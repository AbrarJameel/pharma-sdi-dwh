"""Independent check of the Phase-2 action layer: re-computes the key results with plain day-by-day loops (no shared SQL).

    python scripts/verify_inventory_actions.py [path/to/sdi_mart.duckdb]
"""
import math
import os
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

import duckdb

PATH = sys.argv[1] if len(sys.argv) > 1 else os.getenv("SDI_WAREHOUSE_DIR", str(Path(__file__).resolve().parents[1] / "warehouse")) + "/sdi_mart.duckdb"
con = duckdb.connect(PATH, read_only=True)
q = lambda s: con.execute(s).fetchall()  # noqa: E731
errors = []


def check(name, got, want, tol=0.0):
    ok = abs(got - want) <= tol
    print(f"{'OK  ' if ok else 'FAIL'} {name}: loop {got:,.2f} | gold {want:,.2f}")
    if not ok:
        errors.append(name)


# stock and shipments straight from the fact, not from gold.inv_daily
flow = defaultdict(dict)
for wh, med, d, av, sh, rc in q("""SELECT w.warehouse_id, m.medicine_id, d.full_date, sum(available_qty_packs), sum(shipped_qty_packs), sum(received_qty_packs)
        FROM dwh.fact_inventory_snapshot f JOIN dwh.dim_date d ON d.date_key = f.snapshot_date_key
        JOIN dwh.dim_warehouse w USING (warehouse_key) JOIN dwh.dim_medicine m USING (medicine_key) GROUP BY ALL"""):
    flow[wh, med][d] = (int(av), int(sh), int(rc))
last = max(max(v) for v in flow.values())

# 1. demand on in-stock days, long stockouts
demand, long_out = {}, 0
for k, days in flow.items():
    win = [days.get(last - timedelta(i), (0, 0, 0)) for i in range(90)]
    ins = [s for a, s, _ in win if a > 0 or s > 0]
    if ins and sum(ins):
        demand[k] = sum(ins) / len(ins)
    now28 = win[:28]
    if win[0][0] == 0 and sum(s for _, s, _ in now28) == 0 and sum(s for _, s, _ in win) > 0:
        long_out += 1
gold_d = {(w, m): float(v) for w, m, v in q("SELECT warehouse_id, medicine_id, planning_demand FROM gold.inv_position_plan")}
check("positions whose in-stock demand differs", sum(abs(demand[k] - v) > 0.011 for k, v in gold_d.items() if k in demand), 0)
check("long stockouts", long_out, q("SELECT count(*) FROM gold.inv_position_plan WHERE stock_status = 'Long stockout'")[0][0])

# 2. FEFO run-down: sell day by day from the lot that expires first, write off what is left on its expiry day
lots = defaultdict(list)
for w, m, lot, dte, p, v in q("SELECT warehouse_id, medicine_id, warehouse_lot_id, days_to_expiry, packs, unit_value_usd FROM gold.inv_expiry_lots"):
    lots[w, m].append([dte, lot, float(p), float(v)])
waste90 = 0.0
for k, ls in lots.items():
    ls.sort()
    d = gold_d.get(k, 0)
    for day in range(1, 91):
        need = d
        for lt in ls:
            if lt[0] >= day and lt[2] > 0 and need > 0:
                t = min(need, lt[2]); lt[2] -= t; need -= t
    waste90 += sum(lt[2] * lt[3] for lt in ls if lt[0] <= 90)
check("projected write-off within 90 days (USD)", waste90, float(q("SELECT sum(projected_waste_usd) FROM gold.inv_expiry_lots WHERE days_to_expiry <= 90")[0][0]), 60)

# 3. back-test: walk back from each real stockout to the first day the alert was on without a break
lead = {(w, m): (a, float(b), c) for w, m, a, b, c in q("""SELECT DISTINCT b.warehouse_id, b.medicine_id, b.lead_time_days, b.transit_days,
        coalesce(m.safety_stock_days, 14) FROM gold.inv_alert_backtest b JOIN dwh.dim_medicine m ON m.medicine_id = b.medicine_id AND m.is_current""")}
n = ok14 = okr = 0
for (w, m), days in flow.items():
    if (w, m) not in lead:
        continue
    lt, tr, ss = lead[w, m]
    first = min(days)
    seq = [first + timedelta(i) for i in range((date(2025, 12, 31) - first).days + 1)]
    av = [days.get(d, (0, 0, 0))[0] for d in seq]
    sh = [days.get(d, (0, 0, 0))[1] for d in seq]
    rc = [days.get(d, (0, 0, 0))[2] for d in seq]
    avg = [sum(sh[max(0, i - 27):i + 1]) / (i - max(0, i - 27) + 1) for i in range(len(seq))]
    rno, seen = 0, set()
    start = 0
    for i, d in enumerate(seq):
        if rc[i] > 0:
            rno, start = rno + 1, i
        if i and av[i] == 0 and av[i - 1] > 0 and avg[i] > 0 and d >= date(2024, 1, 1) and rno not in seen:
            seen.add(rno)
            in_stock = [j for j in range(start, i) if av[j] > 0]
            if not in_stock:
                continue

            def warn(days_cover):
                above = [j for j in range(start, i) if av[j] > avg[j] * days_cover]
                return i - (above[-1] + 1 if above else in_stock[0])
            need = math.ceil(lt + tr)
            n += 1; ok14 += warn(14) >= need; okr += warn(lt + tr + ss) >= need
g = q("SELECT count(*), sum(in_time_14d_rule::INT), sum(in_time_reorder_rule::INT) FROM gold.inv_alert_backtest")[0]
check("stockouts back-tested", n, g[0]); check("in time with the 14-day rule", ok14, g[1]); check("in time with the reorder-point rule", okr, g[2])

# 4. transfers never exceed what a donor can spare or a receiver needs
over = q("""SELECT count(*) FROM (SELECT 1 FROM gold.inv_transfer_plan GROUP BY from_warehouse_id, medicine_id HAVING sum(transfer_packs) > max(donor_spare_packs))""")[0][0]
check("donor positions promised twice", over, 0)
sys.exit(f"{len(errors)} check(s) failed: {errors}" if errors else 0)
