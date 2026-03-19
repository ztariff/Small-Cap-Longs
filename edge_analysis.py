#!/usr/bin/env python3
"""
Edge Analysis for Small Cap Long Trades
Analyzes unified_dataset.csv to identify statistical edges in getting long small caps.
"""

import pandas as pd
import numpy as np
from pathlib import Path
import sys

# Configuration
DATA_FILE = "/sessions/zen-nifty-hawking/mnt/C-SmallCapLongs/analysis/unified_dataset.csv"
OUTPUT_FILE = "/sessions/zen-nifty-hawking/mnt/C-SmallCapLongs/analysis/edge_findings.txt"

class EdgeAnalyzer:
    def __init__(self, csv_path):
        print("Loading unified dataset...")
        self.df = pd.read_csv(csv_path)
        self.output = []

        # Log startup info
        self.log(f"\n{'='*80}")
        self.log(f"UNIFIED DATASET ANALYSIS")
        self.log(f"{'='*80}\n")
        self.log(f"Total rows: {len(self.df):,}")
        self.log(f"Total columns: {len(self.df.columns)}")
        self.log(f"Date range: {self.df['date'].min()} to {self.df['date'].max()}")
        self.log(f"Unique tickers: {self.df['ticker'].nunique():,}")

    def log(self, msg=""):
        """Print and save to output"""
        print(msg)
        self.output.append(str(msg))

    def save_output(self):
        """Write all output to file"""
        with open(OUTPUT_FILE, 'w') as f:
            f.write('\n'.join(self.output))
        print(f"\nFull output saved to {OUTPUT_FILE}")

    def flag_edge(self, description, win_rate=None, n=None, rr=None):
        """Flag statistically meaningful edges"""
        flags = []
        if win_rate is not None and n is not None:
            if win_rate > 0.55 and n >= 100:
                flags.append(f"⭐ WIN RATE: {win_rate:.1%} (n={n})")
        if rr is not None:
            if rr >= 1.5:
                flags.append(f"⭐ RISK/REWARD: {rr:.2f}")

        if flags:
            self.log(f"  {description}")
            for flag in flags:
                self.log(f"    {flag}")

    def analyze_basic_stats(self):
        """Basic dataset statistics"""
        self.log(f"\n{'='*80}")
        self.log("1. BASIC STATISTICS")
        self.log(f"{'='*80}\n")

        self.log(f"Filter types distribution:")
        for ftype, count in self.df['filter_type'].value_counts().items():
            pct = count / len(self.df) * 100
            self.log(f"  {ftype}: {count:,} ({pct:.1f}%)")

        self.log(f"\nPrice distribution:")
        self.log(f"  Median open: ${self.df['daily_open'].median():.2f}")
        self.log(f"  Mean open: ${self.df['daily_open'].mean():.2f}")
        self.log(f"  Min open: ${self.df['daily_open'].min():.2f}")
        self.log(f"  Max open: ${self.df['daily_open'].max():.2f}")

        self.log(f"\nVolume distribution:")
        self.log(f"  Median daily volume: {self.df['daily_volume'].median():,.0f}")
        self.log(f"  Mean daily volume: {self.df['daily_volume'].mean():,.0f}")
        self.log(f"  Median RVOL: {self.df['rvol'].median():.2f}x")

        self.log(f"\nDaily returns (open-to-close):")
        self.log(f"  Median: {self.df['close_vs_open_pct'].median():.2f}%")
        self.log(f"  Mean: {self.df['close_vs_open_pct'].mean():.2f}%")
        self.log(f"  % days with close > open: {(self.df['close_vs_open_pct'] > 0).sum() / len(self.df) * 100:.1f}%")

    def analyze_gappers(self):
        """Gapper analysis by gap size"""
        self.log(f"\n{'='*80}")
        self.log("2. GAPPER ANALYSIS")
        self.log(f"{'='*80}\n")

        gappers = self.df[self.df['filter_type'].str.contains('GAPPER', na=False)].copy()
        self.log(f"Total gapper events: {len(gappers):,}\n")

        # Create gap buckets
        gap_buckets = [
            (10, 20, "10-20%"),
            (20, 30, "20-30%"),
            (30, 50, "30-50%"),
            (50, 100, "50-100%"),
            (100, 1000, "100%+")
        ]

        for gap_min, gap_max, label in gap_buckets:
            mask = (gappers['gap_pct'] >= gap_min) & (gappers['gap_pct'] < gap_max)
            subset = gappers[mask].copy()
            n = len(subset)

            if n == 0:
                continue

            self.log(f"Gap: {label} (n={n})")

            # Open-to-high (upside from entry)
            o2h = subset['day_range_from_open_pct']  # Already computed as (high-open)/open*100
            self.log(f"  Open-to-high % (upside):")
            self.log(f"    Median: {o2h.median():.2f}%")
            self.log(f"    Mean: {o2h.mean():.2f}%")

            # Open-to-low (downside risk)
            o2l = subset['day_drawdown_from_open_pct']  # Already computed as (open-low)/open*100
            self.log(f"  Open-to-low % (drawdown risk):")
            self.log(f"    Median: {o2l.median():.2f}%")
            self.log(f"    Mean: {o2l.mean():.2f}%")

            # Open-to-close
            o2c = subset['close_vs_open_pct']
            self.log(f"  Open-to-close % (all-day hold):")
            self.log(f"    Median: {o2c.median():.2f}%")
            self.log(f"    Mean: {o2c.mean():.2f}%")

            # Win rate (close > open)
            win_rate = (subset['close_vs_open_pct'] > 0).sum() / n
            self.log(f"  Bull day win rate: {win_rate:.1%}")

            # Scalp win rate (high > open by 5%+)
            scalp_wins = (o2h >= 5.0).sum() / n
            self.log(f"  Scalp opportunity (high > open + 5%): {scalp_wins:.1%}")

            # Risk/reward
            median_upside = o2h.median()
            median_downside = o2l.median()
            rr = median_upside / median_downside if median_downside > 0 else 0
            self.log(f"  Risk/Reward (upside/downside): {rr:.2f}")

            self.flag_edge(f"{label} gap bucket", win_rate=win_rate, n=n, rr=rr)
            self.log()

        # Premarket data comparison
        self.log(f"\nGAPPERS WITH PREMARKET DATA VS WITHOUT:")
        with_pm = gappers[gappers['pm_volume'] > 0]
        without_pm = gappers[gappers['pm_volume'].isna() | (gappers['pm_volume'] == 0)]

        self.log(f"  With PM data: {len(with_pm):,}")
        if len(with_pm) > 0:
            self.log(f"    Median open-to-high: {with_pm['day_range_from_open_pct'].median():.2f}%")
            self.log(f"    Median open-to-low: {with_pm['day_drawdown_from_open_pct'].median():.2f}%")
            self.log(f"    Bull day rate: {(with_pm['close_vs_open_pct'] > 0).sum() / len(with_pm):.1%}")

        self.log(f"  Without PM data: {len(without_pm):,}")
        if len(without_pm) > 0:
            self.log(f"    Median open-to-high: {without_pm['day_range_from_open_pct'].median():.2f}%")
            self.log(f"    Median open-to-low: {without_pm['day_drawdown_from_open_pct'].median():.2f}%")
            self.log(f"    Bull day rate: {(without_pm['close_vs_open_pct'] > 0).sum() / len(without_pm):.1%}")

    def analyze_premarket_signals(self):
        """Premarket signal analysis"""
        self.log(f"\n{'='*80}")
        self.log("3. PREMARKET SIGNAL ANALYSIS")
        self.log(f"{'='*80}\n")

        # Filter rows with PM data
        pm_data = self.df[self.df['pm_volume'] > 0].copy()
        self.log(f"Rows with premarket volume: {len(pm_data):,}\n")

        if len(pm_data) == 0:
            self.log("No premarket data available")
            return

        # PM volume quartiles
        self.log(f"Premarket volume impact:")
        quartiles = pm_data['pm_volume'].quantile([0.25, 0.5, 0.75])

        pm_buckets = [
            (0, quartiles[0.25], "Q1 (lowest)"),
            (quartiles[0.25], quartiles[0.5], "Q2"),
            (quartiles[0.5], quartiles[0.75], "Q3"),
            (quartiles[0.75], pm_data['pm_volume'].max() * 2, "Q4 (highest)")
        ]

        for pm_min, pm_max, label in pm_buckets:
            mask = (pm_data['pm_volume'] >= pm_min) & (pm_data['pm_volume'] < pm_max)
            subset = pm_data[mask]
            n = len(subset)

            if n == 0:
                continue

            self.log(f"  {label} (n={n}):")
            self.log(f"    Median open-to-high: {subset['day_range_from_open_pct'].median():.2f}%")
            self.log(f"    Median open-to-close: {subset['close_vs_open_pct'].median():.2f}%")

        # PM range as predictor
        self.log(f"\nPremarket range impact:")
        pm_data['pm_range_pct'] = ((pm_data['pm_high'] - pm_data['pm_low']) / pm_data['pm_open'] * 100).fillna(0)
        pm_range_quartiles = pm_data[pm_data['pm_range_pct'] > 0]['pm_range_pct'].quantile([0.25, 0.5, 0.75])

        pm_range_buckets = [
            (0, pm_range_quartiles[0.25], "Narrow"),
            (pm_range_quartiles[0.25], pm_range_quartiles[0.5], "Medium-Low"),
            (pm_range_quartiles[0.5], pm_range_quartiles[0.75], "Medium-High"),
            (pm_range_quartiles[0.75], 1000, "Wide")
        ]

        for r_min, r_max, label in pm_range_buckets:
            mask = (pm_data['pm_range_pct'] >= r_min) & (pm_data['pm_range_pct'] < r_max)
            subset = pm_data[mask]
            n = len(subset)

            if n == 0:
                continue

            self.log(f"  {label} (n={n}):")
            self.log(f"    Median intraday range: {subset['range_pct'].median():.2f}%")
            self.log(f"    Median open-to-close: {subset['close_vs_open_pct'].median():.2f}%")

        # Gap above vs below PM high
        self.log(f"\nGap direction vs premarket high:")
        above_pm = pm_data[pm_data['open_vs_pm_high_pct'] > 0]
        below_pm = pm_data[pm_data['open_vs_pm_high_pct'] <= 0]

        self.log(f"  Gapped above PM high (n={len(above_pm)}):")
        self.log(f"    Median open-to-high: {above_pm['day_range_from_open_pct'].median():.2f}%")
        self.log(f"    Median open-to-close: {above_pm['close_vs_open_pct'].median():.2f}%")
        self.log(f"    Bull day rate: {(above_pm['close_vs_open_pct'] > 0).sum() / len(above_pm):.1%}")

        self.log(f"  Gapped below/at PM high (n={len(below_pm)}):")
        self.log(f"    Median open-to-high: {below_pm['day_range_from_open_pct'].median():.2f}%")
        self.log(f"    Median open-to-close: {below_pm['close_vs_open_pct'].median():.2f}%")
        self.log(f"    Bull day rate: {(below_pm['close_vs_open_pct'] > 0).sum() / len(below_pm):.1%}")

        # Volume by 9:45
        self.log(f"\nVolume by 9:45 AM as predictor:")
        vol945_quartiles = pm_data['volume_by_945'].quantile([0.25, 0.5, 0.75])

        vol945_buckets = [
            (0, vol945_quartiles[0.25], "Q1 (slow start)"),
            (vol945_quartiles[0.25], vol945_quartiles[0.5], "Q2"),
            (vol945_quartiles[0.5], vol945_quartiles[0.75], "Q3"),
            (vol945_quartiles[0.75], pm_data['volume_by_945'].max() * 2, "Q4 (hot start)")
        ]

        for v_min, v_max, label in vol945_buckets:
            mask = (pm_data['volume_by_945'] >= v_min) & (pm_data['volume_by_945'] < v_max)
            subset = pm_data[mask]
            n = len(subset)

            if n == 0:
                continue

            o2h = subset['day_range_from_open_pct'].median()
            o2c = subset['close_vs_open_pct'].median()
            self.log(f"  {label} (n={n}): O2H={o2h:.2f}%, O2C={o2c:.2f}%")

    def analyze_volume_profile(self):
        """Volume profile edge analysis"""
        self.log(f"\n{'='*80}")
        self.log("4. VOLUME PROFILE EDGE")
        self.log(f"{'='*80}\n")

        # Peak volume window
        self.log(f"Peak volume window analysis:")
        for window in self.df['peak_volume_window'].value_counts().index:
            if pd.isna(window):
                continue
            subset = self.df[self.df['peak_volume_window'] == window]
            n = len(subset)
            o2h = subset['day_range_from_open_pct'].median()
            o2c = subset['close_vs_open_pct'].median()
            win_rate = (subset['close_vs_open_pct'] > 0).sum() / n
            self.log(f"  {window} (n={n}): O2H={o2h:.2f}%, O2C={o2c:.2f}%, bull={win_rate:.1%}")
            self.flag_edge(f"{window} peak volume", win_rate=win_rate, n=n)

        # First active window
        self.log(f"\nFirst active window analysis:")
        for window in self.df['first_active_window'].value_counts().index:
            if pd.isna(window):
                continue
            subset = self.df[self.df['first_active_window'] == window]
            n = len(subset)
            o2h = subset['day_range_from_open_pct'].median()
            o2c = subset['close_vs_open_pct'].median()
            win_rate = (subset['close_vs_open_pct'] > 0).sum() / n
            self.log(f"  {window} (n={n}): O2H={o2h:.2f}%, O2C={o2c:.2f}%, bull={win_rate:.1%}")
            self.flag_edge(f"{window} first active", win_rate=win_rate, n=n)

        # Volume-only plays (no gap)
        self.log(f"\nVolume-only plays (gap < 5%):")
        no_gap = self.df[self.df['gap_pct'] < 5].copy()

        vol_quartiles = no_gap['daily_volume'].quantile([0.25, 0.5, 0.75])
        vol_buckets = [
            (0, vol_quartiles[0.25], "Q1 (lowest volume)"),
            (vol_quartiles[0.25], vol_quartiles[0.5], "Q2"),
            (vol_quartiles[0.5], vol_quartiles[0.75], "Q3"),
            (vol_quartiles[0.75], no_gap['daily_volume'].max() * 2, "Q4 (highest volume)")
        ]

        for v_min, v_max, label in vol_buckets:
            mask = (no_gap['daily_volume'] >= v_min) & (no_gap['daily_volume'] < v_max)
            subset = no_gap[mask]
            n = len(subset)

            if n == 0:
                continue

            o2h = subset['day_range_from_open_pct'].median()
            win_rate = (subset['close_vs_open_pct'] > 0).sum() / n
            self.log(f"  {label} (n={n}): O2H={o2h:.2f}%, bull={win_rate:.1%}")
            self.flag_edge(f"No-gap {label}", win_rate=win_rate, n=n)

    def analyze_first_30min(self):
        """First 30 minutes analysis"""
        self.log(f"\n{'='*80}")
        self.log("5. FIRST 30 MINUTES ANALYSIS")
        self.log(f"{'='*80}\n")

        df = self.df.copy()
        df['first_30min_range_pct'] = df['first_30min_range_pct'].fillna(0)

        self.log(f"First 30-minute range as predictor:")

        # Create buckets
        f30_quartiles = df[df['first_30min_range_pct'] > 0]['first_30min_range_pct'].quantile([0.25, 0.5, 0.75])

        f30_buckets = [
            (0, f30_quartiles[0.25], "Q1 (narrow)"),
            (f30_quartiles[0.25], f30_quartiles[0.5], "Q2"),
            (f30_quartiles[0.5], f30_quartiles[0.75], "Q3"),
            (f30_quartiles[0.75], df['first_30min_range_pct'].max() * 2, "Q4 (wide)")
        ]

        for r_min, r_max, label in f30_buckets:
            mask = (df['first_30min_range_pct'] >= r_min) & (df['first_30min_range_pct'] < r_max)
            subset = df[mask]
            n = len(subset)

            if n == 0:
                continue

            # Rest of day performance
            morning_vol = subset['morning_volume'].median()
            midday_vol = subset['midday_volume'].median()
            afternoon_vol = subset['afternoon_volume'].median()

            # Estimated returns for each period (using open-to-period patterns)
            # We'll use close_vs_open_pct as proxy
            o2c = subset['close_vs_open_pct'].median()

            self.log(f"  {label} (n={n}):")
            self.log(f"    Median first 30min range: {subset['first_30min_range_pct'].median():.2f}%")
            self.log(f"    Median all-day open-to-close: {o2c:.2f}%")
            self.log(f"    Median daily range: {subset['range_pct'].median():.2f}%")
            self.log(f"    Bull day rate: {(subset['close_vs_open_pct'] > 0).sum() / n:.1%}")

    def analyze_repeat_scanner(self):
        """Repeat scanner hits analysis"""
        self.log(f"\n{'='*80}")
        self.log("6. REPEAT SCANNER HITS")
        self.log(f"{'='*80}\n")

        df = self.df.copy()

        # Appearances in last 5 days
        self.log(f"Multi-day scanner appearances:")
        for apps in sorted(df['appearances_last_5d'].dropna().unique()):
            if apps <= 0:
                continue
            subset = df[df['appearances_last_5d'] == apps]
            n = len(subset)

            if n == 0:
                continue

            o2h = subset['day_range_from_open_pct'].median()
            o2c = subset['close_vs_open_pct'].median()
            win_rate = (subset['close_vs_open_pct'] > 0).sum() / n

            self.log(f"  Hit scanner {int(apps)} times in last 5d (n={n}):")
            self.log(f"    Median open-to-high: {o2h:.2f}%")
            self.log(f"    Median open-to-close: {o2c:.2f}%")
            self.log(f"    Bull day rate: {win_rate:.1%}")
            self.flag_edge(f"Repeat {int(apps)}x in 5d", win_rate=win_rate, n=n)

        # Days since last scan
        self.log(f"\nDays since last scan:")
        df['days_since_last_scan'] = df['days_since_last_scan'].fillna(-1)

        for days in sorted(df[df['days_since_last_scan'] > 0]['days_since_last_scan'].unique()):
            subset = df[df['days_since_last_scan'] == days]
            n = len(subset)

            if n < 50:  # Skip very small buckets
                continue

            o2c = subset['close_vs_open_pct'].median()
            win_rate = (subset['close_vs_open_pct'] > 0).sum() / n

            self.log(f"  {int(days)} days since last scan (n={n}): O2C={o2c:.2f}%, bull={win_rate:.1%}")

    def analyze_price_levels(self):
        """Price level analysis"""
        self.log(f"\n{'='*80}")
        self.log("7. PRICE LEVEL ANALYSIS")
        self.log(f"{'='*80}\n")

        df = self.df.copy()

        price_buckets = [
            (0.50, 1.00, "$0.50-$1.00"),
            (1.00, 2.00, "$1.00-$2.00"),
            (2.00, 5.00, "$2.00-$5.00"),
            (5.00, 10.00, "$5.00-$10.00"),
            (10.00, 20.00, "$10.00-$20.00"),
            (20.00, 100.00, "$20.00+")
        ]

        self.log(f"Performance by price level (at open):\n")

        for p_min, p_max, label in price_buckets:
            mask = (df['daily_open'] >= p_min) & (df['daily_open'] < p_max)
            subset = df[mask]
            n = len(subset)

            if n == 0:
                continue

            o2h = subset['day_range_from_open_pct'].median()
            o2l = subset['day_drawdown_from_open_pct'].median()
            o2c = subset['close_vs_open_pct'].median()
            win_rate = (subset['close_vs_open_pct'] > 0).sum() / n
            rr = o2h / o2l if o2l > 0 else 0

            self.log(f"{label} (n={n}):")
            self.log(f"  Median open-to-high: {o2h:.2f}%")
            self.log(f"  Median open-to-low: {o2l:.2f}%")
            self.log(f"  Median open-to-close: {o2c:.2f}%")
            self.log(f"  Bull day rate: {win_rate:.1%}")
            self.log(f"  Risk/Reward: {rr:.2f}")
            self.flag_edge(f"{label} price level", win_rate=win_rate, n=n, rr=rr)
            self.log()

    def analyze_dollar_volume_rvol(self):
        """Dollar volume and RVOL analysis"""
        self.log(f"\n{'='*80}")
        self.log("8. DOLLAR VOLUME & RVOL ANALYSIS")
        self.log(f"{'='*80}\n")

        df = self.df.copy()
        df['rvol'] = df['rvol'].fillna(0)

        # RVOL impact
        self.log(f"RVOL (relative volume) impact:")
        rvol_quartiles = df[df['rvol'] > 0]['rvol'].quantile([0.25, 0.5, 0.75])

        rvol_buckets = [
            (0, rvol_quartiles[0.25], "Q1 (low RVOL)"),
            (rvol_quartiles[0.25], rvol_quartiles[0.5], "Q2"),
            (rvol_quartiles[0.5], rvol_quartiles[0.75], "Q3"),
            (rvol_quartiles[0.75], df['rvol'].max() * 2, "Q4 (high RVOL)")
        ]

        for r_min, r_max, label in rvol_buckets:
            mask = (df['rvol'] >= r_min) & (df['rvol'] < r_max)
            subset = df[mask]
            n = len(subset)

            if n == 0:
                continue

            o2h = subset['day_range_from_open_pct'].median()
            o2c = subset['close_vs_open_pct'].median()
            win_rate = (subset['close_vs_open_pct'] > 0).sum() / n

            self.log(f"  {label} (n={n}):")
            self.log(f"    Median open-to-high: {o2h:.2f}%")
            self.log(f"    Median open-to-close: {o2c:.2f}%")
            self.log(f"    Bull day rate: {win_rate:.1%}")
            self.flag_edge(f"{label}", win_rate=win_rate, n=n)

        # Dollar volume
        self.log(f"\nDollar volume impact:")
        dv_quartiles = df[df['dollar_volume'] > 0]['dollar_volume'].quantile([0.25, 0.5, 0.75])

        dv_buckets = [
            (0, dv_quartiles[0.25], "Q1 (low $)"),
            (dv_quartiles[0.25], dv_quartiles[0.5], "Q2"),
            (dv_quartiles[0.5], dv_quartiles[0.75], "Q3"),
            (dv_quartiles[0.75], df['dollar_volume'].max() * 2, "Q4 (high $)")
        ]

        for dv_min, dv_max, label in dv_buckets:
            mask = (df['dollar_volume'] >= dv_min) & (df['dollar_volume'] < dv_max)
            subset = df[mask]
            n = len(subset)

            if n == 0:
                continue

            o2h = subset['day_range_from_open_pct'].median()
            win_rate = (subset['close_vs_open_pct'] > 0).sum() / n

            self.log(f"  {label} (n={n}):")
            self.log(f"    Median open-to-high: {o2h:.2f}%")
            self.log(f"    Bull day rate: {win_rate:.1%}")
            self.flag_edge(f"{label}", win_rate=win_rate, n=n)

    def analyze_high_in_first_hour(self):
        """High in first hour analysis"""
        self.log(f"\n{'='*80}")
        self.log("9. HIGH IN FIRST HOUR")
        self.log(f"{'='*80}\n")

        df = self.df.copy()

        # What % of time is daily high hit in first hour?
        high_in_first = (df['high_in_first_hour'] == True).sum()
        total = len(df[df['high_in_first_hour'].notna()])

        self.log(f"Days where the daily high was made in premarket/first hour: {high_in_first}/{total} ({high_in_first/total*100:.1f}%)\n")

        # When high is in first hour vs when it isn't
        self.log(f"Performance when daily high IS in first hour:")
        first_hour_highs = df[df['high_in_first_hour'] == True]
        n = len(first_hour_highs)
        self.log(f"  Count: {n}")
        if n > 0:
            # If high is in first hour, can't make much after
            self.log(f"  Median open-to-high: {first_hour_highs['day_range_from_open_pct'].median():.2f}%")
            # Afternoon should have drawn down
            self.log(f"  Median afternoon return: {first_hour_highs['close_vs_open_pct'].median():.2f}% (limited by early peak)")

        self.log(f"\nPerformance when daily high is NOT in first hour:")
        later_highs = df[df['high_in_first_hour'] == False]
        n = len(later_highs)
        self.log(f"  Count: {n}")
        if n > 0:
            self.log(f"  Median open-to-high: {later_highs['day_range_from_open_pct'].median():.2f}%")
            self.log(f"  Median all-day return: {later_highs['close_vs_open_pct'].median():.2f}%")
            self.log(f"  Bull day rate: {(later_highs['close_vs_open_pct'] > 0).sum() / n:.1%}")

            # Implication: if high is made later, there's continuation potential
            self.flag_edge("Daily high NOT in first hour (continuation potential)",
                          win_rate=(later_highs['close_vs_open_pct'] > 0).sum() / n, n=n)

    def analyze_dilution_tracker(self):
        """Dilution tracker overlay analysis"""
        self.log(f"\n{'='*80}")
        self.log("10. DILUTION TRACKER OVERLAY")
        self.log(f"{'='*80}\n")

        df = self.df.copy()

        with_dt = df[df['dt_has_data'] == True]
        self.log(f"Stocks with dilution tracking data: {len(with_dt):,}\n")

        if len(with_dt) == 0:
            self.log("No dilution tracker data available")
            return

        # Overall risk correlation
        self.log(f"Dilution tracker overall risk impact:")
        for risk_level in sorted(with_dt['dt_overall_risk'].dropna().unique()):
            subset = with_dt[with_dt['dt_overall_risk'] == risk_level]
            n = len(subset)

            if n < 50:
                continue

            o2c = subset['close_vs_open_pct'].median()
            o2h = subset['day_range_from_open_pct'].median()
            win_rate = (subset['close_vs_open_pct'] > 0).sum() / n

            self.log(f"  Risk level '{risk_level}' (n={n}):")
            self.log(f"    Median open-to-high: {o2h:.2f}%")
            self.log(f"    Median open-to-close: {o2c:.2f}%")
            self.log(f"    Bull day rate: {win_rate:.1%}")

        # ATM/Shelf capacity
        self.log(f"\nATM and shelf offerings:")
        has_atm = with_dt[with_dt['dt_atm_capacity'].notna()]
        no_atm = with_dt[with_dt['dt_atm_capacity'].isna()]

        self.log(f"  With ATM capacity (n={len(has_atm)}):")
        if len(has_atm) > 0:
            o2h = has_atm['day_range_from_open_pct'].median()
            win_rate = (has_atm['close_vs_open_pct'] > 0).sum() / len(has_atm)
            self.log(f"    Median open-to-high: {o2h:.2f}%")
            self.log(f"    Bull day rate: {win_rate:.1%}")

        self.log(f"  Without ATM capacity (n={len(no_atm)}):")
        if len(no_atm) > 0:
            o2h = no_atm['day_range_from_open_pct'].median()
            win_rate = (no_atm['close_vs_open_pct'] > 0).sum() / len(no_atm)
            self.log(f"    Median open-to-high: {o2h:.2f}%")
            self.log(f"    Bull day rate: {win_rate:.1%}")

    def run_all(self):
        """Run all analyses"""
        try:
            self.analyze_basic_stats()
            self.analyze_gappers()
            self.analyze_premarket_signals()
            self.analyze_volume_profile()
            self.analyze_first_30min()
            self.analyze_repeat_scanner()
            self.analyze_price_levels()
            self.analyze_dollar_volume_rvol()
            self.analyze_high_in_first_hour()
            self.analyze_dilution_tracker()

            # Final summary
            self.log(f"\n{'='*80}")
            self.log("ANALYSIS COMPLETE")
            self.log(f"{'='*80}\n")

            self.save_output()

        except Exception as e:
            self.log(f"\n❌ ERROR: {str(e)}")
            import traceback
            self.log(traceback.format_exc())
            self.save_output()
            raise

if __name__ == "__main__":
    analyzer = EdgeAnalyzer(DATA_FILE)
    analyzer.run_all()
