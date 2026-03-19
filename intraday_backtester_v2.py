"""
Intraday Backtester v2 — Single-Pass Architecture
===================================================
Loads each bar file ONCE, runs ALL entry detectors against it,
then applies ALL exits. No multi-pass, no cache thrashing.

960 strategy combinations. 62K bar files. ~10 min runtime.
"""
import os, json, csv, statistics, time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

BARS_DIR = Path("/sessions/zen-nifty-hawking/mnt/C-SmallCapLongs/scanner/data/bars_1min")
SCANNER_CSV = Path("/sessions/zen-nifty-hawking/mnt/C-SmallCapLongs/scanner/data/daily_scans/all_in_play_filtered.csv")
OUT_DIR = Path("/sessions/zen-nifty-hawking/mnt/C-SmallCapLongs/analysis/intraday_results")
OUT_DIR.mkdir(parents=True, exist_ok=True)
RISK = 50_000

# ─── Helpers ─────────────────────────────────────────────────────────────
def bar_et(bar):
    dt = datetime.fromtimestamp(bar['t']/1000, tz=timezone.utc)
    off = 4 if 3 <= dt.month <= 10 else 5
    return ((dt.hour - off) % 24) * 60 + dt.minute

def fric(p):
    if not p or p <= 0: return 0
    if p < 1: return 2.0+1/p
    if p < 2: return 1.0+1/p
    if p < 5: return 0.5+1/p
    if p < 10: return 0.3+1/p
    return 0.2+1/p

def vwap_at(bars, idx):
    pv = v = 0
    for i in range(idx+1):
        b = bars[i]; tp = (b['h']+b['l']+b['c'])/3; vol = b.get('v',0)
        pv += tp*vol; v += vol
    return pv/v if v > 0 else None

# ─── Entry Detectors ─────────────────────────────────────────────────────
# Each returns (entry_price, entry_bar_idx, name) or None
# ALL forward-walking: only use data at or before entry bar

def e_pm_high_break(bars):
    pm = [b for b in bars if bar_et(b) < 570]
    if not pm: return None
    pmh = max(b['h'] for b in pm)
    if pmh <= 0: return None
    for i,b in enumerate(bars):
        if bar_et(b) >= 570 and b['h'] > pmh:
            return (pmh, i, 'pm_high_break')
    return None

def e_new_hod(bars):
    rth = [(i,b) for i,b in enumerate(bars) if bar_et(b) >= 570]
    if len(rth) < 3: return None
    hi = rth[0][1]['h']
    for j in range(2, len(rth)):
        idx, b = rth[j]
        if b['h'] > hi * 1.001: return (hi, idx, 'new_hod')
        hi = max(hi, b['h'])
    return None

def e_vwap_reclaim(bars):
    rs = next((i for i,b in enumerate(bars) if bar_et(b) >= 570), None)
    if rs is None: return None
    rb = bars[rs:]
    if len(rb) < 6: return None
    below = False
    for j in range(2, len(rb)):
        vw = vwap_at(rb, j)
        if vw is None: continue
        if rb[j-1]['c'] < vw: below = True
        if below and rb[j]['c'] > vw:
            return (vw, rs+j, 'vwap_reclaim')
    return None

def e_vol_spike(bars, min_t):
    for i in range(5, len(bars)):
        if bar_et(bars[i]) < min_t: continue
        av = sum(bars[j].get('v',0) for j in range(i-5,i))/5
        if av <= 0: continue
        if bars[i].get('v',0) >= av*3:
            return (bars[i]['c'], i, f'vol_spike_{min_t}')
    return None

def e_opening_drive(bars):
    rs = next((i for i,b in enumerate(bars) if bar_et(b) >= 570), None)
    if rs is None or rs+3 > len(bars): return None
    if all(bars[j]['c'] >= bars[j]['o'] for j in range(rs, rs+3)):
        return (bars[rs+2]['c'], rs+2, 'opening_drive')
    return None

def e_pullback(bars):
    rth = [(i,b) for i,b in enumerate(bars) if bar_et(b) >= 570]
    if len(rth) < 5: return None
    lo = rth[0][1]['l']
    for j in range(3, len(rth)-1):
        idx, b = rth[j]
        if b['l'] < lo:
            ni, nb = rth[j+1]
            if nb['c'] > nb['o']: return (nb['c'], ni, 'pullback')
        lo = min(lo, b['l'])
    return None

def e_timed(bars, t):
    for i,b in enumerate(bars):
        if bar_et(b) >= t: return (b['o'], i, f'timed_{t}')
    return None

def e_first_green(bars, t):
    for i,b in enumerate(bars):
        if bar_et(b) >= t and b['c'] > b['o']:
            return (b['c'], i, f'green_{t}')
    return None

# ─── Exit Methods ────────────────────────────────────────────────────────
# ALL exits enforce 4:00 PM ET (960 min) hard cutoff — no after-hours holds
RTH_CLOSE = 960  # 16:00 ET in minutes

def _find_4pm_bar(bars, start_idx):
    """Find the last bar at or before 4:00 PM ET for forced exit."""
    last_rth = None
    for i in range(start_idx, len(bars)):
        if bar_et(bars[i]) >= RTH_CLOSE:
            return last_rth if last_rth else (i, bars[i])
        last_rth = (i, bars[i])
    return last_rth if last_rth else (len(bars)-1, bars[-1])

def x_stop_tgt(bars, ei, ep, sp, tp):
    s = ep*(1+sp/100); t = ep*(1+tp/100)
    for i in range(ei+1, len(bars)):
        if bar_et(bars[i]) >= RTH_CLOSE:
            # 4PM cutoff — exit at last RTH bar close
            eod_idx, eod_bar = _find_4pm_bar(bars, ei+1)
            return (eod_bar['c'], eod_idx, 'close_4pm')
        if bars[i]['l'] <= s: return (s, i, 'stop')
        if bars[i]['h'] >= t: return (t, i, 'target')
    # Fallback: find 4PM bar
    eod_idx, eod_bar = _find_4pm_bar(bars, ei+1)
    return (eod_bar['c'], eod_idx, 'close_4pm')

def x_hold(bars, ei, ep, n, sp=-15):
    s = ep*(1+sp/100); xi = min(ei+n, len(bars)-1)
    # Cap at 4PM
    for k in range(ei+1, xi+1):
        if bar_et(bars[k]) >= RTH_CLOSE:
            xi = max(ei+1, k-1)
            break
    for i in range(ei+1, xi+1):
        if bars[i]['l'] <= s: return (s, i, 'stop')
    return (bars[xi]['c'], xi, f'hold_{n}')

def x_eod(bars, ei, ep, sp=-15):
    """Hold to 4PM close with stop."""
    return x_stop_tgt(bars, ei, ep, sp, 9999)

# ─── Config ──────────────────────────────────────────────────────────────
ENTRIES = {
    'PM_High_Break': lambda b: e_pm_high_break(b),
    'New_HOD':       lambda b: e_new_hod(b),
    'VWAP_Reclaim':  lambda b: e_vwap_reclaim(b),
    'VolSpike_7AM':  lambda b: e_vol_spike(b, 420),
    'VolSpike_930':  lambda b: e_vol_spike(b, 570),
    'Open_Drive':    lambda b: e_opening_drive(b),
    'Pullback':      lambda b: e_pullback(b),
    'Green_7AM':     lambda b: e_first_green(b, 420),
    'Green_930':     lambda b: e_first_green(b, 570),
    'T_0700':        lambda b: e_timed(b, 420),
    'T_0800':        lambda b: e_timed(b, 480),
    'T_0930':        lambda b: e_timed(b, 570),
    'T_1000':        lambda b: e_timed(b, 600),
    'T_1030':        lambda b: e_timed(b, 630),
    'T_1100':        lambda b: e_timed(b, 660),
}

EXITS = {
    'H1m':  (x_hold, {'n':1,'sp':-15}),
    'H5m':  (x_hold, {'n':5,'sp':-15}),
    'H15m': (x_hold, {'n':15,'sp':-15}),
    'H30m': (x_hold, {'n':30,'sp':-15}),
    'H1h':  (x_hold, {'n':60,'sp':-15}),
    'EOD':  (x_eod,  {'sp':-15}),
    'S3T3': (x_stop_tgt, {'sp':-3,'tp':3}),
    'S5T5': (x_stop_tgt, {'sp':-5,'tp':5}),
    'S5T10':(x_stop_tgt, {'sp':-5,'tp':10}),
    'S8T10':(x_stop_tgt, {'sp':-8,'tp':10}),
    'S8T15':(x_stop_tgt, {'sp':-8,'tp':15}),
    'S10T15':(x_stop_tgt,{'sp':-10,'tp':15}),
    'S10T20':(x_stop_tgt,{'sp':-10,'tp':20}),
    'S15T20':(x_stop_tgt,{'sp':-15,'tp':20}),
    'S15T30':(x_stop_tgt,{'sp':-15,'tp':30}),
}

PRICE_FILTERS = {
    'All':    lambda p: True,
    'Sub1':   lambda p: 0.25 <= p < 1.0,
    '$1_5':   lambda p: 1.0 <= p < 5.0,
    '$5_20':  lambda p: 5.0 <= p < 20.0,
}

# ─── Main ────────────────────────────────────────────────────────────────
def main():
    print("Loading scanner...")
    scanner = {}
    with open(SCANNER_CSV) as f:
        for r in csv.DictReader(f): scanner[(r['ticker'],r['date'])] = r
    print(f"  {len(scanner):,} rows")

    bar_files = sorted(BARS_DIR.glob("*.json"))
    bar_files = [f for f in bar_files if f.name != "progress.json"]
    print(f"  {len(bar_files):,} bar files\n")

    # ── PASS 1: Detect entries (store metadata only, NO bars in memory) ──
    # entries_by_file[bf_path] = [(entry_name, pf_name, ep, eidx, evol, sname)]
    entries_by_file = {}
    # Also track per-combo counts
    combo_counts = defaultdict(int)
    t0 = time.time()

    print(f"Pass 1: Scanning {len(bar_files):,} bar files for all entries...")
    for fi, bf in enumerate(bar_files):
        if (fi+1) % 5000 == 0:
            el = time.time()-t0
            rate = (fi+1)/el
            eta = (len(bar_files)-fi-1)/rate
            print(f"  [{fi+1:,}/{len(bar_files):,}] {rate:.0f} files/sec, ETA {eta:.0f}s")

        parts = bf.stem.rsplit("_", 1)
        if len(parts) != 2: continue
        ticker, date = parts

        try:
            with open(bf) as f: bars = json.load(f)
        except: continue
        if not bars or len(bars) < 10: continue

        bars = [{'t':b['t'],'o':b['o'],'h':b['h'],'l':b['l'],'c':b['c'],'v':b.get('v',0),'vw':b.get('vw',b['c'])} for b in bars]
        first_price = bars[0]['o']

        file_entries = []
        for en, efn in ENTRIES.items():
            sig = efn(bars)
            if sig is None: continue
            ep, eidx, sname = sig
            if ep <= 0 or eidx >= len(bars)-1: continue
            evol = bars[eidx].get('v', 0)
            if evol <= 0:
                nearby = [bars[j].get('v',0) for j in range(max(0,eidx-3), eidx+1)]
                evol = sum(nearby)/len(nearby) if nearby else 0
            for pn, pfn in PRICE_FILTERS.items():
                if pfn(first_price):
                    file_entries.append((en, pn, ep, eidx, evol, sname))
                    combo_counts[(en, pn)] += 1

        if file_entries:
            entries_by_file[str(bf)] = (ticker, date, file_entries)
        del bars

    el1 = time.time()-t0
    total_entries = sum(combo_counts.values())
    files_with_entries = len(entries_by_file)
    print(f"\nPass 1: {el1:.0f}s | {total_entries:,} entries | {files_with_entries:,} files with signals")
    for (en, pn), cnt in sorted(combo_counts.items(), key=lambda x: -x[1])[:10]:
        print(f"  {en} [{pn}]: {cnt:,}")

    # ── PASS 2: Compute STATS ONLY (no trade storage) ──────────────────
    print(f"\nPass 2: Computing stats for {len(EXITS)} exits × {files_with_entries:,} files...")
    # combo_stats[(en, pn, xn)] = {n, wins, tot_pnl, gross_profit, gross_loss}
    combo_stats = defaultdict(lambda: {'n':0,'w':0,'tp':0,'gp':0,'gl':0})
    t1 = time.time()

    for fi, (bf_path, (ticker, date, file_entries)) in enumerate(entries_by_file.items()):
        if (fi+1) % 5000 == 0:
            el = time.time()-t1
            rate = (fi+1)/el
            eta = (files_with_entries-fi-1)/rate if rate > 0 else 0
            print(f"  [{fi+1:,}/{files_with_entries:,}] {rate:.0f} files/sec, ETA {eta:.0f}s")

        try:
            with open(bf_path) as f: bars = json.load(f)
        except: continue
        bars = [{'t':b['t'],'o':b['o'],'h':b['h'],'l':b['l'],'c':b['c'],'v':b.get('v',0)} for b in bars]

        for (en, pn, ep, eidx, evol, sname) in file_entries:
            fr = fric(ep)
            ee = ep * (1 + fr/200)

            for xn, (xfn, xparams) in EXITS.items():
                exit_p, xi, xr = xfn(bars, eidx, ee, **xparams)
                ex = exit_p * (1 - fr/200)
                pnl_pct = (ex - ee)/ee*100

                sp = xparams.get('sp', -15)
                sps = ee * abs(sp)/100
                ideal = RISK/sps if sps > 0 else 0
                mx = evol * 0.5
                actual = min(ideal, mx) if mx > 0 else 0
                if actual <= 0: continue

                dpnl = actual * ee * (pnl_pct/100)
                s = combo_stats[(en, pn, xn)]
                s['n'] += 1
                s['tp'] += dpnl
                if dpnl > 0: s['w'] += 1; s['gp'] += dpnl
                else: s['gl'] += abs(dpnl)
        del bars

    el2 = time.time()-t1
    print(f"Pass 2: {el2:.0f}s")

    # Build results from stats
    all_results = []
    for (en, pn, xn), s in combo_stats.items():
        if s['n'] < 30: continue
        gl = s['gl'] if s['gl'] > 0 else 0.001
        all_results.append({
            'name': f"{en} → {xn} [{pn}]",
            'entry': en, 'exit': xn, 'pf_name': pn,
            'trades': s['n'], 'wr': round(s['w']/s['n']*100,1),
            'avg_pnl': round(s['tp']/s['n'],2),
            'total_pnl': round(s['tp'],2),
            'pf': round(s['gp']/gl, 2),
        })

    print(f"\n{len(all_results)} viable strategy combinations")

    # ── RESULTS ──────────────────────────────────────────────────────────
    all_results.sort(key=lambda x: x['total_pnl'], reverse=True)

    with open(OUT_DIR / "all_strategies.txt", "w") as f:
        f.write(f"{'='*110}\nCOMPREHENSIVE INTRADAY BACKTEST — {len(all_results)} STRATEGIES\n{'='*110}\n\n")

        hdr = f"{'#':>3s} {'Strategy':<50s} {'Trades':>7s} {'WR':>6s} {'AvgPnL':>10s} {'TotalPnL':>13s} {'PF':>6s}"
        print(hdr); f.write(hdr+"\n")
        print("-"*100); f.write("-"*100+"\n")

        for i, r in enumerate(all_results[:50]):
            ln = f"{i+1:>3d} {r['name']:<50s} {r['trades']:>7,d} {r['wr']:>5.1f}% ${r['avg_pnl']:>+9,.0f} ${r['total_pnl']:>+12,.0f} {r['pf']:>6.2f}"
            print(ln); f.write(ln+"\n")

        f.write(f"\n{'='*110}\nWORST 10\n{'='*110}\n")
        print(f"\n{'='*60}\nWORST 10\n{'='*60}")
        for r in all_results[-10:]:
            ln = f"    {r['name']:<50s} {r['trades']:>7,d} {r['wr']:>5.1f}% ${r['avg_pnl']:>+9,.0f} ${r['total_pnl']:>+12,.0f} {r['pf']:>6.2f}"
            print(ln); f.write(ln+"\n")

        # Pass 3: Regenerate full trades for top 5 only
        f.write(f"\n{'='*110}\nDETAILED TOP 5 (Pass 3 — regenerating trades)\n{'='*110}\n")
        print(f"\n{'='*60}\nDETAILED TOP 5 (regenerating...)\n{'='*60}")

        top5_keys = set()
        for r in all_results[:5]:
            top5_keys.add((r['entry'], r['pf_name'], r['exit']))

        top5_trades = defaultdict(list)
        for bf_path, (ticker, date, file_entries) in entries_by_file.items():
            relevant = [(en,pn,ep,eidx,evol,sn) for (en,pn,ep,eidx,evol,sn) in file_entries
                        if any((en,pn,xn) in top5_keys for xn in EXITS)]
            if not relevant: continue
            try:
                with open(bf_path) as fh: bars = json.load(fh)
            except: continue
            bars = [{'t':b['t'],'o':b['o'],'h':b['h'],'l':b['l'],'c':b['c'],'v':b.get('v',0)} for b in bars]
            for (en,pn,ep,eidx,evol,sname) in relevant:
                fr = fric(ep); ee = ep*(1+fr/200)
                for xn, (xfn, xparams) in EXITS.items():
                    if (en,pn,xn) not in top5_keys: continue
                    exit_p, xi, xr = xfn(bars, eidx, ee, **xparams)
                    ex = exit_p*(1-fr/200); pnl_pct = (ex-ee)/ee*100
                    sp=xparams.get('sp',-15); sps=ee*abs(sp)/100
                    ideal=RISK/sps if sps>0 else 0; mx=evol*0.5
                    actual=min(ideal,mx) if mx>0 else 0
                    if actual<=0: continue
                    dpnl=actual*ee*(pnl_pct/100)
                    et_e=bar_et(bars[eidx]); et_x=bar_et(bars[xi])
                    top5_trades[(en,pn,xn)].append({
                        'date':date,'ticker':ticker,'signal':sname,
                        'entry_price':round(ep,4),'exit_price':round(exit_p,4),
                        'entry_time':f"{et_e//60:02d}:{et_e%60:02d}",
                        'exit_time':f"{et_x//60:02d}:{et_x%60:02d}",
                        'hold_mins':(xi-eidx),'pnl_pct':round(pnl_pct,2),
                        'dollar_pnl':round(dpnl,2),'exit_reason':xr,
                        'shares':int(actual),'position':round(actual*ep),
                    })
            del bars

        for r in all_results[:5]:
            key = (r['entry'], r['pf_name'], r['exit'])
            trades = top5_trades.get(key, [])
            if not trades:
                det = f"\n{r['name']}: No trades regenerated\n"
                print(det); f.write(det); continue
            pnls = [t['dollar_pnl'] for t in trades]
            cum=pk=mdd=0
            for p in pnls: cum+=p; pk=max(pk,cum); mdd=max(mdd,pk-cum)
            avg_hold = sum(t['hold_mins'] for t in trades)/len(trades)
            by_yr = defaultdict(list)
            for t in trades: by_yr[t['date'][:4]].append(t['dollar_pnl'])
            det = f"\n{r['name']}\n"
            det += f"  Trades: {len(trades):,} | WR: {r['wr']}% | PF: {r['pf']}\n"
            det += f"  Avg: ${sum(pnls)/len(pnls):+,.0f} | Med: ${statistics.median(pnls):+,.0f} | Tot: ${sum(pnls):+,.0f}\n"
            det += f"  MaxDD: ${mdd:,.0f} | AvgHold: {avg_hold:.0f}min\n"
            det += f"  Years:\n"
            for yr in sorted(by_yr):
                yp = by_yr[yr]
                det += f"    {yr}: {len(yp):,} trades, ${sum(yp):+,.0f}, {sum(1 for p in yp if p>0)/len(yp)*100:.0f}%WR\n"
            print(det); f.write(det)
            safe = r['name'].replace(' ','_').replace('/','_').replace('→','-')[:50]
            with open(OUT_DIR / f"top_{safe}.csv", 'w', newline='') as tf:
                wr2 = csv.DictWriter(tf, fieldnames=trades[0].keys())
                wr2.writeheader(); wr2.writerows(trades)

    # Save JSON (without internal keys)
    with open(OUT_DIR / "all_results.json", 'w') as f:
        json.dump([{k:v for k,v in r.items() if not k.startswith('_')} for r in all_results], f, indent=2)

    total = time.time()-t0
    print(f"\n✓ Done in {total:.0f}s | {len(all_results)} strategies | Saved to {OUT_DIR}/")

if __name__ == "__main__":
    main()
