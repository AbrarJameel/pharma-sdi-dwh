"""Analytical Query Layer & Query Optimisation.

Every dashboard widget has up to three implementations, timed with a time.perf_counter() wrapper:
  raw star join     - fact + dimensions on DuckDB (columnar scan, zone-map pruning on date-ordered fact)
  pre-aggregated    - DuckDB gold summary table (rebuilt after each load)
  materialized view - Postgres serving MV / indexed table (what Grafana actually hits)
Results go to ops.query_log -> execution time per widget, daily active query count, error rate.
"""
from __future__ import annotations

import random
import time
import uuid
from datetime import datetime, timezone

from sdi import config
from sdi.db import duck, pg_conn

SALES_JOIN = """FROM dwh.fact_pharmacy_sales f JOIN dwh.dim_date d ON d.date_key=f.sales_date_key
  JOIN dwh.dim_medicine m ON m.medicine_key=f.medicine_key JOIN dwh.dim_pharmacy p ON p.pharmacy_key=f.pharmacy_key
  JOIN dwh.dim_sales_profile sp ON sp.sales_profile_key=f.sales_profile_key"""
CH = "CASE WHEN sp.sales_channel='Ecommerce' THEN 'E-commerce' WHEN p.pharmacy_type='Hospital Pharmacy' THEN 'Hospital' ELSE 'Retail' END"
DEM_JOIN = """FROM dwh.fact_hospital_demand f JOIN dwh.dim_date d ON d.date_key=f.demand_month_key
  JOIN dwh.dim_hospital h ON h.hospital_key=f.hospital_key JOIN dwh.dim_medicine m ON m.medicine_key=f.medicine_key"""

INV_JOIN = """FROM dwh.fact_inventory_snapshot f JOIN dwh.dim_date d ON d.date_key=f.snapshot_date_key
  JOIN dwh.dim_warehouse w ON w.warehouse_key=f.warehouse_key JOIN dwh.dim_medicine m ON m.medicine_key=f.medicine_key"""

WIDGETS = [
    {"widget": "KPI tiles (net sales, GM%, units)",
     "raw": f"SELECT sum(net_sales_amount_usd), 100*sum(gross_margin_usd)/sum(net_sales_amount_usd), sum(quantity_sold_packs) {SALES_JOIN}",
     "agg": "SELECT net_sales_usd, gross_margin_pct, units_sold FROM gold.agg_kpi_snapshot",
     "pg": "SELECT net_sales_usd, gross_margin_pct, units_sold FROM mart_serving.agg_kpi_snapshot"},
    {"widget": "Channel revenue split & GM% by quarter",
     "raw": f"SELECT d.year, d.quarter_name, {CH} ch, sum(net_sales_amount_usd), 100*sum(gross_margin_usd)/sum(net_sales_amount_usd) {SALES_JOIN} GROUP BY ALL",
     "agg": "SELECT year, quarter_name, channel_group, net_sales_usd, gross_margin_pct FROM gold.agg_channel_summary",
     "pg": "SELECT year, quarter_name, channel_group, net_sales_usd, gross_margin_pct FROM mart_serving.mv_channel_quarter"},
    {"widget": "Monthly net sales trend by channel",
     "raw": f"SELECT d.month_start_date, {CH} ch, sum(net_sales_amount_usd) {SALES_JOIN} GROUP BY ALL ORDER BY 1",
     "agg": "SELECT month_start_date, channel_group, sum(net_sales_usd) FROM gold.agg_sales_monthly GROUP BY ALL ORDER BY 1",
     "pg": "SELECT month_start_date, channel_group, net_sales_usd FROM mart_serving.mv_monthly_trend ORDER BY 1"},
    {"widget": "Hospital forecast vs actual ratio (monthly)",
     "raw": f"SELECT d.month_start_date, sum(consumed_quantity_packs)/sum(forecast_demand_packs), 1-sum(forecast_abs_error_packs)/sum(consumed_quantity_packs) {DEM_JOIN} GROUP BY 1 ORDER BY 1",
     "agg": "SELECT month_start_date, actual_to_forecast_ratio, forecast_accuracy_pct FROM gold.agg_forecast_accuracy ORDER BY 1",
     "pg": "SELECT month_start_date, actual_to_forecast_ratio, forecast_accuracy_pct FROM mart_serving.agg_forecast_accuracy ORDER BY 1"},
    {"widget": "Forecast vs actual by hospital",
     "raw": f"SELECT h.hospital_name, d.year, sum(forecast_demand_packs), sum(consumed_quantity_packs), sum(unfulfilled_demand_packs) {DEM_JOIN} GROUP BY ALL",
     "agg": "SELECT hospital_name, year, sum(forecast_packs), sum(consumed_packs), sum(unfulfilled_packs) FROM gold.agg_hospital_monthly GROUP BY ALL",
     "pg": "SELECT hospital_name, year, forecast_packs, consumed_packs, unfulfilled_packs FROM mart_serving.mv_forecast_vs_actual_hospital"},
    {"widget": "Unfulfilled demand by medicine",
     "raw": f"SELECT m.generic_name, sum(unfulfilled_demand_packs) u, sum(stockout_days) {DEM_JOIN} GROUP BY 1 ORDER BY u DESC LIMIT 15",
     "agg": "SELECT generic_name, sum(unfulfilled_packs) u, sum(stockout_days) FROM gold.agg_unfulfilled_by_medicine GROUP BY 1 ORDER BY u DESC LIMIT 15",
     "pg": "SELECT generic_name, sum(unfulfilled_packs) u, sum(stockout_days) FROM mart_serving.agg_unfulfilled_by_medicine GROUP BY 1 ORDER BY u DESC LIMIT 15"},
    {"widget": "Top-10 fast vs slow movers (90 days)",
     "raw": f"""SELECT m.generic_name, m.therapeutic_class, sum(quantity_sold_packs) u {SALES_JOIN}
               WHERE d.full_date > (SELECT max(full_date) FROM dwh.dim_date dd JOIN dwh.fact_pharmacy_sales ff ON ff.sales_date_key=dd.date_key) - 90
               GROUP BY ALL ORDER BY u DESC""",
     "agg": "SELECT generic_name, therapeutic_class, total_units_per_day, velocity_class FROM gold.agg_medicine_velocity ORDER BY velocity_rank",
     "pg": "SELECT generic_name, therapeutic_class, total_units_per_day, velocity_class FROM mart_serving.agg_medicine_velocity ORDER BY velocity_rank"},
    {"widget": "Drill-across: sales vs hospital demand",
     "raw": f"""WITH s AS (SELECT d.month_start_date mo, m.medicine_id, sum(quantity_sold_packs) u {SALES_JOIN} GROUP BY ALL),
                     h AS (SELECT d.month_start_date mo, m.medicine_id, sum(consumed_quantity_packs) c {DEM_JOIN} GROUP BY ALL)
                SELECT * FROM s FULL JOIN h USING (mo, medicine_id)""",
     "agg": "SELECT * FROM gold.agg_sales_vs_demand",
     "pg": "SELECT * FROM mart_serving.agg_sales_vs_demand"},
    {"widget": "BI: hospital scorecard",
     "raw": f"SELECT h.hospital_name, d.year, 1-sum(forecast_abs_error_packs)/sum(consumed_quantity_packs), sum(received_quantity_packs)/sum(requested_quantity_packs), sum(unfulfilled_demand_packs) {DEM_JOIN} GROUP BY ALL",
     "agg": "SELECT hospital_name, year, forecast_accuracy_pct, fill_rate_pct, unfulfilled_packs FROM gold.agg_hospital_scorecard",
     "pg": "SELECT hospital_name, year, forecast_accuracy_pct, fill_rate_pct, unfulfilled_packs FROM mart_serving.agg_hospital_scorecard"},
    {"widget": "BI: promotion effect on margin",
     "raw": f"SELECT sp.promotion_code, 100*sum(gross_margin_usd)/sum(net_sales_amount_usd) {SALES_JOIN} GROUP BY 1",
     "agg": "SELECT promotion_code, 100*sum(gross_margin_usd)/sum(net_sales_usd) FROM gold.agg_promotion_effect GROUP BY 1",
     "pg": "SELECT promotion_code, 100*sum(gross_margin_usd)/sum(net_sales_usd) FROM mart_serving.agg_promotion_effect GROUP BY 1"},
    {"widget": "BI: shortage watchlist",
     "agg": "SELECT * FROM gold.agg_shortage_watchlist WHERE risk_level < '4' ORDER BY risk_level, months_of_cover",
     "pg": "SELECT * FROM mart_serving.agg_shortage_watchlist WHERE risk_level < '4' ORDER BY risk_level, months_of_cover"},
    {"widget": "Drill-through: single transaction lookup",
     "raw": "SELECT * FROM dwh.fact_pharmacy_sales WHERE sales_transaction_id = 'SALE-000250000'"},
    # ---------------- Phase 2: inventory, expiry & replenishment mart
    {"widget": "INV: stock status by warehouse (latest day)", "requires": "inv_status_latest",
     "raw": f"""SELECT w.warehouse_name, m.medicine_id, sum(f.available_qty_packs), sum(f.closing_qty_packs) {INV_JOIN}
               WHERE f.snapshot_date_key = (SELECT max(snapshot_date_key) FROM dwh.fact_inventory_snapshot) GROUP BY ALL""",
     "agg": "SELECT warehouse_name, stock_status, count(*) FROM gold.inv_status_latest GROUP BY ALL",
     "pg": "SELECT warehouse_name, stock_status, skus FROM mart_serving.mv_inv_status_by_warehouse"},
    {"widget": "INV: near-expiry risk matrix (30/60/90 days)", "requires": "inv_expiry_matrix",
     "raw": f"""SELECT w.warehouse_name, m.generic_name, CASE WHEN f.days_to_expiry <= 30 THEN '0-30' WHEN f.days_to_expiry <= 60 THEN '31-60'
                WHEN f.days_to_expiry <= 90 THEN '61-90' ELSE '>90' END b, sum(f.stock_value_usd) {INV_JOIN}
               WHERE f.snapshot_date_key = (SELECT max(snapshot_date_key) FROM dwh.fact_inventory_snapshot) GROUP BY ALL""",
     "agg": "SELECT warehouse_name, generic_name, expiry_bucket, sum(value_usd) FROM gold.inv_expiry_matrix GROUP BY ALL",
     "pg": "SELECT warehouse_name, generic_name, expiry_bucket, sum(value_usd) FROM mart_serving.inv_expiry_matrix GROUP BY 1, 2, 3"},
    {"widget": "INV: FEFO compliance per warehouse & month", "requires": "inv_fefo_monthly",
     "raw": f"""SELECT w.warehouse_name, d.year_month, 100.0*count(*) FILTER (WHERE p.fefo_compliance_flag='Y')/count(*) {INV_JOIN}
                JOIN dwh.dim_inventory_profile p ON p.inventory_profile_key = f.inventory_profile_key
               WHERE f.picked_qty_packs > 0 GROUP BY ALL""",
     "agg": "SELECT warehouse_name, year_month, fefo_compliance_pct FROM gold.inv_fefo_monthly",
     "pg": "SELECT warehouse_name, year_month, fefo_compliance_pct FROM mart_serving.inv_fefo_monthly"},
    {"widget": "INV: daily stock & capacity by warehouse", "requires": "inv_warehouse_daily",
     "raw": f"SELECT d.full_date, w.warehouse_name, sum(f.closing_qty_packs), sum(f.closing_qty_packs)/max(w.total_capacity_packs) {INV_JOIN} GROUP BY ALL",
     "agg": "SELECT snapshot_date, warehouse_name, on_hand_packs, capacity_utilisation_pct FROM gold.inv_warehouse_daily",
     "pg": "SELECT snapshot_date, warehouse_name, on_hand_packs, capacity_utilisation_pct FROM mart_serving.inv_warehouse_daily"},
    {"widget": "INV drill-through: one warehouse lot history", "requires": "inv_daily",
     "raw": "SELECT * FROM dwh.fact_inventory_snapshot WHERE warehouse_lot_id = 'WHLOT-0000500' ORDER BY snapshot_date_key"},
    # ---------------- Phase 3: traceability & cold chain mart
    {"widget": "TRC: zone temperature heat map (per day)", "requires": "trc_zone_day",
     "raw": """SELECT d.full_date, z.storage_zone_id, min(f.temperature_c), max(f.temperature_c), max(f.temp_deviation_c) FROM dwh.fact_sensor_reading f
               JOIN dwh.dim_date d ON d.date_key=f.event_date_key JOIN dwh.dim_storage_zone z ON z.zone_key=f.zone_key WHERE f.zone_key > 0 GROUP BY ALL""",
     "agg": "SELECT day, storage_zone_id, min_c, max_c, worst_deviation_c FROM gold.trc_zone_day",
     "pg": "SELECT day, storage_zone_id, min_c, max_c, worst_deviation_c FROM mart_serving.trc_zone_day"},
    {"widget": "TRC: lots exposed to an excursion", "requires": "trc_lot_exposure",
     "raw": """SELECT m.generic_name, x.warehouse_lot_id, sum(e.duration_hours), max(e.peak_deviation), sum(x.packs_exposed) FROM dwh.fact_lot_exposure x
               JOIN dwh.fact_excursion_event e USING (event_key) JOIN dwh.dim_medicine m USING (medicine_key) WHERE e.event_type='Temperature' GROUP BY ALL""",
     "agg": "SELECT generic_name, warehouse_lot_id, sum(duration_hours), max(peak_deviation), sum(packs_exposed) FROM gold.trc_lot_exposure WHERE event_type='Temperature' GROUP BY ALL",
     "pg": "SELECT generic_name, warehouse_lot_id, sum(duration_hours), max(peak_deviation), sum(packs_exposed) FROM mart_serving.trc_lot_exposure WHERE event_type='Temperature' GROUP BY 1, 2"},
    {"widget": "TRC: carrier OTIF & freight cost", "requires": "trc_carrier_scorecard",
     "raw": """SELECT c.carrier_name, avg((f.otif_flag='Y')::INT), sum(f.freight_cost_usd)/sum(f.shipped_qty_packs) FROM dwh.fact_inbound_delivery f
               JOIN dwh.dim_carrier c USING (carrier_key) GROUP BY 1""",
     "agg": "SELECT carrier_name, otif_pct, freight_per_pack_usd FROM gold.trc_carrier_scorecard WHERE period='All years'",
     "pg": "SELECT carrier_name, otif_pct, freight_per_pack_usd FROM mart_serving.trc_carrier_scorecard WHERE period='All years'"},
    {"widget": "TRC: lot passport (plant to pharmacy)", "requires": "trc_lot_passport",
     "raw": """SELECT p.pharmacy_name, sum(s.quantity_sold_packs) FROM dwh.fact_pharmacy_sales s JOIN dwh.dim_pharmacy p USING (pharmacy_key)
               WHERE s.warehouse_lot_id = 'WHLOT-0000500' GROUP BY 1""",
     "agg": "SELECT * FROM gold.trc_lot_timeline WHERE warehouse_lot_id = 'WHLOT-0000500' ORDER BY step",
     "pg": "SELECT * FROM mart_serving.trc_lot_timeline WHERE warehouse_lot_id = 'WHLOT-0000500' ORDER BY step"},
    # ---------------- Phase 4: queries over several facts. raw = every fact summed at query time, agg = FactNetworkMonth
    {"widget": "ENT: supply, stock and demand per quarter (5 facts)", "requires": "ent_flow_quarter",
     "raw": """WITH d AS (SELECT date_key, year || '-Q' || quarter_no q FROM dwh.dim_date),
        a AS (SELECT q, sum(released_qty_packs) v FROM dwh.fact_manufacturing_batch f JOIN d ON d.date_key = f.release_date_key GROUP BY 1), b AS (SELECT q, sum(received_qty_packs) v FROM dwh.fact_inbound_delivery f JOIN d ON d.date_key = f.actual_delivery_date_key GROUP BY 1),
        c AS (SELECT q, sum(shipped_qty_packs) v, sum(expired_qty_packs * unit_value_usd) e FROM dwh.fact_inventory_snapshot f JOIN d ON d.date_key = f.snapshot_date_key GROUP BY 1), h AS (SELECT q, sum(consumed_quantity_packs) v FROM dwh.fact_hospital_demand f JOIN d ON d.date_key = f.demand_month_key GROUP BY 1),
        s AS (SELECT q, sum(net_sales_amount_usd) v FROM dwh.fact_pharmacy_sales f JOIN d ON d.date_key = f.sales_date_key GROUP BY 1) SELECT * FROM a JOIN b USING (q) JOIN c USING (q) JOIN h USING (q) JOIN s USING (q)""",
     "agg": "SELECT year, quarter_no, sum(delivered_packs), sum(shipped_packs), sum(expired_usd), sum(hospital_used_packs), sum(net_sales_usd) FROM dwh.fact_network_month GROUP BY 1, 2",
     "pg": "SELECT * FROM mart_serving.ent_flow_quarter"},
    {"widget": "ENT: one medicine across all warehouses (4 facts)", "requires": "ent_medicine_360",
     "raw": """WITH m AS (SELECT medicine_key FROM dwh.dim_medicine WHERE medicine_id = 'MED032'), s AS (SELECT warehouse_key, sum(shipped_qty_packs) shipped, sum(expired_qty_packs) expired FROM dwh.fact_inventory_snapshot JOIN m USING (medicine_key) GROUP BY 1),
        d AS (SELECT warehouse_key, sum(received_qty_packs) delivered FROM dwh.fact_inbound_delivery JOIN m USING (medicine_key) GROUP BY 1), x AS (SELECT warehouse_key, count(DISTINCT event_key) alarms FROM dwh.fact_lot_exposure JOIN m USING (medicine_key) GROUP BY 1),
        p AS (SELECT w.warehouse_key, sum(net_sales_amount_usd) usd FROM dwh.fact_pharmacy_sales f JOIN m USING (medicine_key) JOIN dwh.dim_warehouse w ON w.warehouse_id = f.source_warehouse_id GROUP BY 1) SELECT * FROM s LEFT JOIN d USING (warehouse_key) LEFT JOIN x USING (warehouse_key) LEFT JOIN p USING (warehouse_key)""",
     "agg": "SELECT warehouse_key, sum(shipped_packs), sum(expired_packs), sum(delivered_packs), sum(alarms), sum(net_sales_usd) FROM dwh.fact_network_month JOIN dwh.dim_medicine USING (medicine_key) WHERE medicine_id = 'MED032' GROUP BY 1",
     "pg": "SELECT warehouse_key, sum(shipped_packs), sum(expired_packs), sum(delivered_packs), sum(alarms), sum(net_sales_usd) FROM mart_serving.fact_network_month f JOIN mart_serving.dim_medicine m USING (medicine_key) WHERE m.medicine_id = 'MED032' GROUP BY 1"},
    {"widget": "ENT: decision list, patients first", "requires": "ent_action_plan",
     "agg": "SELECT * FROM gold.ent_action_plan ORDER BY rank_no LIMIT 25", "pg": "SELECT * FROM mart_serving.ent_action_plan ORDER BY rank_no LIMIT 25"},
]


def ensure_indexes() -> None:
    """ART index for point look-ups (drill-through); scans rely on zone maps of the date-ordered fact."""
    con = duck()
    con.execute("CREATE INDEX IF NOT EXISTS ix_fact_sales_txn ON dwh.fact_pharmacy_sales (sales_transaction_id)")
    con.execute("CREATE INDEX IF NOT EXISTS ix_dim_med_id ON dwh.dim_medicine (medicine_id)")
    if con.execute("SELECT count(*) FROM duckdb_tables() WHERE table_name = 'fact_inventory_snapshot'").fetchone()[0]:
        con.execute("CREATE INDEX IF NOT EXISTS ix_fact_inv_lot ON dwh.fact_inventory_snapshot (warehouse_lot_id)")
    con.close()


def run_benchmark(refresh_no: int | None = None, reps: int | None = None) -> dict:
    reps = reps or config.QUERY_REPETITIONS
    run_id = f"qbench_{datetime.now(timezone.utc):%Y%m%dT%H%M%S}_{uuid.uuid4().hex[:6]}"
    rng = random.Random()
    dcon = duck(read_only=True)
    logs = []
    gold = {r[0] for r in dcon.execute("SELECT table_name FROM duckdb_tables() WHERE schema_name = 'gold'").fetchall()}
    for w in WIDGETS:
        if w.get("requires") and w["requires"] not in gold:   # Phase-2 widgets only once the inventory mart exists
            continue
        for variant, engine, key in (("raw star join", "duckdb", "raw"), ("pre-aggregated", "duckdb", "agg"),
                                     ("materialized view / indexed", "postgres", "pg")):
            sql = w.get(key)
            if not sql:
                continue
            for _ in range(reps):
                q = sql
                if rng.random() < config.QUERY_FAULT_INJECTION:   # observability test: broken widget query
                    q = sql.replace("SELECT", "SELECT missing_column,", 1)
                started = datetime.now(timezone.utc)
                t0 = time.perf_counter()
                status, err, n = "SUCCESS", None, 0
                try:
                    if engine == "duckdb":
                        n = len(dcon.execute(q).fetchall())
                    else:
                        with pg_conn() as c, c.cursor() as cur:
                            cur.execute(q); n = len(cur.fetchall())
                except Exception as exc:
                    status, err = "FAILED", str(exc).splitlines()[0][:300]
                logs.append((run_id, refresh_no, w["widget"], key, engine, variant, started,
                             round((time.perf_counter() - t0) * 1000, 3), n, status, err))
    dcon.close()
    with pg_conn() as c, c.cursor() as cur:
        cur.executemany("""INSERT INTO ops.query_log (run_id, refresh_no, widget, query_name, engine, variant, started_at,
                           duration_ms, rows_returned, status, error_msg) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", logs)
    failed = sum(1 for x in logs if x[9] == "FAILED")
    return {"run_id": run_id, "queries": len(logs), "failed": failed,
            "error_rate_pct": round(100 * failed / max(len(logs), 1), 2)}
