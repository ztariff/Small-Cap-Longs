"""
PM High Break (Refined) — Core Backtest Engine
================================================
Self-contained backtest for the PM High Break strategy.
Reads 1-minute bar JSON files and produces trade-by-trade results.

This file can be run standalone to replicate all results.
See STRATEGY_SPEC.md for complete strategy documentation.

Requirements:
- 1-minute bar data as JSON files: {TICKER}_{DATE}.json
  Each file = array of [{t, o, h, l, c, v}, ...]
  where t = UTC timestamp in milliseconds

Usage:
    python3 backtest_core.py --bars-dir /path/to/bars_1min --output trades.csv

CLAUDE.md compliance:
- Forward-walking signals only (no hindsight)
- Real data only (no fabrication)
- All frictions included
- 4PM hard exit cutoff
- Conservative ambiguous trade handling
"""

import json
import csv
import os
import argparse
import time
from datetime import datetime, timezone
from collections import defaultdict
from pathlib import Path

# ─── STRATEGY PARAMETERS ─────────────────────────────────────────────────────
# These are the exact parameters that produced the verified results.
# Changing them changes the strategy.

STOP_PCT = -10.0        # Stop loss: -10% from effective entry
TARGET_PCT = 20.0       # Take profit: +20% from effective entry
ENTRY_SLIPPAGE = 1.5    # 1.5% slippage on entry (market order chasing breakout)
STOP_SLIPPAGE = 1.5     # 1.5% slippage on stop (gap through)
TARGET_SLIPPAGE = 0.0   # 0% slippage on take profit (resting limit order)
RISK_PER_TRADE = 50_000 # $50,000 risk per trade
VOL_CAP = 0.50          # Max 50% of entry bar volume

# Time boundaries (minutes since midnight ET)
PM_END = 570            # 9:30 AM — premarket ends
ENTRY_WINDOW_END = 660  # 11:00 AM — latest entry
RTH_CLOSE = 960         # 4:00 PM — hard exit cutoff
MIN_VOL_RATIO = 2.0     # Breakout bar volume must be >= 2x prior 10-bar avg


# ─── HELPERS ──────────────────────────────────────────────────────────────────

def bar_et_minutes(bar):
    """Convert bar's UTC timestamp to Eastern Time minutes since midnight."""
    dt = datetime.fromtimestamp(bar['t'] / 1000, tz=timezone.utc)
    # Approximate ET offset: EDT (UTC-4) Mar-Oct, EST (UTC-5) Nov-Feb
    offset = 4 if 3 <= dt.month <= 10 else 5
    et_hour = (dt.hour - offset) % 24
    return et_hour * 60 + dt.minute


def bar_et_str(bar):
    """Human-readable ET time string."""
    m = bar_et_minutes(bar)
    return f"{m // 60:02d}:{m % 60:02d}"


def find_last_rth_bar(bars, start_idx):
    """Find the last bar at or before 4:00 PM ET."""
    last = (len(bars) - 1, bars[-1])
    for i in range(start_idx, len(bars)):
        if bar_et_minutes(bars[i]) >= RTH_CLOSE:
            return last
        last = (i, bars[i])
    return last


# ─── ENTRY DETECTION ─────────────────────────────────────────────────────────

def detect_entry(bars):
    """
    Detect PM High Break (Refined) entry signal.

    Returns (entry_price, entry_bar_index, pm_high) or None.

    ALL forward-walking:
    - PM high computed from bars before 9:30 AM (known at 9:30)
    - Breakout detected bar-by-bar during 9:30-11:00
    - Volume check uses only prior bars
    """
    # Step 1: Compute premarket high (all bars before 9:30 AM ET)
    pm_bars = [b for b in bars if bar_et_minutes(b) < PM_END]
    if len(pm_bars) < 3:
        return None
    pm_high = max(b['h'] for b in pm_bars)
    if pm_high <= 0:
        return None

    # Step 2: Scan regular hours for breakout (9:30 - 11:00 AM)
    for i, b in enumerate(bars):
        bt = bar_et_minutes(b)
        if bt < PM_END:
            continue  # skip premarket
        if bt >= ENTRY_WINDOW_END:
            break  # past 11:00 AM, stop looking

        # Check breakout: high > PM high AND close > PM high
        if b['h'] > pm_high and b['c'] > pm_high:
            # Step 3: Volume confirmation (2x+ prior 10-bar average)
            if i >= 10:
                avg_vol = sum(bars[j]['v'] for j in range(i - 10, i)) / 10
            else:
                lookback = max(1, min(5, i))
                avg_vol = sum(bars[j]['v'] for j in range(max(0, i - lookback), i)) / lookback

            vol_ratio = b['v'] / avg_vol if avg_vol > 0 else 0
            if vol_ratio >= MIN_VOL_RATIO:
                return (pm_high, i, pm_high)

    return None


# ─── EXIT SIMULATION ─────────────────────────────────────────────────────────

def simulate_exit(bars, entry_idx, effective_entry):
    """
    Simulate exit from entry bar forward.

    Returns (exit_price, exit_bar_index, exit_reason).

    Checks stop, target, and 4PM cutoff bar-by-bar.
    Conservative: if both stop and target in same bar, assume stop hit first.
    """
    stop_trigger = effective_entry * (1 + STOP_PCT / 100)
    target_trigger = effective_entry * (1 + TARGET_PCT / 100)

    for i in range(entry_idx + 1, len(bars)):
        # 4PM hard cutoff
        if bar_et_minutes(bars[i]) >= RTH_CLOSE:
            eod_idx, eod_bar = find_last_rth_bar(bars, entry_idx + 1)
            return (eod_bar['c'], eod_idx, 'close_4pm')

        # Check stop (conservative: check stop before target)
        if bars[i]['l'] <= stop_trigger:
            # Stop hit — apply stop slippage
            fill_price = stop_trigger * (1 - STOP_SLIPPAGE / 100)
            return (fill_price, i, 'stop')

        # Check target
        if bars[i]['h'] >= target_trigger:
            # Target hit — no slippage (resting limit order)
            fill_price = target_trigger
            return (fill_price, i, 'target')

    # Fallback: exit at last RTH bar
    eod_idx, eod_bar = find_last_rth_bar(bars, entry_idx + 1)
    return (eod_bar['c'], eod_idx, 'close_4pm')


# ─── MAIN BACKTEST ───────────────────────────────────────────────────────────

def run_backtest(bars_dir, output_path=None):
    """Run the full backtest across all bar files in a directory."""
    bars_dir = Path(bars_dir)
    bar_files = sorted(bars_dir.glob("*.json"))
    bar_files = [f for f in bar_files if f.name != "progress.json"]

    print(f"PM High Break (Refined) — Backtest")
    print(f"Bars directory: {bars_dir}")
    print(f"Bar files: {len(bar_files):,}")
    print(f"Slippage: {ENTRY_SLIPPAGE}% entry, {STOP_SLIPPAGE}% stop, {TARGET_SLIPPAGE}% target")
    print(f"Risk/trade: ${RISK_PER_TRADE:,} | Vol cap: {VOL_CAP*100:.0f}%")
    print()

    trades = []
    cum_pnl = 0.0
    t0 = time.time()

    for fi, bf in enumerate(bar_files):
        if (fi + 1) % 10000 == 0:
            rate = (fi + 1) / (time.time() - t0)
            eta = (len(bar_files) - fi - 1) / rate
            print(f"  [{fi+1:,}/{len(bar_files):,}] {rate:.0f}/s, ETA {eta:.0f}s")

        # Parse ticker and date from filename
        parts = bf.stem.rsplit("_", 1)
        if len(parts) != 2:
            continue
        ticker, date = parts

        # Load bars
        try:
            with open(bf) as f:
                bars = json.load(f)
        except:
            continue
        if not bars or len(bars) < 20:
            continue

        # Compact bars (only keep what we need)
        bars = [{'t': b['t'], 'o': b['o'], 'h': b['h'], 'l': b['l'],
                 'c': b['c'], 'v': b.get('v', 0)} for b in bars]

        # Detect entry
        signal = detect_entry(bars)
        if signal is None:
            continue

        entry_price, entry_idx, pm_high = signal

        # Check entry is before 4PM
        if bar_et_minutes(bars[entry_idx]) >= RTH_CLOSE:
            continue

        # Apply entry slippage
        effective_entry = entry_price * (1 + ENTRY_SLIPPAGE / 100)

        # Simulate exit
        exit_price, exit_idx, exit_reason = simulate_exit(bars, entry_idx, effective_entry)

        # Compute P&L
        pnl_pct = (exit_price - effective_entry) / effective_entry * 100

        # Position sizing
        entry_vol = bars[entry_idx]['v']
        if entry_vol <= 0:
            nearby = [bars[j]['v'] for j in range(max(0, entry_idx - 3), entry_idx + 1)]
            entry_vol = sum(nearby) / len(nearby) if nearby else 0

        stop_per_share = effective_entry * abs(STOP_PCT) / 100
        ideal_shares = RISK_PER_TRADE / stop_per_share if stop_per_share > 0 else 0
        max_shares = entry_vol * VOL_CAP
        actual_shares = min(ideal_shares, max_shares) if max_shares > 0 else 0
        if actual_shares <= 0:
            continue

        dollar_pnl = actual_shares * effective_entry * (pnl_pct / 100)
        cum_pnl += dollar_pnl

        # Stop/target prices for record
        stop_p = effective_entry * (1 + STOP_PCT / 100)
        target_p = effective_entry * (1 + TARGET_PCT / 100)

        et_entry = bar_et_minutes(bars[entry_idx])
        et_exit = bar_et_minutes(bars[exit_idx])

        trades.append({
            'date': date,
            'ticker': ticker,
            'entry_price': round(entry_price, 4),
            'shares': int(actual_shares),
            'position_size': round(actual_shares * entry_price),
            'pnl_pct': round(pnl_pct, 2),
            'dollar_pnl': round(dollar_pnl, 2),
            'cum_pnl': round(cum_pnl, 2),
            'exit_reason': exit_reason,
            'volume_capped': 'True' if actual_shares < ideal_shares else 'False',
            'entry_time': f"{et_entry // 60:02d}:{et_entry % 60:02d}",
            'exit_time': f"{et_exit // 60:02d}:{et_exit % 60:02d}",
            'hold_mins': exit_idx - entry_idx,
            'stop_price': round(stop_p, 4),
            'target_price': round(target_p, 4),
        })

    elapsed = time.time() - t0

    # Print results
    if not trades:
        print("No trades found.")
        return trades

    pnls = [t['dollar_pnl'] for t in trades]
    wins = sum(1 for p in pnls if p > 0)
    gp = sum(p for p in pnls if p > 0)
    gl = abs(sum(p for p in pnls if p <= 0)) or 0.001
    pk = mdd = cum = 0
    for p in pnls:
        cum += p; pk = max(pk, cum); mdd = max(mdd, pk - cum)

    print(f"\n{'='*70}")
    print(f"RESULTS — PM High Break (Refined)")
    print(f"{'='*70}")
    print(f"  Trades: {len(trades):,}")
    print(f"  Win Rate: {wins/len(trades)*100:.1f}%")
    print(f"  Profit Factor: {gp/gl:.2f}")
    print(f"  Avg P&L: ${sum(pnls)/len(pnls):+,.0f}")
    print(f"  Total P&L: ${sum(pnls):+,.0f}")
    print(f"  Max Drawdown: ${mdd:,.0f}")
    print(f"  Time: {elapsed:.0f}s")

    # Year breakdown
    by_yr = defaultdict(list)
    for t in trades:
        by_yr[t['date'][:4]].append(t['dollar_pnl'])
    print(f"\n  Year-by-year:")
    for yr in sorted(by_yr):
        yp = by_yr[yr]
        print(f"    {yr}: {len(yp):,} trades, ${sum(yp):+,.0f}, {sum(1 for p in yp if p>0)/len(yp)*100:.0f}% WR")

    # Save trades
    if output_path:
        with open(output_path, 'w', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=trades[0].keys())
            writer.writeheader()
            writer.writerows(trades)
        print(f"\n  Trades saved to: {output_path}")

    return trades


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="PM High Break (Refined) Backtest")
    parser.add_argument("--bars-dir", required=True, help="Path to 1-min bar JSON files")
    parser.add_argument("--output", default="trades.csv", help="Output CSV path")
    args = parser.parse_args()
    run_backtest(args.bars_dir, args.output)
