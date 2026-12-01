"""Generates the Phase-2 Grafana dashboards (09-12) for the Inventory, Expiry & Replenishment mart.

    python scripts/build_inventory_dashboards.py   ->  grafana/dashboards/09..12_*.json
09 is the data-engineering view of the inventory pipeline; 10-12 are the BI dashboards.
All panels read Postgres (ops.* and mart_serving.inv_*), republished by inv_04_inventory_mart after every
refresh; dashboards auto-refresh every 10 s.  Filter: $warehouse (multi-select, default All).
"""
import json

from build_grafana_dashboards import DS, OUT, bars, dashboard, stat, table, ts

M = "mart_serving"
WH = "warehouse_id IN ($warehouse)"
INV_TABLES = ("'dwh.fact_inventory_snapshot'", "'dwh.fact_inbound_delivery'", "'dwh.fact_manufacturing_batch'", "'dwh.dim_batch'")
INV_T = "target_table IN (" + ", ".join(INV_TABLES) + ")"
LAST_INV_RUN = f"(SELECT dag_run_id FROM ops.dq_results WHERE {INV_T} ORDER BY checked_at DESC LIMIT 1) AND {INV_T}"
STATUS_COLOURS = {"Stockout": "red", "At risk": "orange", "Healthy": "green", "Overstock": "purple",
                  "0-30 days": "red", "31-60 days": "orange", "61-90 days": "yellow"}
WH_COLOURS = {"Northeast Distribution Center": "blue", "Midwest Distribution Center": "green",
              "Southern Distribution Center": "yellow", "Western Distribution Center": "orange",
              "Southeast Distribution Center": "purple", "New England Cold Chain Hub": "red"}


def style(p):
    if p["type"] in ("barchart", "timeseries", "piechart"):
        for name, colour in {**STATUS_COLOURS, **WH_COLOURS}.items():
            p["fieldConfig"]["overrides"].append({"matcher": {"id": "byName", "options": name},
                                                  "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": colour}}]})
    if p["type"] == "stat":
        p["options"]["reduceOptions"]["fields"] = "/.*/"     # also show text values (dates, names)
    return p


def links():
    return [{"title": t, "type": "link", "url": f"/d/{u}", "keepTime": False, "targetBlank": False}
            for t, u in (("9 Pipeline", "inv-de"), ("10 Stockout vs overstock", "inv-bi-stock"),
                         ("11 Near-expiry", "inv-bi-expiry"), ("12 FEFO", "inv-bi-fefo"))]


def variables():
    q = f"SELECT warehouse_name AS __text, warehouse_id AS __value FROM {M}.dim_warehouse WHERE warehouse_id <> 'UNKNOWN' ORDER BY warehouse_id"
    return {"list": [{"name": "warehouse", "label": "Warehouse", "type": "query", "datasource": DS, "query": q,
                      "definition": q, "multi": True, "includeAll": True, "refresh": 2, "sort": 0,
                      "current": {"selected": True, "text": ["All"], "value": ["$__all"]}}]}


def inv(uid, title, panels, desc="", filt=True):
    d = dashboard(uid, title, [style(p) for p in panels], time_from="now-4y", desc=desc)
    d["tags"] = ["dawh", "phase2", "inventory"]
    d["links"] = links()
    if filt:
        d["templating"] = variables()
    return d


GOODPCT = [{"color": "red", "value": None}, {"color": "orange", "value": 93}, {"color": "green", "value": 96}]
BAD = [{"color": "green", "value": None}, {"color": "orange", "value": 1}, {"color": "red", "value": 10}]

# --------------------------------------------------------------------------------------------- 09 data engineering
DE = inv("inv-de", "INV | 9. Inventory mart pipeline (data engineering)", [
    stat(1, "Snapshot fact rows", f"SELECT snapshot_rows AS rows FROM {M}.inv_kpi_snapshot", 0, 0),
    stat(2, "SnapshotDate partitions", f"SELECT count(*) AS months FROM {M}.inv_partition_stats", 4, 0),
    stat(3, "Latest snapshot day", f"SELECT to_char(data_as_of,'YYYY-MM-DD') AS \"as of\" FROM {M}.inv_kpi_snapshot", 8, 0),
    stat(4, "Inferred batch members", f"SELECT inferred_batches AS batches FROM {M}.inv_kpi_snapshot", 12, 0,
         desc="Batches first seen in a delivery / lot snapshot before their manufacturing record: loaded as inferred (late-arriving) members."),
    stat(5, "DQ checks passed (last run)", f"SELECT count(*) FILTER (WHERE status='PASS') || ' / ' || count(*) AS checks FROM ops.dq_results WHERE dag_run_id = {LAST_INV_RUN}", 16, 0),
    stat(6, "Rows rejected at ingestion (02/03/04)", "SELECT coalesce(sum(rows_rejected),0) AS rows FROM ops.batch_load_log WHERE domain_code IN ('02','03','04')", 20, 0, thresholds=BAD),
    bars(7, "FactInventorySnapshot rows per SnapshotDate partition (month)",
         f"SELECT partition_month, rows_in_partition AS rows FROM {M}.inv_partition_stats ORDER BY 1", 0, 4, 16, 8,
         desc="The snapshot fact is partitioned by SnapshotDate month (parquet lake: snapshot_year=/snapshot_month=). Each refresh adds 3 partitions."),
    bars(8, "Partition load time (s) - latest load of each month", """SELECT partition_month, duration_sec AS seconds FROM (
         SELECT DISTINCT ON (partition_month) partition_month, duration_sec FROM ops.inv_partition_log ORDER BY partition_month, loaded_at DESC) x ORDER BY 1""",
         16, 4, 8, 8),
    table(9, "Inventory source files (02/03/04): rows read, loaded, rejected, load time", """SELECT file_name, refresh_no, rows_read, rows_loaded,
          rows_rejected, duration_sec, rows_per_sec FROM ops.batch_load_log WHERE domain_code IN ('02','03','04') AND status='SUCCESS'
          ORDER BY started_at DESC""", 0, 12, 12, 9),
    table(10, "Data-quality checks on the inventory mart (last run)",
          f"SELECT check_name, target_table, failed_rows, status FROM ops.dq_results WHERE dag_run_id = {LAST_INV_RUN} ORDER BY status DESC, check_name",
          12, 12, 12, 9),
    table(11, "Inventory transform steps (last runs)", """SELECT to_char(logged_at,'MM-DD HH24:MI:SS') AS at, refresh_no, step, target_table, rows_inserted, duration_sec
          FROM ops.transform_log WHERE target_table LIKE 'stage.inv%' OR target_table IN ('dwh.fact_inventory_snapshot','dwh.fact_manufacturing_batch',
          'dwh.fact_inbound_delivery','dwh.dim_warehouse','dwh.dim_batch','dwh.dim_plant','dwh.dim_carrier','dwh.dim_inventory_profile','meta.etl_watermark')
          ORDER BY logged_at DESC LIMIT 40""", 0, 21, 14, 10),
    table(12, "Refresh history of the inventory mart", f"""SELECT refresh_no AS refresh, period_loaded, to_char(data_as_of,'YYYY-MM-DD') AS data_as_of,
          new_snapshot_rows, new_batches, new_delivery_lines, total_snapshot_rows FROM {M}.inv_refresh_history ORDER BY 1""", 14, 21, 10, 10),
], desc="Is the Phase-2 load healthy? partitions, row counts, rejected rows, DQ checks, step timings.", filt=False)

# --------------------------------------------------------------------------------------------- 10 stockout vs overstock
ST = inv("inv-bi-stock", "INV | 10. Regional warehouse stockout vs overstock threshold monitoring", [
    stat(1, "Stock on hand (packs)", f"SELECT sum(on_hand_packs) AS packs FROM {M}.inv_status_latest WHERE {WH}", 0, 0, w=3),
    stat(2, "Stock value (USD)", f"SELECT sum(stock_value_usd) AS value FROM {M}.inv_status_latest WHERE {WH}", 3, 0, w=3, unit="currencyUSD"),
    stat(3, "SKUs in stockout", f"SELECT count(*) AS skus FROM {M}.inv_status_latest WHERE stock_status='Stockout' AND {WH}", 6, 0, w=3, thresholds=BAD),
    stat(4, "SKUs at risk (<14 days cover)", f"SELECT count(*) AS skus FROM {M}.inv_status_latest WHERE stock_status='At risk' AND {WH}", 9, 0, w=3,
         thresholds=[{"color": "green", "value": None}, {"color": "orange", "value": 1}]),
    stat(5, "SKUs overstocked (>180 days)", f"SELECT count(*) AS skus FROM {M}.inv_status_latest WHERE stock_status='Overstock' AND {WH}", 12, 0, w=3,
         thresholds=[{"color": "green", "value": None}, {"color": "purple", "value": 1}]),
    stat(6, "Healthy SKUs", f"SELECT count(*) AS skus FROM {M}.inv_status_latest WHERE stock_status='Healthy' AND {WH}", 15, 0, w=3),
    stat(7, "Replenishment to order (packs)", f"SELECT sum(suggested_replenishment_packs) AS packs FROM {M}.inv_status_latest WHERE {WH}", 18, 0, w=3),
    stat(8, "Data as of", f"SELECT to_char(data_as_of,'YYYY-MM-DD') AS \"as of\" FROM {M}.inv_kpi_snapshot", 21, 0, w=3),
    bars(9, "SKU stock status by warehouse (latest day)", f"""SELECT warehouse_name,
         sum(skus) FILTER (WHERE stock_status='Stockout') AS "Stockout", sum(skus) FILTER (WHERE stock_status='At risk') AS "At risk",
         sum(skus) FILTER (WHERE stock_status='Healthy') AS "Healthy", sum(skus) FILTER (WHERE stock_status='Overstock') AS "Overstock"
         FROM {M}.mv_inv_status_by_warehouse WHERE {WH} GROUP BY 1 ORDER BY 1""", 0, 4, 10, 9, horizontal=True, stacking="normal",
         desc="Status per warehouse x medicine. Days of cover = available / average daily shipments of the last 28 days."),
    ts(10, "Stock on hand by warehouse (packs per day)", f"""SELECT snapshot_date::timestamp AS time, warehouse_name AS metric, on_hand_packs AS value
       FROM {M}.inv_warehouse_daily WHERE {WH} ORDER BY 1""", 10, 4, 14, 9),
    ts(11, "SKUs in stockout vs overstock across the network (daily)", f"""SELECT snapshot_date::timestamp AS time, sum(stockout_skus) AS "Stockout",
       sum(overstock_skus) AS "Overstock" FROM {M}.inv_warehouse_daily WHERE {WH} GROUP BY 1 ORDER BY 1""", 0, 13, 12, 8),
    bars(12, "Capacity utilisation by warehouse (latest day)", f"""SELECT warehouse_name, capacity_utilisation_pct AS "utilisation %"
         FROM {M}.inv_warehouse_daily WHERE snapshot_date = (SELECT max(snapshot_date) FROM {M}.inv_warehouse_daily) AND {WH} ORDER BY 2 DESC""",
         12, 13, 12, 8, unit="percent", horizontal=True),
    table(13, "Act now: stockout / at-risk SKUs with replenishment and transfer advice", f"""SELECT region, warehouse_name, generic_name, therapeutic_class, stock_status,
          available_packs, round(avg_daily_demand_28d::numeric,1) AS daily_demand, days_of_cover, lead_time_days, reorder_point_packs,
          suggested_replenishment_packs, transfer_from_warehouse, transfer_qty_packs
          FROM {M}.inv_status_latest WHERE stock_status IN ('Stockout','At risk') AND {WH} ORDER BY stock_status DESC, days_of_cover NULLS FIRST""",
          0, 21, 24, 9, desc="Reorder point = daily demand x (manufacturing lead time + transit + safety-stock days). Transfer = an overstocked warehouse holding the same medicine."),
    table(14, "Overstock: excess stock beyond 60 days of demand", f"""SELECT region, warehouse_name, generic_name, available_packs, round(avg_daily_demand_28d::numeric,1) AS daily_demand,
          days_of_cover, excess_over_60d_packs, round(stock_value_usd::numeric,0) AS stock_value_usd
          FROM {M}.inv_status_latest WHERE stock_status='Overstock' AND {WH} ORDER BY excess_over_60d_packs DESC LIMIT 20""", 0, 30, 14, 9),
    bars(15, "Inbound OTIF % by carrier (all deliveries)", f"""SELECT carrier_name, round((100.0*sum(lines*otif_pct/100)/sum(lines))::numeric,2) AS "OTIF %"
         FROM {M}.inv_carrier_otif GROUP BY 1 ORDER BY 2""", 14, 30, 10, 9, unit="percent", horizontal=True),
], desc="Which regional warehouse is running out, which is sitting on too much, and what to order or transfer.")

# --------------------------------------------------------------------------------------------- 11 near-expiry matrix
EXP_B = f"FROM {M}.inv_expiry_matrix WHERE {WH}"
EX = inv("inv-bi-expiry", "INV | 11. Near-expiry risk matrix (30 / 60 / 90 days, value at risk)", [
    stat(1, "Value expiring in 30 days", f"SELECT coalesce(sum(value_usd) FILTER (WHERE expiry_bucket <= '1 0-30 days'),0) AS usd {EXP_B}", 0, 0, unit="currencyUSD",
         thresholds=[{"color": "green", "value": None}, {"color": "red", "value": 1}]),
    stat(2, "Value expiring in 60 days", f"SELECT coalesce(sum(value_usd) FILTER (WHERE expiry_bucket <= '2 31-60 days'),0) AS usd {EXP_B}", 4, 0, unit="currencyUSD",
         thresholds=[{"color": "green", "value": None}, {"color": "orange", "value": 1}]),
    stat(3, "Value expiring in 90 days", f"SELECT coalesce(sum(value_usd) FILTER (WHERE expiry_bucket <= '3 61-90 days'),0) AS usd {EXP_B}", 8, 0, unit="currencyUSD",
         thresholds=[{"color": "green", "value": None}, {"color": "yellow", "value": 1}]),
    stat(4, "Lots expiring in 90 days", f"SELECT coalesce(sum(lots) FILTER (WHERE expiry_bucket <= '3 61-90 days'),0) AS lots {EXP_B}", 12, 0),
    stat(5, "Packs below min. sellable shelf life", f"SELECT coalesce(sum(unsellable_packs),0) AS packs {EXP_B}", 16, 0, thresholds=BAD,
         desc="Remaining shelf life shorter than the medicine's minimum remaining shelf life for dispatch (master data)."),
    stat(6, "Avg days to expiry (stock-weighted)", f"SELECT round(sum(packs*avg_days_to_expiry)/nullif(sum(packs),0)) AS days FROM {M}.inv_shelf_life WHERE {WH}", 20, 0),
    bars(7, "Value at risk by warehouse and expiry window (latest day)", f"""SELECT warehouse_name,
         sum(value_usd) FILTER (WHERE expiry_bucket='1 0-30 days') AS "0-30 days", sum(value_usd) FILTER (WHERE expiry_bucket='2 31-60 days') AS "31-60 days",
         sum(value_usd) FILTER (WHERE expiry_bucket='3 61-90 days') AS "61-90 days" {EXP_B} GROUP BY 1 ORDER BY 1""", 0, 4, 10, 9,
         horizontal=True, stacking="normal", unit="currencyUSD"),
    bars(8, "Value expiring within 90 days at each month end (USD)", f"""SELECT to_char(month_end,'YYYY-MM') AS month, sum(value_0_30_usd) AS "0-30 days",
         sum(value_31_60_usd) AS "31-60 days", sum(value_61_90_usd) AS "61-90 days" FROM {M}.inv_expiry_trend WHERE {WH} GROUP BY 1 ORDER BY 1""",
         10, 4, 14, 9, stacking="normal", unit="currencyUSD"),
    table(9, "Near-expiry risk matrix: medicine x warehouse (packs / value expiring within 90 days)", f"""SELECT generic_name, therapeutic_class,
          CASE WHEN bool_or(is_cold_chain) THEN 'Cold chain' ELSE 'Ambient' END AS storage, warehouse_name,
          sum(packs) FILTER (WHERE expiry_bucket='1 0-30 days') AS packs_0_30, sum(packs) FILTER (WHERE expiry_bucket='2 31-60 days') AS packs_31_60,
          sum(packs) FILTER (WHERE expiry_bucket='3 61-90 days') AS packs_61_90, round(sum(value_usd)::numeric,0) AS value_at_risk_usd, min(min_days_to_expiry) AS earliest_expiry_days
          {EXP_B} AND expiry_bucket <= '3 61-90 days' GROUP BY 1,2,4 ORDER BY value_at_risk_usd DESC""", 0, 13, 24, 8),
    bars(10, "Stock by expiry window per warehouse (packs, latest day)", f"""SELECT warehouse_name, sum(packs) FILTER (WHERE expiry_bucket <= '3 61-90 days') AS "<= 90 days",
         sum(packs) FILTER (WHERE expiry_bucket='4 91-180 days') AS "91-180 days", sum(packs) FILTER (WHERE expiry_bucket='5 >180 days') AS "> 180 days"
         {EXP_B} GROUP BY 1 ORDER BY 1""", 0, 21, 12, 9, horizontal=True, stacking="normal"),
    table(11, "Remaining shelf life by warehouse and therapeutic class", f"""SELECT warehouse_name, therapeutic_class, packs, avg_days_to_expiry,
          pct_shelf_life_remaining, below_min_shelf_life_packs FROM {M}.inv_shelf_life WHERE {WH} ORDER BY avg_days_to_expiry""", 12, 21, 12, 9),
], desc="Where will stock expire before it is sold, how much is it worth, and which lots to move first?")

# --------------------------------------------------------------------------------------------- 12 FEFO
F3 = f"FROM {M}.inv_fefo_monthly WHERE month_start_date > (SELECT max(month_start_date) FROM {M}.inv_fefo_monthly) - interval '3 months'"
FE = inv("inv-bi-fefo", "INV | 12. FEFO (first-expired, first-out) compliance score per warehouse", [
    stat(1, "FEFO compliance - last 3 months", f"SELECT round(100.0*sum(compliant_lines)/sum(pick_lines),2) AS \"FEFO %\" {F3} AND {WH}", 0, 0, unit="percent", thresholds=GOODPCT),
    stat(2, "FEFO compliance - all history", f"SELECT round(100.0*sum(compliant_lines)/sum(pick_lines),2) AS \"FEFO %\" FROM {M}.inv_fefo_monthly WHERE {WH}", 4, 0, unit="percent", thresholds=GOODPCT),
    stat(3, "Lowest warehouse (last 3 months)", f"""SELECT warehouse_name || ': ' || round(100.0*sum(compliant_lines)/sum(pick_lines),1) || ' %' AS warehouse {F3} AND {WH}
         GROUP BY warehouse_name ORDER BY sum(compliant_lines)::numeric/sum(pick_lines) LIMIT 1""", 8, 0, w=6),
    stat(4, "Packs picked out of FEFO order (3 months)", f"SELECT sum(non_fefo_packs) AS packs {F3} AND {WH}", 14, 0, w=5,
         thresholds=[{"color": "green", "value": None}, {"color": "orange", "value": 1000}, {"color": "red", "value": 5000}]),
    stat(5, "Picking accuracy (3 months)", f"SELECT round((sum(picking_accuracy_pct*pick_lines)/sum(pick_lines))::numeric,2) AS \"accuracy %\" {F3} AND {WH}", 19, 0, w=5, unit="percent"),
    bars(6, "FEFO compliance score per warehouse - last 3 months (target 96 %)", f"""SELECT warehouse_name, round(100.0*sum(compliant_lines)/sum(pick_lines),2) AS "FEFO %"
         {F3} AND {WH} GROUP BY 1 ORDER BY 2""", 0, 4, 10, 9, unit="percent", horizontal=True),
    ts(7, "Monthly FEFO compliance by warehouse (%)", f"""SELECT month_start_date::timestamp AS time, warehouse_name AS metric, fefo_compliance_pct AS value
       FROM {M}.inv_fefo_monthly WHERE {WH} ORDER BY 1""", 10, 4, 14, 9, unit="percent"),
    bars(8, "Packs picked out of FEFO order per quarter", f"""SELECT quarter_name, sum(non_fefo_packs) AS "non-FEFO packs" FROM {M}.inv_fefo_monthly
         WHERE {WH} GROUP BY quarter_name, date_trunc('quarter', month_start_date) ORDER BY date_trunc('quarter', month_start_date)""", 0, 13, 12, 8),
    table(9, "FEFO by warehouse and month (latest 12 months)", f"""SELECT year_month, warehouse_name, pick_lines, compliant_lines, fefo_compliance_pct,
          non_fefo_packs, picking_accuracy_pct FROM {M}.inv_fefo_monthly WHERE month_start_date > (SELECT max(month_start_date) FROM {M}.inv_fefo_monthly) - interval '12 months'
          AND {WH} ORDER BY year_month DESC, fefo_compliance_pct""", 12, 13, 12, 8),
], desc="Are warehouses shipping the earliest-expiring lots first? Non-FEFO picking creates the near-expiry stock on dashboard 11.")

INV = {"09_inv_pipeline": DE, "10_inv_stock_status": ST, "11_inv_near_expiry": EX, "12_inv_fefo": FE}

if __name__ == "__main__":
    for name, d in INV.items():
        (OUT / f"{name}.json").write_text(json.dumps(d, indent=2))
        print("wrote", name, len(d["panels"]), "panels")
