"""
Pass 1: Small Cap Daily Scanner
================================
Scans every trading day over 5 years using Polygon Grouped Daily Bars.
Identifies "in play" small caps using two filters:

  Filter A — GAPPERS: 10%+ gap at the open (today's open vs yesterday's close)
             with RVOL 2x+. Catches names with overnight catalysts.

  Filter B — VOLUME MONSTERS: RVOL 3x+ with $1M+ dollar volume, regardless of
             gap size. Catches names that develop volume intraday (11 AM runners,
             midday breakouts, names that slowly get discovered).

Gap = (today_open - yesterday_close) / yesterday_close
This requires tracking prior close per ticker as we walk forward chronologically.

Output: JSON files per day in data/daily_scans/
        Summary CSV: data/daily_scans/all_in_play.csv

CLAUDE.md compliance:
- No fabricated data — every number comes from Polygon API
- No silent gaps — missing days are logged and counted
- All output written to files, not just stdout
"""

import os
import json
import csv
import time
import requests
import datetime
import sys
from collections import defaultdict
from pathlib import Path

# ─── CONFIG ───────────────────────────────────────────────────────────────────
API_KEY = "cBE5Kbq9yllt0Yj29mDQjBcIKfAYQlHF"
BASE_URL = "https://api.polygon.io"

# Scanner parameters
LOOKBACK_YEARS = 5
MIN_PRICE = 0.50          # Filter out sub-penny / ultra-low-price junk
MAX_PRICE = 30.00         # Small cap runners typically under $30

# Filter A — Gappers
MIN_GAP_PCT = 10.0        # 10%+ gap at open vs prior close
MIN_GAP_RVOL = 2.0        # At least 2x relative volume on gap days
MIN_GAP_DOLLAR_VOL = 500_000  # At least $500K dollar volume for gappers

# Filter B — Volume Monsters (no gap required)
MIN_MONSTER_RVOL = 3.0    # 3x+ relative volume to qualify without a gap
MIN_MONSTER_DOLLAR_VOL = 1_000_000  # $1M+ dollar volume floor for volume plays

# Rate limiting
CALLS_PER_MINUTE = 200    # Conservative for top-tier plan
SLEEP_BETWEEN_CALLS = 60.0 / CALLS_PER_MINUTE

# Paths
SCRIPT_DIR = Path(__file__).parent
DATA_DIR = SCRIPT_DIR / "data"
DAILY_DIR = DATA_DIR / "daily_scans"
DETAILS_DIR = DATA_DIR / "ticker_details"
SUMMARY_CSV = DAILY_DIR / "all_in_play.csv"
PROGRESS_FILE = DAILY_DIR / "progress.json"
VOLUME_HISTORY_FILE = DATA_DIR / "volume_history.json"
PRIOR_CLOSE_FILE = DATA_DIR / "prior_closes.json"
ERROR_LOG = DAILY_DIR / "errors.log"

DAILY_DIR.mkdir(parents=True, exist_ok=True)
DETAILS_DIR.mkdir(parents=True, exist_ok=True)


def log_error(msg):
    """Append error to log file."""
    with open(ERROR_LOG, "a") as f:
        f.write(f"{datetime.datetime.now().isoformat()} | {msg}\n")
    print(f"  [ERROR] {msg}")


def api_get(url, params=None):
    """Make a GET request to Polygon with retry logic."""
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
            else:
                log_error(f"HTTP {resp.status_code} for {url}: {resp.text[:200]}")
                return None
        except requests.exceptions.RequestException as e:
            log_error(f"Request failed for {url}: {e}")
            if attempt < 2:
                time.sleep(2)
    return None


def get_trading_days(start_date, end_date):
    """Generate list of weekdays. Holidays will return empty from API."""
    days = []
    current = start_date
    while current <= end_date:
        if current.weekday() < 5:
            days.append(current)
        current += datetime.timedelta(days=1)
    return days


def get_grouped_daily(date_str):
    """Fetch grouped daily bars for all tickers on a given date."""
    url = f"{BASE_URL}/v2/aggs/grouped/locale/us/market/stocks/{date_str}"
    return api_get(url, {"adjusted": "true"})


def load_progress():
    """Load progress to allow resuming interrupted runs."""
    if PROGRESS_FILE.exists():
        with open(PROGRESS_FILE) as f:
            return json.load(f)
    return {"completed_dates": [], "failed_dates": []}


def save_progress(progress):
    with open(PROGRESS_FILE, "w") as f:
        json.dump(progress, f)


def load_volume_history():
    """Load rolling volume history for RVOL calculation."""
    if VOLUME_HISTORY_FILE.exists():
        with open(VOLUME_HISTORY_FILE) as f:
            return json.load(f)
    return {}


def save_volume_history(vol_hist):
    with open(VOLUME_HISTORY_FILE, "w") as f:
        json.dump(vol_hist, f)


def load_prior_closes():
    """Load prior day close prices for gap calculation."""
    if PRIOR_CLOSE_FILE.exists():
        with open(PRIOR_CLOSE_FILE) as f:
            return json.load(f)
    return {}


def save_prior_closes(prior_closes):
    with open(PRIOR_CLOSE_FILE, "w") as f:
        json.dump(prior_closes, f)


def compute_rvol(ticker, today_volume, vol_history):
    """Compute relative volume vs 20-day average.
    Returns (rvol_ratio, avg_volume). Returns (None, None) if insufficient history."""
    hist = vol_history.get(ticker, [])
    if len(hist) < 5:  # Need at least 5 days for meaningful RVOL
        return None, None
    avg = sum(hist[-20:]) / len(hist[-20:])
    if avg == 0:
        return None, None
    return today_volume / avg, avg


def scan_single_day(date_str, vol_history, prior_closes, progress):
    """Scan one trading day and return list of in-play tickers."""
    daily_file = DAILY_DIR / f"{date_str}.json"
    if daily_file.exists():
        # Already processed — load and return
        with open(daily_file) as f:
            return json.load(f)

    print(f"Scanning {date_str}...")
    data = get_grouped_daily(date_str)
    time.sleep(SLEEP_BETWEEN_CALLS)

    if not data or data.get("resultsCount", 0) == 0:
        if data and data.get("resultsCount") == 0:
            print(f"  No results for {date_str} (likely holiday)")
        else:
            log_error(f"Failed to fetch grouped daily for {date_str}")
            progress["failed_dates"].append(date_str)
        return []

    results = data.get("results", [])
    candidates = []

    for bar in results:
        ticker = bar.get("T", "")
        close = bar.get("c", 0)
        open_price = bar.get("o", 0)
        high = bar.get("h", 0)
        low = bar.get("l", 0)
        volume = bar.get("v", 0)
        vwap = bar.get("vw", 0)

        # Skip non-stock tickers (options, indices, etc.)
        if ":" in ticker or len(ticker) > 5:
            continue

        # Price filter
        if close < MIN_PRICE or close > MAX_PRICE:
            # Still update prior close and volume history even if filtered
            prior_closes[ticker] = close
            if ticker not in vol_history:
                vol_history[ticker] = []
            vol_history[ticker].append(volume)
            vol_history[ticker] = vol_history[ticker][-30:]
            continue

        # Dollar volume
        dollar_volume = volume * vwap if vwap else volume * close

        # ─── GAP CALCULATION ─────────────────────────────────────────
        # Gap = (today's open - yesterday's close) / yesterday's close
        # This is the true overnight gap, measured at 9:30 AM open print
        prev_close = prior_closes.get(ticker)
        gap_pct = None
        if prev_close and prev_close > 0 and open_price > 0:
            gap_pct = ((open_price - prev_close) / prev_close) * 100

        # Intraday change (open to close)
        intraday_change_pct = 0
        if open_price > 0:
            intraday_change_pct = ((close - open_price) / open_price) * 100

        # Intraday range as % of open
        range_pct = 0
        if open_price > 0:
            range_pct = ((high - low) / open_price) * 100

        # ─── RVOL CALCULATION ────────────────────────────────────────
        rvol, avg_vol = compute_rvol(ticker, volume, vol_history)

        # Update volume history AFTER computing RVOL (use prior days only)
        if ticker not in vol_history:
            vol_history[ticker] = []
        vol_history[ticker].append(volume)
        vol_history[ticker] = vol_history[ticker][-30:]

        # Update prior close for tomorrow's gap calculation
        prior_closes[ticker] = close

        # ─── FILTER A: GAPPERS ───────────────────────────────────────
        # 10%+ gap at the open with 2x+ RVOL and minimum dollar volume
        is_gapper = False
        if (gap_pct is not None
                and gap_pct >= MIN_GAP_PCT
                and rvol is not None
                and rvol >= MIN_GAP_RVOL
                and dollar_volume >= MIN_GAP_DOLLAR_VOL):
            is_gapper = True

        # Also catch gappers without RVOL history if they have big dollar volume
        # (new tickers, recently listed, ticker changes)
        if (gap_pct is not None
                and gap_pct >= MIN_GAP_PCT
                and rvol is None
                and dollar_volume >= MIN_MONSTER_DOLLAR_VOL):
            is_gapper = True

        # ─── FILTER B: VOLUME MONSTERS ───────────────────────────────
        # 3x+ RVOL with $1M+ dollar volume — no gap required
        # These are names that develop volume during the session
        is_volume_monster = False
        if (rvol is not None
                and rvol >= MIN_MONSTER_RVOL
                and dollar_volume >= MIN_MONSTER_DOLLAR_VOL):
            is_volume_monster = True

        # ─── BUILD RESULT ────────────────────────────────────────────
        if is_gapper or is_volume_monster:
            reasons = []
            filter_type = []

            if is_gapper:
                filter_type.append("GAPPER")
                reasons.append(f"Gap +{gap_pct:.1f}%")
                if rvol is not None:
                    reasons.append(f"RVOL {rvol:.1f}x")
                reasons.append(f"$vol ${dollar_volume:,.0f}")

            if is_volume_monster:
                filter_type.append("VOLUME")
                if not is_gapper:  # Avoid duplicate info
                    reasons.append(f"RVOL {rvol:.1f}x")
                    reasons.append(f"$vol ${dollar_volume:,.0f}")
                    if gap_pct is not None:
                        reasons.append(f"Gap {gap_pct:+.1f}%")

            candidates.append({
                "ticker": ticker,
                "date": date_str,
                "open": open_price,
                "high": high,
                "low": low,
                "close": close,
                "volume": volume,
                "vwap": round(vwap, 4) if vwap else None,
                "dollar_volume": round(dollar_volume, 2),
                "gap_pct": round(gap_pct, 2) if gap_pct is not None else None,
                "intraday_change_pct": round(intraday_change_pct, 2),
                "range_pct": round(range_pct, 2),
                "rvol": round(rvol, 2) if rvol else None,
                "avg_volume_20d": round(avg_vol, 0) if avg_vol else None,
                "prev_close": round(prev_close, 4) if prev_close else None,
                "filter_type": "+".join(filter_type),
                "reason": "; ".join(reasons)
            })

    # Sort by dollar volume descending
    candidates.sort(key=lambda x: x["dollar_volume"], reverse=True)

    # Save daily results
    with open(daily_file, "w") as f:
        json.dump(candidates, f, indent=2)

    # Count by filter type
    gapper_count = sum(1 for c in candidates if "GAPPER" in c["filter_type"])
    volume_count = sum(1 for c in candidates if "VOLUME" in c["filter_type"])
    both_count = sum(1 for c in candidates if "GAPPER" in c["filter_type"] and "VOLUME" in c["filter_type"])

    print(f"  Found {len(candidates)} in-play "
          f"({gapper_count} gappers, {volume_count} volume, {both_count} both) "
          f"out of {len(results)} total tickers")
    return candidates


def run_pass1():
    """Main entry point for Pass 1 scanner."""
    print("=" * 70)
    print("PASS 1: Small Cap Daily Scanner")
    print("=" * 70)
    print(f"Lookback: {LOOKBACK_YEARS} years")
    print(f"Filter A (Gappers): Gap >= {MIN_GAP_PCT}% at open, "
          f"RVOL >= {MIN_GAP_RVOL}x, $vol >= ${MIN_GAP_DOLLAR_VOL:,.0f}")
    print(f"Filter B (Volume):  RVOL >= {MIN_MONSTER_RVOL}x, "
          f"$vol >= ${MIN_MONSTER_DOLLAR_VOL:,.0f}")
    print(f"Price range: ${MIN_PRICE} - ${MAX_PRICE}")
    print()

    # Date range
    end_date = datetime.date.today()
    start_date = end_date - datetime.timedelta(days=365 * LOOKBACK_YEARS)
    trading_days = get_trading_days(start_date, end_date)
    print(f"Date range: {start_date} to {end_date} "
          f"({len(trading_days)} potential trading days)")

    # Load state
    progress = load_progress()
    vol_history = load_volume_history()
    prior_closes = load_prior_closes()
    completed = set(progress["completed_dates"])

    # Filter to remaining days
    remaining = [d for d in trading_days if d.isoformat() not in completed]
    print(f"Already completed: {len(completed)} days")
    print(f"Remaining: {len(remaining)} days")
    print()

    all_in_play = []
    batch_count = 0

    for i, day in enumerate(remaining):
        date_str = day.isoformat()
        try:
            candidates = scan_single_day(date_str, vol_history, prior_closes, progress)
            all_in_play.extend(candidates)

            progress["completed_dates"].append(date_str)
            batch_count += 1

            # Save progress every 10 days
            if batch_count % 10 == 0:
                save_progress(progress)
                save_volume_history(vol_history)
                save_prior_closes(prior_closes)
                print(f"  [{i+1}/{len(remaining)}] Progress saved. "
                      f"Total in-play tickers so far: {len(all_in_play)}")

        except KeyboardInterrupt:
            print("\n\nInterrupted! Saving progress...")
            save_progress(progress)
            save_volume_history(vol_history)
            save_prior_closes(prior_closes)
            print(f"Progress saved. Resume by running again.")
            sys.exit(0)
        except Exception as e:
            log_error(f"Unexpected error on {date_str}: {e}")
            progress["failed_dates"].append(date_str)

    # Final save
    save_progress(progress)
    save_volume_history(vol_history)
    save_prior_closes(prior_closes)

    # Write summary CSV — rebuild from all daily JSON files for completeness
    print(f"\nWriting summary CSV...")
    all_records = []
    for f in sorted(DAILY_DIR.glob("2*.json")):
        with open(f) as fh:
            records = json.load(fh)
            all_records.extend(records)

    if all_records:
        all_records.sort(key=lambda x: (x["date"], -x["dollar_volume"]))
        fieldnames = ["date", "ticker", "open", "high", "low", "close", "volume",
                      "vwap", "dollar_volume", "gap_pct", "intraday_change_pct",
                      "range_pct", "rvol", "avg_volume_20d", "prev_close",
                      "filter_type", "reason"]
        with open(SUMMARY_CSV, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(all_records)
        print(f"Summary CSV: {SUMMARY_CSV}")

    # Stats
    unique_tickers = set(r["ticker"] for r in all_records)
    gapper_records = [r for r in all_records if "GAPPER" in r.get("filter_type", "")]
    volume_records = [r for r in all_records if "VOLUME" in r.get("filter_type", "")]
    failed = progress.get("failed_dates", [])
    total_days = len(progress["completed_dates"])

    print(f"\n{'='*70}")
    print(f"SCAN COMPLETE")
    print(f"{'='*70}")
    print(f"Days scanned: {total_days}")
    print(f"Days failed: {len(failed)}")
    if failed:
        print(f"  Failed dates: {failed[:20]}{'...' if len(failed) > 20 else ''}")
        pct_failed = len(failed) / (total_days + len(failed)) * 100
        if pct_failed > 5:
            print(f"  WARNING: {pct_failed:.1f}% of days failed — "
                  f"exceeds 5% threshold per CLAUDE.md")
            print(f"  Consider re-running to fetch missing days.")
    print(f"Total in-play records: {len(all_records)}")
    print(f"  Gapper hits: {len(gapper_records)}")
    print(f"  Volume monster hits: {len(volume_records)}")
    print(f"Unique tickers: {len(unique_tickers)}")
    print(f"Output: {SUMMARY_CSV}")


if __name__ == "__main__":
    run_pass1()
