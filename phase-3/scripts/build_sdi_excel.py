"""Builds docs/SDI.Excel.xlsx: the course DWH-planning template (7 sheets, updated to the implemented
design) + 15 evidence sheets filled from the real pipeline run (ops.* tables, DuckDB mart, profiling)."""
import json
import re
import sys
from pathlib import Path

import duckdb
import openpyxl
import pandas as pd
import psycopg2
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = sys.argv[1]
OUT = ROOT / "docs" / "SDI.Excel.xlsx"
PG = psycopg2.connect("host=/tmp dbname=pharma_dwh user=postgres")
DK = duckdb.connect(str(ROOT / "warehouse" / "sdi_mart.duckdb"), read_only=True)
PROFILE = json.load(open("/tmp/profile.json"))

F = "Calibri"
TITLE_FILL = PatternFill("solid", fgColor="92D050")
HEAD_FILL = PatternFill("solid", fgColor="D9E1F2")
SUB_FILL = PatternFill("solid", fgColor="FFF2CC")
INPUT_FONT = Font(name=F, size=10, color="0000FF")
thin = Side(style="thin", color="BFBFBF")
BORDER = Border(left=thin, right=thin, top=thin, bottom=thin)
WRAP = Alignment(wrap_text=True, vertical="top")


def pgq(sql):
    return pd.read_sql(sql, PG)


def title(ws, text, sub=None, width=10):
    ws["A1"] = text
    ws["A1"].font = Font(name=F, size=17, bold=True)
    ws["A1"].fill = TITLE_FILL
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=width)
    if sub:
        ws["A2"] = sub
        ws["A2"].font = Font(name=F, size=10, italic=True, color="595959")
        ws["A2"].alignment = Alignment(wrap_text=True, vertical="top")
        ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=width)
        ws.row_dimensions[2].height = 45


def table(ws, df, r0, widths=None, fmt=None, header_fill=HEAD_FILL):
    """Write a DataFrame at row r0 (header) and return the last data row."""
    for j, c in enumerate(df.columns, 1):
        cell = ws.cell(r0, j, c)
        cell.font = Font(name=F, size=10, bold=True)
        cell.fill = header_fill
        cell.border = BORDER
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    for i, row in enumerate(df.itertuples(index=False), r0 + 1):
        for j, v in enumerate(row, 1):
            if isinstance(v, float) and pd.isna(v):
                v = None
            if hasattr(v, "isoformat") and not isinstance(v, str):
                v = str(v)[:19]
            cell = ws.cell(i, j, v)
            cell.font = Font(name=F, size=10)
            cell.border = BORDER
            cell.alignment = WRAP
            if fmt and df.columns[j - 1] in fmt:
                cell.number_format = fmt[df.columns[j - 1]]
    if widths:
        for j, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(j)].width = w
    ws.freeze_panes = ws.cell(r0 + 1, 1)
    return r0 + len(df)


def label(ws, r, text, bold=True, fill=None, size=11, col=1):
    c = ws.cell(r, col, text)
    c.font = Font(name=F, size=size, bold=bold)
    if fill:
        c.fill = fill
    return c


# =================================================================== 1. template sheets (updated)
wb = openpyxl.load_workbook(TEMPLATE)
REPL = [
    (r"Generate IDENTITY\(1,1\) surrogate key", "Generate surrogate key: DuckDB SEQUENCE nextval()"),
    (r"Generate IDENTITY\(1,1\)", "Generate surrogate: DuckDB SEQUENCE nextval()"),
    (r"Generate IDENTITY over", "nextval() over"),
    (r"INT IDENTITY surrogate", "INT surrogate (DuckDB SEQUENCE)"),
    (r"BIGINT IDENTITY surrogate", "BIGINT surrogate (DuckDB SEQUENCE)"),
    (r"Generate: CONVERT\(INT, FORMAT\(FullDate,'yyyyMMdd'\)\)", "Generate: CAST(strftime(d,'%Y%m%d') AS INT)"),
    (r"DATEPART\(day\), DATENAME\(weekday\), DATEPART\(weekday\) with Monday = 1", "day(d), dayname(d), isodow(d) - Monday = 1"),
    (r"ISO week: DATEPART\(iso_week\)", "ISO week: weekofyear(d)"),
    (r"DATEPART\(month\), DATENAME\(month\), LEFT\(name,3\)", "month(d), monthname(d), left(monthname(d),3)"),
    (r"FORMAT\(FullDate,'yyyy-MM'\)", "strftime(d,'%Y-%m')"),
    (r"DATEFROMPARTS\(year,month,1\)", "date_trunc('month', d)"),
    (r"DATEPART\(quarter\); 'Q' \+ quarter \+ '-' \+ year", "quarter(d); 'Q' || quarter(d) || '-' || year(d)"),
    (r"DATEPART\(year\)", "year(d)"),
    (r"\bBIT\b", "BOOLEAN"),
    (r"DATETIME2\(0\)", "TIMESTAMP"),
    (r"DATETIME2", "TIMESTAMP"),
    (r"2023-01-01 → 2028-12-31", "2023-01-01 → 2030-12-31"),
    (r"≈2,900", "2,889 (+ unknown member −1)"),
]
for ws in wb.worksheets:
    for row in ws.iter_rows():
        for c in row:
            if isinstance(c.value, str):
                v = c.value
                for a, b in REPL:
                    v = re.sub(a, b, v)
                c.value = v

rd = wb["ReadMe"]
rd["A3"] = (rd["A3"].value + "\n\nPhase-1 implementation evidence (added sheets, filled from the real Airflow run of 16-Nov-2026):\n"
            "Step 7: Bus.Matrix - conformed dimensions across the 3 marts\n"
            "Step 8: Data.Profiling / Data.Quality - source profiling, validation rules and DQ check results\n"
            "Step 9: Source.to.Target + SCD.History - column lineage and real SCD-2 versions\n"
            "Step 10: Airflow.DAGs / Oversampling - orchestration design and generated volumes\n"
            "Step 11: Ingestion / Streaming / Storage / Query metrics - the 4 DE dashboards' data\n"
            "Step 12: KPI.Dictionary / Dashboards / Analytical.Queries / Assumptions / Mart.Sample")
fx = wb["Fact.Table"]
fx["B3"] = ("One row per pharmacy / e-commerce sales transaction (one medicine, one SalesTransactionID) - 500,000 historical "
            "rows (2023-2025) + 94,539 oversampled rows (Q1-Q2 2026, of which 6,836 arrived by streaming) = 594,539 rows")
fx["B6"] = ("DuckDB has no declarative partitions: (1) fact rows are inserted ORDER BY SalesDateKey, so DuckDB zone-maps (min/max per "
            "row-group) prune by date like range partitions; (2) the lake copy is Hive-partitioned parquet "
            "lake/gold/fact_pharmacy_sales/sales_year=YYYY/sales_month=M (42 partitions after refresh 2).")
fx["B7"] = ("Columnar storage (compressed column segments) for scans; ART index on SalesTransactionID (drill-through / idempotent "
            "anti-join) and on DimMedicine.MedicineID; pre-aggregated gold tables + Postgres materialized views for dashboards "
            "(see Query.Metrics).")
fx["B40"] = ("One row per hospital × medicine × calendar month (monthly snapshot of demand, consumption and stock) - 27,216 rows "
             "(12 × 63 × 36) + 2,261 (Q1-26) + 2,297 (Q2-26, incl. new SKU MED064) = 31,774 rows")
fx["B43"] = "Rows ordered by DemandMonthKey (zone-map pruning); parquet export fact_hospital_demand.parquet; small table (31.8k rows)."
fx["B44"] = "Uniqueness of (DemandMonthKey, HospitalKey, MedicineKey) enforced by DQ check; drill-across via conformed MedicineKey / PharmacyKey."
for c in ("B3", "B6", "B7", "B40", "B43", "B44"):
    fx[c].alignment = WRAP

ss = wb["Star.Schema"]
ss._images = []
img = XLImage(str(ROOT / "docs/img/star_schema.png"))
img.width, img.height = 760, 470
ss.add_image(img, "A5")
q1 = DK.execute("""
  WITH s AS (SELECT m.disease_category, sum(f.quantity_sold_packs) units, sum(f.net_sales_amount_usd) net
             FROM dwh.fact_pharmacy_sales f JOIN dwh.dim_date d ON d.date_key=f.sales_date_key
             JOIN dwh.dim_medicine m USING (medicine_key) WHERE d.year=2026 GROUP BY 1),
       h AS (SELECT m.disease_category, sum(consumed_quantity_packs) cons, sum(unfulfilled_demand_packs) unf,
                    sum(stockout_days) so FROM dwh.fact_hospital_demand f JOIN dwh.dim_date d ON d.date_key=f.demand_month_key
             JOIN dwh.dim_medicine m USING (medicine_key) WHERE d.year=2026 GROUP BY 1)
  SELECT * FROM s JOIN h USING (disease_category) ORDER BY net DESC""").df()
q3 = DK.execute("""SELECT d.year, CASE WHEN sp.sales_channel='Ecommerce' THEN 'E-commerce' WHEN p.pharmacy_type='Hospital Pharmacy'
  THEN 'Hospital' ELSE 'Retail' END ch, round(sum(net_sales_amount_usd)) net, round(100*sum(gross_margin_usd)/sum(net_sales_amount_usd),2) gm
  FROM dwh.fact_pharmacy_sales f JOIN dwh.dim_date d ON d.date_key=f.sales_date_key JOIN dwh.dim_pharmacy p USING (pharmacy_key)
  JOIN dwh.dim_sales_profile sp USING (sales_profile_key) GROUP BY ALL ORDER BY 1,2""").df()
top = q1.iloc[0]
ss["L9"] = 4
ss["M9"] = ("H1-2026 (data loaded by refresh 1 & 2): by Disease Category, pharmacy units & net sales next to hospital "
            "consumption, unfulfilled demand and stockout days.")
ss["N9"] = (f"Same drill-across on the refreshed mart proves history + new data are queried together: {top.disease_category} leads "
            f"H1-26 pharmacy revenue (${top.net:,.0f}); total hospital unfulfilled demand in H1-26 = {int(q1.unf.sum())} packs over "
            f"{int(q1.so.sum())} stockout days - low, but concentrated (see Analytical.Queries).")
ss["L10"] = 5
ss["M10"] = "Has the Q1-2026 list-price rise (SCD-2 on DimMedicine) changed margin %? Net sales & GM% by year and channel group."
e26 = q3[(q3.year == 2026)]
ss["N10"] = ("Point-in-time SCD-2 lookups put Q1-26 sales on the new price version; GM% stays at "
             + ", ".join(f"{r.ch} {r.gm}%" for r in e26.itertuples()) + " - margin is uniform across channels, so channel mix does not dilute margin.")
for c in ("M9", "N9", "M10", "N10"):
    ss[c].alignment = WRAP
    ss[c].font = Font(name=F, size=11)
ss["L12"] = "SQL for all queries: see sheet Analytical.Queries"
ss["L12"].font = Font(name=F, size=10, italic=True)

# =================================================================== 2. new sheets
# ---- Bus matrix
ws = wb.create_sheet("Bus.Matrix")
title(ws, "Enterprise Bus Matrix - business processes × conformed dimensions (3 marts → Phase-4 constellation)",
      "X = dimension used by the fact. Conformed dimensions (same keys/attributes) allow drill-across between marts. Phase-1 rows are implemented; Phase 2/3 rows are the plan.", 12)
bm = pd.DataFrame([
    ["1 SDI", "Pharmacy sales", "FactPharmacySales", "Transaction", "X (3 roles)", "X", "X", "X", "", "", "", "X (junk)", "Implemented"],
    ["1 SDI", "Hospital demand & stock", "FactHospitalDemand", "Periodic snapshot (month)", "X", "X", "X", "X", "", "", "", "", "Implemented"],
    ["2 Inventory", "Warehouse stock", "FactWarehouseInventorySnapshot", "Periodic snapshot (day)", "X", "X", "", "", "X", "", "", "", "Phase 2"],
    ["2 Inventory", "Production batches", "FactProductionBatch", "Accumulating snapshot", "X (6 roles)", "X", "", "", "", "X (plant)", "", "", "Phase 2"],
    ["2/3", "Manufacturer shipments", "FactShipmentLine", "Accumulating snapshot", "X (3 roles)", "X", "", "", "X", "X (plant)", "X (carrier)", "", "Phase 2/3"],
    ["3 Cold chain", "IoT telemetry", "FactSensorReading / FactHourlyThermalExposure", "Transaction + aggregate", "X", "X", "", "", "X", "", "X (vehicle)", "X (device)", "Phase 3"],
], columns=["Mart / phase", "Business process", "Fact table", "Fact type", "DimDate", "DimMedicine", "DimPharmacy", "DimHospital",
            "DimWarehouse", "DimPlant/Supplier", "DimCarrier/Vehicle", "Other", "Status"])
table(ws, bm, 4, [12, 22, 30, 22, 12, 12, 12, 12, 13, 15, 16, 12, 12])

# ---- Data profiling
ws = wb.create_sheet("Data.Profiling")
title(ws, "Data Profiling of the OLTP sources (computed with pandas on the full files)",
      "All 7 files summarised first; then column-level profiles of the three Phase-1 sources. 'blank_or_none' counts empty strings and the literal 'None'.", 12)
sm = pd.DataFrame(PROFILE["summary"])
sm["phase1_mart"] = sm.file.str[:2].isin(["01", "05", "06"]).map({True: "Yes", False: "No (Phase 2/3)"})
r = table(ws, sm, 4, [34, 26, 14, 9, 9, 13, 11, 12, 13, 13, 18, 9])
r += 2
for code in ("01", "05", "06"):
    label(ws, r, f"Column profile - {PROFILE[code][0]['file']}", fill=SUB_FILL)
    r = table(ws, pd.DataFrame(PROFILE[code]), r + 1) + 2
ws.freeze_panes = "A5"

# ---- Data quality
ws = wb.create_sheet("Data.Quality")
title(ws, "Data Quality - validation rules at ingestion and DQ checks in the warehouse", None, 8)
rules = pd.DataFrame([
    ["05 Pharmacy sales", "SalesTransactionID, MedicineID, PharmacyID, SalesDate not null", "Ingestion (batch + stream)", "reject row → ods.rejected_records"],
    ["05 Pharmacy sales", "SalesDate is a valid date (yyyy-mm-dd, 2022-2030)", "Ingestion", "reject row"],
    ["05 Pharmacy sales", "UnitRetailPriceUSD > 0 and QuantitySoldPacks > 0", "Ingestion", "reject row"],
    ["05 Pharmacy sales", "MedicineID matches SKU pattern ^MED\\d{3}$", "Ingestion", "reject row"],
    ["05 stream events", "schema complete, numeric price, parsable date (try/except)", "Stream consumer", "count as malformed + quarantine"],
    ["06 Hospital demand", "HospitalDemandRecordID, MedicineID, HospitalID, DemandMonth not null", "Ingestion", "reject row"],
    ["06 Hospital demand", "DemandMonth valid date; ForecastDemandPacks ≥ 0", "Ingestion", "reject row"],
    ["01 Master", "MedicineID not null; RRP > 0; Wholesale > 0", "Ingestion", "reject row"],
    ["02/03/04/07", "business key not null", "Ingestion", "reject row"],
    ["All files", "sha256 already loaded → duplicate file", "File-watcher", "archive as dup_*, not reloaded"],
], columns=["Source", "Rule", "Where", "Action"])
r = table(ws, rules, 3, [22, 62, 26, 34, 14, 14])
r += 2
label(ws, r, "Rejected rows by rule (all refreshes, real run)", fill=SUB_FILL)
rej = pgq("SELECT source, domain_code, reason, count(*) AS rows FROM ods.rejected_records GROUP BY 1,2,3 ORDER BY 1,4 DESC")
r = table(ws, rej, r + 1)
ws.cell(r + 1, 3, "Total rejected").font = Font(name=F, bold=True)
ws.cell(r + 1, 4, f"=SUM(D{r - len(rej) + 1}:D{r})").font = Font(name=F, bold=True)
r += 3
label(ws, r, "Warehouse DQ checks after each load (ops.dq_results) - failed rows per refresh", fill=SUB_FILL)
dq = pgq("""SELECT check_name, target_table, max(failed_rows) FILTER (WHERE refresh_no=0) r0,
            max(failed_rows) FILTER (WHERE refresh_no=1) r1, max(failed_rows) FILTER (WHERE refresh_no=2) r2,
            CASE WHEN max(failed_rows)=0 THEN 'PASS' ELSE 'WARN' END status FROM ops.dq_results GROUP BY 1,2 ORDER BY 2,1""")
dq.columns = ["Check", "Table", "Refresh 0", "Refresh 1", "Refresh 2", "Status"]
table(ws, dq, r + 1)
ws.freeze_panes = "A4"

# ---- Source to target
ws = wb.create_sheet("Source.to.Target")
title(ws, "Source-to-Target lineage: source file column → ODS (Postgres) → DWH (DuckDB) column", "Every ODS column is TEXT (raw, lowercase name) + audit columns _ods_row_id, _load_id, _source_file, _ingest_mode, _event_created_at, _ingested_at. Typing and cleansing happen in sdi_03_transform_load.", 7)
m = []
fact_map = {r[0]: r[0] for r in []}
cols = {t: [c[0] for c in DK.execute(f"DESCRIBE dwh.{t}").fetchall()] for t in
        ["dim_medicine", "dim_pharmacy", "dim_hospital", "dim_sales_profile", "fact_pharmacy_sales", "fact_hospital_demand"]}


def snake(c):
    return re.sub(r"(?<!^)(?=[A-Z][a-z])", "_", c).replace("USD", "_usd").lower().replace("__", "_")


SPECIAL = {"FictionalBrandName": ("dim_medicine", "brand_name", "rename"), "PharmacyCity": ("dim_pharmacy", "city", "rename + TRIM"),
           "PharmacyState": ("dim_pharmacy", "state", "UPPER; derive region"), "HospitalID": (None, None, ""),
           "SalesDate": ("fact_pharmacy_sales", "sales_date_key", "→ DimDate key yyyymmdd"),
           "PharmacyDeliveryDate": ("fact_pharmacy_sales", "delivery_date_key", "→ DimDate key (role)"),
           "BatchExpiryDate": ("fact_pharmacy_sales", "batch_expiry_date_key", "→ DimDate key (role)"),
           "DemandMonth": ("fact_hospital_demand", "demand_month_key", "→ DimDate key (month start)"),
           "MedicineID": ("dim_medicine / facts", "medicine_id → medicine_key", "SCD-2 point-in-time lookup, −1 unknown"),
           "PharmacyID": ("dim_pharmacy / fact", "pharmacy_id → pharmacy_key", "SCD-2 point-in-time lookup"),
           "HospitalPharmacyID": ("fact_hospital_demand", "pharmacy_key", "conformed DimPharmacy lookup"),
           "GTIN14": ("dim_medicine", "gtin14", "repair corrupted master value from 05/06; lpad 14"),
           "PromotionCode": ("dim_sales_profile", "promotion_code/type/pct", "'None' → 'No Promotion'; split LOYALTY5 → Loyalty, 5"),
           "PrescriptionRequiredFlag": ("dim_sales_profile", "prescription_type", "Y → Rx, N → OTC"),
           "ReturnFlag": ("dim_sales_profile", "is_returned", "Y/N → BOOLEAN"), "DeliveryOTIFFlag": ("dim_sales_profile", "is_delivery_otif", "Y/N → BOOLEAN"),
           "ControlledMedicineFlag": ("dim_medicine", "is_controlled", "Y/N → BOOLEAN"), "ColdChainFlag": ("dim_medicine", "is_cold_chain", "Y/N → BOOLEAN"),
           "EffectiveFromDate": ("dim_medicine", "effective_from", "strptime d/mm/yyyy → DATE (SCD-2 validity)"),
           "TraumaLevel": ("dim_hospital", "trauma_level", "'None' → 'Non-trauma'"),
           "City": ("dim_hospital", "city", "TRIM"), "State": ("dim_hospital", "state", "UPPER; derive region"),
           "MinimumRemainingShelfLifeDays": ("dim_medicine", "min_remaining_shelf_life_days", "rename + CAST SMALLINT"),
           "ICD10Category": ("dim_medicine", "icd10_category", "05/06 copy dropped - looked up from master"),
           "GenericName": ("dim_medicine", "generic_name", "05/06 copies dropped - looked up from master"),
           "DiseaseCategory": ("dim_medicine", "disease_category", "05/06 copies dropped - looked up from master"),
           "DeliveryQuantityPacks": ("—", "not loaded", "delivery-level value repeated per sale (not additive at sale grain)"),
           "SourceSystem": ("dim_sales_profile", "source_system", "lineage")}
for code, fname, defaults in [("01", "01_master_data.csv", ["dim_medicine"]), ("05", "05_pharmacy_sales_data.csv",
                              ["fact_pharmacy_sales", "dim_pharmacy", "dim_sales_profile", "dim_hospital"]),
                              ("06", "06_hospital_demand_data.csv", ["fact_hospital_demand", "dim_hospital"])]:
    for p in PROFILE[code]:
        c = p["column"]
        if c in SPECIAL and SPECIAL[c][0]:
            tgt_t, tgt_c, rule = SPECIAL[c]
        else:
            sc = snake(c).replace("i_d", "id").replace("i_c_u", "icu").replace("i_c_d10", "icd10")
            hit = [(t, x) for t in defaults for x in cols[t] if x.replace("_", "") == c.lower().replace("usd", "usd")]
            hit = hit or [(t, x) for t in defaults for x in cols[t] if x.replace("_", "") == sc.replace("_", "")]
            if c == "HospitalID":
                hit = [("dim_hospital / fact_pharmacy_sales", "hospital_id → hospital_key")]
            tgt_t, tgt_c = hit[0] if hit else ("—", "not loaded (redundant / out of mart scope)")
            rule = "CAST / TRIM" if hit else "dropped"
        m.append([fname, c, p["inferred_type"], f"ods.{'src_' + code + ('_master' if code == '01' else '_pharmacy_sales' if code == '05' else '_hospital_demand')}.{c.lower()}",
                  f"dwh.{tgt_t}" if not tgt_t.startswith("—") else tgt_t, tgt_c, rule])
table(ws, pd.DataFrame(m, columns=["Source file", "Source column", "Profiled type", "ODS column (TEXT)", "DWH table", "DWH column", "Transformation"]),
      4, [26, 30, 14, 48, 36, 36, 52])

# ---- SCD history
ws = wb.create_sheet("SCD.History")
title(ws, "SCD history actually produced by the refreshes (DuckDB dims)", "Type-2 versions are created only when a tracked attribute changes; the old row is closed (EffectiveTo = new From − 1, IsCurrent = false). Facts join on business key AND sale/demand date BETWEEN EffectiveFrom AND EffectiveTo.", 10)
r = 4
for t, sql in [
    ("DimMedicine - price rise (R1), supplier change (R2), new SKU (R2)",
     "SELECT medicine_key, medicine_id, generic_name, version_no, recommended_retail_price_usd rrp, wholesale_price_usd wholesale, primary_supplier_id, effective_from, effective_to, is_current FROM dwh.dim_medicine WHERE medicine_id IN (SELECT medicine_id FROM dwh.dim_medicine GROUP BY 1 HAVING count(*)>1) OR medicine_id='MED064' ORDER BY medicine_id, version_no"),
    ("DimPharmacy - PHR030 relocates Los Angeles → Austin (R2)",
     "SELECT pharmacy_key, pharmacy_id, pharmacy_name, version_no, city, state, region, effective_from, effective_to, is_current FROM dwh.dim_pharmacy WHERE pharmacy_id IN (SELECT pharmacy_id FROM dwh.dim_pharmacy GROUP BY 1 HAVING count(*)>1) ORDER BY 2,4"),
    ("DimHospital - HOSP005 adds 120 licensed beds (R1) → bed band changes",
     "SELECT hospital_key, hospital_id, hospital_name, version_no, licensed_beds, bed_size_band, effective_from, effective_to, is_current FROM dwh.dim_hospital WHERE hospital_id IN (SELECT hospital_id FROM dwh.dim_hospital GROUP BY 1 HAVING count(*)>1) ORDER BY 2,4"),
    ("Proof: facts point to the right version (MED005 sales by version)",
     "SELECT m.medicine_id, m.version_no, m.recommended_retail_price_usd rrp, min(f.sales_date_key) first_sale, max(f.sales_date_key) last_sale, count(*) txns, round(avg(f.unit_retail_price_usd),2) avg_price FROM dwh.fact_pharmacy_sales f JOIN dwh.dim_medicine m USING (medicine_key) WHERE m.medicine_id='MED005' GROUP BY ALL ORDER BY 2"),
]:
    label(ws, r, t, fill=SUB_FILL)
    r = table(ws, DK.execute(sql).df(), r + 1, [13, 12, 22, 10, 12, 12, 16, 14, 14, 10]) + 2
ws.freeze_panes = None

# ---- Airflow DAGs
ws = wb.create_sheet("Airflow.DAGs")
title(ws, "Airflow orchestration design (Airflow 2.10.5, LocalExecutor, TaskFlow API)", "DAG files are thin; all logic lives in include/sdi/*.py (one module per pillar). Default args: retries 2, exponential back-off from 30 s, execution timeout 30 min, max_active_runs 1.", 8)
dag = pd.DataFrame([
    ["sdi_00_data_generator", "manual / by master (param refresh_no)", "init_infrastructure", "@task (Python)", "—", "Create schemas ods/ops/mart_serving + ops tables (idempotent DDL)"],
    ["sdi_00_data_generator", "", "generate_refresh", "@task", "init_infrastructure", "R0: drop 7 history files in landing; R≥1: synthesize next quarter for all 7 files (Excel) + stream buffer"],
    ["sdi_00_data_generator", "", "report", "@task", "generate_refresh", "Log rows/files generated (ops.generation_log)"],
    ["sdi_01_batch_ingestion", "every 2 min (+ watchdog REST trigger)", "watch_landing_zone", "PythonSensor (reschedule, poke 15 s, soft-fail)", "—", "File-watcher: new complete files, sha256 registry → idempotent"],
    ["sdi_01_batch_ingestion", "", "list_files", "@task", "watch_landing_zone", "Pull file list from XCom (master data first)"],
    ["sdi_01_batch_ingestion", "", "ingest [mapped]", "@task.expand (dynamic task mapping, 4 parallel)", "list_files", "Read Excel/CSV → validate → COPY into ods.<table> → archive; metrics to ops.batch_load_log"],
    ["sdi_01_batch_ingestion", "", "summarize", "@task", "ingest", "Rows loaded"],
    ["sdi_01_batch_ingestion", "", "trigger_transformation", "TriggerDagRunOperator", "summarize", "Kick sdi_03 (queued if one is running)"],
    ["sdi_02_stream_ingestion", "every 5 min (micro-batch)", "check_buffer", "@task (AirflowSkipException)", "—", "Skip when no pending POS events"],
    ["sdi_02_stream_ingestion", "", "stream_microbatch", "@task", "check_buffer", "Producer/consumer threads, ~120 ev/s ± 35 % wave, micro-batches of 200, latency + throughput per second"],
    ["sdi_02_stream_ingestion", "", "trigger_transformation", "TriggerDagRunOperator", "stream_microbatch", "Kick sdi_03"],
    ["sdi_03_transform_load", "triggered", "load_dimensions_and_facts", "@task", "—", "Watermark extract (_ods_row_id) → SCD2 dims, junk dim, facts in ONE DuckDB transaction → DQ checks"],
    ["sdi_03_transform_load", "", "publish.build_gold", "@task in TaskGroup", "load_dimensions_and_facts", "Rebuild gold.agg_* (pre-aggregated summary tables)"],
    ["sdi_03_transform_load", "", "publish.export_lake", "@task", "build_gold", "Hive-partitioned parquet (year/month) + gold parquet"],
    ["sdi_03_transform_load", "", "publish.publish_serving", "@task", "build_gold", "Copy gold + dims to Postgres mart_serving, REFRESH MATERIALIZED VIEW ×3"],
    ["sdi_03_transform_load", "", "storage_snapshot", "@task (trigger_rule all_done)", "publish", "Row counts, MB, date coverage → ops.storage_snapshot"],
    ["sdi_03_transform_load", "", "query_benchmark", "@task", "storage_snapshot", "Run 25 widget queries ×3 → ops.query_log"],
    ["sdi_99_master_refresh", "manual (demo)", "generate_new_quarter → batch_ingestion → stream_ingestion → transform_and_load", "TriggerDagRunOperator ×4 (wait_for_completion)", "chain", "One click = one observable end-to-end refresh"],
], columns=["DAG", "Schedule", "Task", "Operator", "Upstream", "Purpose"])
r = table(ws, dag, 4, [26, 30, 34, 36, 24, 80])
r += 2
label(ws, r, "Actual DAG runs (Airflow metadata, 16-Nov-2026)", fill=SUB_FILL)
af = pd.read_sql("""SELECT dag_id, run_type, state, count(*) runs, round(avg(extract(epoch FROM end_date-start_date))::numeric,1) avg_seconds
                    FROM dag_run WHERE dag_id LIKE 'sdi%%' GROUP BY 1,2,3 ORDER BY 1,2""",
                 psycopg2.connect("host=/tmp dbname=airflow user=postgres"))
table(ws, af, r + 1)
ws.freeze_panes = "A5"
img = XLImage(str(ROOT / "docs/img/architecture.png")); img.width, img.height = 900, 376
ws.add_image(img, f"A{r + len(af) + 4}")

# ---- Oversampling
ws = wb.create_sheet("Oversampling")
title(ws, "Data Oversampling Layer - method, volumes and scenarios", None, 10)
method = [
    ("Goal", "Simulate a live 24/7 source: each refresh adds ONE NEW CALENDAR QUARTER for all 7 files; history is never deleted (append-only)."),
    ("Refresh 0", "Bootstrap: the provided 2023-2025 files (934,448 rows) dropped into landing/ = initial historical load."),
    ("Refresh 1 / 2", "Q1-2026 / Q2-2026. Two refreshes of every mart as required, over two different time periods."),
    ("Sales volume", "monthly txns = 15,000 (2025 avg) × 1.08^(years since mid-2025) × seasonal index × N(1, 0.03). 1.08 = 2023→2025 CAGR (revenue 8.4 %, txns 7.8 %)."),
    ("Seasonality", "Index from hospital consumption by calendar month (Jan 1.13 … Sep 0.89) - clinical seasonality; POS month counts are distorted by year-end lot postings (Jan-25 = 95k rows) so they were NOT used."),
    ("Sales rows", "Seasonal bootstrap: rows resampled from the same calendar month of 2024-2025 (keeps medicine/channel/segment mix), new IDs, new weekday-weighted dates, re-priced from the CURRENT master price list → Gross = Qty×Price, Net = Gross−Discount (promo %), Tax 6 %, COGS = Qty×Wholesale, GM = Net−COGS always hold."),
    ("Hospital rows", "Full grid 12 hospitals × medicines × 3 months, template = same month of 2025 × 1.04 growth; stock rolled forward Opening(m)=Closing(m−1); request self-corrects toward target stock; unfulfilled, stockout days, service level recomputed."),
    ("Other domains", "02/03/04/07: structural bootstrap of the same quarter of 2025 × 1.08, all date/timestamp columns shifted +1 year, new business keys."),
    ("Stream split", "Last 7 days of each quarter's sales are NOT in the Excel batch: they go to stream_buffer and arrive as real-time POS events."),
    ("Data-quality injection", "0.3 % invalid rows per batch (negative price, null SKU, impossible date) and ~1.5 % malformed stream events → exercise validation & DE dashboards."),
    ("Why this much", "≈ 1 quarter ≈ 9 % of history per refresh: big enough to visibly move every chart and KPI and to stress the 45k-row Excel loads (largest file ≈ 15 s), small enough to run a refresh in ~3 min during a 5-min demo."),
]
for i, (k, v) in enumerate(method, 3):
    ws.cell(i, 1, k).font = Font(name=F, bold=True)
    ws.cell(i, 2, v).alignment = WRAP
    ws.merge_cells(start_row=i, start_column=2, end_row=i, end_column=10)
    ws.row_dimensions[i].height = 32
r = 3 + len(method) + 1
label(ws, r, "Rows generated per refresh and domain (ops.generation_log)", fill=SUB_FILL)
g = pgq("""SELECT domain_code||' '||domain_name AS domain,
           sum(rows_generated) FILTER (WHERE refresh_no=0) r0,
           sum(rows_generated) FILTER (WHERE refresh_no=1 AND target='batch') r1_batch,
           sum(rows_generated) FILTER (WHERE refresh_no=1 AND target='stream') r1_stream,
           sum(rows_generated) FILTER (WHERE refresh_no=2 AND target='batch') r2_batch,
           sum(rows_generated) FILTER (WHERE refresh_no=2 AND target='stream') r2_stream,
           sum(bad_rows_injected) bad_injected
           FROM ops.generation_log GROUP BY 1 ORDER BY 1""").fillna(0)
g.columns = ["Domain", "R0 history 2023-25", "R1 Q1-26 batch", "R1 stream", "R2 Q2-26 batch", "R2 stream", "Bad rows injected"]
r0 = r + 1
last = table(ws, g, r0, [24, 18, 16, 12, 16, 12, 16, 16, 16, 16], fmt={c: "#,##0" for c in g.columns[1:]})
ws.cell(r0, 8, "New rows R1+R2").font = Font(name=F, bold=True); ws.cell(r0, 8).fill = HEAD_FILL
ws.cell(r0, 9, "Growth vs history %").font = Font(name=F, bold=True); ws.cell(r0, 9).fill = HEAD_FILL
for i in range(r0 + 1, last + 1):
    ws.cell(i, 8, f"=SUM(C{i}:F{i})").number_format = "#,##0"
    ws.cell(i, 9, f"=IFERROR(H{i}/B{i},0)").number_format = "0.0%"
ws.cell(last + 1, 1, "Total").font = Font(name=F, bold=True)
for j in range(2, 9):
    col = get_column_letter(j)
    ws.cell(last + 1, j, f"=SUM({col}{r0 + 1}:{col}{last})").number_format = "#,##0"
    ws.cell(last + 1, j).font = Font(name=F, bold=True)
ws.cell(last + 1, 9, f"=IFERROR(H{last + 1}/B{last + 1},0)").number_format = "0.0%"
r = last + 3
label(ws, r, "Business scenarios injected (each one is visible in the warehouse / dashboards)", fill=SUB_FILL)
scn = pd.DataFrame([
    [1, "List-price +4…7 % on MED005, MED012, MED021, MED040, MED055", "DimMedicine SCD-2 new versions effective 2026-01-01", "SCD.History"],
    [1, "HOSP005 +120 licensed beds (280 → 400), demand drivers +5 %", "DimHospital SCD-2; bed band Small → Medium", "SCD.History"],
    [2, "Launch of cold-chain SKU MED064 Insulin Degludec (40 % of Glargine volume)", "New DimMedicine member; slowest mover in 90-day velocity", "Dashboard 5 C"],
    [2, "Semaglutide (MED009) supply shortage: demand +35 %, deliveries capped at 72 %; supplier switched to SUP012", "Consumption/forecast 1.33, stock cover 3.4 → 1.7 months; DimMedicine SCD-2", "Dashboard 5 A"],
    [2, "PHR030 relocates Los Angeles → Austin", "DimPharmacy SCD-2; region West → South", "SCD.History"],
], columns=["Refresh", "Scenario", "Effect in DWH", "Where to see it"])
table(ws, scn, r + 1)
ws.freeze_panes = None

# ---- Ingestion metrics
ws = wb.create_sheet("Ingestion.Metrics")
title(ws, "Batch ingestion metrics (ops.batch_load_log) - data behind Dashboard 1", "Load duration = Timestamp_end − Timestamp_start of read + validate + COPY. Success rate = successful / attempted × 100.", 16)
b = pgq("""SELECT load_id, refresh_no, file_name, domain_name, file_type, file_size_mb, rows_read, rows_loaded, rows_rejected,
           read_seconds, validate_seconds, insert_seconds, duration_sec, rows_per_sec, status FROM ops.batch_load_log ORDER BY load_id""")
for c in b.columns[5:14]:
    b[c] = b[c].astype(float)
last = table(ws, b, 4, [8, 9, 44, 22, 8, 11, 11, 11, 11, 10, 10, 10, 11, 11, 10],
             fmt={"file_size_mb": "0.000", "rows_read": "#,##0", "rows_loaded": "#,##0", "rows_rejected": "#,##0", "rows_per_sec": "#,##0"})
k = last + 2
for i, (lbl, f, nf) in enumerate([
        ("Attempted runs", f"=COUNTA(O5:O{last})", "0"),
        ("Successful runs", f'=COUNTIF(O5:O{last},"SUCCESS")', "0"),
        ("Batch success rate", f"=C{k + 1}/C{k}", "0.0%"),
        ("Rows processed (read)", f"=SUM(G5:G{last})", "#,##0"),
        ("Rows loaded", f"=SUM(H5:H{last})", "#,##0"),
        ("Rows rejected", f"=SUM(I5:I{last})", "#,##0"),
        ("Rejection rate", f"=C{k + 5}/C{k + 3}", "0.000%"),
        ("Avg load duration (s)", f"=AVERAGE(M5:M{last})", "0.00"),
        ("Slowest load (s)", f"=MAX(M5:M{last})", "0.00"),
        ("Avg CSV throughput (rows/s, history)", f'=AVERAGEIFS(N5:N{last},E5:E{last},"csv",G5:G{last},">1000")', "#,##0"),
        ("Avg Excel throughput (rows/s, refreshes)", f'=AVERAGEIFS(N5:N{last},E5:E{last},"xlsx",G5:G{last},">1000")', "#,##0")]):
    ws.cell(k + i, 1, lbl).font = Font(name=F, bold=True)
    ws.merge_cells(start_row=k + i, start_column=1, end_row=k + i, end_column=2)
    c = ws.cell(k + i, 3, f); c.number_format = nf; c.font = Font(name=F, bold=True)
ws.cell(k + 11, 1, "Insight: Excel parsing (openpyxl) is ~13x slower per row than CSV - read_seconds dominate the xlsx loads, COPY dominates CSV loads.").font = Font(name=F, italic=True)
img = XLImage(str(ROOT / "docs/img/dash1_batch.png")); img.width, img.height = 860, 480
ws.add_image(img, f"E{k}")

# ---- Streaming
ws = wb.create_sheet("Streaming.Metrics")
title(ws, "Streaming ingestion metrics - data behind Dashboard 2", "Throughput = events ingested / stream duration; latency = DB commit − event creation; malformed = try/except counter in the consumer.", 12)
s = pgq("SELECT stream_run_id, refresh_no, started_at, duration_sec, events_emitted, events_ingested, events_malformed, throughput_eps, avg_latency_ms, p95_latency_ms, max_latency_ms FROM ops.stream_run_log ORDER BY 1")
s["started_at"] = s.started_at.astype(str).str[:19]
for c in s.columns[3:]:
    s[c] = s[c].astype(float)
last = table(ws, s, 4, [12, 10, 20, 12, 13, 14, 15, 13, 13, 13, 13, 13])
ws.cell(4, 12, "Drop rate %").font = Font(name=F, bold=True); ws.cell(4, 12).fill = HEAD_FILL
for i in range(5, last + 1):
    ws.cell(i, 12, f"=G{i}/E{i}").number_format = "0.00%"
ws.cell(last + 1, 1, "Total / avg").font = Font(name=F, bold=True)
for col, fn in [("E", "SUM"), ("F", "SUM"), ("G", "SUM"), ("H", "AVERAGE"), ("I", "AVERAGE"), ("J", "AVERAGE")]:
    ws[f"{col}{last + 1}"] = f"={fn}({col}5:{col}{last})"
    ws[f"{col}{last + 1}"].number_format = "#,##0.0"
ws[f"L{last + 1}"] = f"=G{last + 1}/E{last + 1}"; ws[f"L{last + 1}"].number_format = "0.00%"
r = last + 3
label(ws, r, "Per-second metrics (line chart data)", fill=SUB_FILL)
ps = pgq("SELECT stream_run_id, second_ts, events_ingested, events_malformed, avg_latency_ms, max_latency_ms FROM ops.stream_metrics_sec ORDER BY 1,2")
ps["second_ts"] = ps.second_ts.astype(str).str[:19]
ps[["avg_latency_ms", "max_latency_ms"]] = ps[["avg_latency_ms", "max_latency_ms"]].astype(float)
table(ws, ps, r + 1)
ws.freeze_panes = "A5"
img = XLImage(str(ROOT / "docs/img/dash2_stream.png")); img.width, img.height = 860, 440
ws.add_image(img, f"H{r + 1}")

# ---- Storage
ws = wb.create_sheet("Storage.Metrics")
title(ws, "Storage & staging metrics (latest ops.storage_snapshot) - data behind Dashboard 3", "Row count = SELECT COUNT(*); MB = pg_total_relation_size (Postgres) / DuckDB blocks × 256 KB / os.path.getsize (DuckDB file, lake dir); coverage = MAX(date) − MIN(date) and distinct year-months.", 12)
st = pgq("""SELECT layer, object_name, domain_name, object_type, row_count, size_mb, min_date, max_date, coverage_days, distinct_months
            FROM ops.storage_snapshot WHERE snapshot_ts = (SELECT max(snapshot_ts) FROM ops.storage_snapshot) ORDER BY 1,4,2""")
st["size_mb"] = st.size_mb.astype(float)
st[["min_date", "max_date"]] = st[["min_date", "max_date"]].astype(str).replace({"None": None, "NaT": None})
last = table(ws, st, 4, [20, 34, 20, 12, 13, 11, 12, 12, 12, 12, 16], fmt={"row_count": "#,##0", "size_mb": "#,##0.000"})
ods = [i for i in range(5, last + 1) if ws.cell(i, 1).value == "ODS (Postgres)"]
ws.cell(4, 11, "% of ODS rows").font = Font(name=F, bold=True); ws.cell(4, 11).fill = HEAD_FILL
for i in ods:
    ws.cell(i, 11, f"=E{i}/SUM($E${ods[0]}:$E${ods[-1]})").number_format = "0.0%"
r = last + 2
label(ws, r, "Growth per refresh (max rows per object and refresh)", fill=SUB_FILL)
gr = pgq("""SELECT object_name, max(row_count) FILTER (WHERE refresh_no=0) r0, max(row_count) FILTER (WHERE refresh_no=1) r1,
            max(row_count) FILTER (WHERE refresh_no=2) r2 FROM ops.storage_snapshot WHERE object_type IN ('staging','fact')
            GROUP BY 1 ORDER BY 1""")
gl = table(ws, gr, r + 1, fmt={"r0": "#,##0", "r1": "#,##0", "r2": "#,##0"})
ws.cell(r + 1, 5, "Growth R0→R2").font = Font(name=F, bold=True); ws.cell(r + 1, 5).fill = HEAD_FILL
for i in range(r + 2, gl + 1):
    ws.cell(i, 5, f"=IFERROR(D{i}/B{i}-1,0)").number_format = "0.0%"
ws.freeze_panes = "A5"
img = XLImage(str(ROOT / "docs/img/dash3_storage.png")); img.width, img.height = 860, 460
ws.add_image(img, f"G{r + 1}")

# ---- Query metrics
ws = wb.create_sheet("Query.Metrics")
title(ws, "Analytical query layer - execution time per widget and optimisation (ops.query_log) - Dashboard 4", "Each widget timed 3× per benchmark run, after every transform run (11 runs). Speed-up = raw star join ÷ optimised variant. Failed queries are deliberate fault injection (2 %: a missing column) to exercise the error-rate KPI.", 10)
qm = pgq("""SELECT widget, round(avg(duration_ms) FILTER (WHERE variant='raw star join' AND status='SUCCESS'),3) raw_ms,
            round(avg(duration_ms) FILTER (WHERE variant='pre-aggregated' AND status='SUCCESS'),3) preagg_ms,
            round(avg(duration_ms) FILTER (WHERE variant LIKE 'materialized%%' AND status='SUCCESS'),3) mv_ms,
            count(*) executions, count(*) FILTER (WHERE status='FAILED') failed
            FROM ops.query_log GROUP BY 1 ORDER BY 1""")
for c in ("raw_ms", "preagg_ms", "mv_ms"):
    qm[c] = qm[c].astype(float)
qm.columns = ["Widget", "Raw star join DuckDB (ms)", "Pre-aggregated gold DuckDB (ms)", "MV / indexed Postgres (ms)", "Executions", "Failed"]
last = table(ws, qm, 4, [44, 18, 18, 18, 12, 10, 16, 16, 14], fmt={c: "0.00" for c in qm.columns[1:4]})
for j, h in [(7, "Speed-up pre-agg (x)"), (8, "Speed-up MV (x)"), (9, "Error rate %")]:
    ws.cell(4, j, h).font = Font(name=F, bold=True); ws.cell(4, j).fill = HEAD_FILL
for i in range(5, last + 1):
    ws.cell(i, 7, f'=IFERROR(B{i}/C{i},"")').number_format = "0.0x"
    ws.cell(i, 8, f'=IFERROR(B{i}/D{i},"")').number_format = "0.0x"
    ws.cell(i, 9, f"=F{i}/E{i}").number_format = "0.0%"
ws.cell(last + 1, 1, "Overall").font = Font(name=F, bold=True)
for col in "BCD":
    ws[f"{col}{last + 1}"] = f"=AVERAGE({col}5:{col}{last})"; ws[f"{col}{last + 1}"].number_format = "0.00"
for col in "EF":
    ws[f"{col}{last + 1}"] = f"=SUM({col}5:{col}{last})"
ws[f"I{last + 1}"] = f"=F{last + 1}/E{last + 1}"; ws[f"I{last + 1}"].number_format = "0.0%"
r = last + 3
label(ws, r, "Daily active query count & error rate", fill=SUB_FILL)
dd = pgq("SELECT started_at::date::text AS run_day, count(*) queries, count(*) FILTER (WHERE status='FAILED') failed, round(avg(duration_ms)::numeric,2) avg_ms FROM ops.query_log GROUP BY 1")
dd["avg_ms"] = dd.avg_ms.astype(float)
table(ws, dd, r + 1)
r += 4
label(ws, r, "Optimisation techniques used", fill=SUB_FILL)
for i, t in enumerate([
        "Columnar storage + vectorised execution (DuckDB) for star-join scans over 595k facts - every raw widget < 70 ms.",
        "Pre-aggregated summary tables (gold.agg_*) rebuilt after each load ≈ materialized views in DuckDB - KPI tiles 13 ms → 0.5 ms.",
        "Postgres MATERIALIZED VIEWs (mv_channel_quarter, mv_forecast_vs_actual_hospital, mv_monthly_trend) + B-tree indexes on month/medicine for Grafana.",
        "Date-ordered fact inserts → zone-map pruning (partition-like); Hive-partitioned parquet lake by year/month.",
        "ART index on SalesTransactionID for drill-through point look-ups (≈3 ms).",
        "Note: when the raw query is already a few ms (hospital fact, 32k rows) pre-aggregation brings no gain - honest result kept in the table."], r + 1):
    ws.cell(i, 1, "• " + t).alignment = Alignment(wrap_text=False)
img = XLImage(str(ROOT / "docs/img/dash4_query.png")); img.width, img.height = 860, 440
ws.add_image(img, f"A{r + 9}")

# ---- KPI dictionary
ws = wb.create_sheet("KPI.Dictionary")
title(ws, "KPI dictionary - business and data-engineering KPIs implemented", None, 8)
kpi = pd.DataFrame([
    ["Net Sales Revenue", "Business", "Σ NetSalesAmountUSD", "FactPharmacySales", "Fully additive", "Analytical.Queries (BI dashboard: Milestone 2)"],
    ["Gross Margin %", "Business", "Σ GrossMargin ÷ Σ NetSales", "FactPharmacySales", "Non-additive ratio", "Analytical.Queries (BI dashboard: Milestone 2)"],
    ["Channel Revenue Share %", "Business", "Σ Net(channel) ÷ Σ Net(all) per quarter", "gold.agg_channel_summary", "Non-additive", "B"],
    ["Average Basket (USD)", "Business", "Σ Net ÷ Σ TransactionCount", "FactPharmacySales", "Non-additive", "B"],
    ["Discount Rate %", "Business", "Σ Discount ÷ Σ Gross", "FactPharmacySales", "Non-additive", "B (table)"],
    ["Units Sold / Net Units", "Business", "Σ QuantitySold; Σ (Qty − Returned)", "FactPharmacySales", "Fully additive", "Analytical.Queries (BI dashboard: Milestone 2)"],
    ["Actual-to-Forecast Ratio", "Business", "Σ Consumed ÷ Σ Forecast", "FactHospitalDemand", "Non-additive", "A"],
    ["Forecast Accuracy (1 − WMAPE)", "Business", "1 − Σ|Forecast − Consumed| ÷ Σ Consumed", "FactHospitalDemand", "Non-additive", "Analytical.Queries (BI dashboard: Milestone 2)"],
    ["Forecast Bias %", "Business", "Σ (Forecast − Consumed) ÷ Σ Consumed", "FactHospitalDemand", "Non-additive", "A (table)"],
    ["Fill Rate %", "Business", "Σ Received ÷ Σ Requested", "FactHospitalDemand", "Non-additive", "Analytical.Queries (BI dashboard: Milestone 2)"],
    ["Unfulfilled Demand (packs)", "Business", "Σ UnfulfilledDemandPacks", "FactHospitalDemand", "Fully additive", "A"],
    ["Stockout Days", "Business", "Σ StockoutDays", "FactHospitalDemand", "Fully additive", "A"],
    ["Stock Cover (months)", "Business", "ClosingStock(month) ÷ Consumed(month)", "FactHospitalDemand", "Semi-additive (not over time)", "A (Semaglutide)"],
    ["Velocity (units/day, 90d)", "Business", "(pharmacy units + hospital consumption, last 90 days) ÷ 90", "gold.agg_medicine_velocity", "Non-additive", "C"],
    ["Fast / Slow mover class", "Business", "percent_rank of velocity: top 20 % / bottom 20 %", "gold.agg_medicine_velocity", "Attribute", "C"],
    ["Batch Load Duration (s)", "DE - batch", "Timestamp_end − Timestamp_start per file", "ops.batch_load_log", "—", "1"],
    ["Rows Processed per Batch", "DE - batch", "len(df) read; loaded vs rejected", "ops.batch_load_log", "—", "1"],
    ["Batch Success Rate %", "DE - batch", "successful runs ÷ attempted runs × 100", "ops.batch_load_log", "—", "1"],
    ["Stream Throughput (events/s)", "DE - stream", "events ingested ÷ stream duration (and per second)", "ops.stream_run_log / stream_metrics_sec", "—", "2"],
    ["End-to-End Latency (ms)", "DE - stream", "DB commit timestamp − event creation timestamp", "ops.stream_metrics_sec", "—", "2"],
    ["Malformed / Dropped Records", "DE - stream", "try/except counter in consumer validation", "ops.stream_run_log, ods.rejected_records", "—", "2"],
    ["Table Row Count", "DE - storage", "SELECT COUNT(*) per table", "ops.storage_snapshot", "—", "3"],
    ["Storage Footprint (MB)", "DE - storage", "pg_total_relation_size; os.path.getsize(DuckDB file)", "ops.storage_snapshot", "—", "3"],
    ["Date Coverage Span", "DE - storage", "MAX(date) − MIN(date); distinct year-months", "ops.storage_snapshot", "—", "3"],
    ["Query Execution Time (ms)", "DE - query", "time.perf_counter() wrapper per query", "ops.query_log", "—", "4"],
    ["Daily Active Query Count", "DE - query", "count of executed queries per day", "ops.query_log", "—", "4"],
    ["Query Error Rate %", "DE - query", "failed ÷ executed × 100", "ops.query_log", "—", "4"],
], columns=["KPI", "Area", "Formula", "Source", "Additivity", "Dashboard"])
table(ws, kpi, 3, [32, 14, 58, 40, 26, 14])

# ---- Dashboards
ws = wb.create_sheet("Dashboards")
title(ws, "Data-engineering dashboards (Grafana, provisioned as code, auto-refresh 10 s) - panels and the story they tell", "Milestone 1 scope: batch ingestion, streaming ingestion, storage & staging, analytical query layer. The SDI business (BI) dashboards are delivered in Milestone 2.", 6)
db = []
for f in sorted((ROOT / "grafana/dashboards").glob("*.json")):
    d = json.loads(f.read_text())
    for p in d["panels"]:
        db.append([d["title"], p["title"], p["type"], p["targets"][0]["rawSql"][:250]])
r = table(ws, pd.DataFrame(db, columns=["Dashboard", "Panel", "Visual", "SQL (truncated)"]), 3, [44, 60, 12, 120])
r += 2
label(ws, r, "Story each dashboard tells (from the 16-Nov-2026 run)", fill=SUB_FILL)
for i, t in enumerate([
        "1 Batch: 21/21 loads succeeded (100 %); the 500k-row sales history is the slowest file (15 s, COPY-bound) while the 45k-row Excel quarter takes as long (15-17 s, parse-bound) → Excel parsing is the bottleneck to optimise, not Postgres. 278 bad rows were stopped at the door.",
        "2 Streaming: ~141 events/s sustained with a visible ±35 % wave and no back-pressure; avg latency ≈ 0.29 s, p95 ≈ 0.53 s (micro-batch flush every 0.5 s / 200 events); 99 malformed events (1.4 %) quarantined by reason.",
        "3 Storage: sales is 53 % of ODS rows but 62 % of MB; the DuckDB mart holds the same 595k facts in 74 MB vs 363 MB raw in the ODS (≈5x compression); every time-based domain covers 42 months (2023-01 → 2026-06) and history grows append-only.",
        "4 Query: every widget is sub-second (p95 48 ms, slowest 0.22 s on a cold first run); pre-aggregation makes KPI tiles and channel split 28-50x faster, while small-fact widgets gain nothing - optimisation is targeted, not blanket. Error rate 2.3 % = injected faults only.",
        ], r + 1):
    c = ws.cell(i, 1, t); c.alignment = WRAP
    ws.merge_cells(start_row=i, start_column=1, end_row=i, end_column=4); ws.row_dimensions[i].height = 34

# ---- Analytical queries
ws = wb.create_sheet("Analytical.Queries")
title(ws, "Dimensional queries (DuckDB SQL) with results from the refreshed mart", None, 8)
QUERIES = [
    ("Q1 Drill-across H1-2026: pharmacy sales vs hospital demand by disease category", None, q1),
    ("Q2 Net sales and GM% by year and channel group (SCD-2 prices applied point-in-time)", None, q3),
    ("Q3 Top hospital unfulfilled demand H1-2026 by medicine", """SELECT m.generic_name, m.therapeutic_class, d.quarter_name, sum(f.unfulfilled_demand_packs) unfulfilled, sum(f.stockout_days) stockout_days,
  count(DISTINCT f.hospital_key) FILTER (WHERE f.unfulfilled_demand_packs>0) hospitals
FROM dwh.fact_hospital_demand f JOIN dwh.dim_medicine m USING (medicine_key) JOIN dwh.dim_date d ON d.date_key=f.demand_month_key
WHERE d.year=2026 GROUP BY ALL HAVING sum(f.unfulfilled_demand_packs)>0 ORDER BY unfulfilled DESC LIMIT 10""", None),
    ("Q4 Semaglutide shortage: forecast vs actual and stock cover by month", """SELECT d.year_month, sum(forecast_demand_packs) forecast, sum(consumed_quantity_packs) consumed,
  round(sum(consumed_quantity_packs)/sum(forecast_demand_packs),3) actual_to_forecast, sum(received_quantity_packs) received,
  sum(closing_stock_packs) closing_stock, round(sum(closing_stock_packs)/sum(consumed_quantity_packs),2) months_cover
FROM dwh.fact_hospital_demand f JOIN dwh.dim_medicine m USING (medicine_key) JOIN dwh.dim_date d ON d.date_key=f.demand_month_key
WHERE m.medicine_id='MED009' AND d.year_month >= '2025-10' GROUP BY 1 ORDER BY 1""", None),
    ("Q5 Cold-chain medicines: 90-day velocity vs portfolio rank", "SELECT velocity_rank, generic_name, therapeutic_class, pharmacy_units_per_day, round(hosp_consumed_90d/90.0,2) hospital_units_per_day, velocity_class FROM gold.agg_medicine_velocity WHERE is_cold_chain ORDER BY 1", None),
    ("Q6 E-commerce vs store: return rate and discount by customer segment (2025-26)", """SELECT sp.sales_channel, sp.customer_segment, count(*) txns, round(100.0*sum(returned_quantity_packs)/sum(quantity_sold_packs),2) return_rate_pct,
  round(100*sum(discount_amount_usd)/sum(gross_sales_amount_usd),2) discount_pct
FROM dwh.fact_pharmacy_sales f JOIN dwh.dim_sales_profile sp USING (sales_profile_key) JOIN dwh.dim_date d ON d.date_key=f.sales_date_key
WHERE d.year>=2025 GROUP BY ALL ORDER BY 1,2""", None),
]
QUERIES[0] = (QUERIES[0][0], "WITH s AS (...pharmacy units/net by disease, year 2026...), h AS (...hospital consumed/unfulfilled/stockout by disease, 2026...) SELECT * FROM s JOIN h USING (disease_category)", q1)
QUERIES[1] = (QUERIES[1][0], "SELECT d.year, CASE WHEN sp.sales_channel='Ecommerce' THEN 'E-commerce' WHEN p.pharmacy_type='Hospital Pharmacy' THEN 'Hospital' ELSE 'Retail' END ch, sum(net), 100*sum(gm)/sum(net) FROM fact_pharmacy_sales JOIN dim_date/dim_pharmacy/dim_sales_profile GROUP BY ALL", q3)
r = 3
for name, sql, res in QUERIES:
    label(ws, r, name, fill=SUB_FILL)
    ws.cell(r + 1, 1, sql).alignment = WRAP
    ws.cell(r + 1, 1).font = Font(name="Consolas", size=9)
    ws.merge_cells(start_row=r + 1, start_column=1, end_row=r + 1, end_column=8)
    ws.row_dimensions[r + 1].height = 70
    if res is None:
        res = DK.execute(sql).df()
    r = table(ws, res.round(3), r + 2) + 2
for j, w in enumerate([26, 20, 16, 16, 16, 16, 16, 16], 1):
    ws.column_dimensions[get_column_letter(j)].width = w
ws.freeze_panes = None

# ---- Assumptions
ws = wb.create_sheet("Assumptions")
title(ws, "Project assumptions (Phase 1)", None, 4)
asm = [
    "Scope of the SDI mart = 01 master, 05 pharmacy sales, 06 hospital demand. 02/03/04/07 are still generated, ingested and stored in the ODS (storage dashboard covers all 7 domains) but modelled in Phases 2-3.",
    "Grain: sales fact = one transaction (one medicine); hospital fact = hospital × medicine × month snapshot. Stock balances are semi-additive (never summed over time).",
    "Channel groups (used by the analytical queries): E-commerce = SalesChannel 'Ecommerce'; Hospital = physical sales at a Hospital Pharmacy; Retail = physical sales at Chain/Independent pharmacies.",
    "Only 3 SKUs are cold-chain (2-8 °C) in the source (Insulin Glargine, Insulin Aspart, Semaglutide) + MED064 launched in refresh 2; the fast/slow ranking is therefore computed over all SKUs with cold-chain highlighted.",
    "Master GTIN14 is corrupted by Excel (9.506E+12) in the source; it is repaired from the 05/06 GTINs (GS1 check digit validated) - Type-1 attribute.",
    "SCD policy: price, pack, supplier/plant, Rx class, status = Type 2; descriptive names/storage texts = Type 1; DimDate Type 0; junk dimension insert-only.",
    "Late changes: a new SCD-2 version starts at the file's EffectiveFromDate (master) or the first sales date / demand month in which the new attribute values appear (pharmacy / hospital).",
    "Unknown / not-applicable members use key −1 (sales at non-hospital pharmacies → DimHospital −1). No fact row is dropped for a failed lookup.",
    "The warehouse is append-only: refreshes are incremental by watermark (_ods_row_id); duplicate business keys are ignored (idempotent re-runs); duplicate files are detected by sha256.",
    "Oversampling volumes, growth (8 %/yr sales, 4 %/yr hospital demand), seasonality and scenarios are documented in sheet Oversampling; Jan/Dec POS spikes in the source are treated as lot-posting artefacts.",
    "Streaming = POS events of the last 7 days of each quarter replayed at ~120 events/s (configurable). In production this would be Kafka/MQTT; the Airflow micro-batch pattern (every 5 min) is the course-required design.",
    "Ingestion latency/throughput figures come from one laptop-class container (Postgres 16, DuckDB 1.1, Airflow 2.10.5 LocalExecutor); absolute numbers will differ on group machines, ratios will not.",
    "Dashboards are built in Grafana (provisioned JSON, auto-refresh 10 s) because it shows refreshes live without manual republishing; all panels read Postgres (ops.* and mart_serving.*).",
    "Query fault injection (2 %) and data-quality injection (0.3 % batch, 1.5 % stream) are deliberate so the error-rate / rejection metrics are demonstrable; they are labelled as such everywhere.",
]
for i, a in enumerate(asm, 3):
    ws.cell(i, 1, i - 2).font = Font(name=F, bold=True)
    ws.cell(i, 2, a).alignment = WRAP
    ws.row_dimensions[i].height = 34
ws.column_dimensions["A"].width = 5; ws.column_dimensions["B"].width = 150

# ---- Mart sample
ws = wb.create_sheet("Mart.Sample")
title(ws, "Sample rows from the implemented star schema (DuckDB)", None, 12)
r = 3
for t, sql in [("dwh.fact_pharmacy_sales (latest streamed rows)", "SELECT * EXCLUDE (dw_loaded_at) FROM dwh.fact_pharmacy_sales WHERE ingest_mode='stream' ORDER BY sales_key DESC LIMIT 8"),
               ("dwh.fact_hospital_demand (Semaglutide, Jun-2026)", "SELECT * EXCLUDE (dw_loaded_at) FROM dwh.fact_hospital_demand WHERE demand_month_key=20260601 AND medicine_key IN (SELECT medicine_key FROM dwh.dim_medicine WHERE medicine_id='MED009') LIMIT 8"),
               ("dwh.dim_date", "SELECT * FROM dwh.dim_date WHERE date_key IN (-1, 20260101, 20260401, 20260630)"),
               ("dwh.dim_medicine (current, cold chain)", "SELECT * EXCLUDE (scd1_hash, scd2_hash) FROM dwh.dim_medicine WHERE is_cold_chain AND is_current"),
               ("dwh.dim_pharmacy", "SELECT * EXCLUDE (scd2_hash) FROM dwh.dim_pharmacy ORDER BY pharmacy_key LIMIT 8"),
               ("dwh.dim_hospital", "SELECT * EXCLUDE (scd2_hash) FROM dwh.dim_hospital ORDER BY hospital_key LIMIT 8"),
               ("dwh.dim_sales_profile (junk)", "SELECT * EXCLUDE (profile_hash) FROM dwh.dim_sales_profile ORDER BY sales_profile_key LIMIT 8")]:
    label(ws, r, t, fill=SUB_FILL)
    r = table(ws, DK.execute(sql).df(), r + 1) + 2
ws.freeze_panes = None
for j in range(1, 45):
    ws.column_dimensions[get_column_letter(j)].width = 15

# ---- order & tab colours
order = ["ReadMe", "Business.Req.XRay", "OLTP.XRay", "Transform.OLTP", "Dim.Tables", "Fact.Table", "Star.Schema",
         "Bus.Matrix", "Data.Profiling", "Data.Quality", "Source.to.Target", "SCD.History", "Airflow.DAGs", "Oversampling",
         "Ingestion.Metrics", "Streaming.Metrics", "Storage.Metrics", "Query.Metrics", "KPI.Dictionary", "Dashboards",
         "Analytical.Queries", "Assumptions", "Mart.Sample"]
wb._sheets = [wb[n] for n in order]
for n in order[7:]:
    wb[n].sheet_properties.tabColor = "2A78D6"
wb.active = 0
OUT.parent.mkdir(parents=True, exist_ok=True)
wb.save(OUT)
print("saved", OUT, len(order), "sheets")
