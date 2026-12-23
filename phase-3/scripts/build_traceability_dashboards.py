"""Generates the Phase-3 Grafana dashboards (15-19) for the End-to-End Traceability & Cold Chain mart.

    python scripts/build_traceability_dashboards.py   ->  grafana/dashboards/15..19_*.json
Drill path: 15 control tower (is the cold chain proven? what must be blocked?) -> 16 live heat maps (where and when) or
17 carriers (who and at what cost) -> 18 lot passport (one lot from the plant to the pharmacy).  19 is the data-engineering view.
Panels read Postgres (ops.iot_* written by the stream, mart_serving.trc_* published by the mart) and refresh every 10 s.
"""
import json

from build_grafana_dashboards import DS, OUT, bars, dashboard, stat, table, ts
from build_inventory_dashboards import M, colour_status, style, text, tsbars, variables

WH = "warehouse_id IN ($warehouse)"
K = f"{M}.trc_kpi"
STEP = lambda *s: [{"color": s[0], "value": None}] + [{"color": c, "value": v} for v, c in zip(s[1::2], s[2::2])]  # noqa: E731
RED1, OR1, BLUE = STEP("green", 1, "red"), STEP("green", 1, "orange"), STEP("blue")
COLOURS = {"Watched by a sensor": "green", "No sensor": "red", "Stock in the room": "red", "Empty room": "#9AA3AE", "Highest": "orange", "Lowest": "blue",
           "Upper limit": "red", "Lower limit": "red", "Road was fast enough": "orange", "Air was needed": "blue",
           "Temperature": "red", "Humidity": "blue", "Shock": "purple", "NorthStar Medical Logistics": "blue", "BlueLine Healthcare Freight": "green",
           "MedExpress Air Cargo": "orange", "SecureCold Transport": "red", "Continental Pharma Transport": "purple"}
WORDS = {"Block stock now": "red", "Block stock, check sent packs": "red", "Recall check: all packs left": "dark-red", "Already in quarantine": "green", "Hold for QA": "red", "Critical": "red", "Warning": "#A16207",
         "Open": "red", "Closed": "green", "Too warm": "red", "Too cold": "blue", "Humid": "#A16207", "Shock": "purple", "In range": "green", "PASS": "green", "WARN": "#A16207",
         "Road was fast enough": "#A16207", "Air was needed": "green"}


def words(p, *cols):
    for c in cols:
        p["fieldConfig"]["overrides"].append({"matcher": {"id": "byName", "options": c}, "properties": [
            {"id": "custom.cellOptions", "value": {"type": "color-text"}},
            {"id": "mappings", "value": [{"type": "value", "options": {k: {"color": v, "index": i} for i, (k, v) in enumerate(WORDS.items())}}]}]})
    return p


def widths(p, **w):
    for c, v in w.items():
        p["fieldConfig"]["overrides"].append({"matcher": {"id": "byName", "options": c}, "properties": [{"id": "custom.width", "value": v}]})
    return p


def unit(p, u, *cols, dec=0):
    for c in cols:
        p["fieldConfig"]["overrides"].append({"matcher": {"id": "byName", "options": c}, "properties": [{"id": "unit", "value": u}, {"id": "decimals", "value": dec}]})
    return p


def lot_link(p, col="lot"):
    p["fieldConfig"]["overrides"].append({"matcher": {"id": "byName", "options": col}, "properties": [{"id": "links", "value": [
        {"title": "Open the passport of this lot (dashboard 18)", "url": f"/d/trc-bi-lot?var-lot=${{__data.fields.{col}}}", "targetBlank": False}]}, {"id": "custom.width", "value": 150}]})
    return p


def heat(p, first, steps, first_width=150, cell=44, dec=1):
    """Table used as a heat map: every cell except the first column is coloured by its own value."""
    d = p["fieldConfig"]["defaults"]
    d["custom"] = {"align": "center", "minWidth": 40, "width": cell, "cellOptions": {"type": "color-background", "mode": "basic"}}
    d["color"], d["thresholds"], d["noValue"] = {"mode": "thresholds"}, {"mode": "absolute", "steps": steps}, " "
    d["decimals"] = dec
    p["options"].update({"cellHeight": "sm"})
    p["fieldConfig"]["overrides"].append({"matcher": {"id": "byName", "options": first}, "properties": [
        {"id": "custom.cellOptions", "value": {"type": "auto"}}, {"id": "custom.align", "value": "left"}, {"id": "custom.width", "value": first_width}]})
    return p


def board(uid, title, panels, desc="", filt=True, frm="now-45M", to="now-5M"):
    for p in panels:
        if p["type"] == "text":
            continue
        style(p)
        if p["type"] == "stat":
            p["options"]["textMode"] = "value"
        if p["type"] in ("barchart", "timeseries", "piechart"):
            for n, c in COLOURS.items():
                p["fieldConfig"]["overrides"].append({"matcher": {"id": "byName", "options": n}, "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": c}}]})
    d = dashboard(uid, title, panels, desc=desc)
    d["time"] = {"from": frm, "to": to}
    d["tags"] = ["dawh", "phase3", "traceability"]
    d["links"] = [{"title": t, "type": "link", "url": f"/d/{u}", "keepTime": False, "targetBlank": False} for t, u in (
        ("15 Control tower", "trc-bi-control"), ("16 Live heat maps", "trc-bi-live"), ("17 Carriers & freight", "trc-bi-carrier"),
        ("18 Lot passport", "trc-bi-lot"), ("19 Pipeline", "trc-de"), ("13 Inventory control tower", "inv-bi-control"))]
    if filt:
        d["templating"] = variables()
    return d


def trend(p, x):
    """Line chart with a number on the x axis (hours of a trip, days in a room) in place of the date."""
    p["type"], p["options"]["xField"] = "trend", x
    for t in p["targets"]:
        t["format"] = "table"
    p["fieldConfig"]["overrides"].append({"matcher": {"id": "byName", "options": x}, "properties": [{"id": "unit", "value": "none"}]})
    return p


def limits(p, *names):
    for n in names:
        p["fieldConfig"]["overrides"].append({"matcher": {"id": "byName", "options": n}, "properties": [
            {"id": "color", "value": {"mode": "fixed", "fixedColor": "red"}}, {"id": "custom.fillOpacity", "value": 0}, {"id": "custom.lineStyle", "value": {"fill": "dash", "dash": [8, 6]}}, {"id": "custom.showPoints", "value": "never"}]})
    return p


# --------------------------------------------------------------------------------------------- 15 control tower
CT = board("trc-bi-control", "TRC | 15. Cold-chain control tower: is every lot proven safe?", [
    stat(1, "Stock value to block now", f"SELECT coalesce(sum(value_on_hand_usd), 0) AS usd FROM {M}.trc_hold_list WHERE {WH}", 0, 0, w=4, unit="currencyUSD", thresholds=RED1,
         desc="Lots that were outside their limits long or far enough to need a QA decision, and are still on the shelf."),
    stat(2, "Lots to block now", f"SELECT count(*) AS lots FROM {M}.trc_hold_list WHERE packs_on_hand > 0 AND {WH}", 4, 0, w=3, thresholds=RED1),
    stat(3, "Stock watched by a sensor", f"SELECT round((100.0 * coalesce(sum(value_now_usd) FILTER (WHERE has_sensor), 0) / nullif(sum(value_now_usd), 0))::numeric, 1) AS pct FROM {M}.trc_zone_status WHERE {WH}",
         7, 0, w=4, unit="percent", thresholds=STEP("red", 50, "orange", 90, "green")),
    stat(4, "... after the sensor plan", f"SELECT stock_watched_after_plan_pct AS pct FROM {K}", 11, 0, w=4, unit="percent", thresholds=STEP("red", 50, "orange", 90, "green")),
    stat(5, "Sent out after", f"SELECT coalesce(sum(value_exposed_usd), 0) AS usd FROM {M}.trc_hold_list WHERE packs_on_hand <= 0 AND {WH}", 15, 0, w=3, unit="currencyUSD", thresholds=RED1,
         desc="Lots exposed in the last 90 days that already left the warehouse completely: QA must decide about a recall."),
    stat(6, "Hidden trips", f"SELECT excursions_not_reported AS trips FROM {K}", 18, 0, w=3, thresholds=RED1,
         desc="The logger shows a temperature excursion, but the delivery document (03) says 'no excursion'."),
    stat(7, "Data as of", f"SELECT to_char(data_as_of, 'YYYY-MM-DD') AS d FROM {K}", 21, 0, w=3, thresholds=BLUE),
    lot_link(widths(words(unit(table(8, "1. QA list: block these lots, or check a recall (click a lot for its passport)", f"""SELECT warehouse_lot_id AS lot, generic_name AS medicine, warehouse_id AS wh, exposure_stage AS exposed,
          to_char(last_event_ts, 'YYYY-MM-DD') AS last_event, hours_out_of_range AS hours_out, peak_c AS worst_c, mean_kinetic_temp_c AS mkt_c, packs_on_hand AS on_shelf, packs_shipped_after AS sent_after, value_exposed_usd AS value_usd, action
          FROM {M}.trc_hold_list WHERE {WH} ORDER BY packs_on_hand > 0, value_exposed_usd DESC""", 0, 4, 24, 10,
          desc="mkt_c = mean kinetic temperature: one number for the heat a lot received. sent_after = packs that left the warehouse after the event. value_usd = value of the lot when it was exposed."), "currencyUSD", "value_usd"), "action"), medicine=150, exposed=120, action=250)),
    bars(9, "2. Stock value with and without a sensor, by warehouse (latest day)", f"""SELECT warehouse_name, coalesce(sum(value_now_usd) FILTER (WHERE has_sensor), 0) AS "Watched by a sensor",
         coalesce(sum(value_now_usd) FILTER (WHERE NOT has_sensor), 0) AS "No sensor" FROM {M}.trc_zone_status WHERE {WH} GROUP BY 1 ORDER BY 1""", 0, 14, 12, 12, horizontal=True, stacking="normal", unit="currencyUSD"),
    widths(unit(unit(table(10, "3. Move these idle sensors (they watch cold rooms that never held stock)", f"""SELECT priority AS no, device_id AS sensor, to_zone AS move_to, to_warehouse AS warehouse, value_now_usd AS value_usd,
          value_watched_cumulative_usd AS total_usd FROM {M}.trc_sensor_plan ORDER BY priority""", 12, 14, 12, 12,
          desc="Cold rooms with stock come first, then the zones with the highest stock value."), "currencyUSD", "value_usd"), "currencyUSD", "total_usd", dec=2), no=40, sensor=165, move_to=135, warehouse=215, value_usd=95, total_usd=90),
    tsbars(11, "4. Temperature alarms per month: with stock in the room vs empty room", f"""SELECT month_start_date::timestamp AS time, sum(alarms_with_stock) AS "Stock in the room", sum(alarms - alarms_with_stock) AS "Empty room"
         FROM {M}.trc_alarm_monthly WHERE event_type = 'Temperature' AND {WH} GROUP BY 1 ORDER BY 1""", 0, 26, 12, 8, stacked=True),
    ts(12, "Share of lot-days with a temperature reading (evidence, %)", f"""SELECT month_start_date::timestamp AS time, zone_type AS metric, round((100.0 * sum(covered_lot_days) / sum(lot_days))::numeric, 1) AS value
         FROM {M}.trc_coverage_monthly WHERE {WH} GROUP BY 1, 2 ORDER BY 1""", 12, 26, 12, 8, unit="percent", desc="100 % would mean: for every lot and every day we can show the temperature of its room."),
    table(13, "What each refresh added", f"""SELECT CASE refresh_no WHEN 0 THEN 'History' ELSE 'Refresh ' || refresh_no END AS load, readings, to_char(first_event, 'YYYY-MM-DD') AS "from", to_char(last_event, 'YYYY-MM-DD') AS "to",
          temperature_events AS temp_alarms, temperature_events_with_stock AS with_stock, critical_events AS critical, hours_out_of_range AS hours_out, coalesce(silent_hours, 0) AS sensor_silent_h, trips_with_excursion AS warm_trips
          FROM {M}.trc_refresh_history ORDER BY refresh_no""", 0, 34, 24, 6),
], desc="Start here. Which lots must be blocked, where are we blind, and which idle sensors close the gap.")

# --------------------------------------------------------------------------------------------- 16 live heat maps
DAYS = 12     # fits the panel width, so "today" stays visible
_cols = lambda expr: ", ".join(f"max({expr}) FILTER (WHERE a.d - day = {i}) AS \"{'today' if i == 0 else '-' + str(i)}\"" for i in range(DAYS - 1, -1, -1))  # noqa: E731
_asof = f"(SELECT max(day) AS d FROM {M}.trc_zone_day) a"
HSTEPS = STEP("#CDE8CF", 0.01, "#F2CC0C", 1.5, "#FF9830", 3, "#E02F44")
BUCKET = 6
_trip = ", ".join(f"max(deviation_c) FILTER (WHERE b = {i}) AS \"{i * BUCKET}-{(i + 1) * BUCKET} h\"" for i in range(14))
LIVE = "ops.iot_live"
LV = board("trc-bi-live", "TRC | 16. Live temperature & humidity excursion heat maps", [
    stat(1, "Sensors in range now", f"SELECT count(*) FILTER (WHERE status = 'In range') || ' of ' || count(*) AS s FROM {LIVE} WHERE asset_type = 'WarehouseZone'", 0, 0, w=4, thresholds=BLUE,
         desc="Newest reading of every fixed sensor, written by the stream before the mart is rebuilt."),
    stat(2, "Out of range now", f"SELECT count(*) AS s FROM {LIVE} WHERE asset_type = 'WarehouseZone' AND status <> 'In range'", 4, 0, w=4, thresholds=RED1),
    stat(3, "Alerts raised by the stream", "SELECT count(*) AS alerts FROM ops.iot_alert_log WHERE refresh_no = (SELECT max(refresh_no) FROM ops.iot_alert_log)", 8, 0, w=4, thresholds=OR1),
    stat(4, "Newest reading", f"SELECT to_char(max(event_ts), 'YYYY-MM-DD HH24:MI') AS t FROM {LIVE}", 12, 0, w=5, thresholds=BLUE),
    stat(5, "Alert delay p95", "SELECT p95_latency_ms AS ms FROM ops.stream_run_log WHERE stream_name = 'IoT sensors' AND status = 'SUCCESS' ORDER BY stream_run_id DESC LIMIT 1", 17, 0, w=3, unit="ms", thresholds=BLUE),
    stat(6, "Longest silent sensor", f"""SELECT coalesce(max(duration_hours), 0) AS h FROM {M}.trc_events, {_asof} WHERE event_type = 'Sensor silent' AND start_ts > a.d - 30 AND {WH}""", 20, 0, w=4, unit="suffix: h", thresholds=STEP("green", 6, "orange", 24, "red"),
         desc="Last 30 days. A silent sensor means there is no proof for the stock in that room."),
    heat(table(7, "Temperature heat map: worst degrees C outside the limits, per room and day (last 12 days)", f"""SELECT storage_zone_id AS zone, {_cols('worst_deviation_c')}
         FROM {M}.trc_zone_day, {_asof} WHERE day > a.d - {DAYS} AND {WH} GROUP BY 1 ORDER BY 1""", 0, 4, 12, 25, desc="Green 0 = all readings of that day in range. Blank = no reading that day. 'today' = last day in the data."), "zone", HSTEPS, 128),
    heat(table(8, "Humidity heat map: worst reading of the day as % of the limit (100 = limit reached)", f"""SELECT storage_zone_id AS zone, {_cols('humidity_of_limit_pct')}
         FROM {M}.trc_zone_day, {_asof} WHERE day > a.d - {DAYS} AND {WH} GROUP BY 1 ORDER BY 1""", 12, 4, 12, 25, desc="Every room is compared with its own limit: 65 % relative humidity in normal rooms, 75 % in cold rooms. Above 100 = excursion."), "zone", STEP("#D6E6FA", 90, "#A9C9F2", 95, "#F2CC0C", 100.01, "#E02F44"), 128, dec=0),
    heat(table(9, "In-transit heat map: degrees C outside the range, by hours since dispatch (worst trips first, then the newest)", f"""WITH h AS (SELECT shipment_id, carrier_name, deviation_c,
         floor(extract(epoch FROM exposure_hour_ts - min(exposure_hour_ts) OVER (PARTITION BY shipment_id)) / 3600 / {BUCKET})::int AS b, max(exposure_hour_ts) OVER (PARTITION BY shipment_id) AS e FROM {M}.trc_trip_hour WHERE {WH})
         SELECT shipment_id || '  ' || carrier_name AS trip, {_trip} FROM h GROUP BY 1 ORDER BY max(deviation_c) DESC, max(e) DESC LIMIT 14""", 0, 29, 24, 13, desc="One row = one vehicle trip. A red block shows how many hours the cooling was off."), "trip", HSTEPS, 360, 84),
    widths(words(table(10, "Alerts as they arrive from the stream (newest first)", f"""SELECT to_char(event_ts, 'YYYY-MM-DD HH24:MI') AS reading_time, place, alert_type AS type, measured, limit_text AS allowed, severity, to_char(raised_at, 'HH24:MI:SS') AS raised
          FROM ops.iot_alert_log ORDER BY alert_id DESC LIMIT 100""", 0, 42, 12, 10), "severity"), reading_time=140, place=150),
    widths(words(table(11, "Excursion events with stock in the room (newest first)", f"""SELECT to_char(start_ts, 'YYYY-MM-DD HH24:MI') AS start, coalesce(storage_zone_id, shipment_id) AS place, event_type AS type, duration_hours AS hours, peak_value AS worst,
          lots_exposed AS lots, value_exposed_usd AS value_usd, disposition FROM {M}.trc_events WHERE stock_at_risk AND event_type <> 'Shock' AND {WH} ORDER BY start_ts DESC LIMIT 60""", 12, 42, 12, 10), "disposition"),
          start=140, place=130, type=105, disposition=150, hours=60, lots=50, worst=65),
    ts(12, "Hours out of range per week and warehouse", f"""SELECT date_trunc('week', day)::timestamp AS time, warehouse_name AS metric, sum(hours_out_of_range) AS value FROM {M}.trc_zone_day WHERE {WH} GROUP BY 1, 2 ORDER BY 1""", 0, 52, 24, 8, unit="suffix: h"),
], desc="Where and when is it too warm or too humid: rooms and vehicles, live from the sensor stream.", frm="now-24M", to="now-5M")

# --------------------------------------------------------------------------------------------- 17 carriers
SC = f"{M}.trc_carrier_scorecard"
CR = board("trc-bi-carrier", "TRC | 17. Carrier OTIF delivery performance & freight cost efficiency", [
    stat(1, "OTIF, last 12 months", f"SELECT otif_pct_12m AS pct FROM {K}", 0, 0, w=4, unit="percent", thresholds=STEP("red", 85, "orange", 95, "green"), desc="On time and in full. Target 95 %."),
    stat(2, "Late lines (12 months)", f"SELECT sum(late_lines) AS lines FROM {SC} WHERE period = 'Last 12 months'", 4, 0, w=4, thresholds=BLUE),
    stat(3, "Freight cost (12 months)", f"SELECT sum(freight_usd) AS usd FROM {SC} WHERE period = 'Last 12 months'", 8, 0, w=4, unit="currencyUSD", thresholds=BLUE),
    stat(4, "Air freight not needed", f"SELECT air_extra_cost_12m_usd AS usd FROM {K}", 12, 0, w=4, unit="currencyUSD", thresholds=OR1,
         desc="Extra cost of air over road, only where the product needs no cooling and the warehouse still had stock for longer than the road trip + 7 days."),
    stat(5, "Trips with a hard shock", f"SELECT round((100.0 * sum(trips_with_hard_shock) / nullif(sum(monitored_trips), 0))::numeric, 1) AS pct FROM {SC} WHERE period = 'Last 12 months'", 16, 0, w=4, unit="percent", thresholds=STEP("green", 5, "orange", 25, "red")),
    stat(6, "Trips outside temperature", f"SELECT coalesce(sum(trips_with_excursion), 0) AS trips FROM {SC} WHERE period = 'Last 12 months'", 20, 0, w=4, thresholds=RED1),
    bars(7, "OTIF % by carrier, last 12 months (target 95 %)", f"SELECT carrier_name, otif_pct AS \"OTIF %\" FROM {SC} WHERE period = 'Last 12 months' ORDER BY 2 DESC", 0, 4, 12, 8, horizontal=True, unit="percent"),
    bars(8, "Freight cost per 1,000 pack-miles by carrier, last 12 months", f"SELECT carrier_name || ' (' || lower(transport_mode) || ')' AS carrier, freight_per_1000_pack_miles_usd AS \"USD per 1,000 pack-miles\" FROM {SC} WHERE period = 'Last 12 months' ORDER BY 2",
         12, 4, 12, 8, horizontal=True, unit="currencyUSD"),
    ts(9, "OTIF % per quarter", f"SELECT quarter_start::timestamp AS time, carrier_name AS metric, otif_pct AS value FROM {M}.trc_carrier_quarter ORDER BY 1", 0, 12, 12, 8, unit="percent"),
    ts(10, "Freight cost per 1,000 pack-miles, per quarter", f"SELECT quarter_start::timestamp AS time, carrier_name AS metric, freight_per_1000_pack_miles_usd AS value FROM {M}.trc_carrier_quarter ORDER BY 1", 12, 12, 12, 8, unit="currencyUSD"),
    widths(table(11, "Carrier scorecard, last 12 months", f"""SELECT carrier_name AS carrier, transport_mode AS mode, lines, otif_pct AS otif, on_time_pct AS on_time, in_full_pct AS in_full, avg_days_late AS days_late, avg_transit_hours AS hours,
          freight_usd AS freight, freight_per_pack_usd AS per_pack, freight_per_1000_pack_miles_usd AS per_1k_mi, freight_per_otif_pack_usd AS good_pack, damaged_per_10k AS damaged, hard_shock_pct AS shock_pct, trips_with_excursion AS warm
          FROM {SC} WHERE period = 'Last 12 months' ORDER BY otif_pct DESC""", 0, 20, 24, 8, desc="per_1k_mi = freight per 1,000 pack-miles. good_pack = freight divided by the packs that arrived on time and in full. damaged = per 10,000 packs. shock_pct = trips with a shock above 3.5 g. warm = trips outside the temperature limits."), carrier=220, mode=130),
    bars(12, "Extra cost of air freight per quarter: needed or not?", f"""SELECT * FROM (SELECT quarter_name AS quarter, sum(extra_cost_usd) FILTER (WHERE verdict = 'Air was needed') AS "Air was needed", sum(extra_cost_usd) FILTER (WHERE verdict <> 'Air was needed') AS "Road was fast enough"
         FROM {M}.trc_air_review WHERE {WH} GROUP BY 1 ORDER BY min(dispatch_date) DESC LIMIT 8) x ORDER BY right(quarter, 4), quarter""", 0, 28, 10, 9, stacking="normal", unit="currencyUSD"),
    widths(table(13, "Air shipments that could go by road (newest first)", f"""SELECT to_char(dispatch_date, 'YYYY-MM-DD') AS sent, shipment_id AS shipment, generic_name AS medicine, warehouse_id AS wh, packs, cover_days_at_dispatch AS cover_d, road_days AS road_d,
          air_freight_usd AS air_usd, road_freight_usd AS road_usd, extra_cost_usd AS extra_usd FROM {M}.trc_air_review WHERE verdict = 'Road was fast enough' AND {WH} ORDER BY dispatch_date DESC LIMIT 40""", 10, 28, 14, 9), sent=95, shipment=150, medicine=130),
], desc="Which carrier keeps its promise, at what price, and which air freight can be avoided.")

# --------------------------------------------------------------------------------------------- 18 lot passport
PA, L = f"{M}.trc_lot_passport", "warehouse_lot_id = '$lot'"
LP = board("trc-bi-lot", "TRC | 18. Lot passport: one lot from the plant to the pharmacy", [
    stat(1, "Medicine", f"SELECT generic_name AS m FROM {PA} WHERE {L}", 0, 0, w=5, thresholds=BLUE),
    stat(2, "Evidence", f"SELECT substr(evidence, 3) AS e FROM {PA} WHERE {L}", 5, 0, w=6, thresholds=BLUE),
    stat(3, "Days with readings", f"SELECT covered_pct AS pct FROM {PA} WHERE {L}", 11, 0, w=3, unit="percent", thresholds=STEP("red", 50, "orange", 95, "green")),
    stat(4, "Temperature events", f"SELECT temperature_events AS n FROM {PA} WHERE {L}", 14, 0, w=3, thresholds=RED1),
    stat(5, "Packs on the shelf", f"SELECT packs_on_hand AS n FROM {PA} WHERE {L}", 17, 0, w=3, thresholds=BLUE),
    stat(6, "Packs sent out after event", f"SELECT coalesce(max(packs_shipped_after), 0) AS n FROM {M}.trc_lot_exposure WHERE {L} AND event_type = 'Temperature'", 20, 0, w=4, thresholds=RED1),
    widths(table(7, "The way of this lot, step by step", f"SELECT to_char(at, 'YYYY-MM-DD HH24:MI') AS \"when\", what, place, detail FROM {M}.trc_lot_timeline WHERE {L} ORDER BY at, step", 0, 4, 24, 11), when=140, what=220, place=260),
    limits(trend(ts(8, "On the road: temperature by hour of the trip (C)", f"""SELECT (extract(epoch FROM t.exposure_hour_ts - min(t.exposure_hour_ts) OVER ()) / 3600)::int AS "hour", t.max_temperature_c AS "Highest", t.min_allowed_c AS "Lower limit", t.max_allowed_c AS "Upper limit" FROM {M}.trc_trip_hour t
        JOIN {PA} p USING (shipment_id) WHERE p.{L} ORDER BY 1""", 0, 15, 12, 9, unit="celsius", desc="Trips of the last 12 months and all trips with an excursion."), "hour"), "Lower limit", "Upper limit"),
    limits(ts(9, "In the room: lowest and highest temperature per day (C)", f"""SELECT z.day::timestamp AS time, z.min_c AS "Lowest", z.max_c AS "Highest", z.min_temp_c AS "Lower limit", z.max_temp_c AS "Upper limit" FROM {M}.trc_zone_day z
        JOIN {PA} p ON p.storage_zone_id = z.storage_zone_id AND z.day BETWEEN p.first_day AND p.last_day WHERE p.{L} ORDER BY 1""", 12, 15, 12, 9, unit="celsius", desc="Empty = the room of this lot has no sensor."), "Lower limit", "Upper limit"),
    widths(table(10, "Pharmacies that sold packs of this lot (file 05, contact list)", f"SELECT pharmacy_id AS id, pharmacy_name AS pharmacy, pharmacy_city AS city, pharmacy_state AS state, to_char(first_delivery, 'YYYY-MM-DD') AS first, to_char(last_delivery, 'YYYY-MM-DD') AS last, packs_sold AS packs FROM {M}.trc_downstream WHERE {L} ORDER BY packs_sold DESC",
          0, 24, 12, 9, desc="File 05 is only a sample of the packs that left the warehouse, so this list is not complete."), pharmacy=230),
    lot_link(widths(table(11, "Other lots of the same production batch", f"SELECT b.warehouse_lot_id AS lot, b.warehouse_id AS wh, b.storage_zone_id AS zone, b.packs_on_hand AS packs, substr(b.evidence, 3) AS evidence FROM {PA} b JOIN {PA} p USING (production_batch_id) WHERE p.{L} ORDER BY 1", 12, 24, 12, 9), zone=130)),
], desc="Batch, trip, room, alarms, stock and pharmacies of one lot on one page.", filt=False, frm="now-24M")
_q = f"SELECT warehouse_lot_id AS __value, warehouse_lot_id || ' ' || generic_name AS __text FROM {PA} ORDER BY evidence, value_on_hand_usd DESC"
LP["templating"] = {"list": [{"name": "lot", "label": "Lot", "type": "query", "datasource": DS, "query": _q, "definition": _q, "multi": False, "includeAll": False, "refresh": 2, "sort": 0}]}

# --------------------------------------------------------------------------------------------- 19 data engineering
IOT = "stream_name = 'IoT sensors'"
LASTDQ = "dag_run_id = (SELECT dag_run_id FROM ops.dq_results WHERE dag_run_id LIKE 'trc:%' ORDER BY checked_at DESC LIMIT 1)"
DE = board("trc-de", "TRC | 19. Sensor stream & traceability mart pipeline (data engineering)", [
    stat(1, "Sensor readings in the mart", f"SELECT readings AS rows FROM {K}", 0, 0, w=4, thresholds=BLUE),
    stat(2, "Loads (batch + micro-batches)", f"SELECT sum(loads) AS n FROM {M}.trc_refresh_history", 4, 0, w=4, thresholds=BLUE),
    stat(3, "Streamed sensor events", f"SELECT coalesce(sum(events_ingested), 0) AS n FROM ops.stream_run_log WHERE {IOT}", 8, 0, w=4, thresholds=BLUE),
    stat(4, "Malformed events caught", f"SELECT coalesce(sum(events_malformed), 0) AS n FROM ops.stream_run_log WHERE {IOT}", 12, 0, w=4, thresholds=OR1),
    stat(5, "Rows rejected in file 07", "SELECT coalesce(sum(rows_rejected), 0) AS n FROM ops.batch_load_log WHERE domain_code = '07'", 16, 0, w=4, thresholds=OR1),
    stat(6, "DQ checks passed (last run)", f"SELECT count(*) FILTER (WHERE status = 'PASS') || ' / ' || count(*) AS c FROM ops.dq_results WHERE {LASTDQ}", 20, 0, w=4, thresholds=BLUE),
    ts(7, "Stream throughput (events per second)", f"SELECT s.second_ts AS time, 'run ' || s.stream_run_id AS metric, s.events_ingested AS value FROM ops.stream_metrics_sec s JOIN ops.stream_run_log r USING (stream_run_id) WHERE r.{IOT} ORDER BY 1", 0, 4, 12, 8),
    ts(8, "Latency from event to database (ms)", f"SELECT s.second_ts AS time, s.avg_latency_ms AS \"average\", s.max_latency_ms AS \"maximum\" FROM ops.stream_metrics_sec s JOIN ops.stream_run_log r USING (stream_run_id) WHERE r.{IOT} AND s.avg_latency_ms IS NOT NULL ORDER BY 1", 12, 4, 12, 8, unit="ms"),
    widths(table(9, "Micro-batches of the sensor stream (newest first)", f"""SELECT stream_run_id AS run, refresh_no AS refresh, to_char(started_at, 'MM-DD HH24:MI:SS') AS started, duration_sec AS sec, events_ingested AS ingested, events_malformed AS malformed, throughput_eps AS per_sec, p95_latency_ms AS p95_ms, status
          FROM ops.stream_run_log WHERE {IOT} ORDER BY 1 DESC LIMIT 60""", 0, 12, 12, 9), run=50, refresh=65, started=130),
    words(widths(table(10, "Data-quality checks (last run)", f"SELECT check_name, failed_rows AS failed, status FROM ops.dq_results WHERE {LASTDQ} ORDER BY failed_rows DESC, check_name", 12, 12, 12, 9), check_name=420), "status"),
    widths(table(11, "Mart steps (last runs)", """SELECT to_char(logged_at, 'MM-DD HH24:MI:SS') AS at, refresh_no AS r, step, target_table, rows_inserted AS rows, duration_sec AS sec FROM ops.transform_log WHERE target_table = 'stage.trc_07' OR target_table LIKE '%etl_watermark (07)'
          OR target_table IN ('dwh.fact_sensor_reading', 'dwh.fact_hourly_exposure', 'dwh.fact_excursion_event', 'dwh.fact_lot_exposure', 'dwh.dim_device', 'dwh.dim_storage_zone', 'dwh.dim_vehicle', 'dwh.dim_telemetry_profile') ORDER BY logged_at DESC LIMIT 40""", 0, 21, 14, 10), at=130, r=40, step=220, target_table=240),
    widths(table(12, "Rejected sensor records by reason", "SELECT source, left(reason, 60) AS reason, count(*) AS rows FROM ods.rejected_records WHERE domain_code = '07' GROUP BY 1, 2 ORDER BY 3 DESC", 14, 21, 10, 10), source=70, reason=400),
], desc="Is the sensor stream healthy, and is the mart up to date?", filt=False, frm="now-3h", to="now")


def tune(b, pid, **kw):
    p = next(x for x in b["panels"] if x["id"] == pid)
    p["fieldConfig"]["defaults"].update(kw.pop("defaults", {}))
    p["options"].update(kw)


for _b, _i in ((CR, 7), (CR, 8)):
    tune(_b, _i, showValue="always", legend={"showLegend": False}, defaults={"min": 0})
tune(CR, 7, defaults={"min": 0, "max": 100, "color": {"mode": "thresholds"}, "thresholds": {"mode": "absolute", "steps": STEP("red", 85, "orange", 95, "green")}})
tune(CR, 9, defaults={"min": 50, "max": 100})
tune(CR, 12, xTickLabelRotation=0)
tune(CT, 12, defaults={"min": 0, "max": 100})
tune(CT, 8, defaults={"noValue": "No lot on the shelf needs a QA decision"})
tune(LP, 8, defaults={"noValue": "No hourly curve: the trip is older than 12 months and stayed in range"})
tune(LP, 9, defaults={"noValue": "This room has no sensor: there is no proof"})
tune(LP, 10, defaults={"noValue": "No sale in file 05, but packs may have left (see tile above)"})
for _p in (LV["panels"][7],):
    _p["fieldConfig"]["defaults"]["decimals"] = 0
TRC = {"15_trc_control_tower": CT, "16_trc_live_heatmaps": LV, "17_trc_carriers": CR, "18_trc_lot_passport": LP, "19_trc_pipeline": DE}

if __name__ == "__main__":
    for name, d in TRC.items():
        (OUT / f"{name}.json").write_text(json.dumps(d, indent=2))
        print("wrote", name, len(d["panels"]), "panels")
