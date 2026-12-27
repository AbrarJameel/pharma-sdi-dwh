"""Generates the Phase-4 Grafana dashboards (20, 21).

    python scripts/build_enterprise_dashboards.py   ->  grafana/dashboards/20_*.json, 21_*.json
20 is the 360-degree inventory intelligence view (one story: trust -> chain -> decision -> live), 21 the health of the whole data platform.
Colour rule, the same on every dashboard: red = act now, orange = watch, green = good, blue = neutral number, purple = too much stock.
"""
import json

from build_grafana_dashboards import OUT, bars, dashboard, stat, table, ts
from build_inventory_dashboards import M, colour_status, text, tsbars, variables
from build_traceability_dashboards import BLUE, STEP, board, trend, unit, widths

WH = "warehouse_id IN ($warehouse)"
RED1, K = STEP("green", 1, "red"), f"{M}.ent_kpi"
EMPTY = "('Stockout', 'Long stockout')"
WORDS = {"1 Patients at risk": "dark-red", "2 Empty shelf": "red", "3 Less than 14 days": "orange", "4 Order now": "#A16207", "OK": "green", "BROKEN": "red", "NO DATA": "#7A8699", "PASS": "green", "EXPLAINED": "#A16207", "WARN": "red",
         "Stock blocked after heat": "red", "Alert": "red", "Warning": "orange", "Empty": "red", "Low": "orange", "Too warm": "red", "Too cold": "blue", "success": "green", "failed": "red", "running": "blue", "crashed": "red",
         "RETRY": "orange", "FAILED": "red", "SLA MISS": "red", "yes": "green", "partly": "orange"}
SERIES = {"No plan": "red", "Inventory plan alone": "orange", "Enterprise plan": "green", "Made": "#5794F2", "Delivered": "#8AB8FF", "Shipped to customers": "#FF9830", "Used in hospitals": "#73BF69", "Empty": "red", "Under 14 days": "orange", "Reorder now": "yellow",
          "Healthy": "green", "Too much": "purple", "Empty shelves": "red", "Below reorder point": "orange", "Sales": "blue", "Warehouse": "orange", "IoT": "green", "Shipments": "purple", "Manufacturing": "yellow", "Every fact joined": "red", "Month table": "blue", "Postgres copy": "green",
          "Average": "blue", "Slowest": "orange"}


def words(p, *cols):
    for c in cols:
        p["fieldConfig"]["overrides"].append({"matcher": {"id": "byName", "options": c}, "properties": [{"id": "custom.cellOptions", "value": {"type": "color-text"}},
            {"id": "mappings", "value": [{"type": "value", "options": {k: {"color": v, "index": i} for i, (k, v) in enumerate(WORDS.items())}}]}]})
    return p


def paint(d):
    for p in d["panels"]:
        if p["type"] in ("barchart", "timeseries", "trend"):
            o = p["fieldConfig"]["overrides"]
            o[:] = [x for x in o if x["matcher"]["options"] not in SERIES]
            o += [{"matcher": {"id": "byName", "options": n}, "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": c}}]} for n, c in SERIES.items()]
    return d


def row_link(p, cols, title, url):
    for c in cols:
        p["fieldConfig"]["overrides"].append({"matcher": {"id": "byName", "options": c}, "properties": [{"id": "links", "value": [{"title": title, "url": url, "targetBlank": False}]}]})
    return p


LINKS = [("20 Inventory 360", "ent-bi-360"), ("21 Data platform", "ent-de"), ("13 Inventory", "inv-bi-control"), ("14 One position", "inv-bi-position"), ("15 Cold chain", "trc-bi-control"), ("18 Lot passport", "trc-bi-lot"), ("5 Sales", "sdi-bi")]


def finish(d, refresh="5s"):
    d["tags"], d["refresh"] = ["dawh", "phase4", "enterprise"], refresh
    d["links"] = [{"title": t, "type": "link", "url": f"/d/{u}", "keepTime": False, "targetBlank": False} for t, u in LINKS]
    for p in d["panels"]:
        if p["type"] == "table":                       # a word without its own colour stays in the normal text colour
            p["fieldConfig"]["defaults"].update({"thresholds": {"mode": "absolute", "steps": [{"color": "text", "value": None}]}, "noValue": " "})
        if p["type"] in ("trend", "timeseries") and p["fieldConfig"]["defaults"]["custom"].get("drawStyle") != "bars":
            p["fieldConfig"]["defaults"]["custom"].update({"fillOpacity": 0, "lineWidth": 3, "showPoints": "never"})
    return paint(d)


# --------------------------------------------------------------------------------------------- 20 inventory 360
B360 = finish(board("ent-bi-360", "ENT | 20. 360-degree inventory intelligence: one plan for the whole chain", [
    text(1, "## 1 · Can we trust the stock on paper?", 0, 0, 24, 2),
    stat(2, "Empty on paper", f"SELECT count(*) FROM {M}.ent_position_plan WHERE book_status IN {EMPTY} AND {WH}", 0, 2, w=3, thresholds=STEP("blue"), desc="A shelf = one medicine in one warehouse. This is what the inventory mart alone shows."),
    stat(3, "Really empty", f"SELECT count(*) FROM {M}.ent_position_plan WHERE stock_status IN {EMPTY} AND {WH}", 3, 2, w=3, thresholds=RED1, desc="The same shelves after removing the lots that quality must block, because they were too warm (cold-chain mart)."),
    stat(4, "Stock blocked after heat", f"SELECT coalesce(sum(blocked_usd), 0) FROM {M}.ent_blocked_lot WHERE {WH}", 6, 2, w=4, unit="currencyUSD", thresholds=RED1, desc="Packs that are on the shelf, but may not be sold until quality (QA) decides."),
    stat(5, "Unsafe packs stopped", f"SELECT coalesce(sum(unsafe_packs), 0) FROM {M}.ent_unsafe_transfer WHERE from_warehouse_id IN ($warehouse)", 10, 2, w=4, unit="locale", thresholds=STEP("green"), desc="The inventory plan alone would send these packs to another warehouse. They come from blocked lots, so the enterprise plan stops them."),
    stat(6, "Hospital shortages", f"SELECT count(*) FROM {M}.ent_patient_risk WHERE {WH}", 14, 2, w=4, thresholds=RED1, desc="One medicine in one hospital that runs out before the warehouse gets new stock."),
    stat(7, "Not served / day", f"SELECT coalesce(sum(demand_value_per_day_usd), 0) FROM {M}.ent_position_plan WHERE stock_status IN {EMPTY} AND {WH}", 18, 2, w=3, unit="currencyUSD", thresholds=RED1),
    stat(8, "Data as of", f"SELECT to_char(data_as_of, 'DD Mon YYYY') FROM {K}", 21, 2, w=3, thresholds=BLUE),
    text(10, "## 2 · What does the whole chain look like?", 0, 6, 24, 2),
    bars(11, "From the plant to the patient, packs per quarter", f"""SELECT q AS quarter, released_packs AS "Made", delivered_packs AS "Delivered", shipped_packs AS "Shipped to customers", hospital_used_packs AS "Used in hospitals"
         FROM (SELECT * FROM {M}.ent_flow_quarter ORDER BY quarter_start DESC LIMIT 6) x ORDER BY quarter_start""", 0, 8, 9, 9, unit="short", desc="Four facts from three marts on one time axis. Production comes in waves; hospitals use almost the same every quarter."),
    bars(12, "Shelves by warehouse, only safe stock counted", f"""SELECT warehouse_name, count(*) FILTER (WHERE alert_status IN {EMPTY}) AS "Empty", count(*) FILTER (WHERE alert_status = 'At risk') AS "Under 14 days", count(*) FILTER (WHERE alert_status = 'Reorder now') AS "Reorder now",
         count(*) FILTER (WHERE alert_status = 'Healthy') AS "Healthy", count(*) FILTER (WHERE alert_status = 'Overstock') AS "Too much" FROM {M}.ent_position_plan WHERE {WH} GROUP BY 1 ORDER BY 1""", 9, 8, 8, 9, horizontal=True, stacking="normal"),
    trend(ts(13, "Empty shelves in the next 40 days: three plans", f"""SELECT day_no AS day, max(empty_positions) FILTER (WHERE plan LIKE '1%') AS "No plan", max(empty_positions) FILTER (WHERE plan LIKE '2%') AS "Inventory plan alone", max(empty_positions) FILTER (WHERE plan LIKE '3%') AS "Enterprise plan"
         FROM {M}.ent_forward GROUP BY 1 ORDER BY 1""", 17, 8, 7, 9, desc="Calculated at today's demand for all warehouses. Blocked lots help nobody, so the inventory plan alone fills fewer shelves."), "day"),
    text(20, "## 3 · What do we do today? Patients first", 0, 17, 24, 2),
    row_link(widths(unit(words(table(21, "One decision list (click a medicine to open its shelf)", f"""SELECT rank_no AS no, priority, warehouse_id AS wh, medicine_id AS med, generic_name AS medicine, root_cause AS why, blocked_packs AS blocked, round(worst_hospital_days) AS hospital_days, days_until_stock AS stock_in_days,
         from_transfer_packs AS move, transfer_from AS "from", from_open_order_packs + from_transit_packs AS on_the_way, new_order_packs AS new_order, demand_value_per_day_usd AS usd_day FROM {M}.ent_action_plan WHERE {WH} ORDER BY rank_no LIMIT 60""", 0, 19, 24, 12,
         desc="hospital_days = days the medicine still lasts in the hospital with the least stock. stock_in_days = days until the first new packs reach the warehouse. move / on_the_way / new_order = packs."), "priority", "why"), "locale", "usd_day"),
         no=45, priority=150, wh=75, med=88, medicine=185, why=270, blocked=80, hospital_days=115, stock_in_days=115, move=75, on_the_way=95, new_order=90, usd_day=90), ("medicine", "med"), "Open this shelf (dashboard 14)", "/d/inv-bi-position?var-wh=${__data.fields.wh}&var-med=${__data.fields.med}"),
    widths(words(table(22, "Hospitals that run out first, and who can lend", f"""SELECT hospital_id AS hospital, generic_name AS medicine, round(days_left) AS lasts_days, days_until_stock AS stock_in_days, gap_packs AS needs, donors AS lend_from, CASE WHEN bridged THEN 'yes' ELSE 'partly' END AS covered
         FROM {M}.ent_patient_risk WHERE {WH} ORDER BY days_left, gap_packs DESC""", 0, 31, 13, 9, desc="Another hospital with more than 30 days of the same medicine lends packs until the warehouse is filled again. No pack is lent twice."), "covered"), hospital=95, medicine=165, lasts_days=95, stock_in_days=115, needs=70, lend_from=190, covered=80),
    unit(widths(table(23, "Stopped: transfers that would have moved heat-damaged stock", f"""SELECT t.generic_name AS medicine, t.from_warehouse_id AS "from", t.to_warehouse_id AS "to", t.unsafe_packs AS packs, round((t.unsafe_packs * t.unit_usd)::numeric) AS usd, b.lots, b.peak AS max_temp_c
         FROM {M}.ent_unsafe_transfer t JOIN (SELECT warehouse_id, medicine_id, string_agg(warehouse_lot_id, ', ') lots, max(peak_c) peak FROM {M}.ent_blocked_lot GROUP BY 1, 2) b ON b.warehouse_id = t.from_warehouse_id AND b.medicine_id = t.medicine_id ORDER BY 4 DESC""", 13, 31, 11, 9,
         desc="The inventory mart alone planned these transfers. The cold-chain mart knows that the lots were too warm."), medicine=150, **{"from": 75, "to": 75}, packs=70, usd=80, lots=150, max_temp_c=95), "currencyUSD", "usd"),
    text(30, "## 4 · What happens right now? (live simulation, it carries out this plan day by day)", 0, 40, 24, 2),
    stat(31, "Simulated time", "SELECT to_char(sim_now, 'DD Mon YYYY, HH24:00') FROM ops.live_state", 0, 42, w=5, thresholds=BLUE, desc="The simulation runs all day and night. One simulated day takes four minutes. It starts on the day after the last refresh."),
    stat(32, "Empty shelves now", f"SELECT count(*) FROM ops.live_stock WHERE status = 'Empty' AND demand_day > 0 AND {WH}", 5, 42, w=4, thresholds=RED1),
    stat(33, "Below reorder point", f"SELECT count(*) FROM ops.live_stock WHERE status = 'Below reorder point' AND {WH}", 9, 42, w=4, thresholds=STEP("green", 1, "orange")),
    stat(34, "Packs arrived since the refresh", f"SELECT coalesce(sum(in_packs), 0) FROM ops.live_stock WHERE {WH}", 13, 42, w=4, unit="locale", thresholds=BLUE),
    stat(35, "Packs customers could not get", f"SELECT coalesce(sum(missed_packs), 0) FROM ops.live_stock WHERE {WH}", 17, 42, w=4, unit="locale", thresholds=RED1),
    stat(36, "Rooms too warm", "SELECT count(*) FROM (SELECT DISTINCT ON (business_key) status FROM ops.live_event WHERE domain = 'IoT' AND created_at > now() - interval '2 minutes' ORDER BY business_key, live_event_id DESC) x WHERE status = 'Too warm'", 21, 42, w=3, thresholds=RED1),
    trend(ts(37, "The plan at work: shelves per simulated day", f"""SELECT round((extract(epoch FROM e.sim_ts - s.sim_start) / 86400)::numeric, 2) AS day, count(*) FILTER (WHERE e.status = 'Empty') AS "Empty shelves", count(*) FILTER (WHERE e.status = 'Low') AS "Below reorder point"
         FROM ops.live_event e JOIN ops.live_state s ON s.session_no >= e.session_no AND e.sim_ts >= s.sim_start WHERE e.event_type = 'Stock count' AND e.session_no = (SELECT max(session_no) FROM ops.live_event) AND e.{WH} GROUP BY 1 HAVING count(*) > 5 ORDER BY 1""", 0, 46, 11, 10, desc="Counted four times per simulated day. Transfers arrive after 3 to 4 days, production orders after 3 to 6 weeks."), "day"),
    widths(words(table(38, "Newest events that matter", f"""SELECT to_char(e.sim_ts, 'DD Mon HH24:MI') AS "when", e.domain AS area, e.event_type AS event, coalesce(e.warehouse_id, 'plant') AS place, coalesce(m.generic_name, e.business_key) AS what, e.qty_packs AS packs, e.measure AS temp_c, e.status
         FROM ops.live_event e LEFT JOIN (SELECT DISTINCT medicine_id, generic_name FROM {M}.ent_position_plan) m USING (medicine_id)
         WHERE e.event_type IN ('Batch released', 'Shipment sent', 'Transfer sent', 'Delivery arrived', 'Transfer arrived', 'Shelf empty', 'Reorder point reached', 'Temperature alarm') AND (e.warehouse_id IS NULL OR e.{WH}) ORDER BY e.live_event_id DESC LIMIT 40""", 11, 46, 13, 10), "status"),
         when=105, area=105, event=160, place=70, packs=70, temp_c=70, status=130),
    text(40, "## 5 · One line per medicine", 0, 56, 24, 2),
    unit(widths(table(41, "The whole chain of every medicine (last 12 months, all warehouses)", f"""SELECT generic_name AS medicine, therapeutic_class AS class, delivered AS delivered_packs, otif_pct AS on_time_full, usable_packs AS safe_stock, blocked_packs AS blocked, days_of_cover AS cover_days, empty_shelves AS empty, overfull_shelves AS overfull,
         hospital_days_left AS hospital_days, unserved_usd_day AS lost_usd_day, new_order_packs AS new_order, sales_usd FROM {M}.ent_medicine_360 ORDER BY best_rank NULLS LAST, medicine""", 0, 58, 24, 12), medicine=180), "percent", "on_time_full"),
], desc="Start here. Joins supply, demand, stock and cold-chain risk into one plan that uses only safe stock and puts patients first.", frm="now-1h", to="now"))

# --------------------------------------------------------------------------------------------- 21 data platform
LASTC = "(SELECT max(checked_at) FROM ops.sla_check)"
DE = finish(board("ent-de", "ENT | 21. Health of the whole data platform (data engineering)", [
    stat(1, "Promises kept (SLA)", f"SELECT count(*) FILTER (WHERE status = 'OK') || ' of ' || count(*) FROM ops.sla_check WHERE checked_at = {LASTC}", 0, 0, w=4, thresholds=BLUE, desc="Checked every two minutes by ent_09_sla_monitor. The list below names every promise."),
    stat(2, "Broken promises", f"SELECT count(*) FILTER (WHERE status = 'BROKEN') FROM ops.sla_check WHERE checked_at = {LASTC}", 4, 0, w=3, thresholds=RED1),
    stat(3, "Tasks healed by a retry", "SELECT count(*) FROM ops.task_event WHERE event = 'RETRY' AND happened_at > now() - interval '24 hours'", 7, 0, w=4, thresholds=BLUE, desc="Tasks that failed once and were started again by the retry policy (last 24 hours)."),
    stat(4, "Tasks failed for good", "SELECT count(*) FROM ops.task_event WHERE event = 'FAILED' AND happened_at > now() - interval '24 hours'", 11, 0, w=3, thresholds=RED1),
    stat(5, "Threads alive", "SELECT count(*) FILTER (WHERE last_beat > now() - interval '60 seconds' AND state = 'running') || ' of ' || count(*) FROM ops.live_thread", 14, 0, w=3, thresholds=BLUE),
    stat(6, "Events / min", "SELECT round(coalesce(sum(events), 0) / 5.0) FROM ops.live_minute WHERE minute_ts > now() - interval '5 minutes'", 17, 0, w=3, thresholds=BLUE),
    stat(7, "Cross-mart checks", f"SELECT count(*) FILTER (WHERE status = 'PASS') || ' + ' || count(*) FILTER (WHERE status = 'EXPLAINED') || ' of ' || count(*) FROM {M}.ent_reconcile", 20, 0, w=4, thresholds=BLUE, desc="Passed + explained of all checks. Explained = a known effect of the data, described in the report."),
    widths(words(table(10, "Every promise, newest check", f"SELECT c.rule AS promise, round(c.actual_value, 1) AS now, c.limit_value AS \"limit\", c.unit, c.status, p.why FROM ops.sla_check c JOIN ops.sla_policy p USING (rule) WHERE c.checked_at = {LASTC} ORDER BY c.status <> 'BROKEN', c.kind, c.rule", 0, 4, 13, 13), "status"),
         promise=245, now=75, limit=70, unit=60, status=85),
    widths(words(table(11, "Every DAG, newest run", "SELECT dag_id AS dag, last_state AS state, to_char(last_start, 'DD Mon HH24:MI') AS started, round(last_minutes, 1) AS minutes, sla_minutes AS \"limit\", runs_24h AS runs, retries_24h AS retries, success_pct_24h AS ok_pct FROM ops.dag_health ORDER BY dag_id", 13, 4, 11, 13), "state"),
         dag=245, state=78, started=110, minutes=78, limit=60, runs=60, retries=65, ok_pct=65),
    tsbars(12, "Live events per minute, by area", "SELECT minute_ts AS time, domain AS metric, events AS value FROM ops.live_minute WHERE $__timeFilter(minute_ts) ORDER BY 1", 0, 17, 12, 9, stacked=True),
    ts(13, "From event to database (ms)", "SELECT minute_ts AS time, sum(avg_latency_ms * (events + malformed)) / nullif(sum(events + malformed), 0) AS \"Average\", max(max_latency_ms) AS \"Slowest\" FROM ops.live_minute WHERE $__timeFilter(minute_ts) GROUP BY 1 ORDER BY 1", 12, 17, 12, 9, unit="ms"),
    bars(14, "How long the cross-mart sensors waited (minutes)", "SELECT 'R' || refresh_no || ' · ' || waiting_for AS sensor, round((waited_sec / 60)::numeric, 1) AS minutes FROM (SELECT DISTINCT ON (refresh_no, waiting_for) * FROM ops.sensor_wait ORDER BY refresh_no, waiting_for, passed_at DESC) x ORDER BY refresh_no, waited_sec", 0, 26, 8, 9, horizontal=True, desc="The enterprise DAG starts together with the refresh. Each sensor holds it back until that mart reports 'ready'."),
    bars(15, "Same question, three ways to answer it (ms)", """SELECT CASE WHEN widget LIKE '%5 facts%' THEN 'Chain per quarter' ELSE 'One medicine' END AS question, round((percentile_cont(0.5) WITHIN GROUP (ORDER BY duration_ms) FILTER (WHERE query_name = 'raw'))::numeric, 1) AS "Every fact joined", round((percentile_cont(0.5) WITHIN GROUP (ORDER BY duration_ms) FILTER (WHERE query_name = 'agg'))::numeric, 1) AS "Month table",
         round((percentile_cont(0.5) WITHIN GROUP (ORDER BY duration_ms) FILTER (WHERE query_name = 'pg'))::numeric, 1) AS "Postgres copy" FROM ops.query_log WHERE widget LIKE 'ENT:%' AND status = 'SUCCESS' AND run_id = (SELECT max(run_id) FROM ops.query_log WHERE widget LIKE 'ENT:%') GROUP BY 1 HAVING avg(duration_ms) FILTER (WHERE query_name = 'raw') IS NOT NULL""", 8, 26, 8, 9, desc="Multi-fact query: joining the big facts at query time against the month table that already holds them side by side."),
    widths(words(table(16, "Simulator threads", "SELECT thread, state, extract(epoch FROM now() - last_beat)::int AS sec_ago, events AS rounds, malformed AS broken, restarts FROM ops.live_thread ORDER BY 1", 16, 26, 8, 9, desc="Five producers, one writer and one status thread. A supervisor starts a dead thread again."), "state"), thread=118, state=72, sec_ago=75, rounds=68, broken=62, restarts=68),
    widths(words(table(17, "Do the marts agree with each other?", f"SELECT check_name AS \"check\", tables_compared AS tables, difference, status FROM {M}.ent_reconcile ORDER BY status = 'PASS', check_name", 0, 35, 12, 11), "status"), check=270, tables=300, difference=80, status=110),
    widths(words(table(18, "Retries and failures (newest first)", "SELECT to_char(happened_at, 'DD Mon HH24:MI:SS') AS \"when\", dag_id AS dag, task_id AS task, try_number AS try, event, message FROM ops.task_event ORDER BY event_id DESC LIMIT 30", 12, 35, 12, 11), "event"), when=130, dag=230, task=150, event=75, **{"try": 45}),
    widths(table(19, "Rows and size of every layer (newest measurement)", """SELECT layer, count(*) AS objects, sum(row_count) AS "rows", round(sum(size_mb)::numeric, 1) AS mb, to_char(min(min_date), 'DD Mon YYYY') AS first_day, to_char(max(max_date), 'DD Mon YYYY') AS last_day FROM ops.storage_snapshot WHERE snapshot_ts = (SELECT max(snapshot_ts) FROM ops.storage_snapshot)
          OR (layer, snapshot_ts) IN (SELECT layer, max(snapshot_ts) FROM ops.storage_snapshot GROUP BY 1) GROUP BY 1 ORDER BY 1""", 0, 46, 10, 7), layer=150, objects=75, mb=65),
    widths(table(20, "What each refresh changed in the plan", f"SELECT 'R' || refresh_no AS refresh, to_char(data_as_of, 'DD Mon YYYY') AS data_until, empty_really AS empty_shelves, blocked_usd, unserved_usd_day AS lost_usd_day, overstock_usd, patients_first, transfer_packs AS moved, new_order_packs AS ordered FROM {M}.ent_refresh_history ORDER BY refresh_no", 10, 46, 14, 7), refresh=70, data_until=110, empty_shelves=115, blocked_usd=105, lost_usd_day=105, overstock_usd=115, patients_first=110, moved=80, ordered=85),
], desc="Is the platform healthy right now? Promises, DAGs, live stream, sensors, query speed and agreement between the marts.", filt=False, frm="now-30m", to="now"))

ENT = {"20_ent_inventory_360": B360, "21_ent_data_platform": DE}
if __name__ == "__main__":
    for name, d in ENT.items():
        (OUT / f"{name}.json").write_text(json.dumps(d, indent=2))
        print("wrote", name, len(d["panels"]), "panels")
