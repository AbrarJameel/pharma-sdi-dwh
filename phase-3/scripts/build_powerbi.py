"""Builds the final Power BI dashboard as code: powerbi/ColdChain.pbip (TMDL model + PBIR report).

    python scripts/build_powerbi.py            needs: pip install duckdb   (only used to read the parquet column types)
The model imports the gold tables of the parquet lake (data/lake/gold), the same tables Grafana reads from Postgres, so both
tools show the same numbers and no database password is stored.  After every refresh: open the file and press Refresh.
Another PC: Transform data > Edit parameters > DataFolder = your .../phase-3/data/lake/gold folder.
"""
import json
import shutil
from pathlib import Path

import duckdb
from powerbi_design import background

ROOT = Path(__file__).resolve().parents[1]
GOLD, OUT, NAME = ROOT / "data" / "lake" / "gold", ROOT / "powerbi", "ColdChain"
INK, INDIGO = "#17123F", "#3A35C9"
RED, ORANGE, GREEN, REST, LIGHT = "#D9042B", "#E8730C", "#00A389", "#7683F4", "#BCC5FF"
# One colour = one meaning on every page: RED act now, ORANGE warning or avoidable cost, GREEN (teal) good, indigo neutral.
# Design rules: the headline states the finding; one strong colour marks the key bar, the rest is soft indigo; every number has a goal or a
# comparison; the key number is the largest and stands top left; everything fits on one screen.  Headlines are measures (T ...), so they stay true after a refresh.
CELL, PALE = "#FF9F45", "#FFE0BD"     # warning cells with dark text
NIGHT, LINE = "#120E36", "#DDE0FB"     # area around the page, thin lines
TILES = {}     # text versions of the key numbers, filled by Page.card

# model table: (parquet file, columns or None for all)
TABLES = {
    "Date": ("dim_date", ["full_date", "year", "quarter_name", "year_month", "month_start_date"]),
    "Warehouse": ("dim_warehouse", ["warehouse_id", "warehouse_name"]),
    "Carrier": ("dim_carrier", ["carrier_id", "carrier_name"]),
    "Medicine": ("dim_medicine", ["medicine_id", "generic_name", "storage_condition"]),
    "Zone day": ("trc_zone_day", ["day", "warehouse_id", "storage_zone_id", "zone_type", "min_c", "max_c", "humidity_of_limit_pct", "hours_out_of_range", "worst_deviation_c", "lots_in_zone"]),
    "Alarms": ("trc_events", ["event_key", "event_type", "place", "start_ts", "severity", "warehouse_id", "storage_zone_id", "shipment_id", "duration_hours", "peak_deviation", "lots_exposed", "value_exposed_usd", "stock_at_risk", "disposition"]),
    "Zones today": ("trc_zone_status", ["warehouse_id", "storage_zone_id", "zone_type", "has_sensor", "lots_now", "value_now_usd", "zone_status"]),
    "Block list": ("trc_hold_list", ["warehouse_lot_id", "medicine_id", "generic_name", "warehouse_id", "exposure_stage", "last_event_ts", "hours_out_of_range", "worst_deviation_c", "mean_kinetic_temp_c",
                                     "peak_c", "packs_on_hand", "value_on_hand_usd", "value_exposed_usd", "packs_shipped_after", "action"]),
    "Sensor plan": ("trc_sensor_plan", ["priority", "device_id", "from_zone", "to_zone", "to_warehouse", "zone_type", "value_now_usd"]),
    "Deliveries": ("trc_delivery_line", None),
    "Trips": ("trc_shipment", ["shipment_id", "carrier_id", "transport_mode", "warehouse_id", "dispatch_date", "readings", "max_c", "max_allowed_c", "hours_out_of_range", "critical_shocks", "excursion_flag_on_paper", "trip_result"]),
    "Air freight": ("trc_air_review", ["shipment_id", "dispatch_date", "warehouse_id", "medicine_id", "generic_name", "packs", "air_freight_usd", "road_freight_usd", "extra_cost_usd", "road_days", "cover_days_at_dispatch", "verdict"]),
    "Evidence": ("trc_coverage_monthly", ["month_start_date", "warehouse_id", "zone_type", "lot_days", "covered_lot_days"]),
    "Refreshes": ("trc_refresh_history", ["refresh_no", "readings", "first_event", "last_event", "temperature_events", "temperature_events_with_stock", "critical_events", "hours_out_of_range", "trips_with_excursion"]),
    "As of": ("trc_kpi", ["data_as_of"]),
}
RELATIONS = [("Zone day", "day", "Date", "full_date"), ("Alarms", "start_date", "Date", "full_date"), ("Deliveries", "dispatch_date", "Date", "full_date"), ("Trips", "dispatch_date", "Date", "full_date"),
             ("Air freight", "dispatch_date", "Date", "full_date"), ("Evidence", "month_start_date", "Date", "full_date"),
             ("Deliveries", "carrier_id", "Carrier", "carrier_id"), ("Trips", "carrier_id", "Carrier", "carrier_id"), ("Deliveries", "medicine_id", "Medicine", "medicine_id")] + [
             (t, "warehouse_id", "Warehouse", "warehouse_id") for t in ("Zone day", "Alarms", "Zones today", "Block list", "Deliveries", "Trips", "Air freight", "Evidence")]
L12 = "VAR d = MAX('As of'[data_as_of]) RETURN CALCULATE({m}, FILTER(ALL('Date'), 'Date'[full_date] > d - 365 && 'Date'[full_date] <= d))"
USD, PCT, INT = "\\$#,0", "0.0%", "#,0"
MEASURES = {   # name: (DAX, format, description)
    "Stock value": ("SUM('Zones today'[value_now_usd])", USD, "Value of all stock on the last day of the data"),
    "Watched stock": ("CALCULATE([Stock value], 'Zones today'[has_sensor] = TRUE())", USD, "Stock in zones that have a sensor"),
    "Stock without a sensor": ("CALCULATE([Stock value], 'Zones today'[has_sensor] = FALSE())", USD, "Stock in zones without any sensor"),
    "Stock watched %": ("DIVIDE([Watched stock], [Stock value])", PCT, "Share of the stock value in zones with a sensor"),
    "Stock watched % after plan": ("DIVIDE([Watched stock] + SUM('Sensor plan'[value_now_usd]), [Stock value])", PCT, "The same share after moving the idle sensors"),
    "Idle sensors": ("CALCULATE(COUNTROWS('Zones today'), 'Zones today'[zone_status] = \"Sensor in a room never used\") + 0", INT, "Sensors in rooms that never held stock"),
    "Lots to block": ("CALCULATE(COUNTROWS('Block list'), 'Block list'[packs_on_hand] > 0) + 0", INT, "Lots on the shelf that need a QA decision"),
    "Value to block": ("SUM('Block list'[value_on_hand_usd]) + 0", USD, "Stock value of the lots to block"),
    "Packs to block": ("SUM('Block list'[packs_on_hand]) + 0", INT, "Packs of the lots to block"),
    "Exposed value sent out": ("CALCULATE(SUM('Block list'[value_exposed_usd]), 'Block list'[packs_on_hand] <= 0) + 0", USD, "Lots exposed in the last 90 days that already left the warehouse"),
    "Temperature alarms": ("CALCULATE(COUNTROWS('Alarms'), 'Alarms'[event_type] = \"Temperature\", 'Alarms'[place] = \"Warehouse\")", INT, "Periods in which a room was outside its limits"),
    "Alarms with stock": ("CALCULATE([Temperature alarms], 'Alarms'[stock_at_risk] = TRUE())", INT, "Alarms while stock was in the room"),
    "Alarms in an empty room": ("CALCULATE([Temperature alarms], 'Alarms'[stock_at_risk] = FALSE())", INT, "Alarms without any stock in the room"),
    "Alarms with stock %": ("DIVIDE([Alarms with stock], [Temperature alarms])", PCT, "Share of the alarms that matter"),
    "Hours out of range": ("SUM('Zone day'[hours_out_of_range])", "#,0", "Hours outside the allowed temperature"),
    "Worst deviation": ("MAX('Zone day'[worst_deviation_c])", "0.0", "Largest distance from the allowed range in degrees C"),
    "Humidity % of limit": ("MAX('Zone day'[humidity_of_limit_pct])", "0", "Worst reading as % of the limit of the room"),
    "Heat colour": (f"SWITCH(TRUE(), [Hours out of range] > 24, \"{RED}\", [Hours out of range] > 6, \"{CELL}\", [Hours out of range] > 0, \"#F1F2FF\", \"#FFFFFF\")", None, "Cell colour of the temperature heat map: only what matters is coloured"),
    "Humidity colour": (f"SWITCH(TRUE(), [Humidity % of limit] > 110, \"{CELL}\", [Humidity % of limit] > 100, \"{PALE}\", \"#FFFFFF\")", None, "Cell colour of the humidity heat map"),
    "Evidence %": ("DIVIDE(SUM('Evidence'[covered_lot_days]), SUM('Evidence'[lot_days]))", PCT, "Share of lot-days with a temperature reading"),
    "Delivery lines": ("COUNTROWS('Deliveries')", INT, "Delivery lines"),
    "OTIF %": ("DIVIDE(SUM('Deliveries'[otif]), [Delivery lines])", PCT, "Delivered on time and in full"),
    "On time %": ("DIVIDE(SUM('Deliveries'[on_time]), [Delivery lines])", PCT, "Delivered on or before the promised day"),
    "In full %": ("DIVIDE(SUM('Deliveries'[in_full]), [Delivery lines])", PCT, "Every packed pack arrived"),
    "Freight cost": ("SUM('Deliveries'[freight_usd])", USD, "Freight cost"),
    "Freight per pack": ("DIVIDE([Freight cost], SUM('Deliveries'[packs]))", "\\$0.000", "Freight cost per pack"),
    "Freight per 1,000 pack-miles": ("DIVIDE([Freight cost], SUM('Deliveries'[pack_miles])) * 1000", "\\$0.000", "Fair cost comparison: 1,000 packs moved one mile"),
    "Freight per good pack": ("DIVIDE([Freight cost], CALCULATE(SUM('Deliveries'[packs]), 'Deliveries'[otif] = 1))", "\\$0.000", "Freight cost per pack that arrived on time and in full"),
    "Monitored trips": ("CALCULATE(COUNTROWS('Trips'), 'Trips'[readings] > 0)", INT, "Trips with a logger"),
    "Hard shock %": ("IF(ISEMPTY('Deliveries'), BLANK(), DIVIDE(CALCULATE(COUNTROWS('Trips'), 'Trips'[critical_shocks] > 0), [Monitored trips]))", PCT, "Trips with a shock above 3.5 g"),
    "Warm trips": ("IF(ISEMPTY('Trips') || ISEMPTY('Deliveries'), BLANK(), CALCULATE(COUNTROWS('Trips'), 'Trips'[hours_out_of_range] > 0) + 0)", INT, "Trips outside the temperature range"),
    "Warm trips not reported": ("CALCULATE([Warm trips], 'Trips'[excursion_flag_on_paper] = \"N\") + 0", INT, "The logger shows an excursion, the delivery paper does not"),
    "Air cost that was needed": ("CALCULATE(SUM('Air freight'[extra_cost_usd]), 'Air freight'[verdict] = \"Air was needed\")", USD, "Extra cost of air over road when stock was short"),
    "Air cost that was not needed": ("IF(ISEMPTY('Air freight'), BLANK(), CALCULATE(SUM('Air freight'[extra_cost_usd]), 'Air freight'[verdict] = \"Road was fast enough\") + 0)", USD, "Extra cost of air over road when stock was high enough to wait for a truck"),
    "OTIF %, 12 months": (L12.format(m="[OTIF %]"), PCT, "Last 365 days of the data"),
    "Freight cost, 12 months": (L12.format(m="[Freight cost]"), USD, "Last 365 days of the data"),
    "Air cost not needed, 12 months": (L12.format(m="[Air cost that was not needed]"), USD, "Last 365 days of the data"),
    "Hard shock %, 12 months": (L12.format(m="[Hard shock %]"), PCT, "Last 365 days of the data"),
    "OTIF goal": ("0.95", PCT, "Goal for deliveries on time and in full"),
    "Lowest OTIF colour": (f"IF([OTIF %] = MINX(ALLSELECTED('Carrier'), [OTIF %]), \"{ORANGE}\", \"{REST}\")", None, "Marks the carrier with the lowest OTIF"),
    "Highest freight colour": (f"IF([Freight per 1,000 pack-miles] = MAXX(ALLSELECTED('Carrier'), [Freight per 1,000 pack-miles]), \"{ORANGE}\", \"{REST}\")", None, "Marks the most expensive carrier"),
    "Lowest OTIF cell": (f"IF([OTIF %] = MINX(ALLSELECTED('Carrier'), CALCULATE([OTIF %], ALL('Deliveries'[transport_mode]))), \"{CELL}\")", None, "Cell colour of the lowest OTIF"),
    "Highest cost cell": (f"IF([Freight per good pack] = MAXX(ALLSELECTED('Carrier'), CALCULATE([Freight per good pack], ALL('Deliveries'[transport_mode]))), \"{CELL}\")", None, "Cell colour of the highest cost"),
    "Highest shock cell": (f"IF([Hard shock %] = MAXX(ALLSELECTED('Carrier'), CALCULATE([Hard shock %], ALL('Deliveries'[transport_mode]))), \"{CELL}\")", None, "Cell colour of the most shocks"),
    "Largest gap": ("IF([Stock without a sensor] = MAXX(ALLSELECTED('Warehouse'), [Stock without a sensor]), [Stock without a sensor])", USD, "The warehouse with the most unwatched stock"),
    "No sensor": ("IF(ISBLANK([Largest gap]), [Stock without a sensor])", USD, "Unwatched stock of the other warehouses"),
    "Peak month": ("VAR y = YEAR(MAX('As of'[data_as_of])) RETURN IF([Alarms with stock] = MAXX(FILTER(ALL('Date'[month], 'Date'[year_month], 'Date'[year]), 'Date'[year] >= y - 1), [Alarms with stock]), [Alarms with stock])", INT, "Alarms with stock in the month with the most of them"),
    "Stock in the room": ("IF(ISBLANK([Peak month]), [Alarms with stock])", INT, "Alarms with stock in the other months"),
    "T Spread": ("VAR t = FILTER(VALUES('Carrier'[carrier_name]), NOT ISBLANK([OTIF %])) RETURN \"Best and worst are \" & FORMAT((MAXX(t, [OTIF %]) - MINX(t, [OTIF %])) * 100, \"0.0\") & \" points apart\"", None, "Headline"),
    "Chance margin": ("VAR n = DIVIDE([Delivery lines], COUNTROWS(FILTER(VALUES('Carrier'[carrier_name]), NOT ISBLANK([OTIF %])))) RETURN 1.96 * SQRT(2 * [OTIF %] * (1 - [OTIF %]) / n)", PCT, "Two carriers must differ by more than this before it is more than chance (95 %, average number of lines)"),
    "T Chance": ("VAR t = FILTER(VALUES('Carrier'[carrier_name]), NOT ISBLANK([OTIF %])) VAR g = MAXX(t, [OTIF %]) - MINX(t, [OTIF %]) RETURN \"Goal 95 % = dashed line. A gap under \" & FORMAT([Chance margin] * 100, \"0\") & \" points can be chance\"", None, "How sure we are"),
    "Heat text colour": (f"SWITCH(TRUE(), [Hours out of range] > 24, \"#FFFFFF\", [Hours out of range] > 6, \"{INK}\", [Hours out of range] > 0, \"#5A57A6\", \"#C3C6EE\")", None, "Small values step back"),
    "Humidity text colour": (f"IF([Humidity % of limit] > 100, \"{INK}\", \"#5A57A6\")", None, "Values inside the limit step back"),
    # headlines and comparisons
    "T Summary": ("\"Only \" & FORMAT([Stock watched %], \"0.0%\") & \" of the stock is watched, and \" & [Lots to block] & \" lots must be blocked now\"", None, "Headline of page 1"),
    "T Watched": ("\"of \" & FORMAT([Stock value], \"$#,0\") & \" stock. Expected after moving \" & COUNTROWS('Sensor plan') & \" sensors: \" & FORMAT([Stock watched % after plan], \"0.0%\")", None, "Comparison"),
    "T Block": ("FORMAT([Value to block], \"$#,0\") & \" on the shelf\"", None, "Comparison"),
    "T Sent": ("CALCULATE(COUNTROWS('Block list'), 'Block list'[packs_on_hand] <= 0) + 0 & \" to check for a recall\"", None, "Comparison"),
    "T OTIF 12": ("FORMAT(ABS([OTIF %, 12 months] - [OTIF goal]) * 100, \"0.0\") & IF([OTIF %, 12 months] < [OTIF goal], \" points below\", \" points above\") & \" 95 %\"", None, "Comparison"),
    "T Air 12": ("FORMAT(DIVIDE([Air cost not needed, 12 months], [Freight cost, 12 months]), \"0.0%\") & \" of the freight cost\"", None, "Comparison"),
    "T Gap": ("VAR t = TOPN(1, ALL('Warehouse'[warehouse_name]), [Stock without a sensor]) RETURN MAXX(t, 'Warehouse'[warehouse_name]) & \" has the largest gap\"", None, "Headline"),
    "T Alarms": ("VAR y = YEAR(MAX('As of'[data_as_of])) VAR d = FILTER(ALL('Date'), 'Date'[year] >= y - 1) VAR e = CALCULATE(DIVIDE([Alarms in an empty room], [Temperature alarms]), d) "
                 "VAR m = TOPN(1, SUMMARIZE(d, 'Date'[year_month]), CALCULATE([Alarms with stock]), DESC, 'Date'[year_month], DESC) RETURN FORMAT(e, \"0%\") & \" of the alarms came from empty rooms. Alarms that matter peaked in \" & IFERROR(FORMAT(DATEVALUE(MAXX(m, 'Date'[year_month]) & \"-01\"), \"mmmm yyyy\"), \"-\")", None, "Headline"),
    "T List": ("[Lots to block] & \" lots to block, \" & CALCULATE(COUNTROWS('Block list'), 'Block list'[packs_on_hand] <= 0) + 0 & \" to check for a recall\"", None, "Headline"),
    "T Block list": ("\"1. Block \" & [Lots to block] & \" lots, check \" & CALCULATE(COUNTROWS('Block list'), 'Block list'[packs_on_hand] <= 0) + 0 & \" for a recall\"", None, "Headline"),
    "T Heat": ("VAR t = ADDCOLUMNS(SUMMARIZE('Zone day', 'Zone day'[storage_zone_id], 'Date'[year_month]), \"h\", [Hours out of range]) VAR m = TOPN(1, t, [h], DESC, 'Zone day'[storage_zone_id]) "
               "RETURN \"Room \" & MAXX(m, 'Zone day'[storage_zone_id]) & \" was worst: \" & FORMAT(MAXX(m, [h]), \"0\") & \" hours out of range in \" & IFERROR(FORMAT(DATEVALUE(MAXX(m, 'Date'[year_month]) & \"-01\"), \"mmmm yyyy\"), \"-\")", None, "Headline of page 2"),
    "T Heat rooms": ("VAR t = ADDCOLUMNS(SUMMARIZE('Zone day', 'Zone day'[storage_zone_id], 'Date'[year_month]), \"h\", [Hours out of range]) RETURN \"Hours outside the temperature limits: \" & COUNTROWS(FILTER(t, [h] > 24)) + 0 & \" of \" & FORMAT(COUNTROWS(t), \"#,0\") & \" values are serious\"", None, "Headline"),
    "T Humidity": ("COUNTROWS(FILTER(VALUES('Warehouse'[warehouse_id]), [Humidity % of limit] > 100)) + 0 & \" of \" & COUNTROWS(FILTER(VALUES('Warehouse'[warehouse_id]), NOT ISBLANK([Humidity % of limit]))) & \" warehouses were too humid\"", None, "Headline"),
    "T Trips": ("[Warm trips] + 0 & IF([Warm trips] = 1, \" warm trip, \", \" warm trips, \") & [Warm trips not reported] & \" not reported on paper\"", None, "Headline"),
    "T Carriers": ("VAR n = COUNTROWS(FILTER(VALUES('Carrier'[carrier_name]), [OTIF %] >= [OTIF goal])) + 0 VAR w = TOPN(1, FILTER(VALUES('Carrier'[carrier_name]), NOT ISBLANK([OTIF %])), [OTIF %], ASC) "
                   "RETURN IF(n = 0, \"No carrier reaches\", n & \" carrier(s) reach\") & \" the 95 % goal, \" & MAXX(w, 'Carrier'[carrier_name]) & \" is lowest\"", None, "Headline of page 3"),
    "T Period": ("\"Who keeps the promise, and at what price? OTIF = on time and in full. Shown: \" & IF(HASONEVALUE('Date'[period]), IF(MAX('Date'[period]) = \"Earlier\", \"before the last 12 months\", \"last 12 months\"), \"all years\")", None, "Question of page 3 with the chosen period"),
    "T OTIF": ("FORMAT(ABS([OTIF %] - [OTIF goal]) * 100, \"0.0\") & IF([OTIF %] < [OTIF goal], \" points below\", \" points above\") & \" 95 %\"", None, "Comparison"),
    "T Cost": ("VAR t = FILTER(VALUES('Carrier'[carrier_name]), NOT ISBLANK([Freight per 1,000 pack-miles])) VAR h = TOPN(1, t, [Freight per 1,000 pack-miles], DESC) VAR l = MINX(t, [Freight per 1,000 pack-miles]) "
               "RETURN MAXX(h, 'Carrier'[carrier_name]) & \": \" & FORMAT(DIVIDE(MAXX(h, [Freight per 1,000 pack-miles]), l), \"0.0\") & \" times the cheapest\"", None, "Headline"),
    "T Air": ("FORMAT(DIVIDE([Air cost that was not needed], [Air cost that was not needed] + [Air cost that was needed]), \"0%\") & \" of the extra air cost was avoidable\"", None, "Headline"),
    "T Air share": ("FORMAT(DIVIDE([Air cost that was not needed], [Freight cost]), \"0.0%\") & \" of the freight cost\"", None, "Comparison"),
    "T Lines": ("\"for \" & FORMAT([Delivery lines], \"#,0\") & \" delivery lines\"", None, "Comparison"),
    "T Shock": ("\"of \" & FORMAT([Monitored trips], \"#,0\") & \" trips with a logger\"", None, "Comparison"),
    "T Trend": ("VAR t = FILTER(VALUES('Date'[quarter]), NOT ISBLANK([OTIF %])) RETURN \"Below the 95 % goal in \" & COUNTROWS(FILTER(t, [OTIF %] < [OTIF goal])) + 0 & \" of \" & COUNTROWS(t) & \" quarters\"", None, "Headline"),
    "T Actions": ("\"Block \" & [Lots to block] & \" lots today, then move \" & COUNTROWS('Sensor plan') & \" idle sensors\"", None, "Headline of page 4"),
    "T Today": ("\"Today \" & FORMAT([Stock watched %], \"0.0%\") & \". Not done yet: move \" & COUNTROWS('Sensor plan') & \" idle sensors\"", None, "Comparison"),
    "T Plan": ("\"2. Move \" & COUNTROWS('Sensor plan') & \" idle sensors to watch \" & FORMAT(SUM('Sensor plan'[value_now_usd]), \"$#,0\") & \" more stock\"", None, "Headline"),
    "T Gain": ("\"+\" & FORMAT(([Stock watched % after plan] - [Stock watched %]) * 100, \"0.0\") & \" points, no new sensor\"", None, "Comparison"),
    "T Unwatched": ("FORMAT([Stock without a sensor], \"$#,0\") & \" is not watched\"", None, "Comparison"),
    "T Road": ("\"3. Use road: \" & CALCULATE(COUNTROWS('Air freight'), 'Air freight'[verdict] = \"Road was fast enough\") & \" of \" & CALCULATE(COUNTROWS('Air freight'), ALL('Air freight'[verdict])) & \" air deliveries were not needed\"", None, "Headline"),
    "T Evidence": ("VAR d = MAX('As of'[data_as_of]) RETURN \"On a normal day only \" & FORMAT(CALCULATE([Evidence %], FILTER(ALL('Date'), 'Date'[full_date] > EOMONTH(d, -3) && 'Date'[full_date] <= d)), \"0%\") & \" of the lots have a temperature reading\"", None, "Headline"),
    "T Refresh": ("VAR n = MAX('Refreshes'[refresh_no]) VAR f = FILTER('Refreshes', 'Refreshes'[refresh_no] = n) RETURN \"Refresh \" & n & \" added \" & FORMAT(SUMX(f, 'Refreshes'[readings]), \"#,0\") & \" readings and \" & SUMX(f, 'Refreshes'[temperature_events_with_stock]) & \" alarms with stock\"", None, "Headline"),
    "Action colour": (f"IF(LEFT(MAX('Block list'[action]), 6) = \"Recall\", \"{RED}\", \"#FFFFFF\")", None, "Filled red = already sent out, needs a recall check"),
    "Action short": ("IF(ISEMPTY('Block list'), BLANK(), IF(LEFT(MAX('Block list'[action]), 6) = \"Recall\", \"Recall check\", \"Block now\"))", None, "Short text for the action list"),
    "Action text colour": (f"IF(LEFT(MAX('Block list'[action]), 6) = \"Recall\", \"#FFFFFF\", \"{RED}\")", None, "Red = act now"),
    "Data until": ("FORMAT(MAX('As of'[data_as_of]), \"d mmm yyyy\")", None, "Last day of the data"),
}


# ------------------------------------------------------------------------------------------------------ semantic model
def tmdl_type(t):
    t = t.upper()
    if t in ("DATE",):
        return "dateTime", "type date", "d mmm yyyy"
    if t.startswith("TIMESTAMP"):
        return "dateTime", "type datetime", "d mmm yyyy"
    if t == "BOOLEAN":
        return "boolean", "type logical", None
    if t.endswith("INT") or t.endswith("INTEGER"):
        return "int64", "Int64.Type", "0"
    if t.startswith("DECIMAL") or t in ("DOUBLE", "FLOAT", "REAL"):
        return "double", "type number", "#,0.0"
    return "string", "type text", None


def build_model(d):
    con = duckdb.connect()
    (d / "definition" / "tables").mkdir(parents=True)
    w = lambda p, s: (d / p).write_text(s, encoding="utf-8", newline="\n")  # noqa: E731
    w("definition.pbism", json.dumps({"version": "4.0", "settings": {}}, indent=2))
    w("definition/database.tmdl", "database\n\tcompatibilityLevel: 1567\n")
    q = lambda n: f"'{n}'" if not n.isidentifier() else n  # noqa: E731
    refs = "".join(f"ref table {q(t)}\n" for t in ["Key figures", *TABLES])
    w("definition/model.tmdl", "model Model\n\tculture: en-US\n\tdefaultPowerBIDataSourceVersion: powerBI_V3\n\tsourceQueryCulture: en-US\n\tdiscourageImplicitMeasures\n\n"
      "annotation __PBI_TimeIntelligenceEnabled = 0\n\n" + refs)
    w("definition/expressions.tmdl", f"expression DataFolder = \"{GOLD}\" meta [IsParameterQuery=true, Type=\"Text\", IsParameterQueryRequired=true]\n")
    m = ["table 'Key figures'\n"]
    for n, (dax, fmt, desc) in MEASURES.items():
        m.append(f"\t/// {desc}\n\tmeasure {q(n)} = {dax}\n" + (f"\t\tformatString: {fmt}\n" if fmt else ""))
    m.append("\tcolumn Info\n\t\tdataType: string\n\t\tisHidden\n\t\tsummarizeBy: none\n\t\tsourceColumn: Info\n")
    m.append("\tpartition 'Key figures' = m\n\t\tmode: import\n\t\tsource = #table(type table [Info = text], {{\"All measures of the model\"}})\n")
    w("definition/tables/Key figures.tmdl", "\n".join(m))
    for t, (f, cols) in TABLES.items():
        types = {r[0]: r[1] for r in con.execute(f"DESCRIBE SELECT * FROM '{(GOLD / (f + '.parquet')).as_posix()}'").fetchall()}
        cols = cols or list(types)
        out = [f"table {q(t)}\n" + ("\tdataCategory: Time\n" if t == "Date" else "")]
        conv = []
        for c in cols:
            dt, mt, fmt = tmdl_type(types[c])
            fmt = "#,0" if c.endswith("_usd") or c in ("readings", "packs", "packs_on_hand", "packs_shipped_after") else fmt
            conv.append(f"{{\"{c}\", {mt}}}")
            out.append(f"\tcolumn {c}\n\t\tdataType: {dt}\n" + ("\t\tisKey\n" if (t, c) == ("Date", "full_date") else "") + (f"\t\tformatString: {fmt}\n" if fmt else "") +
                       ("\t\tsortByColumn: year_month\n" if False else "") + f"\t\tsummarizeBy: none\n\t\tsourceColumn: {c}\n")
        steps = [("Source", f"Parquet.Document(File.Contents(DataFolder & \"\\{f}.parquet\"))"),
                 ("Kept", "Table.SelectColumns(Source, {" + ", ".join(f'"{c}"' for c in cols) + "})"), ("Typed", "Table.TransformColumnTypes(Kept, {" + ", ".join(conv) + "})")]
        last = "Typed"
        if t == "Alarms":
            steps.append(("WithDate", "Table.AddColumn(Typed, \"start_date\", each Date.From([start_ts]), type date)"))
            last = "WithDate"
            out.append("\tcolumn start_date\n\t\tdataType: dateTime\n\t\tformatString: d mmm yyyy\n\t\tsummarizeBy: none\n\t\tsourceColumn: start_date\n")
        if t == "Date":     # the same 365 days as the measures "..., 12 months"
            out.append("\tcolumn period = VAR d = MAX('As of'[data_as_of]) RETURN IF('Date'[full_date] > d - 365 && 'Date'[full_date] <= d, \"Last 12 months\", \"Earlier\")\n\t\tdataType: string\n\t\tsummarizeBy: none\n")
        if t == "Date":     # quarter sorted by time: 2026 Q1
            steps.append(("WithQuarter", "Table.AddColumn(Typed, \"quarter\", each Text.From([year]) & \" \" & Text.Start([quarter_name], 2), type text)"))
            # readable labels, sorted by time: Jan 2025 and Q1 25
            steps.append(("WithMonth", "Table.AddColumn(WithQuarter, \"month\", each Date.ToText([month_start_date], \"MMM yyyy\", \"en-US\"), type text)"))
            steps.append(("WithShort", "Table.AddColumn(WithMonth, \"quarter_short\", each Text.End([quarter], 2) & \" \" & Text.Middle([quarter], 2, 2), type text)"))
            last = "WithShort"
            for c, by in (("quarter", None), ("month", "year_month"), ("quarter_short", "quarter")):
                out.append(f"\tcolumn {c}\n\t\tdataType: string\n" + (f"\t\tsortByColumn: {by}\n" if by else "") + f"\t\tsummarizeBy: none\n\t\tsourceColumn: {c}\n")
        body = ",\n".join(f"\t\t\t\t\t{n} = {e}" for n, e in steps)
        out.append(f"\tpartition {q(t)} = m\n\t\tmode: import\n\t\tsource =\n\t\t\t\tlet\n{body}\n\t\t\t\tin\n\t\t\t\t\t{last}\n")
        w(f"definition/tables/{t}.tmdl", "\n".join(out))
    w("definition/relationships.tmdl", "\n".join(f"relationship r{i:02d}\n\tfromColumn: {q(a)}.{b}\n\ttoColumn: {q(c)}.{e}\n" for i, (a, b, c, e) in enumerate(RELATIONS, 1)))


# ------------------------------------------------------------------------------------------------------ report
VERS = {"visual": "2.16.0", "page": "2.2.0", "report": "3.5.0"}
SCH = "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/"
lit = lambda v: {"expr": {"Literal": {"Value": v}}}  # noqa: E731
s_ = lambda v: lit("'" + v.replace("'", "''") + "'")  # noqa: E731
colour = lambda c: {"solid": {"color": s_(c)}}  # noqa: E731
yes, no = lit("true"), lit("false")


def txt(t):
    """Fixed text, or a measure if written as [T ...]."""
    return {"expr": fld(t)[0]} if t.startswith("[T ") else s_(t)


def fld(ref):
    """'[Measure]' or 'Table.column'"""
    if ref.startswith("["):
        return {"Measure": {"Expression": {"SourceRef": {"Entity": "Key figures"}}, "Property": ref[1:-1]}}, "Key figures." + ref[1:-1]
    t, c = ref.split(".")
    return {"Column": {"Expression": {"SourceRef": {"Entity": t}}, "Property": c}}, ref


def proj(items):
    out = []
    for it in items:
        ref, name = it if isinstance(it, tuple) else (it, None)
        f, qr = fld(ref)
        p = {"field": f, "queryRef": qr, "nativeQueryRef": qr.split(".", 1)[1]}
        if name:
            p["displayName"] = name
        out.append(p)
    return {"projections": out}


def picture(name):
    return {"expr": {"ResourcePackageItem": {"PackageName": "RegisteredResources", "PackageType": 1, "ItemName": name}}}


NAV_ICONS = [(18, 104 + i * 64, 84, 56, c) for i, c in enumerate(("ECA5", "E80A", "truck", "E9D5"))]     # summary, heat map, truck, check list
ZERO = [{"properties": {k: lit("0D") for k in ("left", "right", "top", "bottom")}}]


class Page:
    def __init__(self, name, title, head, sub, wide=1140):
        self.name, self.title, self.v, self.tiles, self.panels, self.boxes, self.alone = name, title, [], [], [], [], []
        c = self.add("image", 0, 0, 1280, 720, frame=False, objects={"general": [{"properties": {"imageUrl": picture(f"{name}.png")}}], "imageScaling": [{"properties": {"imageScalingType": s_("Fill")}}]})
        c["visual"]["visualContainerObjects"]["padding"] = ZERO     # the drawn page, below everything
        self.text("\u2744", 10, 14, 100, 56, 24, True, "#FFFFFF", "center")
        self.text("COLD CHAIN", 10, 60, 100, 32, 9, True, "#FFFFFF", "center")
        self.nav()
        self.text("Colours", 18, 418, 90, 28, 9, True, "#FFFFFF")
        for i, t in enumerate(("Act now", "Warning", "Good", "Neutral")):      # the dots are part of the background picture
            self.text(t, 38, 444 + i * 26, 72, 28, 9, False, "#FFFFFF")
        self.text("Data until", 10, 606, 100, 26, 9, False, "#D6D3FF", "center")
        self.add("card", 10, 626, 100, 34, None, {"Values": ["[Data until]"]}, {"labels": [{"properties": {"fontSize": lit("11D"), "color": colour("#FFFFFF")}}], "categoryLabels": [{"properties": {"show": no}}]}, frame=False)
        self.text("with 4 events added as a test", 12, 660, 96, 44, 8, False, "#D6D3FF", "center")
        self.words(head, sub, 120, 4, wide, 62, 17, 10, "#FFFFFF", "#D6D3FF")     # headline = the finding (measure), below it the question of the page

    def nav(self):
        """Buttons that open the other pages (Ctrl + click while editing).  Shape and icon are drawn in the background picture."""
        st = lambda k, v: {"properties": v, "selector": {"id": k}}  # noqa: E731
        self.add("pageNavigator", 18, 104, 84, 245, None, None, {
            "layout": [{"properties": {"orientation": lit("1D"), "cellPadding": lit("8L")}}], "shape": [{"properties": {"tileShape": s_("rectangleRounded"), "rectangleRoundedCurve": lit("25L")}}],
            "text": [st(k, {"fontColor": colour(c), "fontSize": lit("10D"), "bold": yes if k == "selected" else no, "verticalAlignment": s_("Bottom")}) for k, c in (("default", "#E4E2FF"), ("hover", "#FFFFFF"), ("selected", "#FFFFFF"))],
            "fill": [{"properties": {"show": yes}}] + [st(k, {"fillColor": colour("#FFFFFF"), "transparency": lit(t)}) for k, t in (("default", "100D"), ("hover", "85D"), ("selected", "100D"))],
            "outline": [{"properties": {"show": no}}]}, frame=False)

    def put(self, vtype, x, y, w, h, *a, **k):
        """Content to the right of the navigation bar: the 1232 px grid is drawn on 1144 px."""
        f = 1144 / 1232
        x, w = round(124 + (x - 24) * f), round(w * f)
        if k.pop("panel", True):
            self.panels.append((x, y, w, h))
            k["frame"] = False
        return self.add(vtype, x, y, w, h, *a, **k)

    def add(self, vtype, x, y, w, h, title=None, roles=None, objects=None, sort=None, filt=None, frame=True, sub=None):
        i = len(self.v)
        vc = {"title": [{"properties": {"show": yes, "text": txt(title), "fontSize": lit("12D"), "bold": yes, "fontColor": colour(INK), "titleWrap": yes}}]} if title else {"title": [{"properties": {"show": no}}]}
        if sub:
            vc["subTitle"] = [{"properties": {"show": yes, "text": txt(sub), "fontSize": lit("9D"), "fontColor": colour("#4B4690"), "titleWrap": yes}}]
        vc["background"] = [{"properties": {"show": no}}]
        vc["border"] = [{"properties": {"show": no}}]
        if roles and vtype not in ("card", "slicer"):
            side, top, low = (10, 8, 4) if vtype == "pivotTable" else (14, 10, 6)
            vc["padding"] = [{"properties": {"left": lit(f"{side}D"), "right": lit(f"{side}D"), "top": lit(f"{top}D"), "bottom": lit(f"{low}D")}}]
        if title and roles:
            vc["general"] = [{"properties": {"altText": txt(title)}}]
        if y < 60:     # no button bar on top of the page: Power BI would add empty space for it
            vc["visualHeader"] = [{"properties": {"show": no}}]
        vis = {"visualType": vtype, "objects": objects or {}, "visualContainerObjects": vc, "drillFilterOtherVisuals": True}
        if roles:
            vis["query"] = {"queryState": {r: proj(f) for r, f in roles.items()}}
            if sort:
                vis["query"]["sortDefinition"] = {"sort": [{"field": fld(sort[0])[0], "direction": sort[1]}], "isDefaultSort": False}
        c = {"$schema": SCH + "visualContainer/2.16.0/schema.json", "name": f"{self.name}v{i:02d}", "position": {"x": x, "y": y, "z": i * 1000, "width": w, "height": h, "tabOrder": i * 1000}, "visual": vis}
        if filt:
            c["filterConfig"] = {"filters": filt}
        self.v.append(c)
        return c

    def text(self, t, x, y, w, h, size, bold, col=INK, align="left"):
        return self.add("textbox", x, y, w, h, frame=False, objects={"general": [{"properties": {"paragraphs": [{"textRuns": [{"value": t, "textStyle": {
            "fontSize": f"{size}pt", "fontWeight": "bold" if bold else "normal", "color": col}}], "horizontalTextAlignment": align}]}}]})

    def words(self, big, small, x, y, w, h, s1, s2, c1, c2, b2=False):
        """Two lines that may be measures: a text box with only a title and a subtitle."""
        c = self.text("", x, y, w, h, 1, False)
        o = c["visual"]["visualContainerObjects"]
        o["title"] = [{"properties": {"show": yes, "text": txt(big), "fontSize": lit(f"{s1}D"), "bold": no if b2 else yes, "fontColor": colour(c1), "titleWrap": yes}}]
        if small:
            o["subTitle"] = [{"properties": {"show": yes, "text": txt(small), "fontSize": lit(f"{s2}D"), "bold": yes if b2 else no, "fontColor": colour(c2), "titleWrap": yes}}]
        o["visualHeader"] = [{"properties": {"show": no}}]
        o["padding"] = [{"properties": {"left": lit("5D"), "right": lit("0D"), "top": lit("5D"), "bottom": lit("0D")}}]
        return c

    def card(self, m, label, x, w, col, icon, sub, hero=False, y=74, h=100):
        """Key number with its comparison.  Only the main tile is a gradient; the others are white, and only "act now" numbers are red."""
        f = 1144 / 1232
        x, w = round(124 + (x - 24) * f), round(w * f)
        self.tiles.append((x, y, w, h, {RED: "red", ORANGE: "orange", GREEN: "teal", REST: "blue"}[col], icon, hero))
        t = "T " + m[1:-1].replace("T ", "") + " tile"
        dax, fmt, desc = MEASURES[m[1:-1]]
        TILES[t] = (f"FORMAT({m}, \"{fmt.replace(chr(92), '')}\")", None, "Text of the tile: " + desc)
        if hero:
            self.words(label, f"[{t}]", x + 10, y + 6, 290, 130, 12, 32, "#FFFFFF", "#FFFFFF", True)
            self.words(sub, None, x + 158, y + 34, w - 212, 110, 10, 9, "#FFFFFF", "#FFFFFF")
        else:
            self.words(label, f"[{t}]", x + 7, y + 4, w - 8, 110, 10, 18, INK, RED if col == RED else INK, True)
            self.words(sub, None, x + 7, y + 68, w - 8, 70, 9, 9, "#4B4690", INK)
        self.v[-1]["visual"]["visualContainerObjects"]["title"][0]["properties"]["bold"] = no

    def slicer(self, ref, label, x, w, start=None):
        pre = {"general": [{"properties": {"filter": {"filter": in_filter(ref, start, "s")["filter"]}}}]} if start else {}
        c = self.put("slicer", x, 8, w, 58, None, {"Values": [ref]}, {**pre, "data": [{"properties": {"mode": s_("Dropdown")}}],
                     "header": [{"properties": {"show": yes, "text": s_(label), "textSize": lit("9D"), "fontColor": colour("#D6D3FF")}}],
                     "items": [{"properties": {"fontColor": colour("#FFFFFF"), "background": colour("#2A2070"), "textSize": lit("10D")}}], "selection": [{"properties": {"singleSelect": no}}]}, panel=False)
        p = c["position"]
        p["z"] += 500000     # above the frames of the tiles, so a click always reaches the filter
        self.boxes.append((p["x"], p["y"], p["width"], p["height"]))
        return c

    def grid(self, title, cols, x, y, w, h, sort=None, sub=None, filt=None, bars=None, cells=(), pad=3, size=10):
        """List without heavy lines: white header, thin lines between the rows."""
        return self.put("tableEx", x, y, w, h, title, {"Values": cols}, {
            "total": [{"properties": {"totals": no}}], "grid": [{"properties": {"textSize": lit(f"{size}D"), "rowPadding": lit(f"{pad}D"), "gridHorizontal": yes, "gridHorizontalColor": colour(LINE), "gridVertical": no, "outlineColor": colour(LINE)}}],
            "columnHeaders": [{"properties": {"bold": yes, "fontColor": colour(INDIGO), "backColor": colour("#FFFFFF"), "wordWrap": yes, "columnAdjustment": s_("growToFit")}}],
            "values": [{"properties": {"backColorPrimary": colour("#FFFFFF"), "backColorSecondary": colour("#FFFFFF"), "fontColorPrimary": colour(INK), "fontColorSecondary": colour(INK)}}, *cells],
            **({"columnFormatting": [data_bars(bars, LIGHT)]} if bars else {})}, sort, filt, sub=sub)


ROUND = {"properties": {"cornerType": s_("rounded"), "cornerRadiusUnit": s_("pixels"), "cornerRadius": lit("4D")}}


def series(cols, labels=True, legend=True, dec=None, units="0D", start=None, end=None, small=False):
    axis = {**({"start": lit(f"{start}D")} if start is not None else {}), **({"end": lit(f"{end}D")} if end is not None else {})}
    return {"dataPoint": [{"properties": {"fill": colour(c)}, "selector": {"metadata": "Key figures." + m}} for m, c in cols.items()],
            "legend": [{"properties": {"show": yes if legend else no, "position": s_("Top"), "fontSize": lit("9D"), "labelColor": colour(INK)}}],
            "categoryAxis": [{"properties": {"showAxisTitle": no, "axisType": s_("Categorical"), "labelColor": colour(INK), "fontSize": lit("8D" if small else "9D"), "maxMarginFactor": lit("50L"), "innerPadding": lit("35L")}}],
            "valueAxis": [{"properties": {"showAxisTitle": no, "show": no if labels else yes, "gridlineColor": colour(LINE), "fontSize": lit("9D"), "labelColor": colour(INK), "labelDisplayUnits": lit(units), **axis}}],
            "labels": [{"properties": {"show": yes if labels else no, "fontSize": lit("10D"), "bold": yes, "labelDisplayUnits": lit(units), **({"labelPrecision": lit(f"{dec}L")} if dec is not None else {})}}]}


def by_measure(measure, serie=None):
    """Bar colour from a measure (of one series if there are several)."""
    return [{"properties": {"fill": {"solid": {"color": {"expr": fld(measure)[0]}}}}, "selector": {"data": [{"dataViewWildcard": {"matchingOption": 1}}], **({"metadata": "Key figures." + serie} if serie else {})}}]


def goal_line(label=yes):
    return [{"properties": {"show": yes, "displayName": s_("Goal 95 %"), "value": lit("0.95D"), "lineColor": colour(INK), "transparency": lit("0D"), "style": s_("dashed"), "width": lit("2D"),
                            "dataLabelShow": label, "dataLabelText": s_("Name"), "dataLabelColor": colour(INK), "dataLabelHorizontalPosition": s_("Right")}, "selector": {"id": "1"}}]


def cell_colour(ref, measure):
    return {"properties": {"backColor": {"solid": {"color": {"expr": fld(measure)[0]}}}}, "selector": {"data": [{"dataViewWildcard": {"matchingOption": 1}}], "metadata": fld(ref)[1]}}


def data_bars(ref, col):
    return {"properties": {"dataBars": {"positiveColor": colour(col), "negativeColor": colour(RED), "axisColor": colour("#C5D0DC"), "reverseDirection": no, "hideText": no}}, "selector": {"metadata": ref}}


def in_filter(ref, values, name):
    f, _ = fld(ref)
    t, c = ref.split(".")
    return {"name": name, "field": f, "type": "Categorical", "filter": {"Version": 2, "From": [{"Name": "a", "Entity": t, "Type": 0}], "Where": [{"Condition": {"In": {
        "Expressions": [{"Column": {"Expression": {"SourceRef": {"Source": "a"}}, "Property": c}}], "Values": [[{"Literal": {"Value": v}}] for v in values]}}}]}}


def heat(p, title, rows, cols, measure, cmeasure, tmeasure, x, y, w, h, sub, pad, cw, size=9):
    return p.put("pivotTable", x, y, w, h, title, {"Rows": [(rows, "Room" if "zone" in rows else "Warehouse")], "Columns": [cols], "Values": [measure]}, {
        "values": [{"properties": {"backColorPrimary": colour("#FFFFFF"), "backColorSecondary": colour("#FFFFFF")}},
                   {"properties": {"backColor": {"solid": {"color": {"expr": fld(cmeasure)[0]}}}, "fontColor": {"solid": {"color": {"expr": fld(tmeasure)[0]}}}}, "selector": {"data": [{"dataViewWildcard": {"matchingOption": 1}}], "metadata": fld(measure)[1]}}],
        "subTotals": [{"properties": {"rowSubtotals": no, "columnSubtotals": no}}],
        "grid": [{"properties": {"textSize": lit(f"{size}D"), "rowPadding": lit(f"{pad}D"), "gridHorizontal": yes, "gridHorizontalColor": colour("#FFFFFF"), "gridVertical": yes, "gridVerticalColor": colour("#FFFFFF"), "gridVerticalWeight": lit("2D"), "outlineColor": colour(LINE)}}],
        "columnWidth": [{"properties": {"value": lit(f"{cw}D")}, "selector": {"metadata": fld(measure)[1]}}],
        "columnHeaders": [{"properties": {"fontSize": lit("8D"), "autoSizeColumnWidth": no, "wordWrap": yes, "bold": yes, "fontColor": colour(INDIGO), "backColor": colour("#FFFFFF"), "alignment": s_("Center")}}],
        "rowHeaders": [{"properties": {"fontSize": lit(f"{size}D"), "fontColor": colour(INK), "backColor": colour("#FFFFFF")}}]}, sub=sub)


def pages(facts):
    act = {"properties": {"backColor": {"solid": {"color": {"expr": fld("[Action colour]")[0]}}}, "fontColor": {"solid": {"color": {"expr": fld("[Action text colour]")[0]}}}}, "selector": {"data": [{"dataViewWildcard": {"matchingOption": 1}}], "metadata": "Block list.action"}}
    a = Page("summary", "1 Summary", "[T Summary]", facts["summary"])
    a.card("[Stock watched %]", "Stock watched by a sensor", 24, 400, ORANGE, "EC05", "[T Watched]", hero=True)
    a.card("[Lots to block]", "Lots to block now", 436, 196, RED, "E733", "[T Block]")
    a.card("[Exposed value sent out]", "Exposed, already sent", 644, 196, RED, "E7B8", "[T Sent]")
    a.card("[OTIF %, 12 months]", "On time and in full", 852, 196, ORANGE, "E823", "[T OTIF 12]")
    a.card("[Air cost not needed, 12 months]", "Avoidable air freight", 1060, 196, ORANGE, "E709", "[T Air 12]")
    a.put("barChart", 24, 184, 490, 256, "[T Gap]", {"Category": ["Warehouse.warehouse_name"], "Y": ["[Watched stock]", ("[Largest gap]", "No sensor, largest gap"), ("[No sensor]", "No sensor")], "Tooltips": ["[Stock without a sensor]"]},
          series({"Watched stock": GREEN, "Largest gap": ORANGE, "No sensor": REST}, dec=0, units="1000D"), ("[Stock without a sensor]", "Descending"), sub="Stock value on the last day, by warehouse")
    a.put("columnChart", 526, 184, 730, 256, "[T Alarms]", {"Category": ["Date.month"], "Y": [("[Peak month]", "Stock in the room, peak month"), ("[Stock in the room]", "Stock in the room"), ("[Alarms in an empty room]", "Empty room")]},
          series({"Peak month": RED, "Stock in the room": REST, "Alarms in an empty room": LIGHT}, labels=False), ("Date.month", "Ascending"), [in_filter("Date.year", facts["years"], "yr")], sub="Temperature alarms per month since 2025")
    a.grid("[T List]", [("Block list.warehouse_lot_id", "Lot"), ("Block list.generic_name", "Medicine"), ("Warehouse.warehouse_name", "Warehouse"), ("Block list.last_event_ts", "Last event"),
           ("Block list.hours_out_of_range", "Hours out"), ("Block list.peak_c", "Worst °C"), ("Block list.mean_kinetic_temp_c", "MKT °C"), ("Block list.packs_on_hand", "On shelf"), ("Block list.packs_shipped_after", "Sent after"),
           ("Block list.value_exposed_usd", "Value USD"), ("Block list.action", "Action")], 24, 450, 1232, 258, ("Block list.value_exposed_usd", "Descending"), bars="Block list.value_exposed_usd", cells=[act], pad=2,
           sub="Lots that were too warm in the last 90 days. MKT = average temperature in which warm hours count more")

    b = Page("heatmap", "2 Heat maps", "[T Heat]", facts["heat"], 770)
    b.slicer("Warehouse.warehouse_name", "Warehouse", 856, 196)
    b.slicer("Date.year", "Year", 1064, 192, start=facts["years"])
    heat(b, "[T Heat rooms]", "Zone day.storage_zone_id", "Date.month", "[Hours out of range]", "[Heat colour]", "[Heat text colour]", 24, 74, 866, 634, "Red = more than 24 hours in the month, orange = more than 6 hours. One reading stands for 3 hours", 2, 37)
    heat(b, "[T Humidity]", "Warehouse.warehouse_id", "Date.quarter_short", "[Humidity % of limit]", "[Humidity colour]", "[Humidity text colour]", 902, 74, 354, 266, "Highest reading, 100 = the limit", 3, 38)
    b.grid("[T Trips]", [("Carrier.carrier_name", "Carrier"), ("Trips.dispatch_date", "Sent"), ("Trips.max_c", "Max °C"), ("Trips.hours_out_of_range", "Hours")],
           902, 350, 354, 146, ("Trips.hours_out_of_range", "Descending"), sub="Trips from the plant to the warehouse", filt=[in_filter("Trips.trip_result", ["'Temperature excursion'"], "hot")], size=9)
    n = b.put("textbox", 902, 506, 354, 202, "How to read this page", None, {"general": [{"properties": {"paragraphs": [{"textRuns": [
        {"value": k + "  ", "textStyle": {"fontSize": "10pt", "fontWeight": "bold", "color": INDIGO}}, {"value": v, "textStyle": {"fontSize": "10pt", "color": INK}}]} for k, v in (
            ("Room", "WH004-AMB-02 is ambient room 2 (15-25 °C) of warehouse 4. COLD = 2-8 °C."), ("3 or 6", "One or two warm readings. Normal, no action."), ("Humidity", "Dark orange = more than 10 % over the limit."),
            ("Test events", "The failure in WH006 (March 2026) and the heat wave in WH004 (June 2026) were added to test this dashboard."))]}}]})
    n["visual"]["visualContainerObjects"]["padding"] = [{"properties": {k: lit("10D") for k in ("left", "right", "top", "bottom")}}]

    c = Page("carriers", "3 Carriers", "[T Carriers]", "[T Period]", 770)
    c.slicer("Warehouse.warehouse_name", "Warehouse", 856, 196)
    per = c.slicer("Date.period", "Period", 1064, 192, start=["'Last 12 months'"])
    c.card("[OTIF %]", "Deliveries on time and in full", 24, 400, ORANGE, "E823", "[T OTIF]", hero=True)
    c.card("[Air cost that was not needed]", "Avoidable air freight", 436, 196, ORANGE, "E709", "[T Air share]")
    c.card("[Hard shock %]", "Trips with a hard shock", 644, 196, ORANGE, "E945", "[T Shock]")
    c.card("[Freight cost]", "Freight cost", 852, 196, REST, "E8C7", "[T Lines]")
    c.card("[Freight per 1,000 pack-miles]", "Freight rate", 1060, 196, REST, "EC4A", "1,000 packs, one mile")
    c.put("barChart", 24, 184, 402, 250, "[T Spread]", {"Category": ["Carrier.carrier_name"], "Y": ["[OTIF %]"]},
          {**series({"OTIF %": REST}, legend=False, dec=1, start=0, end=1), "dataPoint": by_measure("[Lowest OTIF colour]") + [ROUND], "y1AxisReferenceLine": goal_line(no)}, ("[OTIF %]", "Descending"), sub="[T Chance]")
    c.put("barChart", 438, 184, 402, 250, "[T Cost]", {"Category": ["Carrier.carrier_name"], "Y": ["[Freight per 1,000 pack-miles]"]},
          {**series({"Freight per 1,000 pack-miles": REST}, legend=False, dec=2, start=0), "dataPoint": by_measure("[Highest freight colour]") + [ROUND]}, ("[Freight per 1,000 pack-miles]", "Descending"), sub="USD to move 1,000 packs one mile")
    air = c.put("columnChart", 852, 184, 404, 250, "[T Air]", {"Category": ["Date.year"], "Y": [("[Air cost that was not needed]", "Avoidable"), ("[Air cost that was needed]", "Needed")]},
                series({"Air cost that was not needed": ORANGE, "Air cost that was needed": REST}, units="1000D", dec=0), ("Date.year", "Ascending"), sub="All years: extra cost of air over road")
    line = c.put("lineChart", 24, 444, 440, 264, "[T Trend]", {"Category": ["Date.quarter_short"], "Y": ["[OTIF %]"]}, {**series({"OTIF %": INDIGO}, labels=False, legend=False, start=0.8, end=1), "y1AxisReferenceLine": goal_line(), "lineStyles": [{"properties": {"strokeWidth": lit("3L")}}]},
                 ("Date.quarter_short", "Ascending"), sub="All years: on time and in full. The axis starts at 80 %")
    c.alone = [{"source": per["name"], "target": v["name"], "type": "NoFilter"} for v in (air, line)]     # history stays visible
    c.grid("Fast is not cheap: score of each carrier", [("Carrier.carrier_name", "Carrier"), ("Deliveries.transport_mode", "Mode"), ("[Delivery lines]", "Lines"), ("[OTIF %]", "OTIF"), ("[On time %]", "On time"), ("[In full %]", "In full"),
           ("[Freight per good pack]", "Per good pack"), ("[Hard shock %]", "Hard shock")], 476, 444, 780, 264, ("[OTIF %]", "Descending"), sub="Orange = weakest value. Per good pack = freight cost divided by the packs that arrived on time and in full", pad=6, size=9,
           cells=[cell_colour("[OTIF %]", "[Lowest OTIF cell]"), cell_colour("[Freight per good pack]", "[Highest cost cell]"), cell_colour("[Hard shock %]", "[Highest shock cell]")])

    d = Page("actions", "4 Actions", "[T Actions]", facts["actions"])
    d.card("[Stock watched % after plan]", "Watched stock, expected", 24, 400, GREEN, "EAFC", "[T Today]", hero=True)
    d.card("[Lots to block]", "Lots to block now", 436, 196, RED, "E733", "[T Block]")
    d.card("[Warm trips not reported]", "Warm trip, not on paper", 644, 196, ORANGE, "E9CA", "read the logger on arrival")
    d.card("[Idle sensors]", "Idle sensors", 852, 196, ORANGE, "E701", "in rooms never used")
    d.card("[Air cost not needed, 12 months]", "Avoidable air freight", 1060, 196, ORANGE, "E709", "in the last 12 months")
    d.grid("[T Block list]", [("Block list.warehouse_lot_id", "Lot"), ("Block list.generic_name", "Medicine"), ("Warehouse.warehouse_name", "Warehouse"), ("Block list.value_exposed_usd", "Value USD"), ("[Action short]", "Action")], 24, 184, 610, 256, ("Block list.value_exposed_usd", "Descending"), cells=[{**act, "selector": {**act["selector"], "metadata": "Key figures.Action short"}}], pad=4, size=9)
    d.grid("[T Plan]", [("Sensor plan.priority", "No"), ("Sensor plan.device_id", "Sensor"), ("Sensor plan.to_zone", "Move to"), ("Sensor plan.to_warehouse", "Warehouse"), ("Sensor plan.value_now_usd", "Stock USD")], 646, 184, 610, 312, ("Sensor plan.priority", "Ascending"),
           bars="Sensor plan.value_now_usd", size=9, pad=3)
    d.grid("[T Road]", [("Air freight.dispatch_date", "Sent"), ("Air freight.generic_name", "Medicine"), ("Warehouse.warehouse_name", "Warehouse"), ("Air freight.cover_days_at_dispatch", "Stock days"), ("Air freight.extra_cost_usd", "Extra USD")], 24, 450, 610, 258,
           ("Air freight.dispatch_date", "Descending"), filt=[in_filter("Air freight.verdict", ["'Road was fast enough'"], "road")], bars="Air freight.extra_cost_usd", size=9)
    d.put("areaChart", 646, 506, 610, 202, "[T Evidence]", {"Category": ["Date.quarter_short"], "Y": ["[Evidence %]"]}, series({"Evidence %": REST}, small=True, labels=False, legend=False, start=0, end=1), ("Date.quarter_short", "Ascending"), sub="Lots with a reading, per quarter. Goal: 100 %")
    for p in (a, b, c, d):     # rounded bars where this version of Power BI can draw them
        for v in p.v:
            if v["visual"]["visualType"] in ("barChart", "columnChart") and ROUND not in v["visual"]["objects"]["dataPoint"]:
                v["visual"]["objects"]["dataPoint"].append(ROUND)
    return [a, b, c, d]


def build_report(d, ps):
    w = lambda p, o: ((d / p).parent.mkdir(parents=True, exist_ok=True), (d / p).write_text(json.dumps(o, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n"))  # noqa: E731
    w("definition.pbir", {"version": "4.0", "datasetReference": {"byPath": {"path": f"../{NAME}.SemanticModel"}}})
    theme = {"name": "ColdChain", "dataColors": [REST, GREEN, ORANGE, RED, INDIGO, LIGHT], "background": "#FFFFFF", "foreground": INK, "tableAccent": INDIGO, "good": GREEN, "neutral": ORANGE, "bad": RED,
             "textClasses": {"label": {"fontFace": "Segoe UI", "fontSize": 9, "color": INK}, "title": {"fontFace": "Segoe UI Semibold", "fontSize": 11, "color": INK}}}
    w("StaticResources/RegisteredResources/ColdChain.json", theme)
    w("definition/version.json", {"$schema": SCH + "versionMetadata/1.0.0/schema.json", "version": "2.0.0"})
    w("definition/report.json", {"$schema": SCH + "report/3.5.0/schema.json", "themeCollection": {
        "baseTheme": {"name": "CY24SU10", "reportVersionAtImport": VERS, "type": "SharedResources"}, "customTheme": {"name": "ColdChain.json", "reportVersionAtImport": VERS, "type": "RegisteredResources"}},
        "resourcePackages": [{"name": "SharedResources", "type": "SharedResources", "items": [{"name": "CY24SU10", "path": "BaseThemes/CY24SU10.json", "type": "BaseTheme"}]}, {"name": "RegisteredResources", "type": "RegisteredResources", "items": [{"name": "ColdChain.json", "path": "ColdChain.json", "type": "CustomTheme"}] + [{"name": f"{p.name}.png", "path": f"{p.name}.png", "type": "Image"} for p in ps] + [{"name": "plain.png", "path": "plain.png", "type": "Image"}]}]})
    w("definition/pages/pages.json", {"$schema": SCH + "pagesMetadata/1.1.0/schema.json", "pageOrder": [p.name for p in ps], "activePageName": ps[0].name})
    background(d / "StaticResources" / "RegisteredResources" / "plain.png")
    for i, p in enumerate(ps):
        w(f"definition/pages/{p.name}/page.json", {"$schema": SCH + "page/2.2.0/schema.json", "name": p.name, "displayName": p.title[2:], "displayOption": "FitToPage", "height": 720, "width": 1280, **({"visualInteractions": p.alone} if p.alone else {}),
          "objects": {"outspace": [{"properties": {"color": colour(NIGHT), "transparency": lit("0D")}}],
                      "background": [{"properties": {"color": colour(NIGHT), "transparency": lit("0D"), "image": {"image": {"name": s_("plain.png"), "scaling": s_("Fit"), "url": picture("plain.png")}}}}]}})
        background(d / "StaticResources" / "RegisteredResources" / f"{p.name}.png", p.tiles, p.panels, p.boxes, NAV_ICONS, i)
        for v in p.v:
            w(f"definition/pages/{p.name}/visuals/{v['name']}/visual.json", v)


def facts():
    """The question of each page; the finding above it is a measure."""
    con = duckdb.connect()
    last = con.execute(f"SELECT max(year(data_as_of)) FROM '{(GOLD / 'trc_kpi.parquet').as_posix()}'").fetchone()[0]
    return {"years": [f"{y}L" for y in (2025, 2026) if y <= last],
            "summary": "Can we prove that every pack stayed at the right temperature?",
            "heat": "Where and when was it too warm or too humid? Pick a warehouse or a year to zoom in.",
            "actions": "What do we do on Monday? Three lists, the most urgent first."}


if __name__ == "__main__":
    for s in ("SemanticModel", "Report"):
        if (OUT / f"{NAME}.{s}").exists():
            shutil.rmtree(OUT / f"{NAME}.{s}")     # generated folders only
        (OUT / f"{NAME}.{s}").mkdir(parents=True)
    (OUT / f"{NAME}.pbip").write_text(json.dumps({"version": "1.0", "artifacts": [{"report": {"path": f"{NAME}.Report"}}], "settings": {"enableAutoRecovery": True}}, indent=2))
    ps = pages(facts())
    MEASURES.update(TILES)
    build_model(OUT / f"{NAME}.SemanticModel")
    build_report(OUT / f"{NAME}.Report", ps)
    print("built", OUT / f"{NAME}.pbip", f"{len(MEASURES)} measures, {len(TABLES)} tables")
