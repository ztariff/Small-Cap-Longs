# KITE Backtest Fix — Critical Issues

## Problem #1: Missing Scanner Universe Filter (THE BIG ONE)

The PM High Break strategy only applies to stocks that qualified for the daily scanner on that specific date. You CANNOT just run PM high break on every stock — that produces 39K garbage trades instead of 14K qualified ones.

**The scanner criteria (a stock must meet ONE of these on that specific date):**

- **Gapper:** Gap ≥10% (today's open vs yesterday's close) AND RVOL ≥2x AND dollar volume ≥$500K
- **Volume Monster:** RVOL ≥3x AND dollar volume ≥$1M (no gap required)

**Additional filters:**
- Market cap < $2B
- NYSE or NASDAQ only
- Common stock only (no ETFs, warrants, preferred shares)
- Price: $0.50 - $30.00

**How to implement in KITE:**
On each date, before looking for PM high breaks, you must first determine which stocks qualify. You need:
1. Yesterday's close for each stock (for gap calculation)
2. 20-day average volume (for RVOL calculation)
3. Today's daily volume (for RVOL and dollar volume)
4. Market cap (for the <$2B filter)

If KITE cannot compute these in real-time, use the pre-computed scanner output file: `PMBreak_Refined_trades.csv` contains every qualifying (ticker, date) pair. You can extract the unique (ticker, date) pairs from this file and only run the PM high break logic on those specific combinations.

```python
# Extract qualifying ticker-date pairs from our scanner results
import csv
qualifying = set()
with open('PMBreak_Refined_trades.csv') as f:
    for r in csv.DictReader(f):
        qualifying.add((r['ticker'], r['date']))
# Only run PM high break on stocks in this set
```

## Problem #2: Different PM High Values

KITE's premarket data may include different bars than Polygon's. This is expected — different data feeds have different extended hours coverage.

**The correct PM high definition:**
- Premarket = all bars from 4:00 AM ET to 9:29 AM ET
- PM high = highest HIGH across all premarket bars
- If KITE has fewer premarket bars (e.g., starting at 7:00 AM), the PM high will be different
- This is a data source difference, not a logic error

**Mitigation:** If KITE's premarket data starts later than Polygon's, you can use 7:00 AM as the PM start time. The results will differ slightly but the strategy logic is the same. Document which time window your PM data covers.

## Problem #3: Entry Price

**Correct entry logic:**
- Entry price = PM high (the level where you place the buy stop)
- Effective entry = PM high × 1.015 (1.5% slippage on entry)
- The entry should NOT be the bar's open, close, or VWAP — it should be exactly at PM high + slippage

If KITE's sim fills at market price when the stop triggers, the fill will be slightly different from PM high. This is actually more realistic than our assumption. Accept the difference.

## Problem #4: Entry Signal Refinement

The strategy is PM High Break **REFINED**, not raw. All three conditions must be met:

1. ✅ Bar HIGH > PM high (price exceeded the level)
2. ✅ Bar CLOSE > PM high (bar closed above — not just a wick)
3. ✅ Bar VOLUME ≥ 2× average of prior 10 bars (volume confirmation)
4. ✅ Time between 9:30 AM and 11:00 AM ET only

If KITE is only checking condition 1 (price > PM high) without the close-above and volume checks, that explains many of the extra trades.

## Problem #5: Slippage Model

- Entry: 1.5% slippage (you pay more)
- Stop loss: 1.5% slippage (you get a worse fill)
- Take profit: 0% slippage (resting limit order fills at exact price)
- 4PM forced close: use last bar's close

## Problem #6: Position Sizing

- Risk per trade: $50,000
- Shares = $50,000 / (effective_entry × 10%)
- Cap at 50% of the breakout bar's volume
- This cap is critical — without it you'll be oversized in thin names

## Expected Results After Fix

With the scanner filter properly applied and all three entry conditions enforced:
- ~14,000 trades (not 39,000)
- ~62-67% win rate
- Positive P&L every year 2021-2026
- Profit factor ~1.8-2.5 depending on slippage assumptions

The exact numbers will differ from Polygon-based results due to data feed differences, but the strategy should be clearly profitable.

## Quick Validation

Pick 5 specific dates from `PMBreak_Refined_trades.csv` and manually verify:
1. The stock qualified for the scanner on that date
2. PM high matches (within reasonable data feed variance)
3. The breakout bar closed above PM high with 2x volume
4. Entry was between 9:30-11:00 AM
5. Exit reason matches (stop/target/4pm close)

If all 5 match, the implementation is correct. If PM highs differ by >5%, investigate the data feed discrepancy.
