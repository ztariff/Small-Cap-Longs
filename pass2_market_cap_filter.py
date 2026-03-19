"""
Pass 2: Market Cap + Ticker Type + Exchange Filter
====================================================
Takes the in-play tickers from Pass 1 and filters to:
  1. Common stocks ONLY (no ETFs, funds, warrants, units, ADRs, etc.)
  2. NYSE / NASDAQ exchanges only
  3. Market cap < $2B

This is critical because Pass 1's grouped daily bars don't include ticker type,
so ETFs, bond funds, and other non-stock products slip through. Pass 2 eliminates
them using Polygon's ticker details endpoint.

Output: data/ticker_details/{TICKER}.json (cached — one-time cost)
        data/daily_scans/all_in_play_filtered.csv
        data/daily_scans/filter_stats.json

CLAUDE.md compliance:
- No fabricated data — market caps and types come from Polygon
- Missing ticker details are surfaced, not silently skipped
- Resumable — ticker details are cached individually
"""

import os
import json
import csv
import time
import requests
import sys
from pathlib import Path

API_KEY = "cBE5Kbq9yllt0Yj29mDQjBcIKfAYQlHF"
BASE_URL = "https://api.polygon.io"

MAX_MARKET_CAP = 2_000_000_000
EXCHANGES = {"XNYS", "XNAS", "XNMS", "XASE"}

# Polygon ticker types for common stocks
# "CS" = Common Stock. We exclude everything else:
# ETF, ETN, FUND, UNIT, RIGHT, WARRANT, PFD (preferred), ADRC, OS, etc.
ALLOWED_TYPES = {"CS"}

SLEEP_BETWEEN_CALLS = 0.35  # ~170 calls/min

SCRIPT_DIR = Path(__file__).parent
DATA_DIR = SCRIPT_DIR / "data"
DAILY_DIR = DATA_DIR / "daily_scans"
DETAILS_DIR = DATA_DIR / "ticker_details"
INPUT_CSV = DAILY_DIR / "all_in_play.csv"
OUTPUT_CSV = DAILY_DIR / "all_in_play_filtered.csv"
STATS_FILE = DAILY_DIR / "filter_stats.json"
PROGRESS_FILE = DETAILS_DIR / "fetch_progress.json"

DETAILS_DIR.mkdir(parents=True, exist_ok=True)


def api_get(url, params=None):
    if params is None:
        params = {}
    params["apiKey"] = API_KEY
    for attempt in range(3):
        try:
            resp = requests.get(url, params=params, timeout=30)
            if resp.status_code == 200:
                return resp.json()
            elif resp.status_code == 429:
                wait = 2 ** (attempt + 2)
                print(f"  Rate limited, waiting {wait}s...")
                time.sleep(wait)
                continue
            elif resp.status_code == 404:
                return {"not_found": True}
            else:
                print(f"  HTTP {resp.status_code} for {url}")
                return None
        except requests.exceptions.RequestException as e:
            if attempt < 2:
                time.sleep(2)
    return None


def get_ticker_details(ticker):
    """Fetch and cache ticker details."""
    cache_file = DETAILS_DIR / f"{ticker}.json"
    if cache_file.exists():
        with open(cache_file) as f:
            return json.load(f)

    url = f"{BASE_URL}/v3/reference/tickers/{ticker}"
    data = api_get(url)
    time.sleep(SLEEP_BETWEEN_CALLS)

    if data and data.get("results"):
        result = data["results"]
        with open(cache_file, "w") as f:
            json.dump(result, f, indent=2)
        return result
    elif data and data.get("not_found"):
        miss = {"ticker": ticker, "not_found": True}
        with open(cache_file, "w") as f:
            json.dump(miss, f)
        return miss
    return None


def run_pass2():
    print("=" * 70)
    print("PASS 2: Market Cap + Type + Exchange Filter")
    print("=" * 70)

    if not INPUT_CSV.exists():
        print(f"ERROR: {INPUT_CSV} not found. Run pass1_daily_scanner.py first.")
        return

    # Load all in-play records
    with open(INPUT_CSV) as f:
        reader = csv.DictReader(f)
        all_records = list(reader)

    print(f"Loaded {len(all_records):,} in-play records")

    # Get unique tickers
    unique_tickers = sorted(set(r["ticker"] for r in all_records))
    print(f"Unique tickers to check: {len(unique_tickers):,}")

    # Check cache
    cached = sum(1 for t in unique_tickers if (DETAILS_DIR / f"{t}.json").exists())
    to_fetch = len(unique_tickers) - cached
    print(f"Already cached: {cached:,}")
    print(f"Need to fetch: {to_fetch:,}")
    if to_fetch > 0:
        est_minutes = (to_fetch * SLEEP_BETWEEN_CALLS) / 60
        print(f"Estimated time: ~{est_minutes:.0f} minutes")
    print()

    stats = {
        "total_tickers": len(unique_tickers),
        "passed_filter": 0,
        "failed_market_cap": 0,
        "failed_exchange": 0,
        "failed_type": 0,
        "not_found": 0,
        "fetch_errors": 0,
        "no_market_cap_data": 0,
    }

    ticker_status = {}
    type_counts = {}  # Track what types we're seeing

    for i, ticker in enumerate(unique_tickers):
        try:
            details = get_ticker_details(ticker)
        except KeyboardInterrupt:
            print(f"\n\nInterrupted at ticker {i+1}/{len(unique_tickers)}.")
            print("Cached ticker details are preserved. Re-run to continue.")
            sys.exit(0)

        if details is None:
            stats["fetch_errors"] += 1
            ticker_status[ticker] = "fetch_error"
            continue

        if details.get("not_found"):
            stats["not_found"] += 1
            ticker_status[ticker] = "not_found"
            continue

        # ─── TYPE CHECK (most important — kills ETFs, funds, warrants) ───
        ticker_type = details.get("type", "")
        type_counts[ticker_type] = type_counts.get(ticker_type, 0) + 1

        if ticker_type not in ALLOWED_TYPES:
            stats["failed_type"] += 1
            ticker_status[ticker] = f"fail_type_{ticker_type}"
            continue

        # ─── EXCHANGE CHECK ──────────────────────────────────────────────
        exchange = details.get("primary_exchange", "")
        if exchange not in EXCHANGES:
            stats["failed_exchange"] += 1
            ticker_status[ticker] = "fail_exchange"
            continue

        # ─── MARKET CAP CHECK ────────────────────────────────────────────
        market_cap = details.get("market_cap")
        if market_cap is None:
            # No market cap data — keep it but flag it
            stats["no_market_cap_data"] += 1
            ticker_status[ticker] = "pass_no_mcap"
            continue

        if market_cap > MAX_MARKET_CAP:
            stats["failed_market_cap"] += 1
            ticker_status[ticker] = "fail_mcap"
            continue

        stats["passed_filter"] += 1
        ticker_status[ticker] = "pass"

        if (i + 1) % 500 == 0:
            print(f"  [{i+1:,}/{len(unique_tickers):,}] "
                  f"Passed: {stats['passed_filter']:,} | "
                  f"Type fail: {stats['failed_type']:,} | "
                  f"MCap fail: {stats['failed_market_cap']:,}")

    # Filter records
    passing_tickers = {t for t, s in ticker_status.items()
                       if s in ("pass", "pass_no_mcap")}
    filtered_records = [r for r in all_records if r["ticker"] in passing_tickers]

    # Write filtered CSV
    if filtered_records:
        fieldnames = list(filtered_records[0].keys())
        with open(OUTPUT_CSV, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(filtered_records)

    # Write stats
    stats["total_records_in"] = len(all_records)
    stats["total_records_out"] = len(filtered_records)
    stats["unique_passing_tickers"] = len(passing_tickers)
    stats["type_distribution"] = type_counts
    with open(STATS_FILE, "w") as f:
        json.dump(stats, f, indent=2)

    print(f"\n{'='*70}")
    print(f"FILTER COMPLETE")
    print(f"{'='*70}")
    print(f"Tickers checked: {stats['total_tickers']:,}")
    print(f"  Passed (CS, <$2B, NYSE/NASDAQ): {stats['passed_filter']:,}")
    print(f"  Passed (no mcap data, kept):     {stats['no_market_cap_data']:,}")
    print(f"  Failed type (ETFs/funds/etc):    {stats['failed_type']:,}")
    print(f"  Failed market cap (>$2B):        {stats['failed_market_cap']:,}")
    print(f"  Failed exchange:                 {stats['failed_exchange']:,}")
    print(f"  Not found:                       {stats['not_found']:,}")
    print(f"  Fetch errors:                    {stats['fetch_errors']:,}")
    if stats['fetch_errors'] > 0:
        pct = stats['fetch_errors'] / stats['total_tickers'] * 100
        print(f"  WARNING: {pct:.1f}% fetch errors — consider re-running")
    print(f"\nTicker type distribution:")
    for t_type, count in sorted(type_counts.items(), key=lambda x: -x[1]):
        marker = " <-- KEPT" if t_type in ALLOWED_TYPES else ""
        print(f"  {t_type or '(empty)'}: {count:,}{marker}")
    print(f"\nRecords: {stats['total_records_in']:,} -> {stats['total_records_out']:,}")
    print(f"Unique passing tickers: {len(passing_tickers):,}")
    print(f"Output: {OUTPUT_CSV}")


if __name__ == "__main__":
    run_pass2()
