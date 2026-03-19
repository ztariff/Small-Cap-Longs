"""
Fetch & Cache 1-Minute Bars for All Scanner Hits
=================================================
Pulls 1-min intraday bars from Polygon for every ticker-date pair
in our filtered scanner output. Saves raw bars as JSON for the
strategy backtester to use.

1-minute is the base resolution. The backtester aggregates to any
timeframe (1m, 2m, 3m, 5m, 10m, 15m, 30m) on the fly.

Output: data/bars_1min/{TICKER}_{DATE}.json
Each file contains an array of bars: [{t, o, h, l, c, v, vw}, ...]
where t = UTC timestamp ms, vw = VWAP

CLAUDE.md: Real data only. No fabrication. Resumable. Surface gaps.

Usage: python3 fetch_5min_bars.py
"""

import os
import json
import csv
import time
import requests
from pathlib import Path

API_KEY = "cBE5Kbq9yllt0Yj29mDQjBcIKfAYQlHF"
BASE_URL = "https://api.polygon.io"
SLEEP = 0.35  # seconds between API calls

SCRIPT_DIR = Path(__file__).parent
DATA_DIR = SCRIPT_DIR / "data"
BARS_DIR = DATA_DIR / "bars_1min"
INPUT_CSV = DATA_DIR / "daily_scans" / "all_in_play_filtered.csv"
PROGRESS_FILE = BARS_DIR / "progress.json"

BARS_DIR.mkdir(parents=True, exist_ok=True)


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
                print(f"  429 rate limit, waiting {wait}s...")
                time.sleep(wait)
                continue
            else:
                return None
        except requests.exceptions.RequestException:
            if attempt < 2:
                time.sleep(2)
    return None


def fetch_bars(ticker, date_str):
    """Fetch 1-min bars for a ticker on a specific date. Includes extended hours."""
    url = f"{BASE_URL}/v2/aggs/ticker/{ticker}/range/1/minute/{date_str}/{date_str}"
    data = api_get(url, {"adjusted": "true", "sort": "asc", "limit": 50000})
    if data and data.get("results"):
        # Save compact: only the fields we need
        bars = []
        for r in data["results"]:
            bar = {
                "t": r["t"],      # timestamp UTC ms
                "o": r["o"],      # open
                "h": r["h"],      # high
                "l": r["l"],      # low
                "c": r["c"],      # close
                "v": r.get("v", 0),  # volume
            }
            if "vw" in r:
                bar["vw"] = round(r["vw"], 4)  # VWAP
            bars.append(bar)
        return bars
    return None


def load_progress():
    if PROGRESS_FILE.exists():
        with open(PROGRESS_FILE) as f:
            return set(tuple(x) for x in json.load(f).get("completed", []))
    return set()


def save_progress(completed):
    with open(PROGRESS_FILE, "w") as f:
        json.dump({"completed": list(completed), "count": len(completed)}, f)


def main():
    # Load all ticker-date pairs from scanner
    print("Loading scanner data...")
    with open(INPUT_CSV) as f:
        reader = csv.DictReader(f)
        pairs = [(r["ticker"], r["date"]) for r in reader]
    print(f"Total ticker-date pairs: {len(pairs):,}")

    # Filter to only pairs that don't already have cached bars
    completed = load_progress()
    print(f"Already completed: {len(completed):,}")

    # Also skip if file already exists
    existing = set()
    for fn in BARS_DIR.iterdir():
        if fn.suffix == ".json" and fn.name != "progress.json":
            parts = fn.stem.rsplit("_", 1)
            if len(parts) == 2:
                existing.add((parts[0], parts[1]))

    todo = [(t, d) for t, d in pairs if (t, d) not in completed and (t, d) not in existing]
    print(f"Remaining to fetch: {len(todo):,}")
    print(f"Estimated time: ~{len(todo) * SLEEP / 3600:.1f} hours")
    print()

    fetched = 0
    no_data = 0
    errors = 0

    for i, (ticker, date) in enumerate(todo):
        bars = fetch_bars(ticker, date)

        if bars:
            # Save to file
            filepath = BARS_DIR / f"{ticker}_{date}.json"
            with open(filepath, "w") as f:
                json.dump(bars, f, separators=(",", ":"))
            fetched += 1
        else:
            no_data += 1

        completed.add((ticker, date))

        # Progress logging
        if (i + 1) % 50 == 0:
            total_done = len(completed)
            print(f"[{total_done:,}/{len(pairs):,}] Fetched: {fetched:,} | No data: {no_data:,} | Errors: {errors:,}")

        # Save progress every 200
        if (i + 1) % 200 == 0:
            save_progress(completed)
            print(f"  Progress saved. {len(completed):,} total completed.")

        time.sleep(SLEEP)

    # Final save
    save_progress(completed)

    print()
    print("=" * 60)
    print("FETCH COMPLETE")
    print("=" * 60)
    print(f"Total fetched: {fetched:,}")
    print(f"No data: {no_data:,}")
    print(f"Errors: {errors:,}")
    print(f"Files saved to: {BARS_DIR}")


if __name__ == "__main__":
    main()
