"""Builds the two Phase-3 workbooks from a finished pipeline run (R0 -> R1 -> R2):

    docs/Phase.3.DWH.Excel.xlsx  - sources, generator, ingestion, stream, range check, model, mapping, DQ, storage, queries
    docs/Phase.3.BI.Excel.xlsx   - drill-down story, KPIs with live formulas, lots to block with editable limits, heat maps,
                                   sensor plan, carriers, air freight, refresh evidence, scenario tests, dashboards

    SDI_PG_DSN=... SDI_WAREHOUSE_DIR=... python scripts/build_phase3_excels.py
"""
import os
import sys
import warnings
from pathlib import Path

os.environ.setdefault("SDI_PG_DSN", "host=localhost port=5433 dbname=pharma_dwh user=airflow password=airflow")
import openpyxl  # noqa: E402
import pandas as pd  # noqa: E402
from openpyxl.chart import BarChart, LineChart, Reference  # noqa: E402
from openpyxl.formatting.rule import CellIsRule, ColorScaleRule, DataBarRule, FormulaRule  # noqa: E402
from openpyxl.styles import Alignment, Font  # noqa: E402
from openpyxl.utils import get_column_letter as L  # noqa: E402

import build_phase2_excels as b2  # noqa: E402
from build_phase2_excels import AMBER, GREEN, GROUP, IMG, PURPLE, RED, ROOT, SRC, chart, dk, fcell, para, pg, put_img, widths  # noqa: E402
from xl_style import BORDER, F, HEAD_FILL, INPUT_FONT, SUB_FILL, WRAP, label, table, title  # noqa: E402

warnings.filterwarnings("ignore")
sys.path.insert(0, str(ROOT / "include"))
M = "mart_serving."
K = pg(f"SELECT * FROM {M}trc_kpi").iloc[0]
STATE = pd.read_csv(IMG / "trc_refresh_state.csv").set_index("refresh_no")
RH = pg(f"SELECT * FROM {M}trc_refresh_history ORDER BY refresh_no")
TRC = "('07')"
USD, INT, PCT = "$#,##0", "#,##0", "0.0%"


def col_num(df):
    """Decimal -> float, so Excel gets real numbers."""
    for c in df.columns:
        if df[c].dtype == object and df[c].map(lambda v: type(v).__name__ == "Decimal").any():
            df[c] = df[c].astype(float)
    return df


def pgn(sql):
    return col_num(pg(sql))


def readme(wb, name, subtitle, sheets, notes):
    ws = wb.active
    ws.title = "ReadMe"
    title(ws, name, subtitle, width=6)
    r = 4
    for k, v in (("Course", "Data Analytics and Warehousing, IBA Karachi, Fall 2026"), ("Project", "Pharma Cold-Chain DWH + BI - Phase 3: Traceability & IoT Telemetry data mart"),
                 ("Group", GROUP), ("Run of record", "Docker/Airflow pipeline: first load R0 (2023-2025), refresh R1 (Q1-2026), refresh R2 (Q2-2026)"), ("Data as of", str(K.data_as_of)[:10])):
        label(ws, r, k)
        ws.cell(r, 2, v).font = Font(name=F, size=10)
        r += 1
    r += 1
    label(ws, r, "Sheets", fill=HEAD_FILL)
    ws.cell(r, 2, "What it contains").font = Font(name=F, bold=True)
    ws.cell(r, 2).fill = HEAD_FILL
    for s, d in sheets:
        r += 1
        c = ws.cell(r, 1, s)
        c.hyperlink = f"#'{s}'!A1"
        c.font = Font(name=F, size=10, color="0563C1", underline="single")
        ws.cell(r, 2, d).font = Font(name=F, size=10)
        ws.cell(r, 2).alignment = WRAP
    r += 2
    label(ws, r, "How to read", fill=HEAD_FILL)
    for n in notes:
        r += 1
        para(ws, r, n, cols=6, h=30)
    widths(ws, [26, 110, 12, 12, 12, 12])


def sheet(wb, name, head, sub=None, w=10):
    ws = wb.create_sheet(name)
    title(ws, head, sub, width=w)
    return ws


def one_colour(ch, col="5B62F0"):
    """All bars in one neutral colour (same colour rules as in Power BI)."""
    ch.varyColors = False
    ch.series[0].graphicalProperties.solidFill = col


def unfreeze(ws):
    """Removes the frozen header completely; a leftover pane selection makes the file unreadable for Excel."""
    from openpyxl.worksheet.views import Selection
    ws.freeze_panes = None
    ws.sheet_view.selection = [Selection()]


# ===================================================================================== DWH workbook
def dwh_workbook():
    wb = openpyxl.Workbook()
    readme(wb, "Phase.3.DWH.Excel - Traceability & IoT Telemetry data mart (data engineering & DWH)",
           "How the mart is built: sources, generated data, batch and stream ingestion, range check, dimensional model, mapping, quality, storage and queries. "
           "The business side (KPIs, dashboards, decisions) is in Phase.3.BI.Excel.", [
        ("Requirements", "Each requirement of the project plan, how we solved it, and where the proof is"),
        ("Architecture", "Pipeline picture and the Airflow DAGs with their tasks"),
        ("Source_Profile", "Files 03, 04 and 07: rows, keys, dates, and how they link"),
        ("Source_Columns", "Every column of file 07: type, empty values, range, and its target in the mart"),
        ("Generator", "Rows generated per refresh, and the events we put in on purpose"),
        ("Ingestion", "Batch loads of 03, 04 and 07: rows, rejected rows, speed (live formulas)"),
        ("Stream", "Micro-batch runs: events, malformed events, delay, alerts (live formulas)"),
        ("Range_Check", "Limits used for each room type, and the alerts raised while streaming"),
        ("Bus_Matrix", "Facts of all phases against the shared dimensions"),
        ("Star_Schema", "Picture of the star schema"),
        ("Dimensions", "Each dimension: type, key, unknown member, rows"),
        ("Facts", "Each fact: grain, type, measures, rows"),
        ("Column_Dictionary", "All columns of the Phase-3 tables"),
        ("ETL_Mapping", "From source column to target column, with the rule"),
        ("Hourly_Exposure", "Worked example: one hot trip, hour by hour, with the mean kinetic temperature as a live formula"),
        ("Partitions", "Sensor readings per month and refresh"),
        ("DQ_Checks", "Data-quality checks per refresh"),
        ("Transform_Log", "Steps of the mart load with rows and seconds"),
        ("Storage", "Rows and size per table and layer"),
        ("Query_Layer", "Speed of the dashboard queries: star join, result table, Postgres (live formulas)"),
        ("DE_Dashboard", "Data-engineering dashboard 19 (real screenshot)"),
        ("Assumptions", "Assumptions about data and model, with the reason")],
           ["Numbers come from the pipeline run R0, R1, R2. Bold cells are live Excel formulas over the data on the same sheet.", "Click a sheet name to jump to it."])

    ws = sheet(wb, "Requirements", "Phase 3: requirement, solution, proof", w=3)
    table(ws, pd.DataFrame([
        ["Goal: regulatory compliance, batch cold-chain integrity, excursion alerting", "Every alarm is linked to the lots that were in the room or on the trip. QA gets one list: block, or check a recall.", "Phase.3.BI.Excel: Drilldown_Story, Block_List"],
        ["Input datasets 03, 04 and 07", "07 -> FactSensorReading. 03 and 04 are reused from Phase 2 (FactInboundDelivery, FactInventorySnapshot) to find the lots.", "Source_Profile, Bus_Matrix"],
        ["Conformed Dim_Medicine, Dim_Vehicle, Dim_Device", "DimMedicine shared with Phases 1 and 2 and gives the temperature limits. DimVehicle and DimDevice are new.", "Dimensions"],
        ["Micro-batch Airflow DAG every 1 to 5 minutes", "iot_05_sensor_stream runs every 2 minutes, loads the waiting sensor events in micro-batches, and starts the mart when new data arrived.", "Architecture, Stream"],
        ["Dynamic range validation", "Every reading is compared with the limits of the medicine it protects, not with one fixed number. A reading outside goes to the alert table at once.", "Range_Check, Stream"],
        ["Hourly thermal exposure tables", "FactHourlyExposure: per sensor and hour the lowest, average and highest temperature, minutes outside the range and degree-hours.", "Facts, Hourly_Exposure"],
        ["Live temperature and humidity heat maps (zones and vehicles)", "Grafana dashboard 16 (refresh every 10 seconds) and page 2 of the Power BI report.", "Phase.3.BI.Excel: Heatmap_Temperature, Heatmap_Humidity"],
        ["Carrier OTIF performance and freight cost efficiency", "Grafana dashboard 17 and page 3 of the Power BI report.", "Phase.3.BI.Excel: Carrier_Scorecard, Air_Freight"],
        ["Data is appended; each mart refreshed twice; all 7 files generated", "sdi_99_master_refresh creates one new quarter for all 7 files and loads it. Done for Q1-2026 and Q2-2026.", "Generator, Ingestion, DQ_Checks"],
        ["Data-engineering dashboards: ingestion, streaming, storage, queries", "Dashboards 1 to 4 cover all files; dashboard 19 shows the Phase-3 pipeline.", "DE_Dashboard"],
        ["Modular DAGs", "Eight small DAGs. The master DAG only starts the others in the right order.", "Architecture"]],
        columns=["Requirement (project plan)", "How we solved it", "Proof"]), 3, widths=[52, 100, 52])

    ws = sheet(wb, "Architecture", "Pipeline and Airflow DAGs", w=4)
    put_img(ws, "trc_architecture.png", "A3", 1000)
    table(ws, pd.DataFrame([
        ["sdi_99_master_refresh", "new quarter -> batch -> stream -> transform -> inventory mart -> sensor stream -> traceability mart", "TriggerDagRunOperator, waits for each step", "One start = one refresh"],
        ["iot_05_sensor_stream", "stream_micro_batches", "schedule every 2 minutes", "Loads waiting sensor events; range check; alerts; newest state per sensor. Skips while a master refresh runs."],
        ["trc_06_traceability_mart", "extract, load_dimensions, load_readings", "watermark on the ODS row number", "Only new readings are loaded, so a second run adds nothing"],
        ["trc_06_traceability_mart", "build_exposure", "one transaction", "Hourly table, alarm periods, lots per alarm"],
        ["trc_06_traceability_mart", "finalize_and_dq", "", "13 quality checks, then the watermark moves"],
        ["trc_06_traceability_mart", "publish: build_gold, export_lake, publish_serving", "task group", "19 result tables. 4 rules must hold, or nothing is published. Then Parquet (Power BI) and Postgres (Grafana)."],
        ["trc_06_traceability_mart", "storage_and_queries", "trigger_rule all_done", "Sizes and query times for dashboards 3, 4 and 19"]],
        columns=["DAG", "Tasks", "Airflow feature", "What it does"]), 25, widths=[28, 62, 44, 90])
    unfreeze(ws)

    ws = sheet(wb, "Source_Profile", "Source files of Phase 3", "History = given files 2023-2025. R1 and R2 = rows loaded by the refreshes (batch and stream).", w=11)
    s3, s4, s7 = (pd.read_csv(SRC / f, dtype=str, keep_default_na=False) for f in ("03_manufacturer_delivery_data.csv", "04_warehouse_data.csv", b7))
    ods = pg("SELECT domain_code, refresh_no, sum(rows_loaded) l, sum(rows_rejected) r FROM ops.batch_load_log WHERE domain_code IN ('03','04','07') AND status='SUCCESS' GROUP BY 1,2")
    st = pg("SELECT refresh_no, sum(events_ingested) n FROM ops.stream_run_log WHERE stream_name = 'IoT sensors' GROUP BY 1").set_index("refresh_no").n
    rows = []
    for code, df, pk, d, nm in (("03", s3, ["ShipmentID", "ShipmentLineNumber"], "DispatchDate", "Deliveries from plant to warehouse"), ("04", s4, ["InventorySnapshotID"], "SnapshotDate", "Warehouse stock per lot and day"),
                                ("07", s7, ["SensorReadingID"], "EventTimestampUTC", "Sensor readings (rooms and trips)")):
        o = ods[ods.domain_code == code].set_index("refresh_no")
        rows.append([code, nm, len(df), len(df.columns), " + ".join(pk), int(df.duplicated(pk).sum()), df[d].min()[:10], df[d].max()[:10], int(o.l.get(1, 0)), int(o.l.get(2, 0)),
                     int(st.get(1, 0)) if code == "07" else 0, int(st.get(2, 0)) if code == "07" else 0, int(o.r.sum())])
    last = table(ws, pd.DataFrame(rows, columns=["File", "Content", "History rows", "Columns", "Key", "Duplicate keys", "First date", "Last date", "R1 batch", "R2 batch", "R1 stream", "R2 stream", "Rejected rows"]), 4,
                 widths=[7, 36, 13, 9, 34, 11, 12, 12, 11, 11, 11, 11, 13], fmt={c: INT for c in ("History rows", "R1 batch", "R2 batch", "R1 stream", "R2 stream")})
    label(ws, last + 1, "Total")
    for c in (3, 9, 10, 11, 12, 13):
        fcell(ws, last + 1, c, f"=SUM({L(c)}5:{L(c)}{last})", INT, True)
    r = last + 4
    label(ws, r, "How the files link (share of rows whose partner exists, history files)", fill=SUB_FILL)
    trip = s7[s7.ShipmentID != ""] if "ShipmentID" in s7 else s7.iloc[0:0]
    zone = s7[s7.StorageZoneID != ""] if "StorageZoneID" in s7 else s7.iloc[0:0]
    table(ws, pd.DataFrame([["07 -> 03", "sensor trip -> ShipmentID", round(100 * trip.ShipmentID.isin(s3.ShipmentID).mean(), 1)], ["07 -> 04", "sensor room -> StorageZoneID", round(100 * zone.StorageZoneID.isin(s4.StorageZoneID).mean(), 1)],
                            ["04 -> 03", "lot -> inbound ShipmentID", round(100 * s4.InboundShipmentID.isin(s3.ShipmentID).mean(), 1)]], columns=["Link", "Keys", "Matched %"]), r + 1)
    para(ws, r + 6, f"Rooms that hold stock: {s4.StorageZoneID.nunique()}. Rooms with a sensor: {zone.StorageZoneID.nunique()}. Rooms with both: {len(set(zone.StorageZoneID) & set(s4.StorageZoneID))}. "
         "So most sensors do not watch the rooms where the stock is. This is the main finding of Phase 3.", cols=8, h=32, bold=True)
    ws.freeze_panes = "A5"

    ws = sheet(wb, "Source_Columns", "File 07: columns and their target", w=9)
    tgt = {"SensorReadingID": "sensor_reading_id", "DeviceID": "DimDevice", "EventTimestampUTC": "event_ts, DimDate, DimHour", "StorageZoneID": "DimStorageZone", "ShipmentID": "shipment_id -> FactInboundDelivery", "TemperatureC": "temperature_c",
           "RelativeHumidityPct": "humidity_pct", "HumidityPct": "humidity_pct", "ShockG": "shock_g", "BatteryLevelPct": "battery_pct", "SignalStrengthDbm": "signal_dbm", "DataLatencySeconds": "latency_seconds", "SourceStream": "kept in the ODS", "SSCC18": "kept in the ODS",
           "StorageMinTempC": "limit, only if no medicine is known", "StorageMaxTempC": "limit, only if no medicine is known", "MaxHumidityPct": "limit, only if no medicine is known", "WarehouseID": "DimWarehouse", "Latitude": "latitude", "Longitude": "longitude"}
    rows = []
    for c in s7.columns:
        v, num = s7[c], pd.to_numeric(s7[c], errors="coerce")
        isn = num.notna().mean() > .95
        t = tgt.get(c) or ("DimTelemetryProfile / range check" if "Flag" in c or "Severity" in c or "Quality" in c or "Status" in c else "DimDevice" if "Device" in c or "Asset" in c or "Stream" in c else "used in the load or kept in the ODS")
        rows.append([c, "number" if isn else "text", int((v == "").sum()), v.nunique(), str(num.min() if isn else v.min())[:22], str(num.max() if isn else v.max())[:22], str(v.iloc[0])[:30], t])
    table(ws, pd.DataFrame(rows, columns=["Column", "Type", "Empty", "Distinct", "Lowest", "Highest", "Example", "Target"]), 3, widths=[32, 10, 10, 10, 24, 24, 30, 42], fmt={"Empty": INT, "Distinct": INT})

    ws = sheet(wb, "Generator", "Generated data per refresh", w=8)
    para(ws, 3, "Method: the same quarter of 2025 is the template for the new quarter, so season and quantities stay realistic. Shipments and lots get new keys, and the sensor readings of a trip or room use the same keys and days, "
         "so files 03, 04 and 07 still match. A small share of wrong rows is added on purpose to test the checks. The first two thirds of file 07 arrive as a batch file, the last days as a live stream.", cols=8, h=62)
    gen = pg("SELECT refresh_no, domain_code, target, file_name, rows_generated, bad_rows_injected, period_start, period_end FROM ops.generation_log WHERE domain_code IN ('03','04','07') ORDER BY refresh_no, domain_code, target")
    last = table(ws, gen, 5, fmt={"rows_generated": INT})
    label(ws, last + 1, "Total")
    for c in (5, 6):
        fcell(ws, last + 1, c, f"=SUM({L(c)}6:{L(c)}{last})", INT, True)
    label(ws, last + 3, "Events added on purpose (the dashboards must find them)", fill=SUB_FILL)
    table(ws, pd.DataFrame(SCENARIOS, columns=["Refresh", "Event", "Expected signal", "Where to see it"]), last + 4)
    widths(ws, [12, 60, 60, 44, 16, 18, 14, 14])
    unfreeze(ws)

    ws = sheet(wb, "Ingestion", "Batch loads of files 03, 04 and 07", w=13)
    bl = col_num(pg("SELECT refresh_no, file_name, domain_code, file_size_mb, rows_read, rows_loaded, rows_rejected, duration_sec, status FROM ops.batch_load_log WHERE domain_code IN ('03','04','07') ORDER BY load_id"))
    last = table(ws, bl, 3, widths=[11, 46, 12, 12, 12, 12, 13, 12, 11, 12, 12], fmt={"rows_read": INT, "rows_loaded": INT, "file_size_mb": "0.00", "duration_sec": "0.00"})
    for c, h in ((10, "rows / second"), (11, "rejected %")):
        table_head(ws, 3, c, h)
    for i in range(4, last + 1):
        fcell(ws, i, 10, f"=IFERROR(E{i}/H{i},0)", INT); fcell(ws, i, 11, f"=IFERROR(G{i}/E{i},0)", "0.00%")
    r = last + 2
    for a, f_, fm in (("Files loaded", f"=COUNTA(B4:B{last})", "0"), ("Successful loads", f'=COUNTIF(I4:I{last},"SUCCESS")/COUNTA(I4:I{last})', "0%"), ("Rows read", f"=SUM(E4:E{last})", INT), ("Rows rejected", f"=SUM(G4:G{last})", INT), ("Seconds", f"=SUM(H4:H{last})", "0.0")):
        label(ws, r, a); fcell(ws, r, 2, f_, fm, True); r += 1

    ws = sheet(wb, "Stream", "Sensor stream: micro-batches", "Producer thread -> check -> COPY to Postgres. The delay is the time from sending an event until it is stored.", w=12)
    sr = col_num(pg("SELECT refresh_no, stream_name, started_at, duration_sec, events_emitted, events_ingested, events_malformed, avg_latency_ms, p95_latency_ms, max_latency_ms FROM ops.stream_run_log ORDER BY stream_name, started_at"))
    last = table(ws, sr, 4, widths=[11, 14, 20, 13, 15, 15, 17, 15, 15, 15, 14, 14], fmt={"events_emitted": INT, "events_ingested": INT})
    for c, h in ((11, "events / second"), (12, "malformed %")):
        table_head(ws, 4, c, h)
    for i in range(5, last + 1):
        fcell(ws, i, 11, f"=IFERROR(F{i}/D{i},0)", INT); fcell(ws, i, 12, f"=IFERROR(G{i}/E{i},0)", "0.0%")
    r = last + 2
    label(ws, r, "Alerts raised while streaming", fill=SUB_FILL)
    al = pg("SELECT refresh_no, alert_type, severity, count(*) alerts, count(DISTINCT device_id) sensors, min(event_ts) first_event, max(event_ts) last_event FROM ops.iot_alert_log GROUP BY 1,2,3 ORDER BY 1,2,3")
    e = table(ws, al, r + 1)
    label(ws, e + 1, "Total alerts"); fcell(ws, e + 1, 4, f"=SUM(D{r + 2}:D{e})", INT, True)
    ws.freeze_panes = "A5"

    ws = sheet(wb, "Range_Check", "Limits and range check", "The limits are not typed in. They come from the medicines that are stored in the room or that travel on the trip (DimMedicine).", w=8)
    z = col_num(dk("SELECT zone_type, min_temp_c::DOUBLE min_temp_c, max_temp_c::DOUBLE max_temp_c, max_humidity_pct::DOUBLE max_humidity_pct, count(*) rooms, sum(has_sensor::INT) rooms_with_sensor FROM dwh.dim_storage_zone WHERE zone_key > 0 GROUP BY ALL ORDER BY 1"))
    last = table(ws, z, 4, widths=[28, 70, 42, 18, 12, 18, 16, 16])
    label(ws, last + 2, "Rules", fill=SUB_FILL)
    e = table(ws, pd.DataFrame(RULES, columns=["Event", "When", "Critical when"]), last + 3)
    chk = dk("SELECT p.temp_status, count(*) readings, sum(f.file_flag_differs::INT) differs_from_file FROM dwh.fact_sensor_reading f JOIN dwh.dim_telemetry_profile p USING (telemetry_profile_key) GROUP BY 1 ORDER BY 2 DESC")
    label(ws, e + 2, "Our check against the flag in the file", fill=SUB_FILL)
    e2 = table(ws, chk, e + 3, fmt={"readings": INT})
    label(ws, e2 + 1, "Total")
    for c in (2, 3):
        fcell(ws, e2 + 1, c, f"=SUM({L(c)}{e + 4}:{L(c)}{e2})", INT, True)
    label(ws, e2 + 3, "Try it: type a reading", fill=SUB_FILL)
    for i, (a, v) in enumerate((("Temperature (C)", 9.4), ("Room (Cold / Ambient)", "Cold"))):
        label(ws, e2 + 4 + i, a, bold=False); c = ws.cell(e2 + 4 + i, 2, v); c.font = INPUT_FONT; c.border = BORDER
    label(ws, e2 + 6, "Result")
    lo = f'IF(B{e2 + 5}="Cold",INDEX(B5:B{last},MATCH("Cold*",A5:A{last},0)),INDEX(B5:B{last},MATCH("Ambient*",A5:A{last},0)))'
    hi = lo.replace("(B5:B", "(C5:C")
    fcell(ws, e2 + 6, 2, f'=IF(B{e2 + 4}>{hi},"Too warm by "&TEXT(B{e2 + 4}-{hi},"0.0")&" C",IF(B{e2 + 4}<{lo},"Too cold by "&TEXT({lo}-B{e2 + 4},"0.0")&" C","In range"))', bold=True)
    unfreeze(ws)

    ws = sheet(wb, "Bus_Matrix", "Bus matrix: facts and shared dimensions", w=16)
    dims = ["Date", "Hour", "Medicine", "Warehouse", "Batch", "Carrier", "Device", "StorageZone", "Vehicle", "Plant", "Pharmacy", "Hospital", "Profile (junk)"]
    fx = [("1", "FactPharmacySales", "1010000000111"), ("1", "FactHospitalDemand", "1010000000110"), ("2", "FactInventorySnapshot", "1011100000001"), ("2", "FactInboundDelivery", "1011110001000"), ("2", "FactManufacturingBatch", "1010100001000"),
          ("3", "FactSensorReading", "1101001110001"), ("3", "FactHourlyExposure", "1100001110000"), ("3", "FactExcursionEvent", "1001001110000"), ("3", "FactLotExposure", "1011110000000")]
    table(ws, pd.DataFrame([[p, n] + ["X" if q_ == "1" else "" for q_ in m] for p, n, m in fx], columns=["Phase", "Fact"] + dims), 3, widths=[8, 26] + [12] * 13)
    n0 = 4 + len(fx)
    label(ws, n0, "Used by")
    for j in range(3, 16):
        c = fcell(ws, n0, j, f'=COUNTIF({L(j)}4:{L(j)}{n0 - 1},"X")', "0", True); c.alignment = Alignment(horizontal="center")
        for i in range(4, n0):
            ws.cell(i, j).alignment = Alignment(horizontal="center")
    ws.conditional_formatting.add(f"C4:O{n0 - 1}", CellIsRule(operator="equal", formula=['"X"'], fill=GREEN))

    ws = sheet(wb, "Star_Schema", "Star schema of Phase 3", "Grey line = key; a line to the dashed frame counts for all three facts inside. Orange arrow = source of a fact.", w=8)
    put_img(ws, "trc_star_report.png", "A4", 1050)

    ws = sheet(wb, "Dimensions", "Dimensions", w=7)
    d = [["DimDevice", "new, SCD1", "device_key", "one sensor or logger", "device_type, asset_type, interval_minutes", "dwh.dim_device"], ["DimStorageZone", "new, SCD1", "zone_key", "one room", "zone_type, limits, has_sensor", "dwh.dim_storage_zone"],
         ["DimVehicle", "new, SCD1", "vehicle_key", "carrier x transport mode", "transport_mode, is_refrigerated", "dwh.dim_vehicle"], ["DimTelemetryProfile", "new, junk", "telemetry_profile_key", "one combination of 7 flags", "severity, temp_status, humidity_breach, shock_breach, door_open, quality, late", "dwh.dim_telemetry_profile"],
         ["DimHour", "new, fixed", "hour_key", "one hour of the day", "hour_label, day_part", "dwh.dim_hour"], ["DimDate", "shared", "date_key", "one day", "used as event, start, detected and end date", "dwh.dim_date"], ["DimMedicine", "shared, SCD2", "medicine_key", "one version of a medicine", "gives the limits", "dwh.dim_medicine"],
         ["DimBatch", "shared, SCD1", "batch_key", "one production batch", "plant, release, expiry", "dwh.dim_batch"], ["DimWarehouse", "shared, SCD1", "warehouse_key", "one warehouse", "name, city, capacity", "dwh.dim_warehouse"], ["DimCarrier", "shared, SCD1", "carrier_key", "one carrier", "name", "dwh.dim_carrier"]]
    for x in d:
        key = x[2]
        x += [int(dk(f"SELECT count(*) FROM {x[5]}").iloc[0, 0]), "yes (-1)" if int(dk(f"SELECT count(*) FROM {x[5]} WHERE {key} = -1").iloc[0, 0]) else "no"]
    table(ws, pd.DataFrame(d, columns=["Dimension", "Type", "Key", "One row is", "Main attributes", "Table", "Rows", "Unknown member"]), 3, widths=[22, 16, 24, 28, 62, 28, 10, 16], fmt={"Rows": INT})

    ws = sheet(wb, "Facts", "Facts", w=7)
    fct = [["FactSensorReading", "transaction", "Every row of this fact table is one reading from one sensor.", "temperature_c, humidity_pct, shock_g (not additive); temp_deviation_c", "event year / month (Parquet)", "dwh.fact_sensor_reading"], ["FactHourlyExposure", "aggregate", "Every row of this fact table is one sensor in one hour.", "out_of_range_minutes, degree_hours (additive); min / avg / max", "-", "dwh.fact_hourly_exposure"],
           ["FactExcursionEvent", "accumulating snapshot", "Every row of this fact table is one alarm of one sensor, from start to end.", "duration_hours, degree_hours (additive); peak_value, mean_kinetic_temp_c", "-", "dwh.fact_excursion_event"], ["FactLotExposure", "bridge", "Every row of this fact table is one lot that was affected by one alarm.", "packs_exposed, value_exposed (only additive for different lots)", "-", "dwh.fact_lot_exposure"]]
    for x in fct:
        x.append(int(dk(f"SELECT count(*) FROM {x[5]}").iloc[0, 0]))
    table(ws, pd.DataFrame(fct, columns=["Fact", "Type", "Grain (what one row means)", "Measures", "Partitioned by", "Table", "Rows"]), 3, widths=[22, 22, 72, 70, 28, 28, 12], fmt={"Rows": INT})

    ws = sheet(wb, "Column_Dictionary", "Columns of the Phase-3 tables", w=4)
    cd = dk("""SELECT table_name, column_name, data_type, CASE WHEN column_name LIKE '%\\_key' ESCAPE '\\' THEN 'key' WHEN data_type LIKE 'DECIMAL%' OR data_type IN ('INTEGER','SMALLINT','DOUBLE','BIGINT') THEN 'measure / number' ELSE 'attribute' END AS role
               FROM duckdb_columns() WHERE schema_name = 'dwh' AND table_name IN ('dim_device','dim_storage_zone','dim_vehicle','dim_telemetry_profile','dim_hour','fact_sensor_reading','fact_hourly_exposure','fact_excursion_event','fact_lot_exposure') ORDER BY table_name, column_index""")
    last = table(ws, cd, 3, widths=[28, 30, 20, 20])
    ws.auto_filter.ref = f"A3:D{last}"

    ws = sheet(wb, "ETL_Mapping", "From source to target", w=4)
    table(ws, pd.DataFrame([
        ["07.EventTimestampUTC", "FactSensorReading.event_ts, event_date_key, event_hour_key", "text to timestamp"], ["07.DeviceID", "device_key", "SCD1 lookup; new sensors are added first"], ["07.StorageZoneID", "zone_key", "-1 for a trip"],
        ["07.ShipmentID + 03.CarrierID + 03.TransportMode", "vehicle_key", "vehicle = carrier x transport mode (assumption)"], ["07.TemperatureC and DimMedicine limits", "temp_deviation_c", "degrees above the highest or below the lowest limit, else 0"],
        ["07 flags", "telemetry_profile_key", "7 flags in one junk dimension"], ["our check vs. flag in 07", "file_flag_differs", "true when both do not agree"], ["readings of one sensor and hour", "FactHourlyExposure", "min, avg, max; a reading counts until the next one, at most 180 minutes (room) or 60 minutes (trip)"],
        ["readings in a row outside the limit", "FactExcursionEvent", "one alarm period; ends with the first good reading; stays open if there is none"], ["gap longer than 2 x the normal interval", "FactExcursionEvent 'Sensor silent'", "starts at the last reading"],
        ["alarm in a room + 04 lots of that room on that day", "FactLotExposure", "packs and value of every lot in the room"], ["alarm on a trip + 03 lines of that shipment", "FactLotExposure", "every medicine on the trip, linked to its warehouse lot"],
        ["event + DimMedicine", "FactLotExposure.disposition", "decision rule, see Range_Check"]], columns=["Source", "Target", "Rule"]), 3, widths=[52, 60, 90])

    ws = sheet(wb, "Hourly_Exposure", "Worked example: the warmest trip, hour by hour", "Mean kinetic temperature (MKT) = one temperature that gives the same heat damage as the changing temperature. Constant 10,000 K (83.144 kJ/mol divided by the gas constant).", w=8)
    hot = pg(f"SELECT shipment_id FROM {M}trc_shipment WHERE hours_out_of_range > 0 ORDER BY hours_out_of_range DESC LIMIT 1").iloc[0, 0]
    th = col_num(pg(f"SELECT exposure_hour_ts, min_temperature_c, avg_temperature_c, max_temperature_c, max_allowed_c FROM {M}trc_trip_hour WHERE shipment_id = '{hot}' ORDER BY 1"))
    r0 = 8
    label(ws, 4, f"Trip {hot}", fill=SUB_FILL)
    last = table(ws, th, r0, widths=[24, 18, 18, 18, 16, 20, 22])
    table_head(ws, r0, 6, "outside the limit?"); table_head(ws, r0, 7, "heat term EXP(-10000/K)")
    for i in range(r0 + 1, last + 1):
        fcell(ws, i, 6, f'=IF(D{i}>E{i},"yes","no")'); fcell(ws, i, 7, f"=EXP(-10000/(C{i}+273.15))", "0.00E+00")
    label(ws, 5, "Hours outside"); fcell(ws, 5, 2, f'=COUNTIF(F{r0 + 1}:F{last},"yes")', "0", True); label(ws, 6, "MKT of the trip (C)"); fcell(ws, 6, 2, f"=10000/-LN(AVERAGE(G{r0 + 1}:G{last}))-273.15", "0.0", True)
    label(ws, 5, "Highest (C)", col=4); fcell(ws, 5, 5, f"=MAX(D{r0 + 1}:D{last})", "0.0", True)
    ws.conditional_formatting.add(f"F{r0 + 1}:F{last}", CellIsRule(operator="equal", formula=['"yes"'], fill=RED))
    ch = chart(LineChart(), "Temperature on the trip", "hour", "C")
    ch.add_data(Reference(ws, min_col=4, max_col=5, min_row=r0, max_row=last), titles_from_data=True); ch.set_categories(Reference(ws, min_col=1, min_row=r0 + 1, max_row=last)); ws.add_chart(ch, "I4")
    ws.freeze_panes = f"A{r0 + 1}"

    ws = sheet(wb, "Partitions", "Sensor readings per month", "Parquet files are split by event year and month, so a query for one month reads one small file.", w=6)
    p = dk("""SELECT strftime(event_ts, '%Y-%m') AS month, count(*) readings, count(DISTINCT device_key) sensors, count(*) FILTER (WHERE ingest_mode = 'stream') streamed, count(*) FILTER (WHERE temp_deviation_c > 0) out_of_range FROM dwh.fact_sensor_reading GROUP BY 1 ORDER BY 1""")
    last = table(ws, p, 4, widths=[12, 14, 12, 12, 14, 14], fmt={"readings": INT})
    label(ws, last + 1, "Total")
    for c in (2, 4, 5):
        fcell(ws, last + 1, c, f"=SUM({L(c)}5:{L(c)}{last})", INT, True)
    ch = chart(BarChart(), "Readings per month"); ch.add_data(Reference(ws, min_col=2, min_row=4, max_row=last), titles_from_data=True); ch.set_categories(Reference(ws, min_col=1, min_row=5, max_row=last)); ws.add_chart(ch, "H4")

    ws = sheet(wb, "DQ_Checks", "Quality checks per refresh", w=6)
    dq = pg("""SELECT check_name, target_table, max(failed_rows) FILTER (WHERE refresh_no=0) r0, max(failed_rows) FILTER (WHERE refresh_no=1) r1, max(failed_rows) FILTER (WHERE refresh_no=2) r2
               FROM (SELECT DISTINCT ON (refresh_no, check_name) * FROM ops.dq_results WHERE dag_run_id LIKE 'trc:%%' ORDER BY refresh_no, check_name, dq_id DESC) x GROUP BY 1,2 ORDER BY 2,1""")
    last = table(ws, dq.rename(columns={"r0": "R0 failed rows", "r1": "R1 failed rows", "r2": "R2 failed rows"}), 3, widths=[52, 30, 16, 16, 16, 14])
    table_head(ws, 3, 6, "Result")
    for i in range(4, last + 1):
        fcell(ws, i, 6, f'=IF(SUM(C{i}:E{i})=0,"PASS","LOOK")', bold=True)
    ws.conditional_formatting.add(f"F4:F{last}", CellIsRule(operator="equal", formula=['"PASS"'], fill=GREEN)); ws.conditional_formatting.add(f"F4:F{last}", CellIsRule(operator="equal", formula=['"LOOK"'], fill=AMBER))
    para(ws, last + 2, "The check 'delivery says no excursion, logger shows one' is not a loading error. It is a business finding: the delivery paper of one trip says 'N', but the logger measured too much heat.", cols=6, h=32)

    ws = sheet(wb, "Transform_Log", "Steps of the mart load", w=6)
    tl = col_num(pg("SELECT refresh_no, step, target_table, rows_inserted, rows_updated, duration_sec, logged_at FROM ops.transform_log WHERE dag_run_id LIKE 'trc:%%' AND rows_inserted + coalesce(rows_updated, 0) > 0 OR (dag_run_id LIKE 'trc:%%' AND step LIKE 'watermark%%') ORDER BY transform_id"))
    if tl.empty:
        tl = col_num(pg("SELECT refresh_no, step, target_table, rows_inserted, rows_updated, duration_sec, logged_at FROM ops.transform_log WHERE target_table ~ 'sensor|hourly|excursion|lot_exp|vehicle|device|storage_zone|telemetry' ORDER BY transform_id"))
    last = table(ws, tl, 3, widths=[11, 34, 32, 14, 14, 14, 22], fmt={"rows_inserted": INT, "duration_sec": "0.000"})
    label(ws, last + 1, "Total"); fcell(ws, last + 1, 4, f"=SUM(D4:D{last})", INT, True); fcell(ws, last + 1, 6, f"=SUM(F4:F{last})", "0.0", True)

    ws = sheet(wb, "Storage", "Rows and size per layer", w=6)
    so = col_num(pg("""SELECT layer, object_name, row_count, size_mb FROM ops.storage_snapshot WHERE snapshot_ts = (SELECT max(snapshot_ts) FROM ops.storage_snapshot) AND object_name ~ 'iot|sensor|hourly|excursion|lot_exposure|trc|device|vehicle|storage_zone|telemetry' ORDER BY 1, 4 DESC"""))
    last = table(ws, so, 3, widths=[20, 44, 14, 12, 4, 20, 14], fmt={"row_count": INT, "size_mb": "0.00"})
    for j, h in ((6, "Layer"), (7, "MB")):
        table_head(ws, 3, j, h)
    for i, la in enumerate(sorted(so.layer.unique()), 4):
        fcell(ws, i, 6, la); fcell(ws, i, 7, f"=SUMIF(A$4:A${last},F{i},D$4:D${last})", "0.0", True)

    ws = sheet(wb, "Query_Layer", "Speed of the dashboard queries (milliseconds)", w=6)
    ql = col_num(pg("SELECT widget, query_name, round(avg(duration_ms)::numeric, 2) ms FROM ops.query_log WHERE widget LIKE 'TRC%%' AND status = 'SUCCESS' GROUP BY 1,2")).pivot_table(index="widget", columns="query_name", values="ms").reset_index()[["widget", "raw", "agg", "pg"]]
    last = table(ws, ql.rename(columns={"raw": "star join (DuckDB)", "agg": "result table (DuckDB)", "pg": "Postgres (Grafana)"}), 3, widths=[48, 20, 22, 20, 24, 18])
    table_head(ws, 3, 5, "result table is x times faster"); table_head(ws, 3, 6, "Postgres < 100 ms?")
    for i in range(4, last + 1):
        fcell(ws, i, 5, f"=B{i}/C{i}", "0.0", True); fcell(ws, i, 6, f'=IF(D{i}<100,"yes","no")', bold=True)
    ch = chart(BarChart(), "Average time per query", yt="ms"); ch.type = "bar"; ch.add_data(Reference(ws, min_col=2, max_col=4, min_row=3, max_row=last), titles_from_data=True); ch.set_categories(Reference(ws, min_col=1, min_row=4, max_row=last)); ws.add_chart(ch, f"A{last + 3}")

    ws = sheet(wb, "DE_Dashboard", "Dashboard 19: Phase-3 pipeline (real screenshot after R2)", w=10)
    put_img(ws, "gf_trc_de.png", "A3", 1100)
    ws = sheet(wb, "Assumptions", "Assumptions and why", w=3)
    table(ws, pd.DataFrame(ASSUMPTIONS, columns=["Assumption", "Why", "Effect on the results"]), 3, widths=[70, 70, 60])
    wb.save(ROOT / "docs" / "Phase.3.DWH.Excel.xlsx")
    print("DWH workbook", len(wb.sheetnames), "sheets")


def table_head(ws, r, c, text):
    x = ws.cell(r, c, text)
    x.font, x.fill, x.border, x.alignment = Font(name=F, size=10, bold=True), HEAD_FILL, BORDER, Alignment(wrap_text=True, vertical="center")


b7 = next(p.name for p in SRC.glob("07_*.csv"))
SCENARIOS = [
    ["R1 (Q1-2026)", "Cooling failure in a room of WH006 with stock (21 hours)", "Critical alarm, and lots on the QA list", "Dashboards 15, 16; Power BI pages 1, 2"],
    ["R1 (Q1-2026)", "Refrigerated truck of SecureCold loses its cooling on one insulin trip; the delivery paper says 'no excursion'", "Warm trip that is missing on paper", "Dashboards 16, 18; Power BI page 2"],
    ["R2 (Q2-2026)", "Heat wave: the air conditioning at WH004 is too weak for 6 days", "Many alarms in the ambient rooms of WH004", "Dashboards 15, 16; Power BI pages 1, 2"],
    ["R2 (Q2-2026)", "One sensor above stored stock sends nothing for 4 days", "'Sensor silent' event, and lots without evidence", "Dashboards 16, 19"]]
RULES = [["Temperature", "one or more readings in a row outside the limits", "3 C or more outside, or 6 hours or longer"], ["Humidity", "reading above the limit of the room", "-"], ["Shock", "more than 2.5 g on a trip", "more than 3.5 g"], ["Sensor silent", "no reading for more than 2 x the normal interval", "-"],
         ["Decision: Hold for QA", "MKT above the limit, or 6 h or longer, or 5 C or more outside (ambient: above 30 or below 10 C), or a cold product with a critical alarm", ""], ["Decision: Release with a note", "all other temperature alarms", ""],
         ["Decision: Inspect on arrival", "trip with a hard shock", ""], ["Decision: Inspect the packaging", "humidity too high for 6 hours or longer", ""], ["Decision: No evidence, check", "sensor was silent while stock was in the room", ""]]
ASSUMPTIONS = [
    ["A vehicle is one carrier x transport mode.", "The files have no truck or plane number.", "Heat maps for vehicles show carrier and mode, not single trucks."], ["The temperature limits come from DimMedicine (2-8 C or 15-25 C).", "The medicine decides what is safe. The limits inside file 07 are only used when no medicine is known.", "Our check agrees with the flag in file 07 for every reading."],
    ["A reading counts until the next one, at most 180 minutes in a room and 60 minutes on a trip.", "That is the normal time between two readings.", "Hours outside the range are estimates in steps of 3 hours for rooms."], ["Critical = 3 C or more outside, or 6 hours or longer. Hard shock = more than 3.5 g.", "The plan gives no numbers. Common practice in cold-chain work.", "Can be changed in one place; see Try_Limits in the BI workbook."],
    ["MKT is calculated over 24 hours (cold room), 30 days (ambient) or the whole trip.", "Follows the idea of USP <1079>.", "Our list is a proposal. QA must decide with the stability data of the producer."], ["Air freight was not needed when the stock lasted longer than the road trip plus 7 days.", "A truck would have arrived in time.", "The saving is calculated. It has not been observed."],
    ["The OTIF target is 95 %.", "The plan gives no target; 95 % is a common contract value.", "All carriers are below the target."], ["The new quarters copy the pattern of the same quarter of 2025.", "Keeps season and quantities realistic.", "12-month OTIF hardly moves between refreshes; real carriers would vary more."],
    ["Four events were added on purpose (sheet Generator).", "To test whether the dashboards find them.", "They are not real events."], ["File 05 is only a sample of the packs that left the warehouses.", f"Only {K.packs_traced_to_pharmacy_pct:.1f} % of the shipped packs appear there.", "The last step of the trace, from warehouse to pharmacy, is not complete."],
    ["Rooms are known from the zone ids in files 04 and 07.", "There is no master list of rooms.", "A room without stock and without a sensor is not visible."]]


# ===================================================================================== BI workbook
def bi_workbook():
    wb = openpyxl.Workbook()
    readme(wb, "Phase.3.BI.Excel - Traceability & IoT Telemetry (business side)",
           "Can we prove that every pack stayed at the right temperature? This workbook shows the problem, the lots to block, the sensors to move, and the carriers to talk to.", [
        ("Drilldown_Story", "The story in 5 steps, from the whole network to one lot"), ("Problem_Solution", "Each problem: size, cause, action, expected effect"), ("KPI_Results", "Key figures, calculated again with Excel formulas"), ("KPI_Definitions", "How each figure is calculated"),
        ("Block_List", "Lots that QA must block, or check for a recall"), ("Try_Limits", "Change the limits and see how many alarms become critical (live formulas)"), ("Sensor_Coverage", "Stock with and without a sensor, per warehouse (live formulas)"), ("Sensor_Plan", "Which idle sensor goes to which room"),
        ("Alarms_Monthly", "Alarms per month: with stock, and in empty rooms"), ("Heatmap_Temperature", "Hours outside the limits, per room and month"), ("Heatmap_Humidity", "Worst humidity as % of the limit, per room and month"), ("Warm_Trips", "Trips with too much heat, and what the paper says"),
        ("Lot_Passport", "Every lot in stock: plant, trip, room, evidence"), ("Carrier_Scorecard", "OTIF, freight and shocks per carrier (live formulas on the delivery lines)"), ("Carrier_Quarter", "OTIF and freight per quarter"), ("Air_Freight", "Air lines of the last 12 months: needed or not?"),
        ("Refresh_Evidence", "What changed with each refresh, and what it means"), ("Scenario_Tests", "Did the dashboards find the events we put in?"), ("PowerBI_Model", "Tables, relations and measures of the Power BI file"), ("Dashboards", "Each dashboard: question, reader, story"), ("Dashboard_Images", "Real screenshots"),
        ("Insights_Decisions", "What we learned and what to decide"), ("Data_Deliveries", "Delivery lines used by the scorecard formulas"), ("Data_Alarms", "Alarms used by Try_Limits")],
           ["Bold cells are live Excel formulas. Blue cells are inputs you can change.", "'With stock' = medicine was in the room when the alarm happened. An alarm in an empty room harms no product."])
    hold = pgn(f"""SELECT warehouse_lot_id lot, generic_name medicine, warehouse_name warehouse, exposure_stage exposed, last_event_ts last_event, hours_out_of_range hours_out, peak_c worst_c, mean_kinetic_temp_c mkt_c,
                   packs_on_hand on_shelf, value_on_hand_usd shelf_usd, packs_shipped_after sent_after, value_exposed_usd exposed_usd, action FROM {M}trc_hold_list ORDER BY packs_on_hand > 0, value_exposed_usd DESC""")
    zs = pgn(f"SELECT warehouse_id, warehouse_name, storage_zone_id, zone_type, has_sensor, lots_now, value_now_usd, zone_status FROM {M}trc_zone_status ORDER BY 1, 7 DESC")
    plan = pgn(f"SELECT priority, device_id sensor, from_zone, to_zone, to_warehouse, zone_type, lots_now lots, value_now_usd stock_usd FROM {M}trc_sensor_plan ORDER BY 1")
    dl = pgn(f"SELECT d.*, c.carrier_name FROM {M}trc_delivery_line d JOIN (SELECT DISTINCT carrier_id, carrier_name FROM {M}trc_carrier_scorecard) c USING (carrier_id) ORDER BY dispatch_date, shipment_id")
    air = pgn(f"SELECT dispatch_date, shipment_id, generic_name medicine, warehouse_name warehouse, packs, air_freight_usd, road_freight_usd, extra_cost_usd, road_days, cover_days_at_dispatch stock_days, verdict FROM {M}trc_air_review ORDER BY 1 DESC")
    trips = pgn(f"SELECT shipment_id, carrier_name, transport_mode, warehouse_name, dispatch_date, max_c, max_allowed_c, mean_kinetic_temp_c mkt_c, hours_out_of_range hours_out, excursion_flag_on_paper on_paper, trip_result FROM {M}trc_shipment WHERE hours_out_of_range > 0 ORDER BY 9 DESC")
    ev = pgn(f"SELECT event_key, event_type, place, start_ts, warehouse_id, coalesce(storage_zone_id, shipment_id) room_or_trip, duration_hours, peak_deviation, lots_exposed, value_exposed_usd, stock_at_risk, severity, disposition FROM {M}trc_events WHERE event_type = 'Temperature' ORDER BY start_ts DESC")
    ov = STATE
    t0, t1, t2 = (ov.loc[i] for i in (0, 1, 2))
    wt = trips.iloc[0]
    wlot = pgn(f"SELECT warehouse_lot_id, generic_name, packs_exposed, value_exposed_usd, packs_shipped_after FROM {M}trc_lot_exposure WHERE shipment_id = '{wt.shipment_id}' AND event_type = 'Temperature' LIMIT 1").iloc[0]

    ws = sheet(wb, "Drilldown_Story", "The story: from the whole network to one lot", w=5)
    cs = pgn(f"SELECT * FROM {M}trc_carrier_scorecard WHERE period = 'Last 12 months' ORDER BY otif_pct")
    story = [
        [1, "Network", "Can we prove that the stock was kept at the right temperature?", f"No. Only {K.stock_watched_pct:.1f} % of the stock value (${K.stock_value_usd:,.0f}) lies in a room with a sensor. {int(K.idle_sensors)} of {int(K.fixed_sensors)} sensors watch cold rooms that never held stock.", "Dashboard 15 / Power BI page 1"],
        [2, "Alarms", "Are the alarms useful?", f"Only {int(K.temperature_alarms_with_stock_90d)} of the {int(K.temperature_alarms_90d)} temperature alarms of the last 90 days happened while stock was in the room. The rest came from empty rooms.", "Dashboard 15, chart 4"],
        [3, "Rooms", "Where and when was it too warm?", "The heat map shows the cooling failure at WH006 (Q1-2026) and the heat wave at WH004 (June 2026).", "Dashboard 16 / Power BI page 2"],
        [4, "Lots", "Which lots are affected?", f"{int(K.hold_lots)} lots on the shelf (${K.hold_value_usd:,.0f}) must be blocked. {int(K.recall_lots)} more lot(s) already left the warehouse (${K.recall_value_usd:,.0f}): check a recall.", "Sheet Block_List"],
        [5, "One lot", f"What happened to lot {wlot.warehouse_lot_id}?", f"{wlot.generic_name}, ${wlot.value_exposed_usd:,.0f}. The trip {wt.shipment_id} with {wt.carrier_name} was too warm for {wt.hours_out:.0f} hours, up to {wt.max_c:.1f} C (limit {wt.max_allowed_c:.0f} C). The delivery paper says '{wt.on_paper}'. All {wlot.packs_shipped_after:,.0f} packs were sent out.", "Dashboard 18, lot passport"]]
    table(ws, pd.DataFrame(story, columns=["Step", "Level", "Question", "Answer", "Where"]), 3, widths=[7, 12, 46, 110, 34])

    ws = sheet(wb, "Problem_Solution", "Problem, cause, action, effect", w=5)
    table(ws, pd.DataFrame([
        ["No proof of temperature", f"{100 - K.stock_watched_pct:.1f} % of the stock value is not watched", f"Sensors hang in the wrong rooms: {int(K.idle_sensors)} watch rooms that never held stock", f"Move the {len(plan)} idle sensors (sheet Sensor_Plan). No new sensor is needed.", f"Watched stock rises from {K.stock_watched_pct:.1f} % to {K.stock_watched_after_plan_pct:.1f} %"],
        ["Heat damage is not noticed", f"{int(K.hold_lots)} lots (${K.hold_value_usd:,.0f}) are still for sale after an alarm", "Nobody links the alarm to the lots in the room", "Block the lots on the list. QA decides.", "No doubtful pack leaves the warehouse"],
        ["Paper and logger do not agree", f"{int(K.excursions_not_reported)} warm trip was reported as 'no excursion'", "The flag on the paper is filled in by hand", "Read the logger on arrival, before the goods are booked in", "Warm trips are found on the first day"],
        ["Deliveries are late or incomplete", f"OTIF {K.otif_pct_12m:.1f} % (target 95 %). Lowest: {cs.iloc[0].carrier_name} {cs.iloc[0].otif_pct:.1f} %", "Late arrivals and short deliveries, see the scorecard", "Talk to the two lowest carriers; agree on a target in the contract", "Each point of OTIF is about " + f"{cs.lines.sum() / 100:.0f} lines per year"],
        ["Air freight without need", f"{int(K.air_lines_avoidable_12m)} of {int(K.air_lines_12m)} air lines in 12 months", "The stock would have lasted until a truck arrived", "Check the days of stock before booking a plane", f"Up to ${K.air_extra_cost_12m_usd:,.0f} per year (calculated)"]],
        columns=["Problem", "How big", "Cause", "Action", "Expected effect"]), 3, widths=[30, 50, 50, 56, 50])

    # data sheets first, the formulas point to them
    dd = wb.create_sheet("Data_Deliveries"); title(dd, "Delivery lines (03) used by the scorecard", width=10)
    dcols = ["dispatch_date", "shipment_id", "carrier_name", "transport_mode", "warehouse_id", "packs", "freight_usd", "pack_miles", "otif", "on_time", "in_full"]
    d2 = dl[dcols].copy(); d2["dispatch_date"] = pd.to_datetime(d2.dispatch_date)
    for c in ("otif", "on_time", "in_full"):
        d2[c] = d2[c].astype(int)
    dn = table(dd, d2.assign(dispatch_date=d2.dispatch_date.dt.strftime("%Y-%m-%d")), 3, widths=[14, 20, 30, 20, 13, 12, 13, 15, 8, 10, 8])
    for i in range(4, dn + 1):
        c = dd.cell(i, 1); c.value = d2.dispatch_date.iloc[i - 4].to_pydatetime(); c.number_format = "yyyy-mm-dd"
    D = lambda c: f"Data_Deliveries!${c}$4:${c}${dn}"  # noqa: E731
    da = wb.create_sheet("Data_Alarms"); title(da, "Temperature alarms used by Try_Limits", width=10)
    e2 = ev.assign(stock_at_risk=ev.stock_at_risk.astype(int))
    an = table(da, e2, 3, widths=[11, 14, 12, 20, 13, 22, 14, 14, 13, 16, 13, 12, 26])
    A = lambda c: f"Data_Alarms!${c}$4:${c}${an}"  # noqa: E731

    ws = sheet(wb, "Sensor_Coverage", "Stock with and without a sensor (last day)", w=8)
    zn = table(ws, zs.assign(has_sensor=zs.has_sensor.map({True: "yes", False: "no"})), 14, widths=[13, 32, 20, 22, 14, 14, 16, 34], fmt={"value_now_usd": USD})
    for j, h in enumerate(("Warehouse", "Name", "Stock value", "With sensor", "Without sensor", "Watched %"), 1):
        table_head(ws, 4, j, h)
    whs = zs[["warehouse_id", "warehouse_name"]].drop_duplicates().values
    for i, (a, b) in enumerate(whs, 5):
        fcell(ws, i, 1, a); fcell(ws, i, 2, b); fcell(ws, i, 3, f"=SUMIFS(G$15:G${zn},A$15:A${zn},A{i})", USD); fcell(ws, i, 4, f'=SUMIFS(G$15:G${zn},A$15:A${zn},A{i},E$15:E${zn},"yes")', USD); fcell(ws, i, 5, f"=C{i}-D{i}", USD); fcell(ws, i, 6, f"=IFERROR(D{i}/C{i},0)", PCT, True)
    tot = 5 + len(whs)
    fcell(ws, tot, 1, "All", bold=True)
    for c in "CDE":
        fcell(ws, tot, "ABCDE".index(c) + 1, f"=SUM({c}5:{c}{tot - 1})", USD, True)
    fcell(ws, tot, 6, f"=D{tot}/C{tot}", PCT, True)
    ch = chart(BarChart(), "Stock value with and without a sensor"); ch.type, ch.grouping, ch.overlap = "bar", "stacked", 100
    ch.add_data(Reference(ws, min_col=4, max_col=5, min_row=4, max_row=tot - 1), titles_from_data=True); ch.set_categories(Reference(ws, min_col=2, min_row=5, max_row=tot - 1))
    ch.series[0].graphicalProperties.solidFill, ch.series[1].graphicalProperties.solidFill = "00A389", "D9042B"; ws.add_chart(ch, "J3")
    unfreeze(ws)
    cover = f"Sensor_Coverage!F{tot}"

    ws = sheet(wb, "Sensor_Plan", "Move these idle sensors", "Cold rooms with stock first, then the rooms with the highest stock value. The sensors now hang in cold rooms that never held stock.", w=9)
    pn = table(ws, plan, 4, widths=[9, 22, 16, 16, 30, 22, 8, 14, 18, 16], fmt={"stock_usd": USD})
    table_head(ws, 4, 9, "stock added so far"); table_head(ws, 4, 10, "watched % after")
    for i in range(5, pn + 1):
        fcell(ws, i, 9, f"=SUM(H$5:H{i})", USD); fcell(ws, i, 10, f"=(Sensor_Coverage!D{tot}+I{i})/Sensor_Coverage!C{tot}", PCT, True)
    ch = chart(LineChart(), "Watched stock after each move", "sensor"); ch.add_data(Reference(ws, min_col=10, min_row=4, max_row=pn), titles_from_data=True); ch.set_categories(Reference(ws, min_col=1, min_row=5, max_row=pn)); ch.y_axis.number_format = "0%"; ws.add_chart(ch, f"A{pn + 3}")

    ws = sheet(wb, "Block_List", "Lots for QA", "Block = stock is still on the shelf. Recall check = all packs already left the warehouse (exposed in the last 90 days).", w=13)
    hn = table(ws, hold, 4, widths=[28, 26, 32, 14, 20, 10, 9, 9, 10, 13, 11, 14, 32], fmt={"shelf_usd": USD, "exposed_usd": USD, "on_shelf": INT, "sent_after": INT})
    ws.conditional_formatting.add(f"M5:M{hn}", FormulaRule(formula=["LEFT($M5,6)=\"Recall\""], fill=RED)); ws.conditional_formatting.add(f"M5:M{hn}", FormulaRule(formula=["LEFT($M5,5)=\"Block\""], fill=AMBER))
    for i, (a, f_, fm) in enumerate((("Lots to block", f'=COUNTIF(I5:I{hn},">0")', "0"), ("Value on the shelf", f"=SUM(J5:J{hn})", USD), ("Lots to check for a recall", f'=COUNTIF(I5:I{hn},0)', "0"), ("Value sent out", f'=SUMIF(I5:I{hn},0,L5:L{hn})', USD)), hn + 2):
        label(ws, i, a); fcell(ws, i, 2, f_, fm, True)

    ws = sheet(wb, "Try_Limits", "Try other limits", "Change the blue cells. The counts use the alarms in sheet Data_Alarms.", w=5)
    for i, (a, v) in enumerate((("Critical when degrees outside the limit are at least", 3), ("... or when it lasts at least (hours)", 6)), 4):
        label(ws, i, a, bold=False); c = ws.cell(i, 2, v); c.font = INPUT_FONT; c.border = BORDER
    for j, h in enumerate(("Result", "All alarms", "Only with stock in the room"), 1):
        table_head(ws, 7, j, h)
    crit = f"(({A('H')}>=$B$4)+({A('G')}>=$B$5)>0)"
    for i, (a, x, y) in enumerate((("Temperature alarms (rooms and trips)", f"=COUNTA({A('A')})", f"=SUM({A('K')})"), ("Critical with your limits", f"=SUMPRODUCT(--{crit})", f"=SUMPRODUCT({crit}*{A('K')})"), ("Critical in the mart (3 C / 6 h)", f'=COUNTIF({A("L")},"Critical")', f'=COUNTIFS({A("L")},"Critical",{A("K")},1)')), 8):
        fcell(ws, i, 1, a); fcell(ws, i, 2, x, INT, True); fcell(ws, i, 3, y, INT, True)
    fcell(ws, 11, 1, "Critical share"); fcell(ws, 11, 2, "=B9/B8", PCT, True); fcell(ws, 11, 3, "=C9/C8", PCT, True)
    widths(ws, [52, 18, 28, 12, 12])

    ws = sheet(wb, "Alarms_Monthly", "Temperature alarms per month", w=6)
    am = pgn(f"SELECT to_char(month_start_date, 'YYYY-MM') AS month, sum(alarms_with_stock) with_stock, sum(alarms - alarms_with_stock) empty_room, sum(critical) critical, sum(hours) hours FROM {M}trc_alarm_monthly WHERE event_type = 'Temperature' GROUP BY 1 ORDER BY 1")
    mn = table(ws, am, 3, widths=[12, 14, 14, 12, 12, 16])
    table_head(ws, 3, 6, "share with stock")
    for i in range(4, mn + 1):
        fcell(ws, i, 6, f"=IFERROR(B{i}/(B{i}+C{i}),0)", "0%")
    label(ws, mn + 1, "Total")
    for c in "BCDE":
        fcell(ws, mn + 1, "ABCDE".index(c) + 1, f"=SUM({c}4:{c}{mn})", INT, True)
    fcell(ws, mn + 1, 6, f"=B{mn + 1}/(B{mn + 1}+C{mn + 1})", "0%", True)
    ch = chart(BarChart(), "Alarms with stock (red) and in empty rooms (grey)", w=30); ch.grouping, ch.overlap = "stacked", 100
    ch.add_data(Reference(ws, min_col=2, max_col=3, min_row=3, max_row=mn), titles_from_data=True); ch.set_categories(Reference(ws, min_col=1, min_row=4, max_row=mn))
    ch.series[0].graphicalProperties.solidFill, ch.series[1].graphicalProperties.solidFill = "E8730C", "7683F4"; ws.add_chart(ch, "H3")

    for nm, col, agg, head, sub, cols, fm in (("Heatmap_Temperature", "hours_out_of_range", "sum", "Hours outside the temperature limits", "White = none, orange = warning, red = 24 hours or more in the month", ("FFFFFF", "FF9F45", "D9042B", 0, 12, 24), "0"),
                                              ("Heatmap_Humidity", "humidity_of_limit_pct", "max", "Worst humidity as % of the limit of the room", "100 = limit reached (65 % or 75 %, depending on the medicine)", ("FFFFFF", "FFE0BD", "E8730C", 97, 103, 112), "0")):
        ws = sheet(wb, nm, head, sub, w=12)
        h = pgn(f"SELECT storage_zone_id room, to_char(day::date, 'YYYY-MM') m, {agg}({col}) v FROM {M}trc_zone_day WHERE day >= '2025-01-01' GROUP BY 1,2").pivot_table(index="room", columns="m", values="v").reset_index()
        n = table(ws, h, 4, widths=[18] + [9] * 18)
        a, b, c, v1, v2, v3 = cols
        rg = f"B5:{L(len(h.columns))}{n}"
        ws.conditional_formatting.add(rg, ColorScaleRule(start_type="num", start_value=v1, start_color=a, mid_type="num", mid_value=v2, mid_color=b, end_type="num", end_value=v3, end_color=c))
        for row in ws[rg]:
            for x in row:
                x.number_format, x.alignment = fm, Alignment(horizontal="center")
        k_ = len(h.columns) + 1
        table_head(ws, 4, k_, "total" if agg == "sum" else "worst")
        for i in range(5, n + 1):
            fcell(ws, i, k_, f"={'SUM' if agg == 'sum' else 'MAX'}(B{i}:{L(k_ - 1)}{i})", "0", True)
        ws.freeze_panes = "B5"

    ws = sheet(wb, "Warm_Trips", "Trips outside the temperature range", "All trips with a logger were checked. 'on_paper' is the flag in the delivery file.", w=11)
    n = table(ws, trips, 4, widths=[18, 26, 18, 30, 14, 9, 14, 9, 10, 10, 26])
    label(ws, n + 2, "Trips with a logger"); fcell(ws, n + 2, 2, int(K.shipments_monitored), INT, True); label(ws, n + 3, "Warm but not reported"); fcell(ws, n + 3, 2, f'=COUNTIF(J5:J{n},"N")', "0", True)
    ws = sheet(wb, "Lot_Passport", "Passport of the lots that are in stock", "covered % = share of days in stock with a temperature reading. Dashboard 18 shows the full passport of any lot.", w=12)
    lp = pgn(f"""SELECT warehouse_lot_id lot, generic_name medicine, storage_condition, production_batch_id batch, plant_id plant, shipment_id trip, carrier_name carrier, trip_result, warehouse_id wh, storage_zone_id room,
                 days_in_stock, days_with_readings, packs_on_hand, value_on_hand_usd, evidence FROM {M}trc_lot_passport WHERE packs_on_hand > 0 ORDER BY value_on_hand_usd DESC""")
    n = table(ws, lp, 4, widths=[16, 26, 32, 18, 12, 18, 26, 22, 9, 16, 12, 14, 12, 14, 36, 12], fmt={"value_on_hand_usd": USD, "packs_on_hand": INT})
    table_head(ws, 4, 16, "covered %")
    for i in range(5, n + 1):
        fcell(ws, i, 16, f"=IFERROR(L{i}/K{i},0)", "0%")
    ws.conditional_formatting.add(f"P5:P{n}", ColorScaleRule(start_type="num", start_value=0, start_color="F8CBAD", end_type="num", end_value=1, end_color="C6EFCE")); ws.auto_filter.ref = f"A4:P{n}"

    ws = sheet(wb, "Carrier_Scorecard", "Carriers, last 12 months", "Change the blue dates to see another period. All figures are formulas over sheet Data_Deliveries.", w=12)
    end = pd.Timestamp(str(K.data_as_of)[:10]); beg = end - pd.Timedelta(days=364)
    for i, (a, v) in enumerate((("From", beg), ("To", end)), 4):
        label(ws, i, a, bold=False); c = ws.cell(i, 2, v.to_pydatetime()); c.number_format, c.font, c.border = "yyyy-mm-dd", INPUT_FONT, BORDER
    label(ws, 6, "OTIF target", bold=False); c = ws.cell(6, 2, .95); c.number_format, c.font, c.border = "0%", INPUT_FONT, BORDER
    for j, h in enumerate(("Carrier", "Mode", "Lines", "OTIF", "On time", "In full", "Packs", "Freight", "Freight per pack", "Freight per 1,000 pack-miles", "Freight per good pack", "Reaches the target?"), 1):
        table_head(ws, 8, j, h)
    cm = dl.groupby(["carrier_name", "transport_mode"]).size().reset_index()[["carrier_name", "transport_mode"]].values
    per = f'{D("A")},">="&$B$4,{D("A")},"<="&$B$5'
    for i, (a, b) in enumerate(cm, 9):
        ky = f'{D("C")},$A{i},{D("D")},$B{i},{per}'
        fcell(ws, i, 1, a); fcell(ws, i, 2, b); fcell(ws, i, 3, f"=COUNTIFS({ky})", INT)
        for c, s_ in ((4, "I"), (5, "J"), (6, "K")):
            fcell(ws, i, c, f"=IFERROR(SUMIFS({D(s_)},{ky})/C{i},0)", PCT, c == 4)
        fcell(ws, i, 7, f"=SUMIFS({D('F')},{ky})", INT); fcell(ws, i, 8, f"=SUMIFS({D('G')},{ky})", USD); fcell(ws, i, 9, f"=IFERROR(H{i}/G{i},0)", "$0.000"); fcell(ws, i, 10, f"=IFERROR(H{i}/SUMIFS({D('H')},{ky})*1000,0)", "$0.000", True)
        fcell(ws, i, 11, f"=IFERROR(H{i}/SUMIFS({D('F')},{ky},{D('I')},1),0)", "$0.000"); fcell(ws, i, 12, f'=IF(D{i}>=$B$6,"yes","no")', bold=True)
    e = 9 + len(cm)
    fcell(ws, e, 1, "All carriers", bold=True); fcell(ws, e, 3, f"=SUM(C9:C{e - 1})", INT, True); fcell(ws, e, 4, f"=SUMIFS({D('I')},{per})/C{e}", PCT, True); fcell(ws, e, 5, f"=SUMIFS({D('J')},{per})/C{e}", PCT, True); fcell(ws, e, 6, f"=SUMIFS({D('K')},{per})/C{e}", PCT, True)
    fcell(ws, e, 7, f"=SUM(G9:G{e - 1})", INT, True); fcell(ws, e, 8, f"=SUM(H9:H{e - 1})", USD, True)
    ws.conditional_formatting.add(f"L9:L{e - 1}", CellIsRule(operator="equal", formula=['"no"'], fill=AMBER)); ws.conditional_formatting.add(f"L9:L{e - 1}", CellIsRule(operator="equal", formula=['"yes"'], fill=GREEN))
    ch = chart(BarChart(), "OTIF by carrier"); ch.type = "bar"; ch.legend = None; ch.add_data(Reference(ws, min_col=4, min_row=8, max_row=e - 1), titles_from_data=True); ch.set_categories(Reference(ws, min_col=1, min_row=9, max_row=e - 1)); ch.y_axis.number_format = "0%"; ch.y_axis.scaling.min = 0; one_colour(ch); ws.add_chart(ch, f"A{e + 3}")
    ch = chart(BarChart(), "Freight per 1,000 pack-miles"); ch.type = "bar"; ch.legend = None; ch.add_data(Reference(ws, min_col=10, min_row=8, max_row=e - 1), titles_from_data=True); ch.set_categories(Reference(ws, min_col=1, min_row=9, max_row=e - 1)); ch.y_axis.scaling.min = 0; one_colour(ch); ws.add_chart(ch, f"H{e + 3}")
    widths(ws, [30, 20, 9, 10, 10, 10, 13, 13, 12, 16, 14, 14]); unfreeze(ws)
    otif_cell, fr_cell = f"Carrier_Scorecard!D{e}", f"Carrier_Scorecard!H{e}"

    ws = sheet(wb, "Carrier_Quarter", "OTIF and freight per quarter", w=8)
    cq = pgn(f"SELECT quarter_start, carrier_name, otif_pct FROM {M}trc_carrier_quarter").pivot_table(index="quarter_start", columns="carrier_name", values="otif_pct").reset_index()
    cq["quarter_start"] = pd.PeriodIndex(pd.to_datetime(cq.quarter_start), freq="Q").astype(str)
    n = table(ws, cq.rename(columns={"quarter_start": "quarter"}), 3, widths=[12] + [26] * 5)
    label(ws, n + 1, "Average")
    for j in range(2, 7):
        fcell(ws, n + 1, j, f"=AVERAGE({L(j)}4:{L(j)}{n})", "0.0", True)
    ch = chart(LineChart(), "OTIF per quarter (%)", w=28); ch.add_data(Reference(ws, min_col=2, max_col=6, min_row=3, max_row=n), titles_from_data=True); ch.set_categories(Reference(ws, min_col=1, min_row=4, max_row=n)); ch.y_axis.scaling.min = 70; ws.add_chart(ch, f"A{n + 4}")

    ws = sheet(wb, "Air_Freight", "Air freight of the last 12 months", "Not needed = the stock in the warehouse would have lasted longer than the road trip plus the safety days (blue cell).", w=13)
    a12 = air[pd.to_datetime(air.dispatch_date) > end - pd.Timedelta(days=365)].drop(columns="verdict")
    label(ws, 4, "Safety days", bold=False); c = ws.cell(4, 2, 7); c.font, c.border = INPUT_FONT, BORDER
    n = table(ws, a12, 8, widths=[14, 18, 28, 32, 10, 14, 14, 14, 10, 12, 22], fmt={"packs": INT, "air_freight_usd": USD, "road_freight_usd": USD, "extra_cost_usd": USD})
    table_head(ws, 8, 11, "verdict (formula)")
    for i in range(9, n + 1):
        fcell(ws, i, 11, f'=IF(J{i}>I{i}+$B$4,"Road was fast enough","Air was needed")')
    label(ws, 5, "Lines not needed"); fcell(ws, 5, 2, f'=COUNTIF(K9:K{n},"Road*")', "0", True); label(ws, 6, "Extra cost not needed"); fcell(ws, 6, 2, f'=SUMIF(K9:K{n},"Road*",H9:H{n})', USD, True)
    ws.conditional_formatting.add(f"K9:K{n}", FormulaRule(formula=['LEFT($K9,4)="Road"'], fill=AMBER)); ws.freeze_panes = "A9"

    ws = wb.create_sheet("KPI_Results", 3); title(ws, "Key figures, calculated twice", "Left: value from the mart (dashboards). Right: the same figure from an Excel formula. Both must agree.", width=5)
    for j, h in enumerate(("Key figure", "Mart", "Excel formula", "Equal?", "Meaning"), 1):
        table_head(ws, 4, j, h)
    kp = [("Stock watched by a sensor", K.stock_watched_pct / 100, "=" + cover, PCT, .001, "Share of the stock value in a room with a sensor"), ("Watched after moving the sensors", K.stock_watched_after_plan_pct / 100, f"=Sensor_Plan!J{pn}", PCT, .001, "Same share after the plan"),
          ("Lots to block", K.hold_lots, f"=Block_List!B{hn + 2}", "0", 0, "Lots on the shelf after a serious alarm"), ("Value to block", K.hold_value_usd, f"=Block_List!B{hn + 3}", USD, 1, "Stock value of these lots"), ("Lots to check for a recall", K.recall_lots, f"=Block_List!B{hn + 4}", "0", 0, "All packs already left"),
          ("Temperature alarms in rooms", K.temperature_alarms, f'=COUNTIF({A("C")},"Warehouse")', INT, 0, "All alarm periods in rooms since 2023 (trips are counted separately)"), ("OTIF, 12 months", K.otif_pct_12m / 100, "=" + otif_cell, PCT, .001, "On time and in full"), ("Freight, 12 months", t2.freight_12m_usd, "=" + fr_cell, USD, 5, "Cost of all inbound trips"),
          ("Air lines not needed", K.air_lines_avoidable_12m, "=Air_Freight!B5", "0", 0, "Truck would have been fast enough"), ("Air cost not needed", K.air_extra_cost_12m_usd, "=Air_Freight!B6", USD, 5, "Air minus road cost of these lines"), ("Warm trips not reported", K.excursions_not_reported, f"=Warm_Trips!B{trip_n(trips)}", "0", 0, "Logger too warm, paper says N")]
    for i, (a, v, f_, fm, tol, mean) in enumerate(kp, 5):
        fcell(ws, i, 1, a); fcell(ws, i, 2, float(v), fm); fcell(ws, i, 3, f_, fm, True); fcell(ws, i, 4, f'=IF(ABS(B{i}-C{i})<={tol},"yes","NO")', bold=True); fcell(ws, i, 5, mean)
    ws.conditional_formatting.add(f"D5:D{4 + len(kp)}", CellIsRule(operator="equal", formula=['"yes"'], fill=GREEN)); ws.conditional_formatting.add(f"D5:D{4 + len(kp)}", CellIsRule(operator="equal", formula=['"NO"'], fill=RED))
    widths(ws, [36, 16, 16, 10, 52])

    ws = wb.create_sheet("KPI_Definitions", 4); title(ws, "How each figure is calculated", width=4)
    table(ws, pd.DataFrame([["Stock watched %", "stock value in rooms with a sensor / stock value of all rooms, last day", "95 % or more", "Quality manager"], ["Alarm with stock", "temperature alarm while at least one lot was in the room", "0", "Warehouse manager"], ["Hours out of range", "sum of the time until the next reading, for readings outside the limits", "0", "Warehouse manager"],
        ["Mean kinetic temperature", "10000 / -LN(average of EXP(-10000 / T in Kelvin)) - 273.15", "below the upper limit", "QA"], ["Humidity % of limit", "highest humidity / allowed humidity of the room", "below 100", "Warehouse manager"], ["Evidence %", "lot-days with a reading / all lot-days", "100 %", "QA"],
        ["OTIF %", "delivery lines on time and complete / all lines", "95 %", "Logistics manager"], ["Freight per 1,000 pack-miles", "freight cost / (packs x miles) x 1,000", "low; compare the same mode", "Logistics manager"], ["Freight per good pack", "freight cost / packs that arrived on time and in full", "low", "Logistics manager"],
        ["Air freight not needed", "air cost minus road cost, when the stock lasted longer than the road trip + 7 days", "$0", "Logistics manager"], ["Hard shock %", "trips with a shock above 3.5 g / trips with a logger", "low", "Logistics manager"]], columns=["Key figure", "Calculation", "Target", "For whom"]), 3, widths=[30, 90, 28, 22])

    ws = sheet(wb, "Refresh_Evidence", "What each refresh changed", w=6)
    items = [("Readings in the mart", "readings", INT), ("Stock value", "stock_value_usd", USD), ("Stock watched %", "stock_watched_pct", "0.0"), ("Watched after the plan %", "stock_watched_after_plan_pct", "0.0"), ("Temperature alarms in rooms since 2023", "temperature_alarms", INT), ("... with stock in the room", "temperature_alarms_with_stock", INT),
             ("Alarms in the last 90 days", "temperature_alarms_90d", INT), ("... with stock in the room", "temperature_alarms_with_stock_90d", INT), ("Lots to block", "hold_lots", "0"), ("Value to block", "hold_value_usd", USD), ("Lots to check for a recall", "recall_lots", "0"), ("Value sent out", "recall_value_usd", USD),
             ("Warm trips not reported", "excursions_not_reported", "0"), ("OTIF 12 months %", "otif_pct_12m", "0.0"), ("Air lines not needed", "air_lines_avoidable_12m", "0"), ("Air cost not needed", "air_extra_cost_12m_usd", USD), ("Freight 12 months", "freight_12m_usd", USD)]
    for j, h in enumerate(("Key figure", "R0 (31-Dec-2025)", "R1 (31-Mar-2026)", "R2 (30-Jun-2026)", "Change in R1", "Change in R2"), 1):
        table_head(ws, 3, j, h)
    for i, (a, c, fm) in enumerate(items, 4):
        fcell(ws, i, 1, a)
        for j, t in enumerate((t0, t1, t2), 2):
            fcell(ws, i, j, float(t[c]), fm)
        fcell(ws, i, 5, f"=C{i}-B{i}", fm, True); fcell(ws, i, 6, f"=D{i}-C{i}", fm, True)
    r = 4 + len(items) + 1
    label(ws, r, "What it means", fill=SUB_FILL)
    for tx in MEAN(t0, t1, t2, wt):
        r += 1; para(ws, r, tx, cols=6, h=46)
    r += 2
    label(ws, r, "Events per load", fill=SUB_FILL)
    table(ws, col_num(RH.copy())[["refresh_no", "readings", "first_event", "last_event", "temperature_events", "temperature_events_with_stock"]], r + 1, fmt={"readings": INT})
    widths(ws, [34, 20, 22, 22, 20, 28]); unfreeze(ws)

    ws = sheet(wb, "Scenario_Tests", "Did the dashboards find the events?", w=5)
    q1 = pgn(f"SELECT storage_zone_id, start_ts, duration_hours, lots_exposed FROM {M}trc_events WHERE refresh_no = 1 AND event_type = 'Temperature' AND warehouse_id = 'WH006' AND storage_zone_id IS NOT NULL ORDER BY duration_hours DESC LIMIT 1").iloc[0]
    q2 = pgn(f"SELECT count(*) n, sum(duration_hours) h, count(DISTINCT storage_zone_id) z FROM {M}trc_events WHERE refresh_no = 2 AND event_type = 'Temperature' AND warehouse_id = 'WH004' AND start_ts >= '2026-06-15' AND storage_zone_id LIKE '%%-AMB-%%'").iloc[0]
    q3 = pgn(f"SELECT storage_zone_id, duration_hours, lots_exposed FROM {M}trc_events WHERE event_type = 'Sensor silent' ORDER BY duration_hours DESC LIMIT 1").iloc[0]
    res = [f"{q1.storage_zone_id}: {q1.duration_hours:.0f} hours, {int(q1.lots_exposed)} lot(s)", f"{wt.shipment_id}: {wt.max_c:.1f} C, {wt.hours_out:.0f} hours, paper '{wt.on_paper}'", f"{int(q2.n)} alarms, {q2.h:.0f} hours in {int(q2.z)} rooms", f"{q3.storage_zone_id}: silent for {q3.duration_hours:.0f} hours, {int(q3.lots_exposed)} lot(s)"]
    ok = [q1.duration_hours >= 12, wt.on_paper == "N", q2.n >= 3, q3.duration_hours >= 72]
    n = table(ws, pd.DataFrame([s + [x, "yes" if o else "no"] for s, x, o in zip(SCENARIOS, res, ok)], columns=["Refresh", "Event we put in", "Expected signal", "Where", "What the mart shows", "Found?"]), 3, widths=[14, 64, 44, 44, 52, 10])
    ws.conditional_formatting.add(f"F4:F{n}", CellIsRule(operator="equal", formula=['"yes"'], fill=GREEN)); label(ws, n + 2, "Found"); fcell(ws, n + 2, 2, f'=COUNTIF(F4:F{n},"yes")&" of "&COUNTA(F4:F{n})', bold=True)

    import build_powerbi as pb
    ws = sheet(wb, "PowerBI_Model", "Power BI file: tables, relations, measures", "File powerbi/ColdChain.pbip (or ColdChain.pbix). It reads the Parquet result tables, so it shows the same numbers as Grafana.", w=4)
    n = table(ws, pd.DataFrame([[t, f + ".parquet"] for t, (f, _) in pb.TABLES.items()], columns=["Table", "Source"]), 4, widths=[36, 60, 26, 22])
    label(ws, n + 2, "Relations", fill=SUB_FILL); n = table(ws, pd.DataFrame([[f"{a}[{b}]", f"{c}[{e_}]", "many to one"] for a, b, c, e_ in pb.RELATIONS], columns=["From", "To", "Type"]), n + 3)
    label(ws, n + 2, "Measures (DAX)", fill=SUB_FILL); table(ws, pd.DataFrame([[k, " " + v[0], v[2]] for k, v in pb.MEASURES.items()], columns=["Measure", "DAX", "Meaning"]), n + 3); widths(ws, [36, 110, 60, 22]); unfreeze(ws)

    ws = sheet(wb, "Dashboards", "Each dashboard and its story", w=5)
    table(ws, pd.DataFrame(DASH, columns=["Dashboard", "Question", "For whom", "Story", "Tool"]), 3, widths=[34, 52, 24, 100, 12])
    ws = sheet(wb, "Dashboard_Images", "Real screenshots after refresh 2", w=10)
    r = 3
    from PIL import Image as PI
    for f_, cap in (("pbi_summary.png", "Power BI 1 - Summary"), ("pbi_heatmap.png", "Power BI 2 - Heat maps"), ("pbi_carriers.png", "Power BI 3 - Carriers"), ("pbi_actions.png", "Power BI 4 - Actions"), ("gf_trc_control.png", "Grafana 15 - Control tower"), ("gf_trc_live.png", "Grafana 16 - Live heat maps"),
                    ("gf_trc_carrier.png", "Grafana 17 - Carriers and freight"), ("gf_trc_lot.png", "Grafana 18 - Lot passport"), ("gf_trc_de.png", "Grafana 19 - Pipeline")):
        if not (IMG / f_).exists():
            print("missing picture", f_); continue
        label(ws, r, cap, fill=SUB_FILL); put_img(ws, f_, f"A{r + 1}", 950)
        i = PI.open(IMG / f_); r += int(950 * i.height / i.width / 20) + 4

    ws = sheet(wb, "Insights_Decisions", "What we learned, and what to decide", w=4)
    table(ws, pd.DataFrame([
        [f"Only {K.stock_watched_pct:.1f} % of the stock value is watched", f"Move {len(plan)} idle sensors", "Quality manager", "this week"], [f"{int(K.hold_lots)} lots (${K.hold_value_usd:,.0f}) had a serious alarm and are still on the shelf", "Block the lots, QA decides", "QA", "today"],
        [f"{int(K.recall_lots)} lot(s) with a serious alarm already left (${K.recall_value_usd:,.0f})", "Find the receivers, decide about a recall", "QA", "today"], ["A warm insulin trip was reported as good", "Read the logger before booking in the goods", "Goods-in team", "this month"],
        [f"{100 * (1 - K.temperature_alarms_with_stock / K.temperature_alarms):.0f} % of all alarms came from empty rooms", "Show alarms with stock first", "Warehouse managers", "this month"], [f"No carrier reaches 95 % OTIF; {cs.iloc[0].carrier_name} is lowest ({cs.iloc[0].otif_pct:.1f} %)", "Agree on a target with each carrier", "Logistics manager", "next contract"],
        [f"${K.air_extra_cost_12m_usd:,.0f} extra for air freight that was not needed", "Check the days of stock before booking a plane", "Planner", "this month"]], columns=["Insight", "Decision", "Who", "When"]), 3, widths=[76, 56, 22, 18])

    order = ["ReadMe", "Drilldown_Story", "Problem_Solution", "KPI_Results", "KPI_Definitions", "Block_List", "Try_Limits", "Sensor_Coverage", "Sensor_Plan", "Alarms_Monthly", "Heatmap_Temperature", "Heatmap_Humidity", "Warm_Trips", "Lot_Passport", "Carrier_Scorecard", "Carrier_Quarter",
             "Air_Freight", "Refresh_Evidence", "Scenario_Tests", "PowerBI_Model", "Dashboards", "Dashboard_Images", "Insights_Decisions", "Data_Deliveries", "Data_Alarms"]
    wb._sheets = [wb[n_] for n_ in order]
    wb.save(ROOT / "docs" / "Phase.3.BI.Excel.xlsx")
    print("BI workbook", len(wb.sheetnames), "sheets")


def trip_n(trips):
    return 4 + len(trips) + 3


def MEAN(a, b, c, wt):
    return [f"Refresh 1: {int(b.readings - a.readings):,} new readings. The cooling of one ambient room at WH006 failed, and one insulin trip got too warm ({wt.max_c:.1f} C). The value to block changed from ${a.hold_value_usd:,.0f} to ${b.hold_value_usd:,.0f}. The paper of that trip says 'no excursion', so without the logger nobody would know.",
            f"Refresh 2: {int(c.readings - b.readings):,} new readings. A heat wave at WH004 warmed its ambient rooms for 6 days, and one sensor was silent for 4 days. The value to block changed to ${c.hold_value_usd:,.0f}. {int(c.temperature_alarms_with_stock_90d)} of {int(c.temperature_alarms_90d)} recent alarms had stock in the room.",
            f"The watched share moved from {a.stock_watched_pct:.1f} % to {b.stock_watched_pct:.1f} % and {c.stock_watched_pct:.1f} %. No sensor was moved: the stock moved. The proof depends on luck until the sensors follow the stock.",
            "OTIF stays almost the same, because the new quarters copy the pattern of 2025. That is an effect of our data, not a result."]


DASH = [
    ["Power BI 1 - Summary", "Can we prove that every pack stayed at the right temperature?", "Management", "Most stock lies in rooms without a sensor, many alarms come from empty rooms, and a few lots must be blocked today.", "Power BI"],
    ["Power BI 2 - Heat maps", "Where and when was it too warm or too humid?", "Quality, warehouse", "One row per room, one column per month. The red cells show the cooling failure at WH006 and the heat wave at WH004.", "Power BI"],
    ["Power BI 3 - Carriers", "Which carrier keeps its promise, and at what price?", "Logistics", "No carrier reaches 95 %. Air is the most reliable but costs about twice to three times as much per pack-mile. Part of it was not needed.", "Power BI"],
    ["Power BI 4 - Actions", "What do we do on Monday morning?", "Everyone", "Move the idle sensors in this order, send these products by road next time, and see what each refresh added.", "Power BI"],
    ["15 Control tower", "What must QA do now?", "QA", "List of lots to block or recall. A click on a lot opens its passport.", "Grafana"], ["16 Live heat maps", "What is happening right now in rooms and vehicles?", "Warehouse shift", "Refreshes every 10 seconds: newest value per sensor, alerts, and heat maps for temperature and humidity.", "Grafana"],
    ["17 Carriers and freight", "Same question as Power BI page 3, per warehouse", "Logistics", "OTIF, cost per pack-mile, and the list of air lines.", "Grafana"], ["18 Lot passport", "What happened to this lot, from plant to pharmacy?", "QA, auditor", "One page per lot: production, trip with temperature curve, room, alarms, and where the packs went.", "Grafana"],
    ["19 Pipeline", "Did the new data arrive complete and on time?", "Data engineer", "Batch and stream rows, delay, quality checks, storage and query speed.", "Grafana"]]

if __name__ == "__main__":
    dwh_workbook()
    bi_workbook()
