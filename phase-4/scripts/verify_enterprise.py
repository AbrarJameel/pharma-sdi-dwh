"""Repeats the main results of the enterprise plan with independent code (pandas, starting from the base facts).

    python scripts/verify_enterprise.py [path to sdi_mart.duckdb]
"""
import sys
from pathlib import Path

import duckdb
import pandas as pd

c = duckdb.connect(sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).resolve().parents[1] / "warehouse" / "sdi_mart.duckdb"), read_only=True)
d = lambda s: c.execute(s).df()  # noqa: E731
bad = 0


def check(name, a, b):
    global bad
    ok = abs(float(a) - float(b)) < .51
    bad += not ok
    print(("ok   " if ok else "WRONG"), name, "| plan:", a, "| recalculated:", b)


k = d("SELECT * FROM gold.ent_kpi").iloc[0]
last = d("SELECT max(snapshot_date_key) k FROM dwh.fact_inventory_snapshot").k[0]
snap = d(f"SELECT f.warehouse_lot_id lot, w.warehouse_id w, m.medicine_id m, f.available_qty_packs av, f.unit_value_usd v FROM dwh.fact_inventory_snapshot f JOIN dwh.dim_warehouse w USING (warehouse_key) JOIN dwh.dim_medicine m USING (medicine_key) WHERE snapshot_date_key = {last}")
hold = set(d("SELECT warehouse_lot_id FROM gold.trc_hold_list WHERE packs_on_hand > 0").warehouse_lot_id)
b = snap[snap.lot.isin(hold)]
check("blocked packs", k.blocked_packs, b.av.sum()); check("blocked USD", round(k.blocked_usd), round((b.av * b.v).sum()))
plan = d("SELECT warehouse_id w, medicine_id m, stock_status s FROM gold.inv_position_plan"); safe = snap[~snap.lot.isin(hold)].groupby(["w", "m"]).av.sum(); allp = snap.groupby(["w", "m"]).av.sum()
paper = set(map(tuple, plan[plan.s.isin(["Stockout", "Long stockout"])][["w", "m"]].values)); newly = {x for x in allp.index if allp[x] > 0 and safe.get(x, 0) == 0 and x in set(map(tuple, plan[["w", "m"]].values))}
check("empty shelves on paper", k.empty_on_paper, len(paper)); check("really empty shelves", k.empty_really, len(paper | newly))
t = d("SELECT from_warehouse_id w, medicine_id m, transfer_packs q FROM gold.inv_transfer_plan"); g = t.groupby(["w", "m"]).q.sum(); spare = d("SELECT warehouse_id w, medicine_id m, spare_over_60d_packs s FROM gold.ent_position_plan").set_index(["w", "m"]).s
check("unsafe packs in the old transfers", k.unsafe_packs, sum(max(q - spare[i], 0) for i, q in g.items() if i in set(map(tuple, b[["w", "m"]].drop_duplicates().values))))
e = d("SELECT from_warehouse_id w, medicine_id m, sum(transfer_packs) q FROM gold.ent_transfer_plan GROUP BY 1, 2")
check("new transfers larger than the safe stock", 0, sum(r.q > safe.get((r.w, r.m), 0) for r in e.itertuples()))
h = d("SELECT h.hospital_id h, m.medicine_id m, f.closing_stock_packs s, f.consumed_quantity_packs / 30.0 u FROM dwh.fact_hospital_demand f JOIN dwh.dim_hospital h USING (hospital_key) JOIN dwh.dim_medicine m USING (medicine_key) WHERE demand_month_key = (SELECT max(demand_month_key) FROM dwh.fact_hospital_demand)").groupby(["h", "m"], as_index=False).sum()
sup = d("SELECT hospital_id h, warehouse_id w FROM dwh.bridge_hospital_supply WHERE is_main"); act = d("SELECT warehouse_id w, medicine_id m, days_until_stock d FROM gold.ent_action_plan WHERE is_empty")
x = h.merge(sup, on="h").merge(act, on=["w", "m"]); x = x[(x.u > 0) & ((x.s / x.u).round(1) < x.d)]
check("hospital shortages", k.hospital_items_at_risk, len(x)); check("shelves with patients first", k.patients_first, len(x[["w", "m"]].drop_duplicates()))
lend = d("SELECT donor_id h, medicine_id m, sum(packs) q FROM gold.ent_hospital_bridge GROUP BY 1, 2").merge(h, on=["h", "m"]) if len(d("SELECT 1 FROM gold.ent_hospital_bridge LIMIT 1")) else pd.DataFrame(columns=["q", "s", "u"])
check("lenders left with less than 30 days", 0, int((lend.s - lend.q < 30 * lend.u - 1).sum()))
print("all results repeated" if not bad else f"{bad} results differ"); sys.exit(bool(bad))
