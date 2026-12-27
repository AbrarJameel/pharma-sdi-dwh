"""Phase 4 - Enterprise Fact Constellation: one inventory plan on top of the sales, inventory and cold-chain marts.

    build_constellation()  bridge + FactNetworkMonth (every fact summed to the shared grain first, then joined)
    build_decisions()      usable stock -> transfers / orders (tested Phase-2 logic) -> patients first -> FactInventoryDecision
    simulate()             40-day projection of three plans: no plan, inventory plan alone, enterprise plan
    reconcile()            the marts must agree with each other: 14 cross-mart checks
    publish() / export_lake()
Nothing is published when one of GOLD_RULES is broken.
"""
from __future__ import annotations

import math
import time
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from sdi import config
from sdi.db import SQL_DIR, duck, duck_run_file, pg_conn

GOLD_TABLES = ["ent_position_plan", "ent_blocked_lot", "ent_transfer_plan", "ent_action_plan", "ent_hospital_cover", "ent_patient_risk", "ent_hospital_bridge", "ent_unsafe_transfer",
               "ent_medicine_360", "ent_flow_quarter", "ent_forward", "ent_kpi", "ent_refresh_history", "ent_reconcile", "ent_bus_matrix"]
HORIZON = 40

GOLD_RULES = {
    "a blocked pack is in a transfer": """SELECT count(*) FROM (SELECT from_warehouse_id w, medicine_id m, sum(transfer_packs) t FROM gold.ent_transfer_plan GROUP BY 1, 2) x
                                          JOIN gold.ent_position_plan p ON p.warehouse_id = x.w AND p.medicine_id = x.m WHERE x.t > p.available_packs""",
    "a donor pack is promised twice": "SELECT count(*) FROM (SELECT 1 FROM gold.ent_transfer_plan GROUP BY from_warehouse_id, medicine_id HAVING sum(transfer_packs) > max(donor_spare_packs))",
    "a receiver gets more than it needs": "SELECT count(*) FROM (SELECT 1 FROM gold.ent_transfer_plan GROUP BY to_warehouse_id, medicine_id HAVING sum(transfer_packs) > max(receiver_need_packs))",
    "levers do not add up to the need": "SELECT count(*) FROM gold.ent_action_plan WHERE need_packs <> from_transit_packs + from_transfer_packs + from_open_order_packs + new_order_packs",
    "a hospital lends more than it can spare": """SELECT count(*) FROM (SELECT donor_id h, medicine_id m, sum(packs) q FROM gold.ent_hospital_bridge GROUP BY 1, 2) b
                                                 JOIN gold.ent_hospital_cover c ON c.hospital_id = b.h AND c.medicine_id = b.m WHERE b.q > c.spare_over_30d_packs""",
    "book stock is not usable plus blocked": "SELECT count(*) FROM gold.ent_position_plan WHERE book_packs <> available_packs + blocked_packs",
}

# (name, tables, sql that counts the wrong rows, what it means)
RECONCILE = [
    ("month table = stock fact, packs received", "FactNetworkMonth / FactInventorySnapshot", "SELECT abs((SELECT sum(received_packs) FROM dwh.fact_network_month) - (SELECT sum(received_qty_packs) FROM dwh.fact_inventory_snapshot))"),
    ("month table = stock fact, packs shipped", "FactNetworkMonth / FactInventorySnapshot", "SELECT abs((SELECT sum(shipped_packs) FROM dwh.fact_network_month) - (SELECT sum(shipped_qty_packs) FROM dwh.fact_inventory_snapshot))"),
    ("month table = delivery fact, packs", "FactNetworkMonth / FactInboundDelivery", "SELECT abs((SELECT sum(delivered_packs) FROM dwh.fact_network_month) - (SELECT sum(received_qty_packs) FROM dwh.fact_inbound_delivery))"),
    ("month table = hospital fact, packs used", "FactNetworkMonth / FactHospitalDemand", """SELECT abs((SELECT sum(hospital_used_packs) FROM dwh.fact_network_month) - (SELECT sum(consumed_quantity_packs) FROM dwh.fact_hospital_demand))"""),
    ("month table = sales fact, USD", "FactNetworkMonth / FactPharmacySales", """SELECT round(abs((SELECT sum(net_sales_usd) FROM dwh.fact_network_month) - (SELECT sum(net_sales_amount_usd) FROM dwh.fact_pharmacy_sales f JOIN dwh.dim_warehouse w ON w.warehouse_id = f.source_warehouse_id)))"""),
    ("sales rows without a known warehouse", "FactPharmacySales / DimWarehouse", "SELECT count(*) FROM dwh.fact_pharmacy_sales f LEFT JOIN dwh.dim_warehouse w ON w.warehouse_id = f.source_warehouse_id WHERE w.warehouse_id IS NULL"),
    ("sold lot was never in a warehouse", "FactPharmacySales / FactInventorySnapshot", """SELECT count(*) FROM (SELECT DISTINCT warehouse_lot_id FROM dwh.fact_pharmacy_sales WHERE warehouse_lot_id IS NOT NULL) s
        LEFT JOIN (SELECT DISTINCT warehouse_lot_id FROM dwh.fact_inventory_snapshot) i USING (warehouse_lot_id) WHERE i.warehouse_lot_id IS NULL"""),
    ("delivered, but never booked in", "FactInboundDelivery / FactInventorySnapshot", """SELECT count(*) FROM dwh.fact_inbound_delivery f JOIN dwh.dim_date a ON a.date_key = f.actual_delivery_date_key
        LEFT JOIN (SELECT DISTINCT inbound_shipment_id s, warehouse_key, batch_key FROM dwh.fact_inventory_snapshot) i ON i.s = f.shipment_id AND i.warehouse_key = f.warehouse_key AND i.batch_key = f.batch_key
        WHERE i.s IS NULL AND a.full_date <= (SELECT max(snapshot_date) FROM gold.inv_daily)"""),
    ("delivered quantity differs from booked", "FactInboundDelivery / FactInventorySnapshot", """SELECT count(*) FROM (SELECT f.shipment_id, f.warehouse_key, f.batch_key, sum(f.received_qty_packs) q FROM dwh.fact_inbound_delivery f GROUP BY 1, 2, 3) d
        JOIN (SELECT inbound_shipment_id shipment_id, warehouse_key, batch_key, sum(received_qty_packs) q FROM dwh.fact_inventory_snapshot GROUP BY 1, 2, 3) i USING (shipment_id, warehouse_key, batch_key) WHERE d.q <> i.q"""),
    ("alarm points to an unknown lot", "FactLotExposure / FactInventorySnapshot", """SELECT count(*) FROM (SELECT DISTINCT warehouse_lot_id FROM dwh.fact_lot_exposure WHERE exposure_stage = 'In warehouse') x
        LEFT JOIN (SELECT DISTINCT warehouse_lot_id FROM dwh.fact_inventory_snapshot) i USING (warehouse_lot_id) WHERE i.warehouse_lot_id IS NULL"""),
    ("hospital without a supplying warehouse", "BridgeHospitalSupply / DimHospital", "SELECT count(*) FROM (SELECT DISTINCT hospital_id FROM dwh.dim_hospital WHERE hospital_key > 0) h LEFT JOIN dwh.bridge_hospital_supply b ON b.hospital_id = h.hospital_id AND b.is_main WHERE b.hospital_id IS NULL"),
    ("stock and sales end on different days", "FactInventorySnapshot / FactPharmacySales", "SELECT CASE WHEN abs((SELECT max(snapshot_date_key) FROM dwh.fact_inventory_snapshot) - (SELECT max(sales_date_key) FROM dwh.fact_pharmacy_sales)) > 1 THEN 1 ELSE 0 END"),
    ("duplicate row in the month table", "FactNetworkMonth", "SELECT count(*) - count(DISTINCT (month_key, warehouse_key, medicine_key)) FROM dwh.fact_network_month"),
    ("fact row without a medicine", "all facts / DimMedicine", """SELECT (SELECT count(*) FROM dwh.fact_pharmacy_sales WHERE medicine_key < 0) + (SELECT count(*) FROM dwh.fact_inventory_snapshot WHERE medicine_key < 0)
        + (SELECT count(*) FROM dwh.fact_hospital_demand WHERE medicine_key < 0) + (SELECT count(*) FROM dwh.fact_inbound_delivery WHERE medicine_key < 0)"""),
]
EXPLAINED = {"delivered, but never booked in"}      # known effect of the data: explained in the report, shown as a warning


class Enterprise:
    def __init__(self, dag_run_id: str = "manual", refresh_no: int | None = None):
        self.run_id, self.n, self.con, self.log = dag_run_id, refresh_no, duck(), []
        duck_run_file(self.con, "ddl_enterprise.sql")

    def close(self) -> None:
        self.con.close()
        if self.log:
            with pg_conn() as c, c.cursor() as cur:
                cur.executemany("INSERT INTO ops.transform_log (dag_run_id, refresh_no, step, target_table, rows_inserted, rows_updated, duration_sec) VALUES (%s,%s,%s,%s,%s,0,%s)", self.log)

    def _done(self, step, table, t0):
        n = self.con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        self.log.append((self.run_id, self.n, step, table, n, round(time.perf_counter() - t0, 3)))
        return n

    # ------------------------------------------------------------------ constellation
    def build_constellation(self) -> dict:
        t0 = time.perf_counter()
        duck_run_file(self.con, "enterprise_constellation.sql")
        for (col,) in self.con.execute("SELECT column_name FROM duckdb_columns() WHERE schema_name = 'dwh' AND table_name = 'fact_network_month' AND data_type = 'HUGEINT'").fetchall():
            self.con.execute(f"ALTER TABLE dwh.fact_network_month ALTER {col} TYPE BIGINT")          # sum() returns 128-bit numbers: twice the size and slow to add up
        return {"network_months": self._done("enterprise: month table", "dwh.fact_network_month", t0),
                "supply_links": self.con.execute("SELECT count(*) FROM dwh.bridge_hospital_supply WHERE is_main").fetchone()[0]}

    # ------------------------------------------------------------------ decisions
    def build_decisions(self) -> dict:
        c, t0 = self.con, time.perf_counter()
        duck_run_file(c, "gold_enterprise.sql")
        sql = (SQL_DIR / "gold_inventory_actions.sql").read_text()      # transfers + orders: one copy of the logic, run on usable stock
        part = sql[sql.index("-- 2. transfers"):sql.index("-- 4. FEFO")]
        for a, b in (("gold.inv_position_plan", "gold.ent_position_plan"), ("gold.inv_transfer_plan", "gold.ent_transfer_plan"), ("gold.inv_action_plan", "gold.ent_action_base")):
            part = part.replace(a, b)
        c.execute(part)
        duck_run_file(c, "gold_enterprise_actions.sql")
        self._bridge_hospitals()
        c.execute("DELETE FROM dwh.fact_inventory_decision WHERE refresh_no = ?", [self.n])
        c.execute("""INSERT INTO dwh.fact_inventory_decision
            SELECT ?, CAST(strftime(p.snapshot_date, '%Y%m%d') AS INT), w.warehouse_key, m.medicine_key, p.book_packs, p.blocked_packs, p.available_packs, p.planning_demand, p.days_of_cover, p.reorder_point_packs,
                   a.hospital_days_left, coalesce(a.need_packs, 0), coalesce(a.from_transfer_packs, 0), coalesce(a.from_open_order_packs, 0) + coalesce(a.from_transit_packs, 0), coalesce(a.new_order_packs, 0), a.days_until_stock,
                   CASE WHEN p.stock_status IN ('Stockout', 'Long stockout') THEN p.demand_value_per_day_usd ELSE 0 END, CASE WHEN p.stock_status = 'Overstock' THEN p.spare_over_60d_packs * p.unit_value_usd ELSE 0 END, p.blocked_usd,
                   p.stock_status, coalesce(a.priority, 'No action'), a.root_cause, ?, now()
            FROM gold.ent_position_plan p JOIN dwh.dim_warehouse w USING (warehouse_id) JOIN dwh.dim_medicine m ON m.medicine_id = p.medicine_id AND m.is_current
            LEFT JOIN gold.ent_action_plan a ON a.warehouse_id = p.warehouse_id AND a.medicine_id = p.medicine_id""", [self.n, self.run_id])
        return {"decisions": self._done("enterprise: decisions", "dwh.fact_inventory_decision", t0)}

    def _bridge_hospitals(self) -> None:
        """Hospitals that run dry before new stock arrives borrow from hospitals with more than 30 days. The shortest cover chooses first; a pack is lent once."""
        c = self.con
        risk = c.execute("SELECT hospital_id h, medicine_id m, gap_packs g FROM gold.ent_patient_risk ORDER BY days_left, used_per_day DESC, h, m").df()
        spare = {(r.m, r.h): int(r.s) for r in c.execute("SELECT medicine_id m, hospital_id h, spare_over_30d_packs s FROM gold.ent_hospital_cover WHERE spare_over_30d_packs > 0").df().itertuples()}
        rows = []
        for r in risk.itertuples():
            left = int(r.g)
            for k in sorted((k for k in spare if k[0] == r.m and k[1] != r.h), key=lambda k: (-spare[k], k[1])):
                q = min(left, spare[k])
                if q > 0:
                    rows.append((r.m, k[1], r.h, q)); spare[k] -= q; left -= q
        c.execute("CREATE OR REPLACE TABLE gold.ent_hospital_bridge (medicine_id VARCHAR, donor_id VARCHAR, hospital_id VARCHAR, packs BIGINT)")
        if rows:
            c.executemany("INSERT INTO gold.ent_hospital_bridge VALUES (?, ?, ?, ?)", rows)
        c.execute("""CREATE OR REPLACE TABLE gold.ent_patient_risk AS SELECT r.* EXCLUDE (borrow_packs, donors, bridged), coalesce(b.packs, 0) borrow_packs, b.donors, coalesce(b.packs, 0) >= r.gap_packs bridged
                     FROM gold.ent_patient_risk r LEFT JOIN (SELECT medicine_id, hospital_id, sum(packs) packs, string_agg(donor_id, ' + ' ORDER BY packs DESC) donors FROM gold.ent_hospital_bridge GROUP BY 1, 2) b USING (medicine_id, hospital_id)""")

    # ------------------------------------------------------------------ simulation
    def simulate(self) -> dict:
        t0 = time.perf_counter()
        self._forward()
        return {"rows": self._done("enterprise: 40-day projection", "gold.ent_forward", t0)}

    def _forward(self) -> None:
        """Every position day by day for 40 days at today's demand. Blocked lots can never be used."""
        c = self.con
        p = c.execute("""SELECT p.warehouse_id, p.medicine_id, CASE WHEN p.available_packs = 0 AND p.stock_status NOT IN ('Stockout', 'Long stockout') THEN p.on_hand_packs ELSE p.available_packs END::DOUBLE stock, p.blocked_packs, p.planning_demand d, p.unit_value_usd v, p.transit_days, p.lead_time_days,
                                coalesce(o.from_transit_packs, 0) transit, coalesce(o.from_open_order_packs, 0) open_o, coalesce(o.new_order_packs, 0) new_o, coalesce(o.from_transfer_packs, 0) transfer,
                                greatest(datediff('day', p.snapshot_date, o.open_order_eta), 0) + ceil(p.transit_days) open_day
                         FROM gold.ent_position_plan p LEFT JOIN gold.ent_action_plan o USING (warehouse_id, medicine_id)""").df()
        tin = {k: g for k, g in c.execute("SELECT from_warehouse_id f, to_warehouse_id t, medicine_id m, transfer_packs q FROM gold.inv_transfer_plan").df().groupby(["t", "m"])}
        bad = {(r.f, r.m): r.u for r in c.execute("SELECT from_warehouse_id f, medicine_id m, sum(unsafe_packs) u FROM gold.ent_unsafe_transfer GROUP BY 1, 2").df().itertuples()}
        ent_out = {(r.f, r.m): r.q for r in c.execute("SELECT from_warehouse_id f, medicine_id m, sum(transfer_packs) q FROM gold.ent_transfer_plan GROUP BY 1, 2").df().itertuples()}
        inv = {(r.w, r.m): r for r in c.execute("SELECT warehouse_id w, medicine_id m, from_open_order_packs o, new_order_packs n FROM gold.inv_action_plan").df().itertuples()}
        rows = []
        for s, name in enumerate(("1 No plan", "2 Inventory plan alone", "3 Enterprise plan")):
            stock, arr = p.stock.to_numpy(float).copy(), np.zeros((len(p), HORIZON + 1))
            for i, r in enumerate(p.itertuples()):
                k, td = (r.warehouse_id, r.medicine_id), min(int(math.ceil(r.transit_days)), HORIZON)
                arr[i, min(td, HORIZON)] += r.transit
                od = min(int(r.open_day), HORIZON) if r.open_day == r.open_day else HORIZON
                nd = min(int(r.lead_time_days + math.ceil(r.transit_days)), HORIZON)
                if s == 0:
                    arr[i, od] += r.open_o
                elif s == 1:                        # blocked packs that this plan sends are stopped at the receiver: they help nobody
                    x = inv.get(k)
                    got = 0 if k not in tin else sum(max(g.q - bad.get((g.f, g.m), 0), 0) for g in tin[k].itertuples())
                    arr[i, td] += got
                    if x is not None:
                        arr[i, od] += x.o; arr[i, nd] += x.n
                else:
                    stock[i] -= ent_out.get(k, 0)
                    arr[i, td] += r.transfer; arr[i, od] += r.open_o; arr[i, nd] += r.new_o
            if s == 1:
                for i, r in enumerate(p.itertuples()):
                    out = sum(g.q for (t, m), gg in tin.items() if m == r.medicine_id for g in gg.itertuples() if g.f == r.warehouse_id)
                    stock[i] = max(stock[i] - max(out - bad.get((r.warehouse_id, r.medicine_id), 0), 0), 0)
            d, v = p.d.to_numpy(float), p.v.to_numpy(float)
            for day in range(HORIZON + 1):
                stock = stock + arr[:, day]
                served = np.minimum(stock, d); short = d - served; stock = stock - served
                rows.append((name, day, int((short > .5 * d)[d > 0].sum()), float((short * v).sum()), float((stock * v).sum())))
        f = pd.DataFrame(rows, columns=["plan", "day_no", "empty_positions", "unserved_usd", "stock_usd"])
        f["unserved_usd_cum"] = f.groupby("plan").unserved_usd.cumsum()
        c.register("f_", f)
        c.execute("CREATE OR REPLACE TABLE gold.ent_forward AS SELECT * FROM f_"); c.unregister("f_")

    # ------------------------------------------------------------------ checks, KPIs
    def reconcile(self) -> dict:
        c, t0, rows = self.con, time.perf_counter(), []
        for name, tables, sql in RECONCILE:
            n = int(c.execute(sql).fetchone()[0] or 0)
            rows.append((name, tables, n, "PASS" if n == 0 else "EXPLAINED" if name in EXPLAINED else "WARN"))
        c.execute("CREATE OR REPLACE TABLE gold.ent_reconcile (check_name VARCHAR, tables_compared VARCHAR, difference BIGINT, status VARCHAR)")
        c.executemany("INSERT INTO gold.ent_reconcile VALUES (?, ?, ?, ?)", rows)
        with pg_conn() as pg, pg.cursor() as cur:
            cur.executemany("INSERT INTO ops.dq_results (dag_run_id, refresh_no, check_name, target_table, failed_rows, status) VALUES (%s,%s,%s,%s,%s,%s)",
                            [(self.run_id, self.n, r[0], "enterprise: " + r[1], r[2], "PASS" if r[3] == "PASS" else "WARN") for r in rows])
        c.execute(f"""CREATE OR REPLACE TABLE gold.ent_bus_matrix AS SELECT f.table_name fact, replace(replace(k.column_name, '_key', ''), 'zone', 'storage_zone') dimension_key FROM duckdb_tables() f JOIN duckdb_columns() k USING (schema_name, table_name)
                      WHERE schema_name = 'dwh' AND (f.table_name LIKE 'fact_%') AND k.column_name LIKE '%_key' AND k.column_name NOT IN ('sales_key','demand_key','inventory_key','mfg_key','delivery_key','reading_key','event_key','business_key')""")
        self._kpis()
        self._done("enterprise: cross-mart checks", "gold.ent_reconcile", t0)
        return {"passed": sum(r[3] == "PASS" for r in rows), "of": len(rows), "not_ok": [r for r in rows if r[3] != "PASS"]}

    def _kpis(self) -> None:
        c = self.con
        c.execute("""CREATE OR REPLACE TABLE gold.ent_kpi AS
            WITH p AS (SELECT max(snapshot_date) data_as_of, count(*) positions, count(*) FILTER (WHERE book_status IN ('Stockout', 'Long stockout')) empty_on_paper, count(*) FILTER (WHERE stock_status IN ('Stockout', 'Long stockout')) empty_really, sum(blocked_packs) blocked_packs, sum(blocked_usd) blocked_usd,
                              sum(stock_value_usd) stock_usd, sum(demand_value_per_day_usd) FILTER (WHERE stock_status IN ('Stockout', 'Long stockout')) unserved_usd_day, sum(spare_over_60d_packs * unit_value_usd) FILTER (WHERE stock_status = 'Overstock') overstock_usd FROM gold.ent_position_plan),
            a AS (SELECT count(*) FILTER (WHERE priority LIKE '1%') patients_first, count(*) FILTER (WHERE is_empty AND first_lever < '4') empty_helped_without_order, sum(from_transfer_packs) transfer_packs, sum(new_order_packs) new_order_packs FROM gold.ent_action_plan),
            h AS (SELECT count(*) hospital_items_at_risk, count(DISTINCT hospital_id) hospitals_at_risk, count(*) FILTER (WHERE bridged) bridged FROM gold.ent_patient_risk),
            u AS (SELECT coalesce(sum(unsafe_packs), 0) unsafe_packs, coalesce(round(sum(unsafe_packs * unit_usd)), 0) unsafe_usd FROM gold.ent_unsafe_transfer),
            f AS (SELECT round(max(unserved_usd_cum) FILTER (WHERE plan LIKE '1%')) unserved_40d_no_plan, round(max(unserved_usd_cum) FILTER (WHERE plan LIKE '2%')) unserved_40d_inventory_plan, round(max(unserved_usd_cum) FILTER (WHERE plan LIKE '3%')) unserved_40d_enterprise FROM gold.ent_forward),
            e AS (SELECT coalesce(sum(projected_waste_usd), 0) waste_90d_usd FROM gold.inv_expiry_lots WHERE days_to_expiry <= 90),
            x AS (SELECT count(DISTINCT warehouse_lot_id) lots_sent_after_alarm, sum(packs) packs_sent_after_alarm FROM (SELECT warehouse_lot_id, max(packs_shipped_after) packs FROM gold.trc_lot_exposure WHERE disposition = 'Hold for QA' AND packs_shipped_after > 0 GROUP BY 1)),
            t AS (SELECT stock_watched_pct, otif_pct_12m FROM gold.trc_kpi)
            SELECT * FROM p, a, h, u, f, e, x, t""")
        c.execute("""CREATE OR REPLACE TABLE gold.ent_refresh_history AS SELECT refresh_no, strptime(max(decision_date_key)::VARCHAR, '%Y%m%d')::DATE data_as_of, count(*) positions, count(*) FILTER (WHERE stock_status IN ('Stockout', 'Long stockout') AND blocked_packs = 0) empty_on_paper,
            count(*) FILTER (WHERE stock_status IN ('Stockout', 'Long stockout')) empty_really, sum(blocked_packs) blocked_packs, round(sum(blocked_usd)) blocked_usd, round(sum(unserved_usd_day)) unserved_usd_day, round(sum(overstock_usd)) overstock_usd,
            count(*) FILTER (WHERE priority LIKE '1%') patients_first, sum(transfer_packs) transfer_packs, sum(new_order_packs) new_order_packs FROM dwh.fact_inventory_decision GROUP BY 1 ORDER BY 1""")

    def check_rules(self) -> None:
        broken = [n for n, sql in GOLD_RULES.items() if self.con.execute(sql).fetchone()[0]]
        if broken:
            raise ValueError(f"the enterprise plan breaks its rules, nothing published: {broken}")


# ---------------------------------------------------------------------- lake, serving
def export_lake() -> dict:
    con = duck(read_only=True)
    out = config.LAKE_DIR / "gold"
    out.mkdir(parents=True, exist_ok=True)
    con.execute(f"""COPY (SELECT * FROM dwh.fact_network_month) TO '{out / 'fact_network_month'}'
                    (FORMAT PARQUET, PARTITION_BY (year), COMPRESSION ZSTD, OVERWRITE_OR_IGNORE)""")
    con.execute(f"COPY dwh.fact_inventory_decision TO '{out / 'fact_inventory_decision.parquet'}' (FORMAT PARQUET)")
    for t in GOLD_TABLES:
        con.execute(f"COPY gold.{t} TO '{out / (t + '.parquet')}' (FORMAT PARQUET)")
    con.close()
    return {"files": len(GOLD_TABLES) + 1}


def publish() -> dict:
    from sdi.db import pg_run_file
    from sdi.serving import publish_tables
    res = publish_tables([("gold", t) for t in GOLD_TABLES] + [("dwh", t) for t in ("fact_network_month", "bridge_hospital_supply")])
    pg_run_file("serving_enterprise.sql")
    return res


SOURCES = {"sales_demand": ("01", "05", "06"), "inventory": ("02", "03", "04"), "traceability": ("07",)}


def left_to_load(mart: str) -> list[str]:
    """What a mart has not loaded yet: files in the landing zone, buffered live events, ODS rows above its watermark."""
    from sdi.db import pg_query
    from sdi.domains import DOMAINS
    codes, left = SOURCES.get(mart, ()), []
    left += [p.name for p in config.LANDING_DIR.glob("*") if p.name[:2] in codes]
    if mart == "sales_demand":
        left += [p.name for p in config.STREAM_BUFFER_DIR.glob("pos_events_R*.csv")]
    if mart == "traceability":
        left += [p.name for p in config.STREAM_BUFFER_DIR.glob("iot_events_R*.csv")]
    if codes:
        con = duck(read_only=True)
        try:
            mark = dict(con.execute("SELECT source_table, last_row_id FROM meta.etl_watermark").fetchall())
        finally:
            con.close()
        for code in codes:
            t = DOMAINS[code].ods_table
            top = pg_query(f"SELECT coalesce(max(_ods_row_id), 0) n FROM ods.{t}").n[0] if pg_query("SELECT to_regclass(%s) t", (f"ods.{t}",)).t[0] else 0
            if int(top) > int(mark.get(t, 0) or 0):
                left.append(f"{int(top) - int(mark.get(t, 0) or 0)} new rows in ods.{t}")
    return left


def mark_ready(mart: str, refresh_no: int, run_id: str) -> str:
    """A mart reports that it is complete for a refresh. The cross-mart sensors of ent_07 wait for these rows.
    A run in between, with files or events still waiting, must not report: the sensors would open too early."""
    left = left_to_load(mart)
    if left:
        return f"{mart} is not complete yet: {left}"
    with pg_conn() as c, c.cursor() as cur:
        cur.execute("""INSERT INTO ops.mart_status (mart, refresh_no, run_id, completed_at) VALUES (%s,%s,%s,now())
                       ON CONFLICT (mart, refresh_no) DO UPDATE SET run_id = EXCLUDED.run_id, completed_at = now()""", (mart, refresh_no, run_id))
    return f"{mart} is ready for refresh {refresh_no}"


def mart_ready(mart: str, refresh_no: int, since: datetime | None = None) -> bool:
    from sdi.db import pg_query
    r = pg_query("SELECT completed_at FROM ops.mart_status WHERE mart = %s AND refresh_no = %s", (mart, refresh_no))
    return bool(len(r)) and (since is None or r.completed_at[0].to_pydatetime() >= since)


def run_all(dag_run_id: str = "manual", refresh_no: int | None = None) -> dict:
    """Same steps as ent_07_enterprise_constellation, in one call (scripts/run_local.py)."""
    started = datetime.now(timezone.utc)
    e = Enterprise(dag_run_id, refresh_no)
    try:
        res = {**e.build_constellation(), **e.build_decisions(), "simulation": e.simulate(), "checks": e.reconcile()}
        e.check_rules()
    finally:
        e.close()
    res["lake"], res["serving"] = export_lake(), publish()
    mark_ready("enterprise", refresh_no, dag_run_id)
    res["seconds"] = round((datetime.now(timezone.utc) - started).total_seconds(), 1)
    return res
