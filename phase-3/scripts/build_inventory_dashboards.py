"""Generates the Phase-2 Grafana dashboards (09-14) for the Inventory, Expiry & Replenishment mart.

    python scripts/build_inventory_dashboards.py   ->  grafana/dashboards/09..14_*.json
09 is the data-engineering view of the inventory pipeline; 10-14 are the BI dashboards.
Drill path: 13 control tower (network -> warehouse -> cause -> action) -> 10 / 11 / 12 (one problem each) -> 14 (one position, its lots).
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
STATUS_COLOURS = {"Long stockout (>28 days)": "dark-red", "Reorder now": "yellow", "Stockout": "red", "At risk": "orange", "Healthy": "green", "Overstock": "purple",
                  "0-30 days": "red", "31-60 days": "orange", "61-90 days": "yellow", "rows": "blue", "seconds": "blue", "Available": "blue",
                  "<= 90 days": "orange", "91-180 days": "yellow", "> 180 days": "green"}
WH_COLOURS = {"Northeast Distribution Center": "blue", "Midwest Distribution Center": "green",
              "Southern Distribution Center": "yellow", "Western Distribution Center": "orange",
              "Southeast Distribution Center": "purple", "New England Cold Chain Hub": "red"}


# Colour rule: blue = neutral, green = good, orange / yellow = watch, red = bad, purple = too much stock.
GOOD_TILES = ("Healthy SKUs", "DQ checks passed (last run)")
BAR_LIMITS = {
    "FEFO compliance score per warehouse - last 3 months (target 96 %)": [{"color": "red", "value": None}, {"color": "orange", "value": 93}, {"color": "green", "value": 96}],
    "Stockouts flagged early enough to reorder (2024-2025, %)": [{"color": "red", "value": None}, {"color": "green", "value": 80}],
    "Packs picked out of FEFO order per quarter": [{"color": "blue", "value": None}, {"color": "red", "value": 45000}]}


def style(p):
    if p["type"] in ("barchart", "timeseries", "piechart"):
        for name, colour in {**STATUS_COLOURS, **WH_COLOURS}.items():
            p["fieldConfig"]["overrides"].append({"matcher": {"id": "byName", "options": name},
                                                  "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": colour}}]})
    if p["type"] == "timeseries" and p["fieldConfig"]["defaults"]["custom"].get("drawStyle") == "line":
        p["fieldConfig"]["defaults"]["custom"]["fillOpacity"] = 0
    if p["type"] == "barchart" and p["options"].get("orientation") == "horizontal" and p["options"].get("stacking") == "normal":
        p["options"]["showValue"] = "never"      # Grafana puts each segment's value at the segment end: reads wrong
    if p["type"] == "table":
        p["fieldConfig"]["defaults"].setdefault("custom", {})["minWidth"] = 60      # default 150 pushes columns out of view
    if p["type"] == "stat":
        p["options"]["reduceOptions"]["fields"] = "/.*/"     # also show text values (dates, names)
        t = p["fieldConfig"]["defaults"]["thresholds"]
        if t["steps"] == [{"color": "green", "value": None}] and p["title"] not in GOOD_TILES:
            t["steps"] = [{"color": "blue", "value": None}]  # a plain number is neither good nor bad
    if p["type"] == "barchart" and p["options"].get("stacking") == "none":
        d = p["fieldConfig"]["defaults"]
        if p["title"] in BAR_LIMITS:
            d["color"], d["thresholds"] = {"mode": "thresholds"}, {"mode": "absolute", "steps": BAR_LIMITS[p["title"]]}
        else:
            d["color"] = {"mode": "fixed", "fixedColor": "blue"}
    return p


def tsbars(pid, title, sql, x, y, w, h, unit=None, desc="", stacked=False):
    """Bars on a real time axis: Grafana spaces the month labels itself, so dates stay readable."""
    p = ts(pid, title, sql, x, y, w, h, unit=unit, desc=desc, draw="bars")
    c = p["fieldConfig"]["defaults"]["custom"]
    c.update({"fillOpacity": 80, "lineWidth": 1, "showPoints": "never", "barAlignment": 0, "gradientMode": "none"})
    if stacked:
        c["stacking"] = {"mode": "normal", "group": "A"}
    return p


def links():
    return [{"title": t, "type": "link", "url": f"/d/{u}", "keepTime": False, "targetBlank": False}
            for t, u in (("13 Control tower", "inv-bi-control"), ("10 Stockout vs overstock", "inv-bi-stock"),
                         ("11 Near-expiry", "inv-bi-expiry"), ("12 FEFO", "inv-bi-fefo"), ("14 Position drill-through", "inv-bi-position"),
                         ("9 Pipeline", "inv-de"), ("15 Cold-chain control tower", "trc-bi-control"))]


def drill(p, widths=None):
    """Table rows open dashboard 14 for that warehouse x medicine (columns wh and med must be in the query)."""
    link = {"title": "Open this position (dashboard 14)", "url": "/d/inv-bi-position?var-wh=${__data.fields.wh}&var-med=${__data.fields.med}", "targetBlank": False}
    o = p["fieldConfig"]["overrides"]
    for col in ("wh", "med", "medicine"):
        o.append({"matcher": {"id": "byName", "options": col}, "properties": [{"id": "links", "value": [link]}]})
    colour_status(p)
    for col, w in {"wh": 78, "med": 85, "status": 130, **(widths or {})}.items():
        o.append({"matcher": {"id": "byName", "options": col}, "properties": [{"id": "custom.width", "value": w}]})
    return p


def colour_status(p, col="status"):
    m = {"Stockout": "red", "Long stockout": "dark-red", "At risk": "orange", "Reorder now": "#A16207", "Healthy": "green", "Overstock": "purple",
         "Redirect surplus now": "red", "Pick first: sells in time": "#A16207", "Slow down inbound / transfer": "orange", "No action": "green"}
    p["fieldConfig"]["overrides"].append({"matcher": {"id": "byName", "options": col}, "properties": [
        {"id": "custom.cellOptions", "value": {"type": "color-text"}},
        {"id": "mappings", "value": [{"type": "value", "options": {k: {"color": v, "index": i} for i, (k, v) in enumerate(m.items())}}]}]})
    return p


def text(pid, md, x, y, w, h):
    return {"id": pid, "title": "", "type": "text", "transparent": True, "gridPos": {"x": x, "y": y, "w": w, "h": h},
            "options": {"mode": "markdown", "content": md}, "fieldConfig": {"defaults": {}, "overrides": []}, "targets": []}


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
    stat(6, "Rows rejected at ingestion (02/03/04)", "SELECT coalesce(sum(rows_rejected),0) AS rows FROM ops.batch_load_log WHERE domain_code IN ('02','03','04')", 20, 0,
         thresholds=[{"color": "green", "value": None}, {"color": "orange", "value": 1}],
         desc="Includes the 0.3 % invalid rows the generator injects on purpose; they are caught by validation and kept in ods.rejected_records."),
    tsbars(7, "FactInventorySnapshot rows per SnapshotDate partition (month)",
         f"SELECT to_date(partition_month || '-01', 'YYYY-MM-DD')::timestamp AS time, rows_in_partition AS rows FROM {M}.inv_partition_stats ORDER BY 1", 0, 4, 16, 8,
         desc="The snapshot fact is partitioned by SnapshotDate month (parquet lake: snapshot_year=/snapshot_month=). Each refresh adds 3 partitions."),
    tsbars(8, "Partition load time (s) - latest load of each month", """SELECT to_date(partition_month || '-01', 'YYYY-MM-DD')::timestamp AS time, duration_sec AS seconds FROM (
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
    stat(1, "Stock (packs)", f"SELECT sum(on_hand_packs) AS packs FROM {M}.inv_status_latest WHERE {WH}", 0, 0, w=3),
    stat(2, "Stock value (USD)", f"SELECT sum(stock_value_usd) AS value FROM {M}.inv_status_latest WHERE {WH}", 3, 0, w=3, unit="currencyUSD"),
    stat(3, "SKUs in stockout", f"SELECT count(*) AS skus FROM {M}.inv_status_latest WHERE stock_status='Stockout' AND {WH}", 6, 0, w=3, thresholds=BAD),
    stat(4, "At risk (<14 d)", f"SELECT count(*) AS skus FROM {M}.inv_status_latest WHERE stock_status='At risk' AND {WH}", 9, 0, w=3,
         thresholds=[{"color": "green", "value": None}, {"color": "orange", "value": 1}]),
    stat(5, "Overstock (>180 d)", f"SELECT count(*) AS skus FROM {M}.inv_status_latest WHERE stock_status='Overstock' AND {WH}", 12, 0, w=3,
         thresholds=[{"color": "green", "value": None}, {"color": "purple", "value": 1}]),
    stat(6, "Healthy SKUs", f"SELECT count(*) AS skus FROM {M}.inv_status_latest WHERE stock_status='Healthy' AND {WH}", 15, 0, w=3),
    stat(7, "Empty > 28 days", f"SELECT count(*) AS skus FROM {M}.inv_position_plan WHERE stock_status='Long stockout' AND {WH}", 18, 0, w=3, thresholds=BAD,
         desc="Shipped within the last 90 days, nothing in stock or shipped for 28 days. The 28-day status calls these 'Inactive', so they used to disappear from the view."),
    stat(8, "Data as of", f"SELECT to_char(data_as_of,'YYYY-MM-DD') AS \"as of\" FROM {M}.inv_kpi_snapshot", 21, 0, w=3),
    bars(9, "SKU stock status by warehouse (latest day)", f"""SELECT warehouse_name,
         sum(skus) FILTER (WHERE stock_status='Stockout') AS "Stockout", sum(skus) FILTER (WHERE stock_status='At risk') AS "At risk",
         sum(skus) FILTER (WHERE stock_status='Healthy') AS "Healthy", sum(skus) FILTER (WHERE stock_status='Overstock') AS "Overstock"
         FROM {M}.mv_inv_status_by_warehouse WHERE {WH} GROUP BY 1 ORDER BY 1""", 0, 4, 10, 9, horizontal=True, stacking="normal",
         desc="Status per warehouse x medicine. Days of cover = available / average daily shipments of the last 28 days."),
    ts(10, "Stock on hand by warehouse (packs per day)", f"""SELECT snapshot_date::timestamp AS time, warehouse_name AS metric, on_hand_packs AS value
       FROM {M}.inv_warehouse_daily WHERE {WH} ORDER BY 1""", 10, 4, 14, 9),
    ts(11, "SKUs in stockout vs overstock across the network (daily)", f"""SELECT snapshot_date::timestamp AS time, sum(stockout_skus) AS "Stockout",
       sum(overstock_skus) AS "Overstock" FROM {M}.inv_warehouse_daily WHERE {WH} GROUP BY 1 ORDER BY 1""", 0, 13, 12, 8,
       desc="The 4-week spike from 1-Jan-2026 is a refresh-boundary effect: generated quarters reuse the 2025 lot mix, so some warehouse x medicine pairs end on 31-Dec and others start on 1-Jan without 28 days of demand history."),
    bars(12, "Capacity utilisation by warehouse (latest day)", f"""SELECT warehouse_name, capacity_utilisation_pct AS "utilisation %"
         FROM {M}.inv_warehouse_daily WHERE snapshot_date = (SELECT max(snapshot_date) FROM {M}.inv_warehouse_daily) AND {WH} ORDER BY 2 DESC""",
         12, 13, 12, 8, unit="percent", horizontal=True),
    drill(table(13, "Act now: how each short position gets stock again (click a row for its lots)", f"""SELECT warehouse_id AS wh, medicine_id AS med, generic_name AS medicine, alert_status AS status,
          days_out_now AS empty_d, available_packs AS available, planning_demand AS demand_day, need_packs AS need, from_transfer_packs AS transfer, transfer_from AS "from",
          from_open_order_packs AS on_order, new_order_packs AS new_order, days_until_stock AS eta_days, demand_value_per_day_usd AS usd_day
          FROM {M}.inv_action_plan WHERE alert_status <> 'Reorder now' AND {WH} ORDER BY demand_value_per_day_usd DESC""", 0, 21, 24, 9,
          desc="Demand is measured on in-stock days only. Need = order-up-to level - available. It is met by goods in transit, then transfers, then open production orders, then a new order. eta_days = days until the first stock arrives."), {"medicine": 190, "from": 140}),
    drill(table(14, "Overstock: stock beyond 60 days of demand, and where it is needed", f"""SELECT p.warehouse_id AS wh, p.medicine_id AS med, p.generic_name AS medicine, p.available_packs AS available,
          p.planning_demand AS per_day, p.days_of_cover AS cover_days, p.spare_over_60d_packs AS spare, round((p.spare_over_60d_packs*p.unit_value_usd)::numeric,0) AS spare_usd,
          coalesce(string_agg(t.to_warehouse_id, ' + ' ORDER BY t.transfer_packs DESC), 'none: stop inbound') AS send_to
          FROM {M}.inv_position_plan p LEFT JOIN {M}.inv_transfer_plan t ON t.from_warehouse_id = p.warehouse_id AND t.medicine_id = p.medicine_id
          WHERE p.stock_status='Overstock' AND p.warehouse_id IN ($warehouse) GROUP BY 1,2,3,4,5,6,7,8 ORDER BY 8 DESC""", 0, 30, 14, 9), {"medicine": 170, "send_to": 150}),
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
    stat(4, "Projected write-off", f"SELECT coalesce(sum(projected_waste_usd),0) AS usd FROM {M}.inv_expiry_lots WHERE days_to_expiry <= 90 AND {WH}", 12, 0, unit="currencyUSD",
         thresholds=[{"color": "green", "value": None}, {"color": "red", "value": 1}],
         desc="What is left when each lot expires if stock is sold in FEFO order at the current demand. The value expiring is the exposure; this is the expected loss."),
    stat(5, "Below min. shelf life", f"SELECT coalesce(sum(unsellable_packs),0) AS packs {EXP_B}", 16, 0, thresholds=BAD,
         desc="Remaining shelf life shorter than the medicine's minimum remaining shelf life for dispatch (master data)."),
    stat(6, "Avg days to expiry", f"SELECT round(sum(packs*avg_days_to_expiry)/nullif(sum(packs),0)) AS days FROM {M}.inv_shelf_life WHERE {WH}", 20, 0),
    bars(7, "Value at risk by warehouse and expiry window (latest day)", f"""SELECT warehouse_name,
         sum(value_usd) FILTER (WHERE expiry_bucket='1 0-30 days') AS "0-30 days", sum(value_usd) FILTER (WHERE expiry_bucket='2 31-60 days') AS "31-60 days",
         sum(value_usd) FILTER (WHERE expiry_bucket='3 61-90 days') AS "61-90 days" {EXP_B} GROUP BY 1 ORDER BY 1""", 0, 4, 10, 9,
         horizontal=True, stacking="normal", unit="currencyUSD"),
    tsbars(8, "Value expiring within 90 days at each month end (USD)", f"""SELECT date_trunc('month', month_end)::timestamp AS time, sum(value_0_30_usd) AS "0-30 days",
         sum(value_31_60_usd) AS "31-60 days", sum(value_61_90_usd) AS "61-90 days" FROM {M}.inv_expiry_trend WHERE {WH} GROUP BY 1 ORDER BY 1""",
         10, 4, 14, 9, unit="currencyUSD", stacked=True),
    drill(table(9, "Near-expiry risk matrix by lot: exposure vs projected write-off (click a row for the position)", f"""SELECT warehouse_id AS wh, medicine_id AS med, generic_name AS medicine, warehouse_lot_id AS lot,
          days_to_expiry AS days, packs, round(stock_value_usd::numeric,0) AS exposure_usd, planning_demand AS demand_day,
          projected_waste_packs AS waste_packs, round(projected_waste_usd::numeric,0) AS writeoff_usd, lot_action AS status
          FROM {M}.inv_expiry_lots WHERE (days_to_expiry <= 90 OR projected_waste_packs > 0) AND {WH} ORDER BY days_to_expiry""", 0, 13, 24, 8), {"medicine": 190, "lot": 150, "status": 220}),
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
    stat(3, "Lowest warehouse (last 3 months)", f"""SELECT warehouse_id || ' ' || split_part(warehouse_name, ' ', 1) || ' ' || round(100.0*sum(compliant_lines)/sum(pick_lines),1) || '%' AS warehouse
         {F3} AND {WH} GROUP BY warehouse_id, warehouse_name ORDER BY sum(compliant_lines)::numeric/sum(pick_lines) LIMIT 1""", 8, 0, w=6),
    stat(4, "Packs picked out of FEFO order (3 months)", f"SELECT sum(non_fefo_packs) AS packs {F3} AND {WH}", 14, 0, w=5,
         thresholds=[{"color": "green", "value": None}, {"color": "orange", "value": 35000}, {"color": "red", "value": 45000}],
         desc="A normal quarter is ~25,000 packs; Q1-2026 (WMS change at WH004) reached ~50,000."),
    stat(5, "Picking accuracy (3 months)", f"SELECT round((sum(picking_accuracy_pct*pick_lines)/sum(pick_lines))::numeric,2) AS \"accuracy %\" {F3} AND {WH}", 19, 0, w=5, unit="percent"),
    bars(6, "FEFO compliance score per warehouse - last 3 months (target 96 %)", f"""SELECT warehouse_name, round(100.0*sum(compliant_lines)/sum(pick_lines),2) AS "FEFO %"
         {F3} AND {WH} GROUP BY 1 ORDER BY 2""", 0, 4, 10, 9, unit="percent", horizontal=True),
    ts(7, "Monthly FEFO compliance by warehouse (%)", f"""SELECT month_start_date::timestamp AS time, warehouse_name AS metric, fefo_compliance_pct AS value
       FROM {M}.inv_fefo_monthly WHERE {WH} AND pick_lines >= 20 ORDER BY 1""", 10, 4, 14, 9, unit="percent",
       desc="Months with fewer than 20 picking lines (only the Jan-2023 start-up month) are left out of this chart."),
    bars(8, "Packs picked out of FEFO order per quarter", f"""SELECT quarter_name, sum(non_fefo_packs) AS "non-FEFO packs" FROM {M}.inv_fefo_monthly
         WHERE {WH} GROUP BY quarter_name, date_trunc('quarter', month_start_date) ORDER BY date_trunc('quarter', month_start_date)""", 0, 13, 12, 8),
    table(9, "FEFO by warehouse and month (latest 12 months)", f"""SELECT year_month, warehouse_name, pick_lines, compliant_lines, fefo_compliance_pct,
          non_fefo_packs, picking_accuracy_pct FROM {M}.inv_fefo_monthly WHERE month_start_date > (SELECT max(month_start_date) FROM {M}.inv_fefo_monthly) - interval '12 months'
          AND {WH} ORDER BY year_month DESC, fefo_compliance_pct""", 12, 13, 12, 8),
], desc="Are warehouses shipping the earliest-expiring lots first? A lot that is skipped gets older on the shelf, so a FEFO lapse removes the time needed to sell it.")

# --------------------------------------------------------------------------------------------- 13 control tower
AP, PP, XL = f"{M}.inv_action_plan", f"{M}.inv_position_plan", f"{M}.inv_expiry_lots"
RED1 = [{"color": "green", "value": None}, {"color": "red", "value": 1}]
OR1 = [{"color": "green", "value": None}, {"color": "orange", "value": 1}]
PUR = [{"color": "green", "value": None}, {"color": "purple", "value": 1}]
BLUE = [{"color": "blue", "value": None}]
CT = inv("inv-bi-control", "INV | 13. Inventory control tower: problem, place, cause, action", [
    text(20, "### 1 · How big is the problem?", 0, 0, 24, 2),
    stat(1, "Positions out of stock", f"SELECT count(*) AS positions FROM {PP} WHERE stock_status IN ('Stockout','Long stockout') AND {WH}", 0, 2, w=4, thresholds=RED1,
         desc="Warehouse x medicine positions with nothing available: stockouts plus long stockouts (empty > 28 days, shipped within 90 days)."),
    stat(2, "Unserved demand per day", f"SELECT coalesce(sum(demand_value_per_day_usd),0) AS usd FROM {PP} WHERE stock_status IN ('Stockout','Long stockout') AND {WH}", 4, 2, w=4, unit="currencyUSD", thresholds=RED1,
         desc="In-stock daily demand x wholesale price. Upper bound: another warehouse may have served part of it."),
    stat(3, "Overstock value", f"SELECT coalesce(sum(spare_over_60d_packs*unit_value_usd),0) AS usd FROM {PP} WHERE stock_status='Overstock' AND {WH}", 8, 2, w=4, unit="currencyUSD", thresholds=PUR,
         desc="Stock beyond 60 days of demand in overstocked positions, at wholesale price."),
    stat(4, "Write-off in 90 days", f"SELECT coalesce(sum(projected_waste_usd),0) AS usd FROM {XL} WHERE days_to_expiry <= 90 AND {WH}", 12, 2, w=4, unit="currencyUSD", thresholds=RED1,
         desc="Projected: packs left when each lot expires, selling first-expired-first-out at current demand."),
    stat(5, "Reorder now", f"SELECT count(*) AS positions FROM {PP} WHERE alert_status='Reorder now' AND {WH}", 16, 2, w=4, thresholds=OR1,
         desc="Counted as Healthy by the 14-day rule, but stock no longer covers lead time + transit + safety stock: order today."),
    stat(6, "Helped with no new order", f"SELECT count(*) FILTER (WHERE first_lever < '4') || ' of ' || count(*) AS positions FROM {AP} WHERE alert_status <> 'Reorder now' AND {WH}", 20, 2, w=4, thresholds=BLUE,
         desc="First stock comes from a transfer or an open production order."),
    text(21, "### 2 · Where is it?", 0, 6, 24, 2),
    bars(7, "Positions by alert and warehouse", f"""SELECT warehouse_name, count(*) FILTER (WHERE alert_status='Long stockout') AS "Long stockout (>28 days)", count(*) FILTER (WHERE alert_status='Stockout') AS "Stockout",
         count(*) FILTER (WHERE alert_status='At risk') AS "At risk", count(*) FILTER (WHERE alert_status='Reorder now') AS "Reorder now", count(*) FILTER (WHERE alert_status='Healthy') AS "Healthy",
         count(*) FILTER (WHERE alert_status='Overstock') AS "Overstock" FROM {PP} WHERE {WH} GROUP BY 1 ORDER BY 1""", 0, 8, 12, 9, horizontal=True, stacking="normal"),
    table(8, "Cost of the problem by warehouse (USD)", f"""SELECT p.warehouse_id AS wh, replace(split_part(p.warehouse_name, ' Distribution', 1), ' Cold Chain Hub', ' hub') AS warehouse,
         round((sum(demand_value_per_day_usd) FILTER (WHERE stock_status IN ('Stockout','Long stockout')))::numeric,0) AS "unserved / day",
         round((sum(spare_over_60d_packs*unit_value_usd) FILTER (WHERE stock_status='Overstock'))::numeric,0) AS overstock,
         coalesce(max(x.w),0) AS "write-off 90 d" FROM {PP} p LEFT JOIN (SELECT warehouse_id, round(sum(projected_waste_usd)::numeric,0) w FROM {XL} WHERE days_to_expiry <= 90 GROUP BY 1) x USING (warehouse_id)
         WHERE {WH} GROUP BY 1,2 ORDER BY 3 DESC""", 12, 8, 12, 9),
    text(22, "### 3 · Why does it happen?", 0, 17, 24, 2),
    bars(9, "Receipt size hardly follows demand (packs per receipt)", f"""SELECT CASE demand_quintile WHEN 1 THEN 'Slowest 20 %' WHEN 2 THEN '2' WHEN 3 THEN '3' WHEN 4 THEN '4' ELSE 'Fastest 20 %' END AS demand,
         round(avg(received_packs)) AS "packs per receipt" FROM {M}.inv_receipt_cover GROUP BY demand_quintile ORDER BY demand_quintile""", 0, 19, 8, 8,
         desc="Receipts grouped by the demand of the 60 days that followed. All warehouses."),
    bars(10, "So the same delivery lasts very differently (days of demand)", f"""SELECT CASE demand_quintile WHEN 1 THEN 'Slowest 20 %' WHEN 2 THEN '2' WHEN 3 THEN '3' WHEN 4 THEN '4' ELSE 'Fastest 20 %' END AS demand,
         percentile_cont(0.5) WITHIN GROUP (ORDER BY days_of_demand_received) AS "median days covered" FROM {M}.inv_receipt_cover GROUP BY demand_quintile ORDER BY demand_quintile""", 8, 19, 8, 8,
         desc="Slow positions become overstock and then expiry; fast positions run out."),
    bars(11, "Stockouts flagged early enough to reorder (2024-2025, %)", f"""SELECT 'Old rule: under 14 days' AS rule, round(100.0*avg(in_time_14d_rule::int),1) AS "in time %" FROM {M}.inv_alert_backtest
         UNION ALL SELECT 'New rule: reorder point', round(100.0*avg(in_time_reorder_rule::int),1) FROM {M}.inv_alert_backtest""", 16, 19, 8, 8, unit="percent",
         desc="Back-test on the provided history: did the alert come at least lead time + transit days before the stockout?"),
    text(23, "### 4 · What do we do today?  Click a row to open the position and its lots", 0, 27, 24, 2),
    drill(table(12, "Transfer now (a pack is promised once only)", f"""SELECT to_warehouse_id AS wh, medicine_id AS med, generic_name AS medicine, from_warehouse_id AS "from", transfer_packs AS packs,
          round(transfer_value_usd::numeric,0) AS usd, days_of_cover_added AS cover_d, receiver_status AS status FROM {M}.inv_transfer_plan
          WHERE to_warehouse_id IN ($warehouse) OR from_warehouse_id IN ($warehouse) ORDER BY transfer_value_usd DESC""", 0, 29, 11, 11), {"medicine": 170, "from": 75}),
    drill(table(13, "Order now: largest unserved demand first", f"""SELECT warehouse_id AS wh, medicine_id AS med, generic_name AS medicine, alert_status AS status, days_out_now AS empty_d, new_order_packs AS new_order,
          from_open_order_packs AS on_order, days_until_stock AS eta_days, demand_value_per_day_usd AS usd_day FROM {AP}
          WHERE new_order_packs + from_open_order_packs > 0 AND {WH} ORDER BY demand_value_per_day_usd DESC""", 11, 29, 13, 11), {"medicine": 165, "status": 115}),
], desc="Start here. Read top to bottom: size of the problem, which warehouse, why it happens, and the action list.")

# --------------------------------------------------------------------------------------------- 14 position drill-through
P1 = "warehouse_id = '$wh' AND medicine_id = '$med'"
PO = inv("inv-bi-position", "INV | 14. Position drill-through: one medicine in one warehouse, down to its lots", [
    stat(1, "Position", f"SELECT warehouse_id || ' · ' || generic_name AS position FROM {PP} WHERE {P1}", 0, 0, w=6, thresholds=BLUE),
    stat(2, "Status", f"SELECT alert_status AS status FROM {PP} WHERE {P1}", 6, 0, w=3, thresholds=BLUE),
    stat(3, "Available (packs)", f"SELECT available_packs AS packs FROM {PP} WHERE {P1}", 9, 0, w=3, thresholds=BLUE),
    stat(4, "Demand per day", f"SELECT planning_demand AS packs FROM {PP} WHERE {P1}", 12, 0, w=3, thresholds=BLUE),
    stat(5, "Reorder point", f"SELECT reorder_point_packs AS packs FROM {PP} WHERE {P1}", 15, 0, w=3, thresholds=BLUE),
    stat(6, "Days empty / 90", f"SELECT days_out_90d AS days FROM {PP} WHERE {P1}", 18, 0, w=3, thresholds=OR1),
    stat(7, "Write-off", f"SELECT coalesce(sum(projected_waste_usd),0) AS usd FROM {XL} WHERE {P1}", 21, 0, w=3, unit="currencyUSD", thresholds=OR1),
    ts(8, "Available stock against the reorder point (packs per day)", f"""SELECT i.snapshot_date::timestamp AS time, i.available_packs AS "Available", p.reorder_point_packs AS "Reorder point"
       FROM {M}.inv_daily i JOIN {PP} p USING (warehouse_id, medicine_id) WHERE i.warehouse_id = '$wh' AND i.medicine_id = '$med' ORDER BY 1""", 0, 4, 16, 10),
    table(9, "Same medicine in the other warehouses", f"""SELECT warehouse_id AS wh, alert_status AS status, available_packs AS available, days_of_cover AS cover_days, spare_over_60d_packs AS spare
          FROM {PP} WHERE medicine_id = '$med' ORDER BY available_packs DESC""", 16, 4, 8, 10),
    colour_status(table(10, "Lots on the shelf in FEFO order, and what is left when they expire", f"""SELECT warehouse_lot_id AS lot, production_batch_id AS batch, inbound_shipment_id AS shipment, days_to_expiry AS days, packs,
          projected_waste_packs AS waste, round(projected_waste_usd::numeric,0) AS waste_usd, lot_action AS status FROM {XL} WHERE {P1} ORDER BY days_to_expiry""", 0, 14, 14, 7)),
    table(11, "Action for this position", f"""SELECT need_packs AS need, from_transit_packs AS in_transit, from_transfer_packs AS transfer, transfer_from AS "from", from_open_order_packs AS on_order,
          new_order_packs AS new_order, days_until_stock AS eta_days FROM {AP} WHERE {P1}""", 14, 14, 10, 7,
          desc="Empty when stock is above the reorder point: nothing to order. Check the lot table for expiry."),
], desc="The last level of the drill-down: the stock curve, the lots and the action for one warehouse x medicine.", filt=False)
_qw = f"SELECT warehouse_name AS __text, warehouse_id AS __value FROM {M}.dim_warehouse WHERE warehouse_id <> 'UNKNOWN' ORDER BY warehouse_id"
_qm = f"SELECT generic_name AS __text, medicine_id AS __value FROM {PP} WHERE warehouse_id = '$wh' ORDER BY generic_name"
PO["templating"] = {"list": [
    {"name": n, "label": lab, "type": "query", "datasource": DS, "query": sql, "definition": sql, "multi": False, "includeAll": False, "refresh": 2, "sort": 0,
     "current": {"selected": True, "text": t, "value": v}} for n, lab, sql, t, v in
    (("wh", "Warehouse", _qw, "New England Cold Chain Hub", "WH006"), ("med", "Medicine", _qm, "Insulin Glargine", "MED007"))]}
PO["time"] = {"from": "now-24M", "to": "now-5M"}
colour_status(next(p for p in PO["panels"] if p["id"] == 9))
next(p for p in PO["panels"] if p["id"] == 11)["fieldConfig"]["defaults"]["noValue"] = "Above the reorder point: nothing to order"
for _p in PO["panels"]:
    if _p["id"] == 10:
        for _c, _w in {"lot": 130, "batch": 150, "shipment": 150, "status": 190}.items():
            _p["fieldConfig"]["overrides"].append({"matcher": {"id": "byName", "options": _c}, "properties": [{"id": "custom.width", "value": _w}]})
    if _p["id"] == 11:
        _p["fieldConfig"]["overrides"].append({"matcher": {"id": "byName", "options": "from"}, "properties": [{"id": "custom.width", "value": 150}]})
    if _p["id"] in (1, 2):
        _p["options"]["textMode"] = "value"
    if _p["id"] == 8:
        _p["fieldConfig"]["overrides"].append({"matcher": {"id": "byName", "options": "Reorder point"}, "properties": [
            {"id": "color", "value": {"mode": "fixed", "fixedColor": "orange"}}, {"id": "custom.lineStyle", "value": {"fill": "dash", "dash": [8, 6]}}]})
for _p in CT["panels"]:
    if _p["id"] == 6:
        _p["options"]["textMode"] = "value"
    if _p["id"] in (9, 10, 11):
        _p["options"].update({"xTickLabelRotation": 0, "showValue": "always", "text": {"valueSize": 14}, "legend": {"showLegend": False}})
    if _p["id"] == 11:
        _p["fieldConfig"]["defaults"].update({"min": 0, "max": 100})
    if _p["id"] in (9, 10):
        _p["fieldConfig"]["defaults"].update({"min": 0})

for _p in FE["panels"]:
    if _p["id"] == 3:
        _p["options"]["textMode"] = "value"
    if _p["id"] == 6:
        _p["fieldConfig"]["defaults"].update({"min": 70, "max": 100})      # below 90 the worst warehouse would have no bar
    if _p["id"] == 7:
        _p["fieldConfig"]["defaults"].update({"min": 70, "max": 100})

INV = {"09_inv_pipeline": DE, "10_inv_stock_status": ST, "11_inv_near_expiry": EX, "12_inv_fefo": FE,
       "13_inv_control_tower": CT, "14_inv_position": PO}

if __name__ == "__main__":
    for name, d in INV.items():
        (OUT / f"{name}.json").write_text(json.dumps(d, indent=2))
        print("wrote", name, len(d["panels"]), "panels")
