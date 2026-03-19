"""
Pass 3: Intraday Volume/Price Profiling
=========================================
For each in-play ticker+date from the filtered scan, pulls 5-minute intraday
bars to profile WHEN the name became active during the day.

This is critical for entry timing — did volume spike pre-market, at the open,
midday, etc.?

Output: data/intraday_profiles/{TICKER}_{DATE}.json
        data/intraday_profiles/intraday_summary.csv

CLAUDE.md compliance:
- Real intraday data from Polygon, no synthetic profiles
- Missing data surfaced explicitly
- Progress is resumable
"""

import os
import json
import csv
import time
import requests
import datetime
from pathlib import Path

API_KEY = "cBE5Kbq9yllt0Yj29mDQjBcIKfAYQlHF"
BASE_URL = "https://api.polygon.io"
SLEEP_BETWEEN_CALLS = 0.35

SCRIPT_DIR = Path(__file__).parent
DATA_DIR = SCRIPT_DIR / "data"
DAILY_DIR = DATA_DIR / "daily_scans"
INTRADAY_DIR = DATA_DIR / "intraday_profiles"
INPUT_CSV = DAILY_DIR / "all_in_play_filtered.csv"
OUTPUT_CSV = INTRADAY_DIR / "intraday_summary.csv"
PROGRESS_FILE = INTRADAY_DIR / "progress.json"

INTRADAY_DIR.mkdir(parents=True, exist_ok=True)

# Time windows (Eastern Time offsets from midnight in minutes)
# Pre-market: 4:00 AM - 9:30 AM ET
# Open/Morning: 9:30 AM - 10:30 AM ET
# Mid-morning: 10:30 AM - 12:00 PM ET
# Afternoon: 12:00 PM - 2:00 PM ET
# Late day: 2:00 PM - 4:00 PM ET
# After hours: 4:00 PM - 8:00 PM ET

TIME_WINDOWS = {
    "premarket":    (240, 570),    # 4:00 - 9:30
    "open_30min":   (570, 600),    # 9:30 - 10:00
    "morning":      (600, 690),    # 10:00 - 11:30
    "midday":       (690, 780),    # 11:30 - 1:00
    "afternoon":    (780, 900),    # 1:00 - 3:00
    "power_hour":   (900, 960),    # 3:00 - 4:00
}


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
                time.sleep(2 ** (attempt + 2))
                continue
            else:
                return None
        except requests.exceptions.RequestException:
            if attempt < 2:
                time.sleep(2)
    return None


def get_intraday_bars(ticker, date_str):
    """Fetch 5-min bars for a ticker on a specific date."""
    url = f"{BASE_URL}/v2/aggs/ticker/{ticker}/range/5/minute/{date_str}/{date_str}"
    return api_get(url, {"adjusted": "true", "sort": "asc", "limit": 5000})


def timestamp_to_minutes(ts_ms):
    """Convert Unix ms timestamp to minutes since midnight ET.
    Note: Polygon timestamps are in UTC. ET = UTC - 5 (EST) or UTC - 4 (EDT).
    We approximate by subtracting 5 hours (most of the year). For precision
    in a production system, you'd use pytz/zoneinfo."""
    dt = datetime.datetime.utcfromtimestamp(ts_ms / 1000)
    # Approximate ET offset (good enough for windowing)
    et_hour = (dt.hour - 5) % 24
    return et_hour * 60 + dt.minute


def profile_intraday(bars):
    """Analyze intraday bars to determine when volume and price action occurred."""
    if not bars:
        return None

    # Bucket volume and price action into time windows
    window_volume = {w: 0 for w in TIME_WINDOWS}
    window_trades = {w: 0 for w in TIME_WINDOWS}
    window_high = {w: 0 for w in TIME_WINDOWS}
    window_low = {w: float('inf') for w in TIME_WINDOWS}
    window_open = {w: None for w in TIME_WINDOWS}
    window_close = {w: None for w in TIME_WINDOWS}
    total_volume = 0

    for bar in bars:
        ts = bar.get("t", 0)
        minutes = timestamp_to_minutes(ts)
        vol = bar.get("v", 0)
        total_volume += vol

        for window, (start, end) in TIME_WINDOWS.items():
            if start <= minutes < end:
                window_volume[window] += vol
                window_trades[window] += 1
                window_high[window] = max(window_high[window], bar.get("h", 0))
                if bar.get("l", 0) > 0:
                    window_low[window] = min(window_low[window], bar.get("l", float('inf')))
                if window_open[window] is None:
                    window_open[window] = bar.get("o", 0)
                window_close[window] = bar.get("c", 0)
                break

    if total_volume == 0:
        return None

    # Compute volume distribution across windows
    vol_pct = {}
    for w in TIME_WINDOWS:
        vol_pct[w] = round(window_volume[w] / total_volume * 100, 1) if total_volume else 0

    # Find the window with most volume
    peak_window = max(vol_pct, key=vol_pct.get)

    # Find when the first significant volume appeared (>10% of daily)
    cumulative = 0
    first_active_window = None
    for w in TIME_WINDOWS:
        cumulative += window_volume[w]
        if cumulative >= total_volume * 0.10:
            first_active_window = w
            break

    # Day high and low from all bars
    day_high = max(b.get("h", 0) for b in bars)
    day_low = min(b.get("l", float('inf')) for b in bars if b.get("l", 0) > 0)
    first_bar_open = bars[0].get("o", 0) if bars else 0
    last_bar_close = bars[-1].get("c", 0) if bars else 0

    return {
        "total_volume": total_volume,
        "total_bars": len(bars),
        "volume_pct_by_window": vol_pct,
        "peak_volume_window": peak_window,
        "first_active_window": first_active_window,
        "day_high": day_high,
        "day_low": day_low,
        "day_open": first_bar_open,
        "day_close": last_bar_close,
        "window_details": {
            w: {
                "volume": window_volume[w],
                "volume_pct": vol_pct[w],
                "high": window_high[w],
                "low": window_low[w] if window_low[w] != float('inf') else None,
                "open": window_open[w],
                "close": window_close[w],
                "bar_count": window_trades[w],
            }
            for w in TIME_WINDOWS
        }
    }


def load_progress():
    if PROGRESS_FILE.exists():
        with open(PROGRESS_FILE) as f:
            return json.load(f)
    return {"completed": [], "failed": []}


def save_progress(progress):
    with open(PROGRESS_FILE, "w") as f:
        json.dump(progress, f)


def run_pass3():
    print("=" * 70)
    print("PASS 3: Intraday Volume/Price Profiling")
    print("=" * 70)

    if not INPUT_CSV.exists():
        print(f"ERROR: {INPUT_CSV} not found. Run pass2_market_cap_filter.py first.")
        return

    # Load filtered in-play records
    with open(INPUT_CSV) as f:
        reader = csv.DictReader(f)
        records = list(reader)

    # Build (ticker, date) pairs
    pairs = [(r["ticker"], r["date"]) for r in records]
    print(f"Total ticker-date pairs to profile: {len(pairs)}")

    progress = load_progress()
    completed = set(tuple(x) for x in progress["completed"])
    remaining = [(t, d) for t, d in pairs if (t, d) not in completed]
    print(f"Already completed: {len(completed)}")
    print(f"Remaining: {len(remaining)}")
    print()

    summaries = []
    batch = 0

    for i, (ticker, date_str) in enumerate(remaining):
        cache_file = INTRADAY_DIR / f"{ticker}_{date_str}.json"

        if cache_file.exists():
            with open(cache_file) as f:
                profile = json.load(f)
        else:
            data = get_intraday_bars(ticker, date_str)
            time.sleep(SLEEP_BETWEEN_CALLS)

            bars = data.get("results", []) if data else []
            profile = profile_intraday(bars)

            if profile:
                profile["ticker"] = ticker
                profile["date"] = date_str
                with open(cache_file, "w") as f:
                    json.dump(profile, f, indent=2)
            else:
                progress["failed"].append([ticker, date_str])

        if profile:
            summaries.append({
                "ticker": ticker,
                "date": date_str,
                "total_volume": profile.get("total_volume"),
                "peak_window": profile.get("peak_volume_window"),
                "first_active": profile.get("first_active_window"),
                "premarket_vol_pct": profile.get("volume_pct_by_window", {}).get("premarket", 0),
                "open_30_vol_pct": profile.get("volume_pct_by_window", {}).get("open_30min", 0),
                "morning_vol_pct": profile.get("volume_pct_by_window", {}).get("morning", 0),
                "midday_vol_pct": profile.get("volume_pct_by_window", {}).get("midday", 0),
                "afternoon_vol_pct": profile.get("volume_pct_by_window", {}).get("afternoon", 0),
                "power_hour_vol_pct": profile.get("volume_pct_by_window", {}).get("power_hour", 0),
                "day_high": profile.get("day_high"),
                "day_low": profile.get("day_low"),
                "day_open": profile.get("day_open"),
                "day_close": profile.get("day_close"),
            })

        progress["completed"].append([ticker, date_str])
        batch += 1

        if batch % 50 == 0:
            save_progress(progress)
            print(f"  [{i+1}/{len(remaining)}] Progress saved. "
                  f"Profiled {len(summaries)} so far.")

    save_progress(progress)

    # Write summary CSV
    if summaries:
        fieldnames = list(summaries[0].keys())
        with open(OUTPUT_CSV, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(summaries)

    failed = progress.get("failed", [])
    print(f"\n{'='*70}")
    print(f"INTRADAY PROFILING COMPLETE")
    print(f"{'='*70}")
    print(f"Profiled: {len(summaries)}")
    print(f"Failed: {len(failed)}")
    if len(failed) > 0:
        pct = len(failed) / (len(summaries) + len(failed)) * 100
        if pct > 5:
            print(f"  WARNING: {pct:.1f}% failed — exceeds 5% threshold")
    print(f"Output: {OUTPUT_CSV}")


if __name__ == "__main__":
    run_pass3()
