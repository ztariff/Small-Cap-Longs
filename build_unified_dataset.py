#!/usr/bin/env python3
"""
Build unified dataset combining:
1. Scanner filtered CSV (62,016 rows)
2. Intraday profiles (~49,000 JSON files)
3. Historical shares timeseries
4. DilutionTracker JSON snapshots

Output: unified_dataset.csv with comprehensive edge analysis columns
"""

import csv
import json
import os
from pathlib import Path
from datetime import datetime, timedelta
from collections import defaultdict
import logging

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

PROJECT_ROOT = "/sessions/zen-nifty-hawking/mnt/C-SmallCapLongs"
SCANNER_CSV = f"{PROJECT_ROOT}/scanner/data/daily_scans/all_in_play_filtered.csv"
INTRADAY_DIR = f"{PROJECT_ROOT}/scanner/data/intraday_profiles"
SHARES_CSV = f"{PROJECT_ROOT}/dilution/data/historical_shares/all_shares_timeseries.csv"
DILUTION_DIR = f"{PROJECT_ROOT}/dilution/data"
OUTPUT_CSV = f"{PROJECT_ROOT}/analysis/unified_dataset.csv"

def parse_numeric_string(s):
    """Parse strings like '131,709,245' to int, return None if invalid."""
    if not s or s == "null" or s == "N/A" or s == "-":
        return None
    try:
        return int(s.replace(",", ""))
    except (ValueError, AttributeError):
        return None

def safe_float(v):
    """Safely convert to float, return None if invalid."""
    if v is None or v == "" or v == "null":
        return None
    try:
        return float(v)
    except (ValueError, TypeError):
        return None

def safe_int(v):
    """Safely convert to int, return None if invalid."""
    if v is None or v == "" or v == "null":
        return None
    try:
        return int(v)
    except (ValueError, TypeError):
        return None

class UnifiedDatasetBuilder:
    def __init__(self):
        self.scanner_data = {}  # (ticker, date) -> row dict
        self.intraday_profiles = {}  # (ticker, date) -> profile dict
        self.shares_data = defaultdict(list)  # ticker -> [(period_date, data)]
        self.dilution_data = {}  # ticker -> dilution dict
        self.all_dates = set()
        self.all_tickers = set()
        self.rows = []

    def load_scanner_csv(self):
        """Load scanner CSV into memory, indexed by (ticker, date)."""
        logger.info(f"Loading scanner CSV from {SCANNER_CSV}")
        with open(SCANNER_CSV, 'r') as f:
            reader = csv.DictReader(f)
            count = 0
            for row in reader:
                ticker = row['ticker']
                date = row['date']
                self.scanner_data[(ticker, date)] = row
                self.all_dates.add(date)
                self.all_tickers.add(ticker)
                count += 1
        logger.info(f"  Loaded {count} scanner rows")

    def load_intraday_profiles(self):
        """Load all intraday profile JSONs from directory."""
        logger.info(f"Loading intraday profiles from {INTRADAY_DIR}")
        if not os.path.exists(INTRADAY_DIR):
            logger.warning(f"  Directory not found: {INTRADAY_DIR}")
            return

        count = 0
        missing_count = 0
        for filename in os.listdir(INTRADAY_DIR):
            if not filename.endswith('.json'):
                continue
            try:
                # Parse TICKER_DATE.json
                parts = filename[:-5].rsplit('_', 1)
                if len(parts) != 2:
                    continue
                ticker, date = parts
                filepath = os.path.join(INTRADAY_DIR, filename)
                with open(filepath, 'r') as f:
                    profile = json.load(f)
                    self.intraday_profiles[(ticker, date)] = profile
                    count += 1
            except Exception as e:
                logger.debug(f"  Error loading {filename}: {e}")
                missing_count += 1

        logger.info(f"  Loaded {count} intraday profiles, {missing_count} errors")

    def load_historical_shares(self):
        """Load historical shares timeseries, indexed by ticker."""
        logger.info(f"Loading historical shares from {SHARES_CSV}")
        with open(SHARES_CSV, 'r') as f:
            reader = csv.DictReader(f)
            count = 0
            for row in reader:
                ticker = row['ticker']
                period_date = row.get('period_date') or row.get('filing_date')
                if ticker and period_date:
                    self.shares_data[ticker].append((period_date, row))
                    count += 1
        logger.info(f"  Loaded {count} share records")

    def load_dilution_tracker(self):
        """Load DilutionTracker JSON files, indexed by ticker."""
        logger.info(f"Loading dilution tracker data from {DILUTION_DIR}")
        if not os.path.exists(DILUTION_DIR):
            logger.warning(f"  Directory not found: {DILUTION_DIR}")
            return

        count = 0
        for filename in os.listdir(DILUTION_DIR):
            if not filename.endswith('.json'):
                continue
            if filename == 'remaining_tickers.json' or filename == 'all_profiles.json':
                continue

            try:
                ticker = filename[:-5]  # Remove .json
                filepath = os.path.join(DILUTION_DIR, filename)
                with open(filepath, 'r') as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        self.dilution_data[ticker] = data
                        count += 1
            except Exception as e:
                logger.debug(f"  Error loading {filename}: {e}")

        logger.info(f"  Loaded {count} dilution tracker records")

    def get_shares_for_date(self, ticker, date):
        """Find most recent quarterly shares data on or before given date."""
        if ticker not in self.shares_data:
            return None, None, None

        shares_list = self.shares_data[ticker]
        best_record = None
        best_date = None
        staleness = None

        for period_date, record in shares_list:
            if not period_date or period_date > date:
                continue
            if best_date is None or period_date > best_date:
                best_date = period_date
                best_record = record

        if best_record and best_date:
            try:
                staleness_days = (datetime.strptime(date, '%Y-%m-%d') -
                                datetime.strptime(best_date, '%Y-%m-%d')).days
            except:
                staleness_days = None

            basic_shares = safe_float(best_record.get('basic_shares'))
            diluted_shares = safe_float(best_record.get('diluted_shares'))
            return basic_shares, diluted_shares, staleness_days

        return None, None, None

    def get_prior_scan_info(self, ticker, date):
        """Get prior scanner appearance info for same ticker."""
        date_obj = datetime.strptime(date, '%Y-%m-%d')
        date_minus_30 = (date_obj - timedelta(days=30)).strftime('%Y-%m-%d')
        date_minus_5 = (date_obj - timedelta(days=5)).strftime('%Y-%m-%d')

        prior_gap = None
        prior_close = None
        days_since = None
        appearances_30d = 0
        appearances_5d = 0
        best_prior_date = None

        for (t, d), row in self.scanner_data.items():
            if t != ticker or d >= date:
                continue

            if d > date_minus_30:
                appearances_30d += 1
                if d > date_minus_5:
                    appearances_5d += 1

            if best_prior_date is None or d > best_prior_date:
                best_prior_date = d
                prior_gap = safe_float(row.get('gap_pct'))
                prior_close = safe_float(row.get('close'))

        if best_prior_date:
            try:
                days_since = (datetime.strptime(date, '%Y-%m-%d') -
                             datetime.strptime(best_prior_date, '%Y-%m-%d')).days
            except:
                days_since = None

        return days_since, prior_gap, prior_close, appearances_30d, appearances_5d

    def extract_intraday_metrics(self, ticker, date):
        """Extract all intraday profile metrics."""
        profile = self.intraday_profiles.get((ticker, date))
        if not profile:
            return {}

        metrics = {}

        # Total and window volumes
        metrics['pm_volume'] = safe_float(profile.get('window_details', {}).get('premarket', {}).get('volume'))
        metrics['open_30min_volume'] = safe_float(profile.get('window_details', {}).get('open_30min', {}).get('volume'))
        metrics['morning_volume'] = safe_float(profile.get('window_details', {}).get('morning', {}).get('volume'))
        metrics['midday_volume'] = safe_float(profile.get('window_details', {}).get('midday', {}).get('volume'))
        metrics['afternoon_volume'] = safe_float(profile.get('window_details', {}).get('afternoon', {}).get('volume'))
        metrics['power_hour_volume'] = safe_float(profile.get('window_details', {}).get('power_hour', {}).get('volume'))

        # Volume percentages
        vpct = profile.get('volume_pct_by_window', {})
        metrics['pm_volume_pct'] = safe_float(vpct.get('premarket'))
        metrics['open_30min_volume_pct'] = safe_float(vpct.get('open_30min'))
        metrics['morning_volume_pct'] = safe_float(vpct.get('morning'))
        metrics['midday_volume_pct'] = safe_float(vpct.get('midday'))
        metrics['afternoon_volume_pct'] = safe_float(vpct.get('afternoon'))
        metrics['power_hour_volume_pct'] = safe_float(vpct.get('power_hour'))

        # Premarket price action
        pm_window = profile.get('window_details', {}).get('premarket', {})
        metrics['pm_high'] = safe_float(pm_window.get('high'))
        metrics['pm_low'] = safe_float(pm_window.get('low'))
        metrics['pm_open'] = safe_float(pm_window.get('open'))
        metrics['pm_close'] = safe_float(pm_window.get('close'))

        # Open 30min price action
        open_30_window = profile.get('window_details', {}).get('open_30min', {})
        metrics['open_30min_high'] = safe_float(open_30_window.get('high'))
        metrics['open_30min_low'] = safe_float(open_30_window.get('low'))

        # Peak window and first active
        metrics['peak_volume_window'] = profile.get('peak_volume_window')
        metrics['first_active_window'] = profile.get('first_active_window')

        # Volume by 9:45 (PM + open_30min)
        pm_vol = metrics['pm_volume'] or 0
        o30_vol = metrics['open_30min_volume'] or 0
        metrics['volume_by_945'] = pm_vol + o30_vol if (pm_vol or o30_vol) else None

        return metrics

    def compute_price_metrics(self, scan_row, intraday_metrics):
        """Compute derived price metrics."""
        metrics = {}

        daily_open = safe_float(scan_row.get('open'))
        daily_high = safe_float(scan_row.get('high'))
        daily_low = safe_float(scan_row.get('low'))
        daily_close = safe_float(scan_row.get('close'))

        pm_high = intraday_metrics.get('pm_high')
        open_30_high = intraday_metrics.get('open_30min_high')
        open_30_low = intraday_metrics.get('open_30min_low')

        # open_vs_pm_high: gap from PM high to open
        if daily_open and pm_high and pm_high > 0:
            metrics['open_vs_pm_high_pct'] = ((daily_open - pm_high) / pm_high) * 100
        else:
            metrics['open_vs_pm_high_pct'] = None

        # first_30min_range_pct
        if open_30_high and open_30_low and daily_open and daily_open > 0:
            metrics['first_30min_range_pct'] = ((open_30_high - open_30_low) / daily_open) * 100
        else:
            metrics['first_30min_range_pct'] = None

        # day_range_from_open_pct
        if daily_high and daily_open and daily_open > 0:
            metrics['day_range_from_open_pct'] = ((daily_high - daily_open) / daily_open) * 100
        else:
            metrics['day_range_from_open_pct'] = None

        # day_drawdown_from_open_pct
        if daily_low and daily_open and daily_open > 0:
            metrics['day_drawdown_from_open_pct'] = ((daily_open - daily_low) / daily_open) * 100
        else:
            metrics['day_drawdown_from_open_pct'] = None

        # close_vs_open_pct
        if daily_close and daily_open and daily_open > 0:
            metrics['close_vs_open_pct'] = ((daily_close - daily_open) / daily_open) * 100
        else:
            metrics['close_vs_open_pct'] = None

        # high_in_first_hour (was the day high in pm + open_30min + morning?)
        # Simplified: check if daily_high <= max(pm_high, open_30_high) and close to pm_open
        # For now, just check if peak was in premarket or open_30min
        peak_window = intraday_metrics.get('peak_volume_window')
        metrics['high_in_first_hour'] = peak_window in ['premarket', 'open_30min', 'morning'] if peak_window else None

        return metrics

    def extract_dilution_metrics(self, ticker):
        """Extract dilution tracker metrics for ticker."""
        metrics = {}
        dt = self.dilution_data.get(ticker)

        if not dt:
            metrics['dt_has_data'] = False
            metrics['dt_overall_risk'] = None
            metrics['dt_offering_ability'] = None
            metrics['dt_overhead_supply'] = None
            metrics['dt_cash_need'] = None
            metrics['dt_float_shares'] = None
            metrics['dt_outstanding_shares'] = None
            metrics['dt_atm_capacity'] = None
            metrics['dt_shelf_capacity'] = None
            metrics['dt_baby_shelf_restricted'] = None
            return metrics

        metrics['dt_has_data'] = True
        metrics['dt_overall_risk'] = dt.get('overall_risk')
        metrics['dt_offering_ability'] = dt.get('offering_ability')
        metrics['dt_overhead_supply'] = dt.get('overhead_supply')
        metrics['dt_cash_need'] = dt.get('cash_need')

        # Parse numeric strings
        metrics['dt_float_shares'] = parse_numeric_string(dt.get('float_shares'))
        metrics['dt_outstanding_shares'] = parse_numeric_string(dt.get('outstanding_shares'))
        metrics['dt_atm_capacity'] = parse_numeric_string(dt.get('remaining_atm_capacity'))
        metrics['dt_shelf_capacity'] = parse_numeric_string(dt.get('total_shelf_capacity'))

        # baby_shelf_restriction: convert to Yes/No
        baby_shelf = dt.get('baby_shelf_restriction')
        if baby_shelf in ['Yes', 'No']:
            metrics['dt_baby_shelf_restricted'] = baby_shelf
        else:
            metrics['dt_baby_shelf_restricted'] = None

        return metrics

    def build_dataset(self):
        """Combine all data sources into unified rows."""
        logger.info(f"Building unified dataset with {len(self.scanner_data)} scanner rows")

        for (ticker, date), scan_row in self.scanner_data.items():
            row = {}

            # From Scanner (Pass 1)
            row['date'] = date
            row['ticker'] = ticker
            row['filter_type'] = scan_row.get('filter_type')

            # Daily OHLCV
            row['daily_open'] = safe_float(scan_row.get('open'))
            row['daily_high'] = safe_float(scan_row.get('high'))
            row['daily_low'] = safe_float(scan_row.get('low'))
            row['daily_close'] = safe_float(scan_row.get('close'))
            row['daily_volume'] = safe_float(scan_row.get('volume'))

            # Gap and metrics
            row['gap_pct'] = safe_float(scan_row.get('gap_pct'))
            row['intraday_change_pct'] = safe_float(scan_row.get('intraday_change_pct'))
            row['range_pct'] = safe_float(scan_row.get('range_pct'))
            row['rvol'] = safe_float(scan_row.get('rvol'))
            row['dollar_volume'] = safe_float(scan_row.get('dollar_volume'))
            row['prev_close'] = safe_float(scan_row.get('prev_close'))

            # From Intraday Profiles (Pass 3)
            intraday = self.extract_intraday_metrics(ticker, date)
            row.update(intraday)

            # Computed price metrics
            price_metrics = self.compute_price_metrics(scan_row, intraday)
            row.update(price_metrics)

            # Prior scan context
            days_since, prior_gap, prior_close, app_30d, app_5d = self.get_prior_scan_info(ticker, date)
            row['days_since_last_scan'] = days_since
            row['prev_scan_gap_pct'] = prior_gap
            row['prev_scan_close'] = prior_close
            row['appearances_last_30d'] = app_30d
            row['appearances_last_5d'] = app_5d

            # From Historical Shares
            basic_shares, diluted_shares, staleness = self.get_shares_for_date(ticker, date)
            row['shares_outstanding_est'] = basic_shares
            row['diluted_shares_est'] = diluted_shares
            row['shares_data_staleness_days'] = staleness

            # From DilutionTracker
            dt_metrics = self.extract_dilution_metrics(ticker)
            row.update(dt_metrics)

            self.rows.append(row)

        logger.info(f"Built {len(self.rows)} unified rows")

    def write_output(self):
        """Write unified dataset to CSV."""
        logger.info(f"Writing output to {OUTPUT_CSV}")

        if not self.rows:
            logger.error("No rows to write!")
            return

        # Define column order
        columns = [
            'date', 'ticker', 'filter_type',
            'daily_open', 'daily_high', 'daily_low', 'daily_close', 'daily_volume',
            'gap_pct', 'intraday_change_pct', 'range_pct', 'rvol', 'dollar_volume', 'prev_close',
            'pm_volume', 'pm_volume_pct', 'pm_high', 'pm_low', 'pm_open', 'pm_close',
            'open_30min_volume', 'open_30min_volume_pct', 'open_30min_high', 'open_30min_low',
            'morning_volume', 'morning_volume_pct',
            'midday_volume', 'midday_volume_pct',
            'afternoon_volume', 'afternoon_volume_pct',
            'power_hour_volume', 'power_hour_volume_pct',
            'peak_volume_window', 'first_active_window', 'volume_by_945',
            'open_vs_pm_high_pct', 'first_30min_range_pct', 'day_range_from_open_pct',
            'day_drawdown_from_open_pct', 'close_vs_open_pct', 'high_in_first_hour',
            'days_since_last_scan', 'prev_scan_gap_pct', 'prev_scan_close',
            'appearances_last_30d', 'appearances_last_5d',
            'shares_outstanding_est', 'diluted_shares_est', 'shares_data_staleness_days',
            'dt_has_data', 'dt_overall_risk', 'dt_offering_ability', 'dt_overhead_supply',
            'dt_cash_need', 'dt_float_shares', 'dt_outstanding_shares',
            'dt_atm_capacity', 'dt_shelf_capacity', 'dt_baby_shelf_restricted',
        ]

        os.makedirs(os.path.dirname(OUTPUT_CSV), exist_ok=True)
        with open(OUTPUT_CSV, 'w', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=columns, restval='')
            writer.writeheader()
            writer.writerows(self.rows)

        logger.info(f"  Written {len(self.rows)} rows to {OUTPUT_CSV}")

    def print_stats(self):
        """Print comprehensive statistics."""
        logger.info("=" * 80)
        logger.info("UNIFIED DATASET STATISTICS")
        logger.info("=" * 80)

        logger.info(f"Total rows: {len(self.rows)}")
        logger.info(f"Unique tickers: {len(set(r['ticker'] for r in self.rows))}")
        logger.info(f"Unique dates: {len(set(r['date'] for r in self.rows))}")

        # Check data coverage
        rows_with_intraday = sum(1 for r in self.rows if r.get('pm_volume') is not None)
        logger.info(f"Rows with intraday profiles: {rows_with_intraday} ({100*rows_with_intraday/len(self.rows):.1f}%)")

        rows_with_dilution = sum(1 for r in self.rows if r.get('dt_has_data'))
        logger.info(f"Rows with DilutionTracker data: {rows_with_dilution} ({100*rows_with_dilution/len(self.rows):.1f}%)")

        rows_with_shares = sum(1 for r in self.rows if r.get('shares_outstanding_est') is not None)
        logger.info(f"Rows with shares data: {rows_with_shares} ({100*rows_with_shares/len(self.rows):.1f}%)")

        # Missing data summary
        missing_intraday = len(self.rows) - rows_with_intraday
        missing_dilution = len(self.rows) - rows_with_dilution
        missing_shares = len(self.rows) - rows_with_shares

        logger.info(f"\nMissing data summary:")
        logger.info(f"  Missing intraday profiles: {missing_intraday} rows")
        logger.info(f"  Missing DilutionTracker data: {missing_dilution} rows")
        logger.info(f"  Missing shares data: {missing_shares} rows")

        # Filter type breakdown
        filter_types = defaultdict(int)
        for r in self.rows:
            filter_types[r.get('filter_type', 'Unknown')] += 1
        logger.info(f"\nFilter type breakdown:")
        for ftype, count in sorted(filter_types.items(), key=lambda x: -x[1]):
            logger.info(f"  {ftype}: {count}")

        # Price metrics coverage
        rows_with_pm_high = sum(1 for r in self.rows if r.get('pm_high') is not None)
        rows_with_high_in_hour = sum(1 for r in self.rows if r.get('high_in_first_hour') is not None)
        rows_with_prior_scan = sum(1 for r in self.rows if r.get('days_since_last_scan') is not None)

        logger.info(f"\nDerived metrics coverage:")
        logger.info(f"  Rows with premarket high: {rows_with_pm_high} ({100*rows_with_pm_high/len(self.rows):.1f}%)")
        logger.info(f"  Rows with high-in-first-hour flag: {rows_with_high_in_hour} ({100*rows_with_high_in_hour/len(self.rows):.1f}%)")
        logger.info(f"  Rows with prior scan data: {rows_with_prior_scan} ({100*rows_with_prior_scan/len(self.rows):.1f}%)")

        logger.info("=" * 80)

def main():
    builder = UnifiedDatasetBuilder()

    builder.load_scanner_csv()
    builder.load_intraday_profiles()
    builder.load_historical_shares()
    builder.load_dilution_tracker()

    builder.build_dataset()
    builder.write_output()
    builder.print_stats()

    logger.info(f"Dataset complete: {OUTPUT_CSV}")

if __name__ == '__main__':
    main()
