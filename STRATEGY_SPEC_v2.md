# PM High Break — Strategy Specification v2 (Category-Optimized)

## IMPORTANT: This supersedes the original STRATEGY_SPEC.md
The original spec used flat -10% stop / +20% target for all trades.
This v2 uses category-specific parameters optimized per PM dollar volume.

---

## Entry Signal (UNCHANGED from v1)

**PM High Break (Refined):**
1. PM high = highest bar high from 4:00-9:29 AM ET (known at 9:30)
2. Breakout bar must CLOSE above PM high (not just wick)
3. Breakout bar volume >= 2x average of prior 10 bars
4. Entry window: 9:30-10:59 AM ET only
5. Entry price = PM high level

---

## PM Dollar Volume Categories (NEW in v2)

Before applying stops/targets, classify each trade by premarket dollar volume:

```
PM Dollar Volume = SUM(bar_volume × (bar_high + bar_low) / 2) for all bars 4:00-9:29 AM
```

| Category | PM Dollar Volume Range | Description |
|---|---|---|
| A: Ghost | < $25,000 | Barely traded premarket |
| B: Thin | $25,000 - $100,000 | Some activity |
| C: Moderate | $100,000 - $500,000 | Real activity |
| D: Active | $500,000 - $2,000,000 | Well-traded |
| E: Heavy | > $2,000,000 | Crowded level |

---

## Category-Optimized Parameters

| Category | Stop | Target | Risk/Trade | Vol Cap | Entry Slip | Stop Slip | TP Slip |
|---|---|---|---|---|---|---|---|
| A: Ghost | -20% | +30% | $10,000 | 10% of bar vol | 1.5% | 1.5% | 0% |
| B: Thin | -15% | +25% | $25,000 | 20% of bar vol | 1.5% | 1.5% | 0% |
| C: Moderate | -15% | +25% | $50,000 | 30% of bar vol | 1.5% | 1.5% | 0% |
| D: Active | -15% | +12% | $50,000 | 40% of bar vol | 1.5% | 1.5% | 0% |
| E: Heavy | -20% | +5% | $50,000 | 50% of bar vol | 1.5% | 1.5% | 0% |

**Why different parameters per category:**
- Ghost/Thin: Wide targets (+25-30%) because thin names can move 30%+ easily. Wide stops because they're volatile. Small risk because you can't get filled with size.
- Moderate: Sweet spot — enough liquidity for real PM high, enough room to run.
- Active: Tighter target (+12%) because more participants competing, breakout doesn't run as far.
- Heavy: Very tight target (+5%) — everyone sees the level, breakout barely runs. Scalp only.

---

## Slippage Model (UNCHANGED)

- Entry: 1.5% (market order chasing breakout)
- Stop: 1.5% (stop triggers, fills worse)
- Take profit: 0% (resting limit order fills at exact price)
- 4PM close: exit at last bar's close price

---

## Position Sizing (CATEGORY-SPECIFIC)

```python
effective_entry = pm_high × 1.015  # 1.5% entry slippage
stop_per_share = effective_entry × abs(stop_pct) / 100
ideal_shares = risk_per_trade / stop_per_share
max_shares = breakout_bar_volume × vol_cap_pct
actual_shares = min(ideal_shares, max_shares)
```

The vol_cap differs per category (10% for Ghost up to 50% for Heavy).

---

## Exit Rules (UNCHANGED except parameters)

- Stop: effective_entry × (1 + stop_pct/100), fill at stop_price × 0.985
- Target: effective_entry × (1 + target_pct/100), fill at exact target_price
- 4PM hard cutoff: exit at close of last bar before 16:00 ET
- Conservative: if both stop and target in same bar's range, assume stop hit first

---

## Verified Results (Polygon, 1.5% entry + 1.5% stop slippage)

| Category | Trades | Win Rate | Avg $/Trade | Total P&L | Profit Factor |
|---|---|---|---|---|---|
| A: Ghost | 3,991 | 71.8% | $355 | $1.4M | 3.98 |
| B: Thin | 3,476 | 64.8% | $1,018 | $3.5M | 2.64 |
| C: Moderate | 3,192 | 61.4% | $3,095 | $9.9M | 2.52 |
| D: Active | 1,494 | 62.5% | $5,366 | $8.0M | 2.01 |
| E: Heavy | 1,811 | 78.5% | $3,498 | $6.3M | 1.62 |
| **COMBINED** | **13,964** | | | **$29.2M** | |

All categories profitable every year 2021-2026.

---

## How to Compute PM Dollar Volume

```python
def compute_pm_dollar_volume(bars):
    """
    bars = list of 1-min bars with keys: t, o, h, l, c, v
    Returns PM dollar volume (sum of volume × avg price for all PM bars)
    """
    pm_dvol = 0
    for b in bars:
        bar_time_et = convert_to_et_minutes(b['t'])  # your timezone conversion
        if bar_time_et < 570:  # before 9:30 AM ET
            avg_price = (b['h'] + b['l']) / 2
            pm_dvol += b['v'] * avg_price
    return pm_dvol
```

Then classify:
```python
if pm_dvol < 25000: category = 'A_Ghost'
elif pm_dvol < 100000: category = 'B_Thin'
elif pm_dvol < 500000: category = 'C_Moderate'
elif pm_dvol < 2000000: category = 'D_Active'
else: category = 'E_Heavy'
```

---

## Comparison: v1 (flat) vs v2 (category-optimized)

| Metric | v1 (flat -10%/+20%) | v2 (category-optimized) |
|---|---|---|
| Total P&L | $54.9M | $29.2M |
| Avg $/trade | $3,932 | $2,090 |

v2 total P&L is lower because:
- Ghost/Thin categories have realistic small positions ($6.7K-$28K avg vs $50K+)
- Active uses tighter +12% target (more realistic for liquid names)
- Heavy uses very tight +5% target (scalp only)

v2 is more realistic and executable. v1 overstated returns by using full $50K risk on illiquid Ghost names.

---

## KITE Implementation Notes

For the KITE backtest, you need to:
1. Compute PM dollar volume from the premarket bars
2. Classify each trade into A/B/C/D/E
3. Apply the category-specific stop, target, risk, and vol_cap
4. Everything else (entry signal, slippage, timing) stays the same

If KITE can't easily segment, start with the flat parameters (stop -10%, target +20%, risk $50K, vol_cap 50%) as a baseline, then add segmentation as a second step.
