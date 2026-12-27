"""Builds the two Phase-2 workbooks from a finished pipeline run (R0 -> R1 -> R2):

    docs/Phase.2.DWH.Excel.xlsx  - sources, generator, ingestion, dimensional model, ETL mapping, partitions, DQ,
                                   storage, query layer, data-engineering dashboard
    docs/Phase.2.BI.Excel.xlsx   - business questions, KPI definitions, live KPI formulas, stock status &
                                   replenishment (editable thresholds), near-expiry matrix, FEFO scorecard,
                                   refresh evidence, scenario tests, dashboard specs, insights

Reads Postgres (ops.*, mart_serving.inv_*), the DuckDB mart and the source CSVs.
    SDI_PG_DSN=... SDI_WAREHOUSE_DIR=... python scripts/build_phase2_excels.py
"""
import json
import os
import sys
from pathlib import Path

import duckdb
import openpyxl
import pandas as pd
import psycopg2
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.drawing.image import Image as XLImage
from openpyxl.formatting.rule import CellIsRule, ColorScaleRule, DataBarRule, FormulaRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.formula import ArrayFormula
from openpyxl.worksheet.hyperlink import Hyperlink  # noqa: F401

from xl_style import BORDER, F, HEAD_FILL, INPUT_FONT, SUB_FILL, WRAP, label, table, title

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "include"))
IMG = ROOT / "docs" / "img"
DSN = os.getenv("SDI_PG_DSN", "host=localhost dbname=pharma_dwh user=airflow password=airflow")
DUCK = Path(os.getenv("SDI_WAREHOUSE_DIR", str(ROOT / "warehouse"))) / "sdi_mart.duckdb"
SRC = Path(os.getenv("SDI_DATA_DIR", str(ROOT / "data"))) / "source"
LAKE = Path(os.getenv("SDI_DATA_DIR", str(ROOT / "data"))) / "lake" / "gold" / "fact_inventory_snapshot"
PG = psycopg2.connect(DSN)
DK = duckdb.connect(str(DUCK), read_only=True)
GROUP = "Abrar Jameel Khatri (ERP 36241) · Muhammad Taqi Salehi (ERP 36235)"
RED, AMBER, GREEN, PURPLE = (PatternFill("solid", fgColor=c) for c in ("F8CBAD", "FFE699", "C6EFCE", "D9D2E9"))
INV_T = "('dwh.fact_inventory_snapshot','dwh.fact_inbound_delivery','dwh.fact_manufacturing_batch','dwh.dim_batch')"


def pg(sql):
    return pd.read_sql(sql, PG)


def dk(sql):
    return DK.execute(sql).df()


def para(ws, r, text, cols=10, h=30, bold=False):
    c = ws.cell(r, 1, text)
    c.alignment = WRAP
    c.font = Font(name=F, size=10, bold=bold)
    ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=cols)
    ws.row_dimensions[r].height = h


def put_img(ws, name, anchor, w):
    img = XLImage(str(IMG / name))
    img.height = int(w * img.height / img.width)
    img.width = w
    ws.add_image(img, anchor)


def chart(ch, t, xt=None, yt=None, w=22, h=9):
    ch.title = t
    ch.roundedCorners = False
    ch.legend.position = "b"
    ch.legend.overlay = False
    ch.x_axis.delete = False
    ch.y_axis.delete = False
    if xt:
        ch.x_axis.title = xt
    if yt:
        ch.y_axis.title = yt
    ch.width, ch.height = w, h
    return ch


def widths(ws, ws_widths):
    for j, w in enumerate(ws_widths, 1):
        ws.column_dimensions[get_column_letter(j)].width = w


def fcell(ws, r, c, formula, fmt=None, bold=False):
    cell = ws.cell(r, c, formula)
    cell.font = Font(name=F, size=10, bold=bold)
    cell.border = BORDER
    if fmt:
        cell.number_format = fmt
    return cell


def readme(wb, name, subtitle, sheets, notes):
    ws = wb.active
    ws.title = "ReadMe"
    title(ws, name, subtitle, width=6)
    r = 4
    for k, v in (("Course", "Data Analytics and Warehousing, IBA Karachi, Fall 2026"),
                 ("Project", "Pharma Cold-Chain DWH + BI - Phase 2: Inventory, Expiry & Replenishment data mart"),
                 ("Group", GROUP), ("Run of record", "Docker/Airflow pipeline, refresh R0 (history 2023-2025) -> R1 (Q1-2026) -> R2 (Q2-2026)"),
                 ("Data as of", str(dk("SELECT max(full_date) FROM dwh.fact_inventory_snapshot f JOIN dwh.dim_date d ON d.date_key=f.snapshot_date_key").iloc[0, 0])[:10])):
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


# ===================================================================================== DWH workbook
def dwh_workbook():
    wb = openpyxl.Workbook()
    sheets = [
        ("Requirements", "Phase-2 specification items mapped to where they are implemented and the evidence sheet"),
        ("Architecture", "Pipeline architecture and the inv_04_inventory_mart DAG (tasks, dependencies, mapping)"),
        ("Source_Profile", "02 manufacturing, 03 deliveries, 04 warehouse snapshots: rows, keys, date ranges, integrity"),
        ("Source_Columns", "Every source column profiled (type, nulls, distinct, min/max, example) and its target"),
        ("Generator", "Oversampling of 02/03/04 per refresh: method, scenarios injected, rows generated"),
        ("Ingestion", "File-watcher batch loads of the 02/03/04 files: rows, rejects, durations (live formulas)"),
        ("Validation", "Validation rules for the inventory files and the rows they rejected"),
        ("Bus_Matrix", "Enterprise bus matrix: 5 facts x conformed dimensions (Phase 1 + Phase 2)"),
        ("Star_Schema", "Phase-2 fact constellation diagram and the grain of each fact"),
        ("Dimensions", "Each dimension: SCD type, keys, attributes, unknown member, row count"),
        ("Facts", "Each fact: type, grain, measures and their additivity, partitioning"),
        ("Column_Dictionary", "All Phase-2 warehouse columns (DuckDB DESCRIBE) with role"),
        ("ETL_Mapping", "Source -> target column mapping and transformation rules for the 3 facts"),
        ("Inferred_Members", "Late-arriving batch keys loaded as inferred DimBatch members, per refresh"),
        ("Partitions", "FactInventorySnapshot partitions by SnapshotDate month: rows, lots, refresh, parquet size"),
        ("DQ_Checks", "13 data-quality checks on the inventory mart, results per refresh"),
        ("Transform_Log", "Inventory transform steps (extract, SCD, partitions, DQ) with timings"),
        ("Storage", "Row counts and footprint of the Phase-2 tables by layer (ODS, DWH, serving, lake)"),
        ("Query_Layer", "Inventory widget queries: raw star join vs pre-aggregated vs Postgres serving (speed-up formulas)"),
        ("DE_Dashboard", "Data-engineering dashboard 9 (preview) and its panels"),
        ("Assumptions", "Modelling and data assumptions with their reasons"),
    ]
    readme(wb, "Phase.2.DWH.Excel - Inventory, Expiry & Replenishment data mart (data engineering & DWH)",
           "Everything about how the Phase-2 mart is built: sources, oversampling, ingestion, dimensional model, ETL, partitions, "
           "data quality, storage and query layer. The BI side (KPIs, dashboards, insights) is in Phase.2.BI.Excel.", sheets,
           ["Numbers come from the run of record (R0 -> R1 -> R2). Cells in black bold are live Excel formulas over the data on the same sheet.",
            "Blue cells are inputs / assumptions you can change. Most tables keep their header row fixed when you scroll; click a sheet name above to jump to it."])

    # ---------------------------------------------------------------- Requirements
    ws = wb.create_sheet("Requirements")
    title(ws, "Phase-2 requirements -> implementation -> evidence", width=4)
    req = pd.DataFrame([
        ["Input datasets 02, 03, 04 (+ conformed Dim_Medicine)", "ods.src_02/03/04 -> FactManufacturingBatch, FactInboundDelivery, FactInventorySnapshot; DimMedicine shared with Phase 1", "Source_Profile, Bus_Matrix"],
        ["Automate daily snapshot extraction in Airflow", "DAG inv_04_inventory_mart scheduled @daily (and triggered by the master refresh): ready_to_run guard -> extract_snapshot_days (watermark on ODS) -> load_snapshot_partition mapped per SnapshotDate month", "Architecture, Transform_Log"],
        ["Dynamic inventory metric: Stockout Risk", "gold.inv_daily / inv_status_latest: days of cover = available / 28-day avg daily shipments; Stockout / At risk (<14 d) / Overstock (>180 d)", "Phase.2.BI.Excel: Stock_Status"],
        ["Dynamic inventory metric: FEFO Compliance %", "gold.inv_fefo_monthly: FEFO-compliant picking lines / picking lines per warehouse x month", "Phase.2.BI.Excel: FEFO_Scorecard"],
        ["Dynamic inventory metric: Days Remaining Shelf Life", "fact.days_to_expiry, gold.inv_shelf_life (stock-weighted days, % of shelf life left, below min sellable life)", "Phase.2.BI.Excel: Shelf_Life"],
        ["Partition snapshot facts by SnapshotDate", "Mapped task per month; parquet lake Hive partitions snapshot_year=/snapshot_month=; fact ordered by date (zone maps)", "Partitions"],
        ["Star schema / fact constellation, DWH paraphernalia", "3 fact types (periodic, accumulating, transactional), SCD1 dims, SCD2 conformed DimMedicine, junk dim, role-playing dates, inferred members, degenerate dims", "Star_Schema, Dimensions, Facts"],
        ["Oversampling with 2 refreshes", "Coherent quarter per refresh for 02/03/04 with scenarios (overstock, FEFO lapse, Semaglutide shortage, new SKU, near-expiry wave)", "Generator"],
        ["Solve the business problem: from symptom to action", "gold_inventory_actions.sql: position plan, transfer plan, action plan, lot run-down, receipt cover, write-off trace, alert back-test; 4 rules checked before every publish",
         "Phase.2.BI.Excel: Drilldown_Story, Action_Plan"],
        ["Data-engineering dashboards", "Grafana 1-4 (batch, stream, storage, query) cover all 7 files; 9 = inventory pipeline", "DE_Dashboard, Ingestion, Storage, Query_Layer"],
        ["BI dashboards: stockout vs overstock, near-expiry matrix, FEFO per warehouse", "Grafana 10-14 (Postgres mart_serving.inv_*)", "Phase.2.BI.Excel"],
    ], columns=["Requirement (project plan, Phase 2)", "How it is implemented", "Evidence"])
    table(ws, req, 3, widths=[48, 110, 34])

    # ---------------------------------------------------------------- Architecture
    ws = wb.create_sheet("Architecture")
    title(ws, "Architecture and Airflow orchestration (Phase 2)", width=8)
    put_img(ws, "inv_architecture.png", "A3", 980)
    tasks = pd.DataFrame([
        ["sdi_99_master_refresh", "generate_new_quarter -> batch_ingestion -> stream_ingestion -> transform_and_load -> inventory_mart", "TriggerDagRunOperator, wait_for_completion", "1 click = 1 refresh (refresh_no param)"],
        ["inv_04_inventory_mart", "schedule @daily + trigger from sdi_99", "schedule='@daily', catchup=False", "daily snapshot extraction; the master refresh also triggers it after the SDI transform"],
        ["inv_04_inventory_mart", "ready_to_run", "@task.short_circuit", "a scheduled run continues only if no refresh is running/queued and DimMedicine exists; triggered runs always continue"],
        ["inv_04_inventory_mart", "extract_snapshot_days", "@task -> list of SnapshotDate months", "ODS delta (rows above watermark) of 02/03/04 copied to DuckDB stage.inv_0x"],
        ["inv_04_inventory_mart", "load_dims_and_supply", "@task", "DimWarehouse/Plant/Carrier (SCD1), DimBatch (+inferred), DimInventoryProfile (junk), FactManufacturingBatch, FactInboundDelivery"],
        ["inv_04_inventory_mart", "load_snapshot_partition", "dynamic task mapping .expand(month=...), max_active_tis_per_dag=1", "one task per SnapshotDate month -> FactInventorySnapshot (DuckDB single writer)"],
        ["inv_04_inventory_mart", "finalize_and_dq", "trigger_rule none_failed", "advance watermarks, 13 DQ checks -> ops.dq_results"],
        ["inv_04_inventory_mart", "publish.build_gold / export_lake / publish_serving", "task group", "gold_inventory.sql (12 tables) -> parquet partitions + Postgres mart_serving + MV"],
        ["inv_04_inventory_mart", "storage_snapshot, query_benchmark", "trigger_rule all_done", "ops.storage_snapshot, ops.query_log (DE dashboards 3, 4)"],
    ], columns=["DAG", "Task(s)", "Airflow feature", "What it does"])
    table(ws, tasks, 25, widths=[26, 60, 46, 90])

    # ---------------------------------------------------------------- Source profile
    ws = wb.create_sheet("Source_Profile")
    title(ws, "Source datasets 02 / 03 / 04 - profile and referential integrity", "History file = provided 2023-2025 csv; refresh rows = loaded into the ODS by R1 and R2.", width=9)
    m = pd.read_csv(SRC / "02_manufacturing_data.csv", dtype=str, keep_default_na=False)
    s = pd.read_csv(SRC / "03_manufacturer_delivery_data.csv", dtype=str, keep_default_na=False)
    w = pd.read_csv(SRC / "04_warehouse_data.csv", dtype=str, keep_default_na=False)
    ods = pg("""SELECT domain_code, refresh_no, sum(rows_loaded) loaded, sum(rows_rejected) rejected FROM ops.batch_load_log
                WHERE domain_code IN ('02','03','04') AND status='SUCCESS' GROUP BY 1,2""")
    prof = []
    for code, df, pk, dcol, nm in (("02", m, ["ManufacturingOrderID"], "OrderDate", "Manufacturing (batches)"),
                                   ("03", s, ["ShipmentID", "ShipmentLineNumber"], "DispatchDate", "Manufacturer delivery (shipment lines)"),
                                   ("04", w, ["InventorySnapshotID"], "SnapshotDate", "Warehouse lot daily snapshots")):
        o = ods[ods.domain_code == code].set_index("refresh_no")
        prof.append([code, nm, len(df), len(df.columns), " + ".join(pk), int(df.duplicated(pk).sum()), df[dcol].min(), df[dcol].max(),
                     df[dcol].str[:7].nunique(), int(o.loaded.get(1, 0)), int(o.loaded.get(2, 0)), int(o.rejected.sum())])
    p = pd.DataFrame(prof, columns=["Code", "Dataset", "History rows", "Columns", "Primary key", "Duplicate keys", "First date", "Last date",
                                    "Months", "R1 rows loaded", "R2 rows loaded", "Rows rejected (R0-R2)"])
    last = table(ws, p, 4, widths=[7, 36, 13, 9, 34, 11, 12, 12, 9, 13, 13, 16])
    r = last + 1
    label(ws, r, "Total")
    for col in (3, 10, 11, 12):
        fcell(ws, r, col, f"=SUM({get_column_letter(col)}5:{get_column_letter(col)}{last})", "#,##0", bold=True)
    r += 2
    label(ws, r, "Referential integrity in the history files (share of child rows whose parent key exists)", fill=SUB_FILL)
    ri = pd.DataFrame([
        ["04 -> 03", "InboundShipmentID -> ShipmentID", round(100 * w.InboundShipmentID.isin(s.ShipmentID).mean(), 2)],
        ["04 -> 02", "ProductionBatchID -> ProductionBatchID", round(100 * w.ProductionBatchID.isin(m.ProductionBatchID).mean(), 2)],
        ["03 -> 02", "ProductionBatchID -> ProductionBatchID", round(100 * s.ProductionBatchID.isin(m.ProductionBatchID).mean(), 2)],
        ["03 -> 02", "ManufacturingOrderID -> ManufacturingOrderID", round(100 * s.ManufacturingOrderID.isin(m.ManufacturingOrderID).mean(), 2)],
    ], columns=["Link", "Keys", "Rows matched %"])
    table(ws, ri, r + 1)
    r += 8
    label(ws, r, "Warehouses in 04 (capacity used for utilisation %)", fill=SUB_FILL)
    wh = w.groupby(["WarehouseID", "WarehouseName"]).agg(capacity=("WarehouseTotalCapacityPacks", "first"), lots=("WarehouseLotID", "nunique"),
                                                          rows=("InventorySnapshotID", "count"), medicines=("MedicineID", "nunique")).reset_index()
    wh["capacity"] = wh.capacity.astype(int)
    table(ws, wh, r + 1, fmt={"capacity": "#,##0", "rows": "#,##0"})
    ws.freeze_panes = "A5"

    # ---------------------------------------------------------------- Source columns
    ws = wb.create_sheet("Source_Columns")
    title(ws, "Source column profile (history files) and target in the mart", width=10)
    tgt = {"SnapshotDate": "snapshot_date_key (DimDate role)", "BatchExpiryDate": "expiry_date_key (DimDate role)", "WarehouseID": "warehouse_key (DimWarehouse)",
           "MedicineID": "medicine_key (DimMedicine SCD2, point-in-time)", "ProductionBatchID": "batch_key (DimBatch)", "WarehouseLotID": "warehouse_lot_id (degenerate)",
           "InventorySnapshotID": "inventory_snapshot_id (degenerate)", "InboundShipmentID": "inbound_shipment_id (degenerate)",
           "InventoryStatus": "DimInventoryProfile (junk)", "StorageCondition": "DimInventoryProfile (junk)", "StockoutFlag": "DimInventoryProfile (junk)",
           "NearExpiryFlag": "DimInventoryProfile (junk)", "FEFOComplianceFlag": "DimInventoryProfile (junk)", "CycleCountPerformedFlag": "DimInventoryProfile (junk)",
           "WarehouseActivityStatus": "DimInventoryProfile (junk)", "PlantID": "plant_key (DimPlant)", "OriginPlantID": "plant_key (DimPlant)",
           "CarrierID": "carrier_key (DimCarrier)", "DestinationWarehouseID": "warehouse_key (DimWarehouse)", "WarehouseName": "DimWarehouse.warehouse_name",
           "WarehouseTotalCapacityPacks": "DimWarehouse.total_capacity_packs", "DestinationCity": "DimWarehouse.city", "DestinationState": "DimWarehouse.state / region"}
    rows = []
    for code, df in (("02", m), ("03", s), ("04", w)):
        for c in df.columns:
            v = df[c]
            num = pd.to_numeric(v, errors="coerce")
            is_num = num.notna().mean() > 0.95
            role = ("date" if "Date" in c or "Timestamp" in c else "key" if c.endswith("ID") or c in ("ShipmentLineNumber", "SSCC18", "GTIN14", "SealNumber")
                    else "flag" if c.endswith("Flag") else "measure" if is_num else "attribute")
            target = tgt.get(c, (c[0].lower() + "".join("_" + ch.lower() if ch.isupper() else ch for ch in c[1:])).replace("_quantity_packs", "_qty_packs")
                             if role in ("measure", "flag") else "-")
            rows.append([code, c, role, "numeric" if is_num else "text", int((v.isna() | (v == "")).sum()), v.nunique(),
                         str(num.min() if is_num else v.min())[:20], str(num.max() if is_num else v.max())[:20], str(v.iloc[0])[:28], target])
    table(ws, pd.DataFrame(rows, columns=["File", "Column", "Role", "Type", "Nulls", "Distinct", "Min", "Max", "Example", "Target in mart"]), 3,
          widths=[6, 32, 10, 9, 8, 9, 14, 14, 26, 44])

    # ---------------------------------------------------------------- Generator
    ws = wb.create_sheet("Generator")
    title(ws, "Oversampling of the inventory sources (refresh = one new quarter)", width=8)
    para(ws, 3, "Method: the same quarter of 2025 is the template for each new quarter (time-shifted by whole years, so seasonality, lot sizes and expiry "
         "profiles stay realistic). Manufacturing orders, batches, shipments and lots get NEW business keys, re-issued consistently across 02, 03 and 04, "
         "so 04 -> 03 -> 02 integrity holds. Scenario changes alter receipts / expiry dates, then each affected lot's daily balance is re-rolled so "
         "closing = opening + received + transfer-in - shipped - transfer-out - damaged - expired + adjustment stays true. 0.3 % deliberately invalid "
         "rows are injected into 04 so the validation step has something to reject.", cols=8, h=75)
    gen = pg("""SELECT refresh_no, domain_code, file_name, rows_generated, bad_rows_injected, period_start, period_end FROM ops.generation_log
                WHERE domain_code IN ('02','03','04') ORDER BY refresh_no, domain_code""")
    last = table(ws, gen, 5, widths=[11, 12, 46, 15, 17, 13, 13, 10])
    fcell(ws, last + 1, 4, f"=SUM(D6:D{last})", "#,##0", bold=True)
    fcell(ws, last + 1, 5, f"=SUM(E6:E{last})", "#,##0", bold=True)
    label(ws, last + 1, "Total generated")
    r = last + 3
    label(ws, r, "Business scenarios injected (what the BI dashboards must detect)", fill=SUB_FILL)
    scn = pd.DataFrame([
        [1, "Q1-2026", "MRP over-plan: receipts of MED012 (Valsartan) and MED021 (Formoterol) at WH002 Midwest x2.6", "Overstock at WH002 (days of cover > 180)", "Dashboard 10"],
        [1, "Q1-2026", "WMS change at WH004 West: 18 % of picking lines not first-expired-first-out", "FEFO compliance at WH004 drops below 80 %", "Dashboard 12"],
        [2, "Q2-2026", "Semaglutide (MED009) API shortage: inbound cut to 35 % (same SKU as the Phase-1 hospital shortage)", "Smaller Semaglutide delivery and stockout at WH006", "Dashboard 10"],
        [2, "Q2-2026", "Launch of cold-chain SKU MED064 Insulin Degludec (cloned from MED007 at 40 % volume)", "New SKU appears in stock and expiry views", "Dashboards 10-11"],
        [2, "Q2-2026", "Supplier recall notice pulls expiry of 2-8 C lots at WH006 forward to 25-95 days after quarter end", "Near-expiry value jumps at the cold-chain hub", "Dashboard 11"],
    ], columns=["Refresh", "Quarter", "Scenario", "Expected signal", "Where"])
    table(ws, scn, r + 1, widths=[11, 12, 46, 15, 17, 13, 13, 10])
    for col, wd in zip("ABCDE", (9, 10, 95, 48, 16)):
        ws.column_dimensions[col].width = wd

    # ---------------------------------------------------------------- Ingestion
    ws = wb.create_sheet("Ingestion")
    title(ws, "Batch ingestion of the inventory files (file-watcher -> validation -> Postgres ODS)", width=10)
    bl = pg("""SELECT refresh_no, file_name, domain_code, file_size_mb, rows_read, rows_loaded, rows_rejected, read_seconds, validate_seconds,
                      insert_seconds, duration_sec, status FROM ops.batch_load_log WHERE domain_code IN ('02','03','04') ORDER BY load_id""")
    last = table(ws, bl, 3, widths=[10, 44, 8, 11, 11, 11, 12, 11, 12, 11, 11, 10],
                 fmt={"rows_read": "#,##0", "rows_loaded": "#,##0"})
    ws.cell(3, 13, "rows/sec").font = Font(name=F, bold=True)
    ws.cell(3, 13).fill = HEAD_FILL
    ws.cell(3, 14, "reject %").font = Font(name=F, bold=True)
    ws.cell(3, 14).fill = HEAD_FILL
    for i in range(4, last + 1):
        fcell(ws, i, 13, f"=IFERROR(E{i}/K{i},0)", "#,##0")
        fcell(ws, i, 14, f"=IFERROR(G{i}/E{i},0)", "0.00%")
    r = last + 2
    for lab_, f, fmt in (("Files loaded", f"=COUNTA(B4:B{last})", "0"), ("Batch success rate", f'=COUNTIF(L4:L{last},"SUCCESS")/COUNTA(L4:L{last})', "0.0%"),
                         ("Rows read", f"=SUM(E4:E{last})", "#,##0"), ("Rows rejected", f"=SUM(G4:G{last})", "#,##0"),
                         ("Overall reject rate", f"=G{last + 1}/E{last + 1}" if False else f"=SUM(G4:G{last})/SUM(E4:E{last})", "0.000%"),
                         ("Total load time (s)", f"=SUM(K4:K{last})", "0.00")):
        label(ws, r, lab_)
        fcell(ws, r, 2, f, fmt, bold=True)
        r += 1

    # ---------------------------------------------------------------- Validation
    ws = wb.create_sheet("Validation")
    title(ws, "Validation rules for 02 / 03 / 04 and rejected rows", width=6)
    rules = pd.DataFrame([
        ["04", "null InventorySnapshotID / MedicineID / WarehouseLotID / WarehouseID", "business keys must be present"],
        ["04", "invalid SnapshotDate", "yyyy-mm-dd between 2022 and 2030"], ["04", "invalid BatchExpiryDate", "yyyy-mm-dd between 2022 and 2030"],
        ["04", "ClosingQuantityPacks < 0", "stock can never be negative"], ["04", "MedicineID not SKU pattern", "^MED\\d{3}$"],
        ["04", "WarehouseID not WH pattern", "^WH\\d{3}$"], ["02", "invalid OrderDate", "valid date"], ["02", "ReleasedQuantityPacks < 0", "non-negative"],
        ["03", "invalid DispatchDate", "valid date"], ["03", "ReceivedQuantityPacks < 0", "non-negative"],
        ["02/03", "null keys (ManufacturingOrderID / ShipmentID, MedicineID)", "business keys must be present"],
    ], columns=["File", "Rule", "Why"])
    last = table(ws, rules, 3, widths=[8, 62, 40, 14])
    rej = pg("""SELECT domain_code, reason, count(*) AS rows_rejected FROM ods.rejected_records WHERE domain_code IN ('02','03','04') GROUP BY 1,2 ORDER BY 3 DESC""")
    label(ws, last + 2, "Rows rejected by rule (all refreshes)", fill=SUB_FILL)
    l2 = table(ws, rej, last + 3)
    label(ws, l2 + 1, "Total")
    fcell(ws, l2 + 1, 3, f"=SUM(C{last + 4}:C{l2})", "#,##0", bold=True)
    ws.freeze_panes = "A4"

    # ---------------------------------------------------------------- Bus matrix
    ws = wb.create_sheet("Bus_Matrix")
    title(ws, "Enterprise bus matrix - conformed dimensions across Phase 1 and Phase 2", width=13)
    dims = ["DimDate", "DimMedicine", "DimWarehouse", "DimBatch", "DimPlant", "DimCarrier", "DimInventoryProfile", "DimPharmacy", "DimHospital", "DimSalesProfile"]
    bm = [["FactPharmacySales (P1)", "transaction", "X (3 roles)", "X", "", "", "", "", "", "X", "X", "X"],
          ["FactHospitalDemand (P1)", "periodic snapshot (month)", "X", "X", "", "", "", "", "", "X", "X", ""],
          ["FactInventorySnapshot (P2)", "periodic snapshot (day)", "X (2 roles)", "X", "X", "X", "", "", "X", "", "", ""],
          ["FactManufacturingBatch (P2)", "accumulating snapshot", "X (7 roles)", "X", "", "X", "X", "", "", "", "", ""],
          ["FactInboundDelivery (P2)", "transaction", "X (3 roles)", "X", "X", "X", "X", "X", "", "", "", ""]]
    df = pd.DataFrame(bm, columns=["Fact (phase)", "Type"] + dims)
    last = table(ws, df, 3, widths=[30, 24] + [14] * len(dims))
    ws.cell(last + 1, 1, "Facts using it").font = Font(name=F, bold=True)
    for j in range(3, 3 + len(dims)):
        col = get_column_letter(j)
        fcell(ws, last + 1, j, f'=COUNTIF({col}4:{col}{last},"X*")', "0", bold=True)
    ws.conditional_formatting.add(f"C4:L{last}", CellIsRule(operator="notEqual", formula=['""'], fill=GREEN))
    para(ws, last + 3, "DimDate and DimMedicine are conformed across both marts (same keys, same attributes), so stock positions can be compared with "
         "sales and hospital demand (drill-across) - the base of the Phase-4 inventory-management constellation.", cols=10, h=35)

    # ---------------------------------------------------------------- Star schema
    ws = wb.create_sheet("Star_Schema")
    title(ws, "Phase-2 fact constellation", width=10)
    put_img(ws, "inv_star_schema.png", "A3", 980)
    grain = pd.DataFrame([
        ["FactInventorySnapshot", "periodic snapshot", "Every row of this fact table is one lot in one warehouse on one day.", dk("SELECT count(*) FROM dwh.fact_inventory_snapshot").iloc[0, 0]],
        ["FactManufacturingBatch", "accumulating snapshot", "Every row of this fact table is one manufacturing order. Its dates are filled in as they happen.", dk("SELECT count(*) FROM dwh.fact_manufacturing_batch").iloc[0, 0]],
        ["FactInboundDelivery", "transaction", "Every row of this fact table is one line of a shipment from a plant to a warehouse.", dk("SELECT count(*) FROM dwh.fact_inbound_delivery").iloc[0, 0]],
    ], columns=["Fact", "Type", "Grain (what one row means)", "Rows (after R2)"])
    table(ws, grain, 42, widths=[28, 22, 84, 16], fmt={"Rows (after R2)": "#,##0"})

    # ---------------------------------------------------------------- Dimensions
    ws = wb.create_sheet("Dimensions")
    title(ws, "Dimensions of the inventory mart", width=8)
    cnt = lambda t: int(dk(f"SELECT count(*) FROM dwh.{t}").iloc[0, 0])  # noqa: E731
    dd = pd.DataFrame([
        ["dim_date", "Type 0 (static)", "date_key yyyymmdd", "full_date", "day/week/month/quarter/year, season; 7 role-playing uses in Phase 2", "-1 Unknown", cnt("dim_date")],
        ["dim_medicine", "SCD Type 2 (conformed, from Phase 1)", "medicine_key", "medicine_id", "class, disease, cold chain, wholesale price (stock value), lead time, safety stock, min sellable shelf life", "-1 Unknown", cnt("dim_medicine")],
        ["dim_warehouse", "SCD Type 1", "warehouse_key", "warehouse_id", "GLN, name, city, state, region, type (Regional DC / Cold-chain hub), total capacity", "-1 Unknown", cnt("dim_warehouse")],
        ["dim_plant", "SCD Type 1", "plant_key", "plant_id", "GLN, plant name", "-1 Unknown", cnt("dim_plant")],
        ["dim_carrier", "SCD Type 1", "carrier_key", "carrier_id", "carrier name", "-1 Unknown", cnt("dim_carrier")],
        ["dim_batch", "SCD Type 1 + inferred members", "batch_key", "production_batch_id", "medicine, plant, MO, release / expiry date, shelf life, quality status, is_inferred", "-1 Unknown", cnt("dim_batch")],
        ["dim_inventory_profile", "Junk dimension", "inventory_profile_key", "profile_hash (md5 of 7 flags)", "inventory status, storage condition, stockout / near-expiry / FEFO / cycle-count flags, activity status", "-1 Unknown", cnt("dim_inventory_profile")],
    ], columns=["Table", "Type", "Surrogate key", "Natural key", "Attributes", "Unknown member", "Rows"])
    last = table(ws, dd, 3, widths=[22, 30, 22, 26, 80, 15, 10], fmt={"Rows": "#,##0"})
    label(ws, last + 1, "Total rows")
    fcell(ws, last + 1, 7, f"=SUM(G4:G{last})", "#,##0", bold=True)
    para(ws, last + 3, "Why SCD1 for warehouse / plant / carrier: their attributes are corrections (names, GLN, capacity), not history we report on. "
         "DimMedicine stays SCD2 because prices drive stock value: a snapshot row joins the medicine version valid on its snapshot date.", cols=7, h=40)

    # ---------------------------------------------------------------- Facts
    ws = wb.create_sheet("Facts")
    title(ws, "Facts, measures and additivity", width=6)
    fm = pd.DataFrame([
        ["FactInventorySnapshot", "opening / closing / available / reserved / quarantine qty", "semi-additive", "sum across warehouses / medicines, never across days (take a day)"],
        ["FactInventorySnapshot", "received / putaway / picked / shipped / transfer in-out / damaged / expired / adjustment", "additive", "flows: sum over any dimension incl. time"],
        ["FactInventorySnapshot", "stock_value_usd (closing x wholesale)", "semi-additive", "value of a day's position"],
        ["FactInventorySnapshot", "days_to_expiry, dock_to_stock_hours, picking_accuracy_pct", "non-additive", "average weighted by packs or lines"],
        ["FactInventorySnapshot", "allocated_bin_capacity_packs", "semi-additive", "capacity of the bin on that day"],
        ["FactManufacturingBatch", "planned / actual / rejected / released qty, costs", "additive", "sum"],
        ["FactManufacturingBatch", "yield_pct, lead / delay / order-to-release days", "non-additive", "ratio of sums / average"],
        ["FactInboundDelivery", "shipped / received / damaged / short qty, freight cost", "additive", "sum"],
        ["FactInboundDelivery", "OTIF / on-time / in-full flags", "non-additive", "count of Y / count of lines"],
    ], columns=["Fact", "Measure(s)", "Additivity", "How to aggregate"])
    table(ws, fm, 3, widths=[26, 70, 16, 60])
    para(ws, 14, "Partitioning: FactInventorySnapshot is loaded one SnapshotDate month at a time (Airflow mapped task), stored ordered by "
         "snapshot date (DuckDB zone maps skip months a query does not need), and exported to the lake as Hive partitions "
         "snapshot_year=YYYY/snapshot_month=M (see Partitions).", cols=4, h=45)

    # ---------------------------------------------------------------- Column dictionary
    ws = wb.create_sheet("Column_Dictionary")
    title(ws, "Column dictionary of the Phase-2 warehouse tables (DuckDB)", width=5)
    rows = []
    for t in ("fact_inventory_snapshot", "fact_manufacturing_batch", "fact_inbound_delivery", "dim_warehouse", "dim_plant", "dim_carrier",
              "dim_batch", "dim_inventory_profile"):
        for c in DK.execute(f"DESCRIBE dwh.{t}").fetchall():
            n = c[0]
            role = ("surrogate key" if n.endswith("_key") and n.split("_key")[0] in t else "foreign key" if n.endswith("_key")
                    else "degenerate dim" if t.startswith("fact") and n.endswith("_id") else "audit" if n in ("ods_row_id", "etl_batch_id", "loaded_at", "updated_at")
                    else "measure" if t.startswith("fact") and c[1] in ("INTEGER", "BIGINT", "SMALLINT") or c[1].startswith("DECIMAL") else "attribute")
            rows.append([f"dwh.{t}", n, c[1], role])
    table(ws, pd.DataFrame(rows, columns=["Table", "Column", "Type", "Role"]), 3, widths=[30, 34, 16, 18])

    # ---------------------------------------------------------------- ETL mapping
    ws = wb.create_sheet("ETL_Mapping")
    title(ws, "Source -> target mapping and transformation rules", width=5)
    mp = pd.DataFrame([
        ["04", "SnapshotDate", "fact_inventory_snapshot.snapshot_date_key", "yyyymmdd smart key; invalid -> -1"],
        ["04", "BatchExpiryDate", "expiry_date_key", "role-playing DimDate"],
        ["04", "WarehouseID", "warehouse_key", "lookup DimWarehouse (SCD1), else -1"],
        ["04", "MedicineID + SnapshotDate", "medicine_key", "point-in-time lookup: SnapshotDate BETWEEN effective_from AND effective_to (SCD2), fallback current version, else -1"],
        ["04", "ProductionBatchID", "batch_key", "lookup DimBatch; keys not in 02 yet were inserted as inferred members first"],
        ["04", "7 status / flag columns", "inventory_profile_key", "md5 hash of the 7 values -> junk dimension (new combinations inserted)"],
        ["04", "InventorySnapshotID, WarehouseLotID, InboundShipmentID, StorageZoneID", "degenerate dimensions", "kept on the fact"],
        ["04", "...QuantityPacks (14 columns)", "..._qty_packs", "cast INT; identity checked by DQ"],
        ["04", "ClosingQuantityPacks x DimMedicine.wholesale_price_usd", "stock_value_usd", "derived (version valid on the snapshot date)"],
        ["04", "row above watermark", "-", "incremental: _ods_row_id > meta.etl_watermark; dedupe lot x day keeping the latest ODS row"],
        ["02", "OrderDate ... ExpiryDate (7 dates)", "7 date keys", "role-playing DimDate"],
        ["02", "BatchReleaseDate - OrderDate", "order_to_release_days", "derived"],
        ["02", "ManufacturingOrderID", "manufacturing_order_id", "grain key; dedupe latest ODS row"],
        ["03", "Dispatch / Promised / ActualDeliveryDate", "3 date keys", "role-playing DimDate"],
        ["03", "Origin plant, destination warehouse, carrier, batch", "plant / warehouse / carrier / batch keys", "SCD1 lookups"],
        ["03", "ShipmentID + ShipmentLineNumber", "grain key", "dedupe; NOT EXISTS against the fact (idempotent re-runs)"],
    ], columns=["Source", "Source column(s)", "Target", "Rule"])
    table(ws, mp, 3, widths=[8, 50, 44, 90])

    # ---------------------------------------------------------------- Inferred members
    ws = wb.create_sheet("Inferred_Members")
    title(ws, "Inferred (late-arriving) DimBatch members", "Lots carried into a new quarter reference batches made before it; their DimBatch row is "
          "created from the snapshot (medicine, plant from the ID, expiry) and upgraded in place when the 02 record arrives.", width=6)
    inf = dk("""SELECT b.refresh_no, count(DISTINCT f.batch_key) FILTER (WHERE d.is_inferred) inferred_batches_referenced,
                       count(DISTINCT f.batch_key) batches_referenced, count(*) FILTER (WHERE d.is_inferred) snapshot_rows_on_inferred
                FROM dwh.fact_inventory_snapshot f JOIN dwh.dim_batch d USING (batch_key) JOIN meta.inv_etl_batch b USING (etl_batch_id)
                GROUP BY 1 ORDER BY 1""")
    last = table(ws, inf, 4, widths=[12, 28, 22, 28, 14])
    ws.cell(4, 5, "inferred share").font = Font(name=F, bold=True)
    ws.cell(4, 5).fill = HEAD_FILL
    for i in range(5, last + 1):
        fcell(ws, i, 5, f"=IFERROR(B{i}/C{i},0)", "0.0%")
    sample = dk("SELECT production_batch_id, medicine_id, plant_id, batch_expiry_date, is_inferred FROM dwh.dim_batch WHERE is_inferred ORDER BY batch_key LIMIT 15")
    label(ws, last + 2, "Sample inferred rows", fill=SUB_FILL)
    table(ws, sample, last + 3)

    # ---------------------------------------------------------------- Partitions
    ws = wb.create_sheet("Partitions")
    title(ws, "FactInventorySnapshot partitions (SnapshotDate month)", width=9)
    ps = pg("SELECT partition_month, loaded_in_refresh, rows_in_partition, lots, snapshot_days, month_end_on_hand_packs FROM mart_serving.inv_partition_stats ORDER BY 1")
    sizes = {}
    if LAKE.exists():
        for y in LAKE.glob("snapshot_year=*"):
            for mo in y.glob("snapshot_month=*"):
                key = f"{y.name.split('=')[1]}-{int(mo.name.split('=')[1]):02d}"
                sizes[key] = round(sum(f.stat().st_size for f in mo.glob("*")) / 1e3, 1)
    ps["parquet_kb"] = ps.partition_month.map(sizes)
    last = table(ws, ps, 3, widths=[16, 18, 18, 8, 14, 24, 12, 12, 12], fmt={"rows_in_partition": "#,##0", "month_end_on_hand_packs": "#,##0"})
    for j, h in ((8, "share of rows"), (9, "cumulative rows")):
        ws.cell(3, j, h).font = Font(name=F, bold=True)
        ws.cell(3, j).fill = HEAD_FILL
    for i in range(4, last + 1):
        fcell(ws, i, 8, f"=C{i}/SUM($C$4:$C${last})", "0.0%")
        fcell(ws, i, 9, f"=SUM($C$4:C{i})", "#,##0")
    label(ws, last + 1, "Total")
    fcell(ws, last + 1, 3, f"=SUM(C4:C{last})", "#,##0", bold=True)
    fcell(ws, last + 1, 7, f"=SUM(G4:G{last})", "#,##0.0", bold=True)
    ch = chart(BarChart(), "Rows per SnapshotDate partition", "month", "rows")
    ch.add_data(Reference(ws, min_col=3, min_row=3, max_row=last), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=1, min_row=4, max_row=last))
    ws.add_chart(ch, "K3")

    # ---------------------------------------------------------------- DQ checks
    ws = wb.create_sheet("DQ_Checks")
    title(ws, "Data-quality checks on the inventory mart, per refresh", width=7)
    dq = pg(f"""SELECT check_name, target_table, refresh_no, failed_rows FROM ops.dq_results WHERE target_table IN {INV_T}""")
    pv = dq.pivot_table(index=["check_name", "target_table"], columns="refresh_no", values="failed_rows", aggfunc="max").reset_index()
    pv.columns = ["Check", "Table"] + [f"R{c} failed rows" for c in pv.columns[2:]]
    last = table(ws, pv, 3, widths=[52, 30, 16, 16, 16, 14, 40])
    ws.cell(3, 6, "Status (R2)").font = Font(name=F, bold=True)
    ws.cell(3, 6).fill = HEAD_FILL
    ws.cell(3, 7, "Comment").font = Font(name=F, bold=True)
    ws.cell(3, 7).fill = HEAD_FILL
    for i in range(4, last + 1):
        fcell(ws, i, 6, f'=IF(E{i}=0,"PASS","WARN")')
        if "released" in str(ws.cell(i, 1).value):
            ws.cell(i, 7, "Genuine source finding: rejected / conditional batches report released <> actual - rejected").alignment = WRAP
    ws.conditional_formatting.add(f"F4:F{last}", CellIsRule(operator="equal", formula=['"PASS"'], fill=GREEN))
    ws.conditional_formatting.add(f"F4:F{last}", CellIsRule(operator="equal", formula=['"WARN"'], fill=AMBER))
    label(ws, last + 1, "Checks passing")
    fcell(ws, last + 1, 6, f'=COUNTIF(F4:F{last},"PASS")&" / "&COUNTA(F4:F{last})', bold=True)

    # ---------------------------------------------------------------- Transform log
    ws = wb.create_sheet("Transform_Log")
    title(ws, "Inventory transform steps and timings", width=7)
    tl = pg("""SELECT refresh_no, step, target_table, rows_inserted, duration_sec FROM ops.transform_log
               WHERE target_table LIKE 'stage.inv%' OR target_table IN ('dwh.fact_inventory_snapshot','dwh.fact_manufacturing_batch','dwh.fact_inbound_delivery',
               'dwh.dim_warehouse','dwh.dim_batch','dwh.dim_plant','dwh.dim_carrier','dwh.dim_inventory_profile','meta.etl_watermark') ORDER BY logged_at""")
    last = table(ws, tl, 3, widths=[10, 34, 32, 14, 13], fmt={"rows_inserted": "#,##0"})
    r = last + 2
    label(ws, r, "Per refresh (live formulas)", fill=SUB_FILL)
    for k, n in enumerate((0, 1, 2)):
        ws.cell(r + 1 + k, 1, n)
        fcell(ws, r + 1 + k, 2, f'=SUMIFS($D$4:$D${last},$A$4:$A${last},A{r + 1 + k},$C$4:$C${last},"dwh.fact_inventory_snapshot")', "#,##0")
        fcell(ws, r + 1 + k, 3, f"=SUMIFS($E$4:$E${last},$A$4:$A${last},A{r + 1 + k})", "0.00")
    ws.cell(r, 2, "snapshot rows").font = Font(name=F, bold=True)
    ws.cell(r, 3, "seconds").font = Font(name=F, bold=True)

    # ---------------------------------------------------------------- Storage
    ws = wb.create_sheet("Storage")
    title(ws, "Storage footprint of the Phase-2 objects (latest snapshot)", width=9)
    st = pg("""SELECT layer, object_name, domain_name, object_type, row_count, size_mb, min_date, max_date, distinct_months FROM ops.storage_snapshot
               WHERE snapshot_ts = (SELECT max(snapshot_ts) FROM ops.storage_snapshot)
                 AND (domain_name IN ('Manufacturing','Manufacturer Delivery','Warehouse Inventory') OR object_name LIKE 'gold.inv%%'
                      OR object_type = 'file' OR object_name = 'mart_serving.*') ORDER BY layer, object_name""")
    last = table(ws, st, 3, widths=[18, 40, 22, 12, 13, 11, 12, 12, 10], fmt={"row_count": "#,##0"})
    label(ws, last + 1, "Total rows / MB")
    fcell(ws, last + 1, 5, f"=SUM(E4:E{last})", "#,##0", bold=True)
    fcell(ws, last + 1, 6, f"=SUM(F4:F{last})", "#,##0.0", bold=True)

    # ---------------------------------------------------------------- Query layer
    ws = wb.create_sheet("Query_Layer")
    title(ws, "Query layer for the inventory widgets: raw star join vs pre-aggregated vs Postgres serving", width=8)
    ql = pg("""SELECT widget, query_name, round(avg(duration_ms)::numeric,2) avg_ms, count(*) runs, sum((status='FAILED')::int) failed
               FROM ops.query_log WHERE widget LIKE 'INV%%' GROUP BY 1,2""")
    pv = ql.pivot_table(index="widget", columns="query_name", values="avg_ms").reset_index()
    pv = pv.reindex(columns=["widget", "raw", "agg", "pg"])
    pv.columns = ["Widget", "Raw star join (ms)", "Pre-aggregated gold (ms)", "Postgres serving / MV (ms)"]
    last = table(ws, pv, 3, widths=[48, 18, 22, 24, 18, 18])
    for j, h in ((5, "speed-up gold vs raw"), (6, "fastest variant")):
        ws.cell(3, j, h).font = Font(name=F, bold=True)
        ws.cell(3, j).fill = HEAD_FILL
    for i in range(4, last + 1):
        fcell(ws, i, 5, f'=IFERROR(B{i}/C{i},"-")', '0.0"x"')
        fcell(ws, i, 6, f'=IF(COUNT(B{i}:D{i})=0,"-",INDEX($B$3:$D$3,MATCH(MIN(B{i}:D{i}),B{i}:D{i},0)))')
    r = last + 2
    label(ws, r, "Query SQL of each widget", fill=SUB_FILL)
    from sdi.query_layer import WIDGETS
    rows = [[w["widget"], k, " ".join(w[k].split())] for w in WIDGETS if w["widget"].startswith("INV") for k in ("raw", "agg", "pg") if w.get(k)]
    table(ws, pd.DataFrame(rows, columns=["Widget", "Variant", "SQL"]), r + 1)
    ws.column_dimensions["C"].width = 22
    for row in ws.iter_rows(min_row=r + 2, min_col=3, max_col=3):
        for c in row:
            c.alignment = WRAP
    ws.freeze_panes = "A4"

    # ---------------------------------------------------------------- DE dashboard
    ws = wb.create_sheet("DE_Dashboard")
    title(ws, "Data-engineering dashboard 9 - inventory mart pipeline (Grafana)", width=10)
    put_img(ws, "gf_inv_de.png", "A3", 1000)
    spec = json.loads((ROOT / "grafana" / "dashboards" / "09_inv_pipeline.json").read_text())
    rows = [[p["title"], p["type"], " ".join(p["targets"][0]["rawSql"].split())[:500]] for p in spec["panels"]]
    table(ws, pd.DataFrame(rows, columns=["Panel", "Type", "SQL"]), 62, widths=[60, 12, 120])

    # ---------------------------------------------------------------- Assumptions
    ws = wb.create_sheet("Assumptions")
    title(ws, "Assumptions", width=3)
    a = pd.DataFrame([
        ["Grain of the snapshot fact", "every row is one lot in one warehouse on one day, exactly as provided in 04 - keeps FEFO, expiry and lot-level drill-through possible"],
        ["Missing day for a warehouse x medicine", "no lot rows = zero stock that day (gap-free calendar in gold.inv_daily), so stockouts between receipts are visible"],
        ["Daily demand (status)", "average daily shipped packs over the last 28 days, per warehouse x medicine"],
        ["Planning demand (orders, transfers, write-off)", "average over in-stock days of the last 90 days: an empty shelf ships nothing, so the 28-day average falls during a stockout and understates the need"],
        ["Long stockout", "nothing available or shipped for 28 days but shipped within 90 days. The data does not say whether a warehouse was meant to stop stocking the medicine, so the planner confirms these"],
        ["Transfers", "a donor keeps 60 days of its own demand and only gives lots with more than 90 days to expiry; gold rules stop the publish if a pack is promised twice"],
        ["Open production orders", "ordered on or before the snapshot day and not yet released; the plan uses planned quantity and planned completion, never the later actuals"],
        ["Stock value", "closing packs x wholesale price of the medicine version valid on the snapshot date (SCD2)"],
        ["Refresh template", "the same quarter of 2025; lots carried into the quarter start with their opening balance and get new keys (inferred batches)"],
        ["Capacity utilisation", "on-hand packs / WarehouseTotalCapacityPacks from 04 (allocated bin capacity is per lot)"],
        ["Lead time for reorder point", "DimMedicine manufacturing lead time + average transit days of deliveries into that warehouse + safety-stock days"],
        ["Released = actual - rejected", "kept as a WARN check, not fixed: 19 source batches (rejected / conditional pass) break it; reported, not hidden"],
        ["DuckDB single writer", "snapshot partitions load one after another (max_active_tis_per_dag = 1)"],
    ], columns=["Topic", "Assumption and reason"])
    table(ws, a, 3, widths=[36, 120])
    return wb


# ===================================================================================== BI workbook
def bi_workbook():
    wb = openpyxl.Workbook()
    sheets = [
        ("Drilldown_Story", "START HERE: the problem from network to warehouse to position to lot, its cause, the action and the proof (live formulas)"),
        ("Problem_Solution", "Business questions of the inventory mart, where each is answered and the decision it supports"),
        ("KPI_Definitions", "Every KPI: definition, formula, threshold, source table, dashboard"),
        ("KPI_Results", "Headline KPIs as live formulas over the data sheets (they recalculate if the thresholds change)"),
        ("Thresholds", "Editable inputs: at-risk / overstock cover, near-expiry windows, FEFO target"),
        ("Stock_Status", "Latest position per warehouse x medicine: cover, status, reorder point (formulas) - the 28-day view of dashboard 10"),
        ("Action_Plan", "Every short position: real need and how it is met - in transit, transfer, open production order, new order"),
        ("Transfer_Plan", "Donor -> receiver transfers with a live check that no pack is promised twice"),
        ("Lot_Rundown", "Every lot on the shelf in FEFO order: days to expiry, demand and the packs projected to be written off"),
        ("Root_Cause", "Why it happens: receipt size against demand (1,095 receipts), and the overstock history behind each write-off"),
        ("Receipt_Cover", "Data behind Root_Cause: packs received, demand of the next 60 days, days of demand received"),
        ("Alert_Backtest", "Proof on 2024-2025 history: how early the old and the new alert would have warned before each real stockout"),
        ("Warehouse_Scorecard", "Status counts, stock and value per warehouse (COUNTIFS / SUMIFS) + chart"),
        ("Expiry_Lots", "Latest stock by warehouse x medicine x expiry window (packs, value)"),
        ("Expiry_Matrix", "Near-expiry risk matrix (SUMIFS): medicine x window and warehouse x window, heat-mapped"),
        ("Expiry_Trend", "Value expiring within 30 / 60 / 90 days at each month end + chart"),
        ("FEFO_Monthly", "FEFO picking lines per warehouse x month"),
        ("FEFO_Scorecard", "FEFO score per warehouse (last 3 months, all history, per quarter) with RAG + chart"),
        ("Shelf_Life", "Remaining shelf life by warehouse x therapeutic class"),
        ("Supply_Side", "Manufacturing release vs plan by plant, and inbound OTIF by carrier"),
        ("Refresh_Evidence", "State after R0, R1 and R2 with change formulas - proof the mart and dashboards refreshed twice"),
        ("Scenario_Tests", "Each injected scenario, the expected signal and what the dashboards showed"),
        ("Dashboard_Specs", "Every panel of dashboards 10-14: type and SQL"),
        ("Dashboard_Images", "Grafana screenshots of dashboards 13, 10, 11, 12 and 14"),
        ("Insights_Decisions", "What the data says and the decision for each finding"),
    ]
    readme(wb, "Phase.2.BI.Excel - Inventory, Expiry & Replenishment BI",
           "How the Phase-2 BI dashboards answer: where are we about to run out, where are we sitting on too much, what will expire before it is "
           "sold, and are warehouses picking first-expired-first-out?", sheets,
           ["Blue cells on Thresholds are inputs: change them and Stock_Status, KPI_Results and FEFO_Scorecard recalculate.",
            "All headline numbers are Excel formulas over the data sheets; data sheets hold the run-of-record extract (as of 30-Jun-2026)."])

    # ---------------------------------------------------------------- Thresholds (inputs)
    th = wb.create_sheet("Thresholds")
    title(th, "Thresholds (inputs)", width=3)
    inputs = [("At-risk cover (days)", 14, "below this many days of cover a SKU is 'At risk' (too late to reorder: see Alert_Backtest; the reorder point is the early alert)"),
              ("Overstock cover (days)", 180, "above this a SKU is 'Overstock' (half a year of demand tied up)"),
              ("Near-expiry window 1 (days)", 30, "red"), ("Near-expiry window 2 (days)", 60, "amber"), ("Near-expiry window 3 (days)", 90, "yellow"),
              ("FEFO target (%)", 0.96, "network norm of 2023-2025 (96.4 %)"), ("FEFO alarm (%)", 0.93, "red below this"),
              ("Keep-on-hand days for transfers", 60, "a donor warehouse keeps 60 days of its own demand")]
    for i, (k, v, why) in enumerate(inputs, 3):
        label(th, i, k, bold=False)
        c = th.cell(i, 2, v)
        c.font = INPUT_FONT
        c.border = BORDER
        if isinstance(v, float):
            c.number_format = "0.0%"
        th.cell(i, 3, why).font = Font(name=F, size=10, italic=True, color="595959")
    widths(th, [34, 12, 90])
    T = {k: f"Thresholds!$B${i}" for i, (k, _, _) in enumerate(inputs, 3)}

    # ---------------------------------------------------------------- Stock status (data + formulas)
    ss = wb.create_sheet("Stock_Status")
    title(ss, "Stock status per warehouse x medicine (latest day) - cover, status and replenishment are formulas", width=18)
    s = pg("""SELECT warehouse_id, warehouse_name, medicine_id, generic_name, therapeutic_class, is_cold_chain, on_hand_packs, available_packs,
                     round(avg_daily_demand_28d::numeric, 2) daily_demand, lead_time_days, transit_days, safety_stock_days, review_cycle_days,
                     stock_value_usd, (SELECT string_agg(from_warehouse_id, ' + ' ORDER BY transfer_packs DESC) FROM mart_serving.inv_transfer_plan t
                      WHERE t.to_warehouse_id = i.warehouse_id AND t.medicine_id = i.medicine_id) transfer_from_warehouse
              FROM mart_serving.inv_status_latest i ORDER BY warehouse_id, medicine_id""")
    s["is_cold_chain"] = s.is_cold_chain.map({True: "Cold chain", False: "Ambient"})
    last = table(ss, s, 3, widths=[10, 26, 10, 24, 24, 11, 11, 11, 11, 9, 9, 9, 9, 13, 11, 12, 11, 12, 13, 13, 13],
                 fmt={"on_hand_packs": "#,##0", "available_packs": "#,##0", "stock_value_usd": "$#,##0"})
    heads = ["days_of_cover", "status", "reorder_point", "order_up_to", "suggested_order", "excess_over_keep"]
    for j, h in enumerate(heads, 16):
        c = ss.cell(3, j, h)
        c.font = Font(name=F, bold=True)
        c.fill = SUB_FILL
        c.border = BORDER
    for i in range(4, last + 1):
        fcell(ss, i, 16, f'=IF(I{i}>0,H{i}/I{i},"")', "0.0")
        fcell(ss, i, 17, f'=IF(AND(H{i}=0,I{i}>0),"Stockout",IF(I{i}=0,"Overstock",IF(H{i}/I{i}<{T["At-risk cover (days)"]},"At risk",'
                         f'IF(H{i}/I{i}>{T["Overstock cover (days)"]},"Overstock","Healthy"))))')
        fcell(ss, i, 18, f"=ROUNDUP(I{i}*(J{i}+K{i}+L{i}),0)", "#,##0")
        fcell(ss, i, 19, f"=ROUNDUP(I{i}*(J{i}+K{i}+L{i}+M{i}),0)", "#,##0")
        fcell(ss, i, 20, f"=IF(H{i}<=R{i},MAX(S{i}-H{i},0),0)", "#,##0")
        fcell(ss, i, 21, f'=MAX(H{i}-ROUNDUP(I{i}*{T["Keep-on-hand days for transfers"]},0),0)', "#,##0")
    rng = f"Q4:Q{last}"
    for val, fill in (("Stockout", RED), ("At risk", AMBER), ("Healthy", GREEN), ("Overstock", PURPLE)):
        ss.conditional_formatting.add(rng, CellIsRule(operator="equal", formula=[f'"{val}"'], fill=fill))
    ss.conditional_formatting.add(f"P4:P{last}", DataBarRule(start_type="num", start_value=0, end_type="num", end_value=365, color="9DC3E6"))
    ss.auto_filter.ref = f"A3:U{last}"
    SS_LAST = last

    # ---------------------------------------------------------------- Action layer (gold_inventory_actions.sql)
    def heads_at(ws, r, c0, names):
        for j, h in enumerate(names, c0):
            c = ws.cell(r, j, h)
            c.font, c.fill, c.border, c.alignment = Font(name=F, bold=True), SUB_FILL, BORDER, WRAP

    ap = wb.create_sheet("Action_Plan")
    title(ap, "Action plan: how each short position gets stock again (sorted by unserved value per day)",
          "Need = order-up-to level on in-stock demand - available. Yellow columns are formulas: what remains after transit, transfers and open orders is the new production order.", width=20)
    d = pg("""SELECT warehouse_id, medicine_id, generic_name, therapeutic_class, alert_status, days_out_now, available_packs, demand_28d, planning_demand, lead_time_days,
                     reorder_point_packs, need_packs, from_transit_packs, from_transfer_packs, transfer_from, from_open_order_packs, demand_value_per_day_usd,
                     first_lever, days_until_stock FROM mart_serving.inv_action_plan ORDER BY demand_value_per_day_usd DESC""")
    AP_LAST = table(ap, d, 3, widths=[10, 10, 24, 26, 14, 9, 10, 10, 10, 9, 11, 10, 10, 10, 18, 11, 12, 24, 10, 12, 12], fmt={
        c: "#,##0" for c in ("available_packs", "reorder_point_packs", "need_packs", "from_transit_packs", "from_transfer_packs", "from_open_order_packs")} | {"demand_value_per_day_usd": "$#,##0"})
    heads_at(ap, 3, 20, ["new_order_packs", "demand understated by"])
    for i in range(4, AP_LAST + 1):
        fcell(ap, i, 20, f"=L{i}-M{i}-N{i}-P{i}", "#,##0")
        fcell(ap, i, 21, f"=IF(I{i}>0,1-H{i}/I{i},0)", "0%")
    for val, fill in (("Stockout", RED), ("Long stockout", RED), ("At risk", AMBER), ("Reorder now", PatternFill("solid", fgColor="FFF2CC"))):
        ap.conditional_formatting.add(f"E4:E{AP_LAST}", CellIsRule(operator="equal", formula=[f'"{val}"'], fill=fill))
    ap.auto_filter.ref = f"A3:U{AP_LAST}"

    tr = wb.create_sheet("Transfer_Plan")
    title(tr, "Transfer plan: move spare stock to the warehouses that are short",
          "Spare = stock beyond 60 days of the donor's own demand, in lots with more than 90 days to expiry. When donors cannot cover everybody, each receiver gets the same share of its need.", width=13)
    d = pg("""SELECT medicine_id, generic_name, from_warehouse_id, to_warehouse_id, receiver_status, donor_spare_packs, receiver_need_packs, transfer_packs,
                     transfer_value_usd, days_of_cover_added FROM mart_serving.inv_transfer_plan ORDER BY transfer_value_usd DESC""")
    TR_LAST = table(tr, d, 3, widths=[11, 26, 12, 12, 14, 12, 12, 12, 13, 12, 14, 14, 10], fmt={
        c: "#,##0" for c in ("donor_spare_packs", "receiver_need_packs", "transfer_packs")} | {"transfer_value_usd": "$#,##0"})
    heads_at(tr, 3, 11, ["promised by this donor", "received by this position", "check"])
    for i in range(4, TR_LAST + 1):
        fcell(tr, i, 11, f"=SUMIFS($H$4:$H${TR_LAST},$A$4:$A${TR_LAST},A{i},$C$4:$C${TR_LAST},C{i})", "#,##0")
        fcell(tr, i, 12, f"=SUMIFS($H$4:$H${TR_LAST},$A$4:$A${TR_LAST},A{i},$D$4:$D${TR_LAST},D{i})", "#,##0")
        fcell(tr, i, 13, f'=IF(AND(K{i}<=F{i},L{i}<=G{i}),"OK","OVER")')
    tr.conditional_formatting.add(f"M4:M{TR_LAST}", CellIsRule(operator="equal", formula=['"OK"'], fill=GREEN))
    tr.conditional_formatting.add(f"M4:M{TR_LAST}", CellIsRule(operator="equal", formula=['"OVER"'], fill=RED))
    label(tr, TR_LAST + 1, "Total")
    fcell(tr, TR_LAST + 1, 8, f"=SUM(H4:H{TR_LAST})", "#,##0", bold=True)
    fcell(tr, TR_LAST + 1, 9, f"=SUM(I4:I{TR_LAST})", "$#,##0", bold=True)
    tr.auto_filter.ref = f"A3:M{TR_LAST}"

    lr = wb.create_sheet("Lot_Rundown")
    title(lr, "Lot run-down: what is left of each lot when it expires (FEFO, current demand)",
          "Sold through a lot = cumulative packs, capped by demand x days to expiry of this lot and of every lot before it. Yellow columns are formulas, so a different demand recalculates the write-off.", width=15)
    d = pg("""SELECT warehouse_id, medicine_id, generic_name, is_cold_chain, warehouse_lot_id, production_batch_id, days_to_expiry, packs, unit_value_usd, stock_value_usd,
                     planning_demand, below_min_shelf_life FROM mart_serving.inv_expiry_lots ORDER BY warehouse_id, medicine_id, days_to_expiry, warehouse_lot_id""")
    d["is_cold_chain"] = d.is_cold_chain.map({True: "Cold chain", False: "Ambient"})
    d["below_min_shelf_life"] = d.below_min_shelf_life.map({True: "Yes", False: "No"})
    LR_LAST = table(lr, d, 3, widths=[10, 10, 24, 11, 15, 18, 9, 10, 10, 13, 10, 12, 13, 12, 13], fmt={"packs": "#,##0", "stock_value_usd": "$#,##0", "unit_value_usd": "$#,##0.00"})
    heads_at(lr, 3, 13, ["sold through this lot", "write-off packs", "write-off USD"])
    for i in range(4, LR_LAST + 1):
        same = f"AND(A{i}=A{i - 1},B{i}=B{i - 1})"
        prev = f"IF({same},M{i - 1},0)" if i > 4 else "0"
        fcell(lr, i, 13, f"=MIN({prev}+H{i},MAX({prev},K{i}*G{i}))", "#,##0")
        fcell(lr, i, 14, f"=ROUND(H{i}-(M{i}-{prev}),0)", "#,##0")
        fcell(lr, i, 15, f"=(H{i}-(M{i}-{prev}))*I{i}", "$#,##0")
    lr.conditional_formatting.add(f"O4:O{LR_LAST}", CellIsRule(operator="greaterThan", formula=["0.5"], fill=RED))
    lr.auto_filter.ref = f"A3:O{LR_LAST}"

    rcv = wb.create_sheet("Receipt_Cover")
    title(rcv, "Every warehouse receipt over 500 packs and the demand it had to serve", width=8)
    d = pg("""SELECT warehouse_id, medicine_id, generic_name, receipt_date::date receipt_date, received_packs, round(demand_next_60d::numeric, 1) demand_next_60d,
                     days_of_demand_received, demand_quintile FROM mart_serving.inv_receipt_cover ORDER BY receipt_date""")
    RC_LAST = table(rcv, d, 3, widths=[11, 11, 26, 12, 12, 14, 14, 10], fmt={"received_packs": "#,##0"})
    rcv.auto_filter.ref = f"A3:H{RC_LAST}"

    ro = wb.create_sheet("Root_Cause")
    title(ro, "Root cause: deliveries are sized in packs, not in days of demand",
          "Receipts grouped into five equal groups by the demand of the 60 days that followed. Formulas over Receipt_Cover.", width=8)
    heads_at(ro, 3, 1, ["Demand group", "Group", "Receipts", "Avg packs per receipt", "Avg demand per day", "Median days of demand per receipt"])
    for n, g in enumerate(("Slowest 20 %", "2nd", "3rd", "4th", "Fastest 20 %"), 1):
        i = 3 + n
        ro.cell(i, 1, g).border = BORDER
        ro.cell(i, 2, n).border = BORDER
        crit = f"Receipt_Cover!$H$4:$H${RC_LAST},B{i}"
        fcell(ro, i, 3, f"=COUNTIFS({crit})", "#,##0")
        fcell(ro, i, 4, f"=AVERAGEIFS(Receipt_Cover!$E$4:$E${RC_LAST},{crit})", "#,##0")
        fcell(ro, i, 5, f"=AVERAGEIFS(Receipt_Cover!$F$4:$F${RC_LAST},{crit})", "0.0")
        ro[f"F{i}"] = ArrayFormula(f"F{i}", f"=MEDIAN(IF(Receipt_Cover!$H$4:$H${RC_LAST}=B{i},Receipt_Cover!$G$4:$G${RC_LAST}))")
        ro[f"F{i}"].number_format, ro[f"F{i}"].border = "0", BORDER
    label(ro, 9, "Fastest / slowest")
    for col in "DE":
        fcell(ro, 9, "ABCDE".index(col) + 1, f"={col}8/{col}4", '0.0"x"', bold=True)
    label(ro, 10, "Correlation of receipt size and demand", bold=False)
    fcell(ro, 10, 4, f"=CORREL(Receipt_Cover!$E$4:$E${RC_LAST},Receipt_Cover!$F$4:$F${RC_LAST})", "0.00", bold=True)
    ch = chart(BarChart(), "Days of demand in one receipt", "Demand group", "days", w=17, h=8)
    ch.add_data(Reference(ro, min_col=6, min_row=3, max_row=8), titles_from_data=True)
    ch.set_categories(Reference(ro, min_col=1, min_row=4, max_row=8))
    ch.legend = None
    ch.series[0].graphicalProperties.solidFill = "1F4E8C"
    ro.add_chart(ch, "H3")
    label(ro, 22, "Every write-off had been overstock first (days flagged Overstock in the 365 days before the write-off)", fill=SUB_FILL)
    d = pg("""SELECT writeoff_date::date writeoff_date, warehouse_id, generic_name, expired_packs, expired_value_usd, overstock_days_prev_365, warning_days,
                     CASE WHEN is_source_history THEN 'provided data' ELSE 'generated refresh' END data_origin FROM mart_serving.inv_writeoff_trace ORDER BY 1""")
    WO_LAST = table(ro, d, 23, widths=[36, 12, 26, 14, 14, 16, 14, 18], fmt={"expired_packs": "#,##0", "expired_value_usd": "$#,##0"})
    label(ro, WO_LAST + 1, "Provided data: write-offs / USD / shortest warning")
    fcell(ro, WO_LAST + 1, 4, f'=COUNTIF(H24:H{WO_LAST},"provided data")', "0", bold=True)
    fcell(ro, WO_LAST + 1, 5, f'=SUMIF(H24:H{WO_LAST},"provided data",E24:E{WO_LAST})', "$#,##0", bold=True)
    fcell(ro, WO_LAST + 1, 7, f'=_xlfn.MINIFS(G24:G{WO_LAST},H24:H{WO_LAST},"provided data")', "0", bold=True)
    para(ro, WO_LAST + 2, "Warning days = first day the position was flagged Overstock to the write-off. Generated quarters re-key the 2025 lots, so their history before 1-Jan-2026 is cut short; the conclusion uses the provided data only.", cols=8, h=30)
    ro.freeze_panes = None
    ro.sheet_view.selection[0].pane = None  # a selection without its pane makes Excel reject the file

    bt = wb.create_sheet("Alert_Backtest")
    title(bt, "Back-test: would the alert have come early enough to reorder?",
          "Every warehouse stockout of 2024-2025 in the provided data (no generated rows). In time = warning days >= manufacturing lead time + transit. Only information known on the day is used.", width=11)
    heads_at(bt, 4, 1, ["Rule", "", "Stockouts", "In time", "In time %", "Median warning (days)"])
    d = pg("""SELECT warehouse_id, medicine_id, generic_name, stockout_date::date stockout_date, days_needed, warning_14d_rule, warning_reorder_rule
              FROM mart_serving.inv_alert_backtest ORDER BY stockout_date, warehouse_id""")
    BT_LAST = table(bt, d, 9, widths=[30, 11, 26, 13, 12, 16, 16, 13, 13])
    heads_at(bt, 9, 8, ["14-day rule in time", "reorder rule in time"])
    for i in range(10, BT_LAST + 1):
        fcell(bt, i, 8, f"=IF(F{i}>=E{i},1,0)", "0")
        fcell(bt, i, 9, f"=IF(G{i}>=E{i},1,0)", "0")
    for i, (nm, w, f) in enumerate((("Old: cover below 14 days", "F", "H"), ("New: at the reorder point", "G", "I")), 5):
        label(bt, i, nm, bold=False)
        fcell(bt, i, 3, f"=COUNT(E10:E{BT_LAST})", "#,##0")
        fcell(bt, i, 4, f"=SUM({f}10:{f}{BT_LAST})", "#,##0")
        fcell(bt, i, 5, f"=D{i}/C{i}", "0.0%", bold=True)
        fcell(bt, i, 6, f"=MEDIAN({w}10:{w}{BT_LAST})", "0")
    bt.auto_filter.ref = f"A9:I{BT_LAST}"

    # ---------------------------------------------------------------- Warehouse scorecard
    ws = wb.create_sheet("Warehouse_Scorecard")
    title(ws, "Warehouse scorecard (latest day) - formulas over Stock_Status", width=11)
    wh = pg("SELECT warehouse_id, warehouse_name, region, warehouse_type, total_capacity_packs FROM mart_serving.dim_warehouse WHERE warehouse_id <> 'UNKNOWN' ORDER BY 1")
    last = table(ws, wh, 3, widths=[11, 30, 12, 15, 14, 10, 10, 10, 10, 13, 13, 12, 12, 12], fmt={"total_capacity_packs": "#,##0"})
    hd = ["Stockout", "At risk", "Healthy", "Overstock", "on hand", "stock value", "utilisation", "order (packs)", "% SKUs ok"]
    for j, h in enumerate(hd, 6):
        c = ws.cell(3, j, h)
        c.font = Font(name=F, bold=True)
        c.fill = SUB_FILL
        c.border = BORDER
    R = f"Stock_Status!$A$4:$A${SS_LAST}"
    for i in range(4, last + 1):
        for j, st in enumerate(("Stockout", "At risk", "Healthy", "Overstock"), 6):
            fcell(ws, i, j, f'=COUNTIFS({R},$A{i},Stock_Status!$Q$4:$Q${SS_LAST},"{st}")', "0")
        fcell(ws, i, 10, f"=SUMIFS(Stock_Status!$G$4:$G${SS_LAST},{R},$A{i})", "#,##0")
        fcell(ws, i, 11, f"=SUMIFS(Stock_Status!$N$4:$N${SS_LAST},{R},$A{i})", "$#,##0")
        fcell(ws, i, 12, f"=IFERROR(J{i}/E{i},0)", "0.0%")
        fcell(ws, i, 13, f"=SUMIFS(Stock_Status!$T$4:$T${SS_LAST},{R},$A{i})", "#,##0")
        fcell(ws, i, 14, f"=IFERROR(H{i}/SUM(F{i}:I{i}),0)", "0%")
    label(ws, last + 1, "Network")
    for j in range(6, 14):
        col = get_column_letter(j)
        if j == 12:
            fcell(ws, last + 1, j, f"=J{last + 1}/SUM(E4:E{last})", "0.0%", bold=True)
        else:
            fcell(ws, last + 1, j, f"=SUM({col}4:{col}{last})", "$#,##0" if j == 11 else "#,##0", bold=True)
    fcell(ws, last + 1, 14, f"=H{last + 1}/SUM(F{last + 1}:I{last + 1})", "0%", bold=True)
    ch = chart(BarChart(), "SKU stock status by warehouse", None, "SKUs")
    ch.type, ch.grouping, ch.overlap = "bar", "stacked", 100
    ch.add_data(Reference(ws, min_col=6, max_col=9, min_row=3, max_row=last), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=2, min_row=4, max_row=last))
    for sser, col in zip(ch.series, ("E34948", "EB6834", "1BAF7A", "6250D6")):
        sser.graphicalProperties.solidFill = col
    ws.add_chart(ch, f"A{last + 4}")

    # ---------------------------------------------------------------- KPI definitions
    ws = wb.create_sheet("KPI_Definitions")
    title(ws, "KPI definitions", width=6)
    kd = pd.DataFrame([
        ["Days of cover", "available packs / average daily shipped packs (last 28 days)", "< 14 at risk, > 180 overstock", "gold.inv_daily", "10"],
        ["Planning demand", "average daily shipped packs on in-stock days of the last 90 days: an empty shelf ships nothing, so empty days are left out", "-", "gold.inv_position_plan", "13, 14"],
        ["Long stockout", "nothing available and nothing shipped for 28 days, but shipped within the last 90 days", "0 is the goal", "gold.inv_position_plan", "10, 13"],
        ["Reorder now", "status Healthy, but available <= reorder point", "order the same day", "gold.inv_position_plan", "13"],
        ["Unserved demand per day (USD)", "planning demand x wholesale price of positions with nothing available (upper bound: another warehouse may serve part of it)", "0 is the goal", "gold.inv_position_plan", "13"],
        ["Need (packs)", "order-up-to level on planning demand - available; met by transit, then transfer, then open orders, then a new order", "-", "gold.inv_action_plan", "10, 13, 14"],
        ["Projected write-off (USD)", "packs left at each lot's expiry if stock sells FEFO at planning demand x wholesale price", "0 is the goal", "gold.inv_expiry_lots", "11, 13, 14"],
        ["Stock status", "Stockout (nothing available, demand > 0) / At risk / Healthy / Overstock (cover > 180 or no demand)", "Thresholds sheet", "gold.inv_status_latest", "10"],
        ["Stockout risk (SKUs)", "count of warehouse x medicine in Stockout + At risk", "0 is the goal", "gold.inv_status_latest", "10"],
        ["Reorder point", "daily demand x (manufacturing lead time + transit days + safety-stock days)", "order when available <= ROP", "gold.inv_status_latest", "10"],
        ["Suggested order", "order-up-to (ROP + review cycle x demand) - available, when available <= ROP", "-", "gold.inv_status_latest", "10"],
        ["Transfer advice", "spare = stock beyond 60 days of the donor's demand, only lots with > 90 days to expiry; shared pro rata when several warehouses need it; a pack is promised once", "-", "gold.inv_transfer_plan", "13"],
        ["Capacity utilisation", "on-hand packs / warehouse total capacity", "-", "gold.inv_warehouse_daily", "10"],
        ["Value expiring in 30/60/90 days", "sum(closing x wholesale price) of lots whose days to expiry <= window", "any value in 30 d = red", "gold.inv_expiry_matrix", "11"],
        ["Below min sellable shelf life", "packs whose days to expiry < DimMedicine.min_remaining_shelf_life_days (customers refuse them)", "0 is the goal", "gold.inv_expiry_matrix", "11"],
        ["Days remaining shelf life", "stock-weighted average days to expiry; % of total shelf life left (DimBatch)", "-", "gold.inv_shelf_life", "11"],
        ["FEFO compliance %", "picking lines flagged FEFO-compliant / all picking lines", "target 96 %, alarm < 93 %", "gold.inv_fefo_monthly", "12"],
        ["Non-FEFO packs", "packs picked from a lot that was not the first to expire", "-", "gold.inv_fefo_monthly", "12"],
        ["Inbound OTIF %", "on-time-in-full delivery lines / lines (plant -> warehouse)", "-", "gold.inv_carrier_otif", "10"],
        ["Manufacturing yield %", "released packs / actual packs", "-", "gold.inv_supply_monthly", "-"],
    ], columns=["KPI", "Definition / formula", "Threshold", "Gold table", "Dashboard"])
    table(ws, kd, 3, widths=[30, 90, 28, 26, 11])

    # ---------------------------------------------------------------- Expiry lots + matrix
    el = wb.create_sheet("Expiry_Lots")
    title(el, "Stock by warehouse x medicine x expiry window (latest day)", width=10)
    e = pg("""SELECT warehouse_id, warehouse_name, medicine_id, generic_name, therapeutic_class, is_cold_chain, expiry_bucket, lots, packs,
                     round(value_usd::numeric, 2) value_usd, min_days_to_expiry, coalesce(unsellable_packs, 0) unsellable_packs
              FROM mart_serving.inv_expiry_matrix ORDER BY expiry_bucket, value_usd DESC""")
    e["is_cold_chain"] = e.is_cold_chain.map({True: "Cold chain", False: "Ambient"})
    EL_LAST = table(el, e, 3, widths=[10, 28, 10, 24, 26, 11, 15, 7, 10, 12, 10, 12], fmt={"packs": "#,##0", "value_usd": "$#,##0"})
    el.auto_filter.ref = f"A3:L{EL_LAST}"

    em = wb.create_sheet("Expiry_Matrix")
    title(em, "Near-expiry risk matrix (value at risk, USD) - SUMIFS over Expiry_Lots", width=8)
    buckets = ["1 0-30 days", "2 31-60 days", "3 61-90 days", "4 91-180 days", "5 >180 days"]
    label(em, 3, "Warehouse x expiry window", fill=SUB_FILL)
    hdr = ["Warehouse"] + [b[2:] for b in buckets] + ["<= 90 days", "share <= 90 d"]
    for j, h in enumerate(hdr, 1):
        c = em.cell(4, j, h)
        c.font = Font(name=F, bold=True)
        c.fill = HEAD_FILL
        c.border = BORDER
    whs = wh.warehouse_name.tolist()
    for i, wn in enumerate(whs, 5):
        em.cell(i, 1, wn).border = BORDER
        for j, b in enumerate(buckets, 2):
            fcell(em, i, j, f'=SUMIFS(Expiry_Lots!$J$4:$J${EL_LAST},Expiry_Lots!$B$4:$B${EL_LAST},$A{i},Expiry_Lots!$G$4:$G${EL_LAST},"{b}")', "$#,##0")
        fcell(em, i, 7, f"=SUM(B{i}:D{i})", "$#,##0", bold=True)
        fcell(em, i, 8, f"=IFERROR(G{i}/SUM(B{i}:F{i}),0)", "0.0%")
    tot = 5 + len(whs)
    em.cell(tot, 1, "Network").font = Font(name=F, bold=True)
    for j in range(2, 8):
        col = get_column_letter(j)
        fcell(em, tot, j, f"=SUM({col}5:{col}{tot - 1})", "$#,##0", bold=True)
    fcell(em, tot, 8, f"=G{tot}/SUM(B{tot}:F{tot})", "0.0%", bold=True)
    em.conditional_formatting.add(f"B5:D{tot - 1}", ColorScaleRule(start_type="num", start_value=0, start_color="FFFFFF", end_type="max", end_color="E34948"))
    r0 = tot + 3
    label(em, r0 - 1, "Medicine x expiry window (only medicines with stock expiring within 180 days)", fill=SUB_FILL)
    for j, h in enumerate(["Medicine", "0-30 days", "31-60 days", "61-90 days", "91-180 days", "<= 90 days", "packs <= 90 d"], 1):
        c = em.cell(r0, j, h)
        c.font = Font(name=F, bold=True)
        c.fill = HEAD_FILL
        c.border = BORDER
    meds = sorted(e[e.expiry_bucket <= "4 91-180 days"].generic_name.unique())
    for i, mn in enumerate(meds, r0 + 1):
        em.cell(i, 1, mn).border = BORDER
        for j, b in enumerate(buckets[:4], 2):
            fcell(em, i, j, f'=SUMIFS(Expiry_Lots!$J$4:$J${EL_LAST},Expiry_Lots!$D$4:$D${EL_LAST},$A{i},Expiry_Lots!$G$4:$G${EL_LAST},"{b}")', "$#,##0")
        fcell(em, i, 6, f"=SUM(B{i}:D{i})", "$#,##0", bold=True)
        fcell(em, i, 7, f'=SUMIFS(Expiry_Lots!$I$4:$I${EL_LAST},Expiry_Lots!$D$4:$D${EL_LAST},$A{i},Expiry_Lots!$G$4:$G${EL_LAST},"<=3 61-90 days")', "#,##0")
    if meds:
        em.conditional_formatting.add(f"B{r0 + 1}:E{r0 + len(meds)}", ColorScaleRule(start_type="num", start_value=0, start_color="FFFFFF", end_type="max", end_color="EB6834"))
    widths(em, [32, 14, 14, 14, 14, 14, 14, 13])

    # ---------------------------------------------------------------- Expiry trend
    et = wb.create_sheet("Expiry_Trend")
    title(et, "Value expiring within 30 / 60 / 90 days at each month end (network)", width=6)
    t = pg("""SELECT to_char(month_end,'YYYY-MM') AS month, round(sum(value_0_30_usd)::numeric,0) v0_30, round(sum(value_31_60_usd)::numeric,0) v31_60,
                     round(sum(value_61_90_usd)::numeric,0) v61_90, round(sum(total_value_usd)::numeric,0) total_value
              FROM mart_serving.inv_expiry_trend GROUP BY 1 ORDER BY 1""")
    last = table(et, t, 3, widths=[10, 13, 13, 13, 14, 14, 14], fmt={c: "$#,##0" for c in t.columns[1:]})
    for j, h in ((6, "at risk <= 90 d"), (7, "share of stock")):
        et.cell(3, j, h).font = Font(name=F, bold=True)
        et.cell(3, j).fill = SUB_FILL
    for i in range(4, last + 1):
        fcell(et, i, 6, f"=SUM(B{i}:D{i})", "$#,##0")
        fcell(et, i, 7, f"=IFERROR(F{i}/E{i},0)", "0.0%")
    ch = chart(BarChart(), "Value expiring within 90 days at month end (USD)", "month", "USD")
    ch.grouping, ch.overlap = "stacked", 100
    ch.add_data(Reference(et, min_col=2, max_col=4, min_row=3, max_row=last), titles_from_data=True)
    ch.set_categories(Reference(et, min_col=1, min_row=4, max_row=last))
    for sser, col in zip(ch.series, ("E34948", "EB6834", "EDA100")):
        sser.graphicalProperties.solidFill = col
    et.add_chart(ch, "I3")

    # ---------------------------------------------------------------- FEFO monthly + scorecard
    fm = wb.create_sheet("FEFO_Monthly")
    title(fm, "FEFO picking lines per warehouse x month", width=9)
    f = pg("""SELECT year_month, quarter_name, warehouse_id, warehouse_name, pick_lines, compliant_lines, non_fefo_packs, picking_accuracy_pct
              FROM mart_serving.inv_fefo_monthly ORDER BY year_month, warehouse_id""")
    FM_LAST = table(fm, f, 3, widths=[11, 12, 11, 30, 11, 14, 14, 16, 12])
    for j, h in ((9, "FEFO %"), (10, "month no")):
        fm.cell(3, j, h).font = Font(name=F, bold=True)
        fm.cell(3, j).fill = SUB_FILL
    for i in range(4, FM_LAST + 1):
        fcell(fm, i, 9, f"=F{i}/E{i}", "0.00%")
        fcell(fm, i, 10, f'=VALUE(SUBSTITUTE(A{i},"-",""))', "0")
    fm.conditional_formatting.add(f"I4:I{FM_LAST}", CellIsRule(operator="lessThan", formula=[T["FEFO alarm (%)"]], fill=RED))
    fm.conditional_formatting.add(f"I4:I{FM_LAST}", CellIsRule(operator="lessThan", formula=[T["FEFO target (%)"]], fill=AMBER))

    fs = wb.create_sheet("FEFO_Scorecard")
    title(fs, "FEFO compliance score per warehouse (formulas over FEFO_Monthly)", width=12)
    months = sorted(f.year_month.unique())
    last3 = months[-3:]
    qs = ["Q4-2025", "Q1-2026", "Q2-2026"]
    hdr = ["Warehouse", "Last 3 months", "All history", "Rank (3 m)", "RAG"] + qs + ["Non-FEFO packs (3 m)"]
    for j, h in enumerate(hdr, 1):
        c = fs.cell(3, j, h)
        c.font = Font(name=F, bold=True)
        c.fill = HEAD_FILL
        c.border = BORDER
    W, MO = f"FEFO_Monthly!$D$4:$D${FM_LAST}", f"FEFO_Monthly!$J$4:$J${FM_LAST}"
    M0 = last3[0].replace("-", "")
    E_, F_, Q_, G_ = (f"FEFO_Monthly!${c}$4:${c}${FM_LAST}" for c in "EFBG")
    fs.cell(2, 1, f"Last 3 months = {last3[0]} to {last3[-1]}").font = Font(name=F, italic=True, size=9)
    for i, wn in enumerate(whs, 4):
        fs.cell(i, 1, wn).border = BORDER
        fcell(fs, i, 2, f'=SUMIFS({F_},{W},$A{i},{MO},">={M0}")/SUMIFS({E_},{W},$A{i},{MO},">={M0}")', "0.00%")
        fcell(fs, i, 3, f"=SUMIFS({F_},{W},$A{i})/SUMIFS({E_},{W},$A{i})", "0.00%")
        fcell(fs, i, 4, f"=RANK(B{i},$B$4:$B${3 + len(whs)},0)", "0")
        fcell(fs, i, 5, f'=IF(B{i}<{T["FEFO alarm (%)"]},"RED",IF(B{i}<{T["FEFO target (%)"]},"AMBER","GREEN"))')
        for j, qn in enumerate(qs, 6):
            fcell(fs, i, j, f'=IFERROR(SUMIFS({F_},{W},$A{i},{Q_},"{qn}")/SUMIFS({E_},{W},$A{i},{Q_},"{qn}"),"")', "0.0%")
        fcell(fs, i, 9, f'=SUMIFS({G_},{W},$A{i},{MO},">={M0}")', "#,##0")
    end = 3 + len(whs)
    fs.cell(end + 1, 1, "Network").font = Font(name=F, bold=True)
    fcell(fs, end + 1, 2, f'=SUMIFS({F_},{MO},">={M0}")/SUMIFS({E_},{MO},">={M0}")', "0.00%", bold=True)
    fcell(fs, end + 1, 3, f"=SUM({F_})/SUM({E_})", "0.00%", bold=True)
    for j, qn in enumerate(qs, 6):
        fcell(fs, end + 1, j, f'=SUMIFS({F_},{Q_},"{qn}")/SUMIFS({E_},{Q_},"{qn}")', "0.0%", bold=True)
    fcell(fs, end + 1, 9, f"=SUM(I4:I{end})", "#,##0", bold=True)
    for val, fill in (("RED", RED), ("AMBER", AMBER), ("GREEN", GREEN)):
        fs.conditional_formatting.add(f"E4:E{end}", CellIsRule(operator="equal", formula=[f'"{val}"'], fill=fill))
    fs.conditional_formatting.add(f"F4:H{end}", CellIsRule(operator="lessThan", formula=[T["FEFO alarm (%)"]], fill=RED))
    widths(fs, [32, 14, 13, 11, 9, 11, 11, 11, 18])
    ch = chart(BarChart(), "FEFO compliance by warehouse per quarter", None, "FEFO %")
    ch.add_data(Reference(fs, min_col=6, max_col=8, min_row=3, max_row=end), titles_from_data=True)
    ch.set_categories(Reference(fs, min_col=1, min_row=4, max_row=end))
    ch.y_axis.scaling.min = 0.7
    ch.y_axis.scaling.max = 1.0
    ch.y_axis.number_format = "0%"
    fs.add_chart(ch, f"A{end + 4}")

    # ---------------------------------------------------------------- Shelf life
    sl = wb.create_sheet("Shelf_Life")
    title(sl, "Remaining shelf life by warehouse x therapeutic class (latest day)", width=8)
    d = pg("""SELECT warehouse_name, therapeutic_class, has_cold_chain, packs, avg_days_to_expiry, pct_shelf_life_remaining, below_min_shelf_life_packs
              FROM mart_serving.inv_shelf_life ORDER BY avg_days_to_expiry""")
    last = table(sl, d, 3, widths=[30, 30, 13, 11, 16, 20, 22, 14], fmt={"packs": "#,##0"})
    sl.cell(3, 8, "below-min share").font = Font(name=F, bold=True)
    sl.cell(3, 8).fill = SUB_FILL
    for i in range(4, last + 1):
        fcell(sl, i, 8, f"=IFERROR(G{i}/D{i},0)", "0.0%")
    label(sl, last + 1, "Network (stock-weighted)")
    fcell(sl, last + 1, 4, f"=SUM(D4:D{last})", "#,##0", bold=True)
    fcell(sl, last + 1, 5, f"=SUMPRODUCT(D4:D{last},E4:E{last})/D{last + 1}", "0", bold=True)
    fcell(sl, last + 1, 7, f"=SUM(G4:G{last})", "#,##0", bold=True)
    fcell(sl, last + 1, 8, f"=G{last + 1}/D{last + 1}", "0.0%", bold=True)
    sl.conditional_formatting.add(f"E4:E{last}", ColorScaleRule(start_type="min", start_color="F8CBAD", end_type="max", end_color="FFFFFF"))
    SL_LAST = last

    # ---------------------------------------------------------------- Supply side
    sp = wb.create_sheet("Supply_Side")
    title(sp, "Supply side of replenishment: manufacturing and inbound deliveries", width=12)
    ms = pg("""SELECT year, plant_name, sum(batches) batches, sum(planned_packs) planned_packs, sum(released_packs) released_packs,
                      sum(rejected_batches) rejected_batches, round(avg(avg_delay_days)::numeric,2) avg_delay_days
               FROM mart_serving.inv_supply_monthly GROUP BY 1,2 ORDER BY 1,2""")
    last = table(sp, ms, 3, widths=[8, 34, 10, 14, 15, 15, 14, 14, 13, 13, 12, 12], fmt={"planned_packs": "#,##0", "released_packs": "#,##0"})
    sp.cell(3, 8, "release vs plan").font = Font(name=F, bold=True)
    sp.cell(3, 8).fill = SUB_FILL
    for i in range(4, last + 1):
        fcell(sp, i, 8, f"=IFERROR(E{i}/D{i},0)", "0.0%")
    co = pg("""SELECT carrier_name, sum(lines) lines, round((sum(lines*otif_pct)/sum(lines))::numeric,2) otif_pct,
                      round((sum(lines*on_time_pct)/sum(lines))::numeric,2) on_time_pct, round((sum(lines*in_full_pct)/sum(lines))::numeric,2) in_full_pct,
                      sum(damaged_packs) damaged_packs FROM mart_serving.inv_carrier_otif GROUP BY 1 ORDER BY 3""")
    label(sp, last + 2, "Inbound OTIF by carrier (all deliveries)", fill=SUB_FILL)
    l2 = table(sp, co, last + 3)
    label(sp, l2 + 1, "Network OTIF")
    fcell(sp, l2 + 1, 3, f"=SUMPRODUCT(B{last + 4}:B{l2},C{last + 4}:C{l2})/SUM(B{last + 4}:B{l2})", "0.00", bold=True)
    sp.freeze_panes = "A4"

    # ---------------------------------------------------------------- KPI results (formulas)
    kr = wb.create_sheet("KPI_Results", 3)
    title(kr, "Headline KPIs (live formulas over the data sheets)", width=4)
    A_ = lambda c: f"Action_Plan!${c}$4:${c}${AP_LAST}"  # noqa: E731
    S_ = lambda c: f"Stock_Status!${c}$4:${c}${SS_LAST}"  # noqa: E731
    E_ = lambda c: f"Expiry_Lots!${c}$4:${c}${EL_LAST}"  # noqa: E731
    rows = [
        ("Stock on hand (packs)", f"=SUM({S_('G')})", "#,##0", "10"),
        ("Stock value (USD)", f"=SUM({S_('N')})", "$#,##0", "10"),
        ("Active warehouse x medicine positions", f"=COUNTA({S_('A')})", "0", "10"),
        ("SKUs in stockout", f'=COUNTIF({S_("Q")},"Stockout")', "0", "10"),
        ("SKUs at risk", f'=COUNTIF({S_("Q")},"At risk")', "0", "10"),
        ("SKUs overstocked", f'=COUNTIF({S_("Q")},"Overstock")', "0", "10"),
        ("SKUs healthy", f'=COUNTIF({S_("Q")},"Healthy")', "0", "10"),
        ("Share of positions healthy", f'=COUNTIF({S_("Q")},"Healthy")/COUNTA({S_("A")})', "0.0%", "10"),
        ("Suggested replenishment, 28-day view (packs)", f"=SUM({S_('T')})", "#,##0", "10"),
        ("Excess stock beyond keep-on-hand (packs)", f'=SUMIFS({S_("U")},{S_("Q")},"Overstock")', "#,##0", "10"),
        ("Value expiring within 30 days", f'=SUMIFS({E_("J")},{E_("G")},"<=1 0-30 days")', "$#,##0", "11"),
        ("Value expiring within 60 days", f'=SUMIFS({E_("J")},{E_("G")},"<=2 31-60 days")', "$#,##0", "11"),
        ("Value expiring within 90 days", f'=SUMIFS({E_("J")},{E_("G")},"<=3 61-90 days")', "$#,##0", "11"),
        ("Value expiring within 90 days - share of stock", f'=SUMIFS({E_("J")},{E_("G")},"<=3 61-90 days")/SUM({E_("J")})', "0.0%", "11"),
        ("Packs below min sellable shelf life", f"=SUM({E_('L')})", "#,##0", "11"),
        ("Avg days to expiry (stock-weighted)", f"=Shelf_Life!E{SL_LAST + 1}", "0", "11"),
        ("FEFO compliance - last 3 months", f"=FEFO_Scorecard!B{end + 1}", "0.00%", "12"),
        ("FEFO compliance - all history", f"=FEFO_Scorecard!C{end + 1}", "0.00%", "12"),
        ("Warehouses below FEFO target (3 months)", f'=COUNTIF(FEFO_Scorecard!E4:E{end},"<>GREEN")', "0", "12"),
        ("Lowest FEFO in any quarter shown", f"=MIN(FEFO_Scorecard!F4:H{end})", "0.0%", "12"),
        ("Long stockouts (empty > 28 days, hidden in the 28-day view)", f'=COUNTIF({A_("E")},"Long stockout")', "0", "10, 13"),
        ("Positions out of stock in total", f'=COUNTIF({A_("E")},"Stockout")+COUNTIF({A_("E")},"Long stockout")', "0", "13"),
        ("Unserved demand per day (USD)", f'=SUMIF({A_("E")},"Stockout",{A_("Q")})+SUMIF({A_("E")},"Long stockout",{A_("Q")})', "$#,##0", "13"),
        ("Positions to reorder now (still in stock)", f'=COUNTIF({A_("E")},"Reorder now")', "0", "13"),
        ("Transfer packs", f"=Transfer_Plan!H{TR_LAST + 1}", "#,##0", "13"),
        ("Transfer value (USD)", f"=Transfer_Plan!I{TR_LAST + 1}", "$#,##0", "13"),
        ("Transfers promised twice (must be 0)", f'=COUNTIF(Transfer_Plan!M4:M{TR_LAST},"OVER")', "0", "13"),
        ("Covered by open production orders (packs)", f"=SUM({A_('P')})", "#,##0", "13"),
        ("New production order needed (packs)", f"=SUM({A_('T')})", "#,##0", "13"),
        ("Projected write-off within 90 days", f'=SUMIF(Lot_Rundown!$G$4:$G${LR_LAST},"<=90",Lot_Rundown!$O$4:$O${LR_LAST})', "$#,##0", "11, 13"),
    ]
    for j, h in enumerate(["KPI", "Value", "Dashboard"], 1):
        c = kr.cell(3, j, h)
        c.font = Font(name=F, bold=True)
        c.fill = HEAD_FILL
        c.border = BORDER
    for i, (k, fml, fmt, dsh) in enumerate(rows, 4):
        kr.cell(i, 1, k).border = BORDER
        fcell(kr, i, 2, fml, fmt, bold=True)
        kr.cell(i, 3, dsh).border = BORDER
    widths(kr, [50, 18, 12])
    KR = {k: f"KPI_Results!B{i}" for i, (k, *_r) in enumerate(rows, 4)}

    # ---------------------------------------------------------------- Drill-down story
    dr = wb.create_sheet("Drilldown_Story", 1)
    title(dr, "Drill-down story: from the problem to the pack that solves it",
          "Goal of Phase 2: eliminate warehouse stockouts, overstocking and product expiry waste. Read top to bottom; every value is a formula, and the last column says where to click next.", width=5)
    r = 4
    def block(name, rows_):
        nonlocal r
        for j, h in enumerate([name, "Value", "What it means", "Dashboard", "Sheet"], 1):
            c = dr.cell(r, j, h)
            c.font, c.fill, c.border = Font(name=F, bold=True), HEAD_FILL, BORDER
        for nm, fml, fmt, mean, dash, sheet in rows_:
            r += 1
            dr.cell(r, 1, nm); dr.cell(r, 3, mean); dr.cell(r, 4, dash)
            c = dr.cell(r, 5, sheet); c.hyperlink = f"#'{sheet}'!A1"
            for j in (1, 3, 4, 5):
                dr.cell(r, j).font = Font(name=F, size=10, color="0563C1", underline="single") if j == 5 else Font(name=F, size=10)
                dr.cell(r, j).alignment, dr.cell(r, j).border = WRAP, BORDER
            fcell(dr, r, 2, fml, fmt, bold=True).alignment = Alignment(vertical="top", horizontal="right")
            dr.row_dimensions[r].height = 18
        r += 2
    K = lambda k: "=" + KR[k]  # noqa: E731
    X = lambda col, w, m: f'=SUMIFS({A_(col)},{A_("A")},"{w}",{A_("B")},"{m}")'  # noqa: E731
    out = f'(({A_("E")}="Stockout")+({A_("E")}="Long stockout"))'
    block("1. How big is the problem? (network)", [
        ("Positions out of stock", K("Positions out of stock in total"), "0", "Warehouse x medicine positions with nothing to ship, including those empty for more than 28 days", "13", "Action_Plan"),
        ("Unserved demand per day", K("Unserved demand per day (USD)"), "$#,##0", "What these positions ship per day when they have stock, at wholesale price (upper bound)", "13", "Action_Plan"),
        ("Positions overstocked", K("SKUs overstocked"), "0", "More than 180 days of demand on the shelf, at the same time", "10", "Stock_Status"),
        ("Stock expiring within 90 days", K("Value expiring within 90 days"), "$#,##0", "Exposure: value of all lots that expire in the window", "11", "Expiry_Lots"),
        ("... of which projected write-off", K("Projected write-off within 90 days"), "$#,##0", "What is left at expiry if stock sells first-expired-first-out at current demand", "11", "Lot_Rundown")])
    block("2. Where? (warehouse)", [
        (f"{w} {n}: unserved per day", f'=SUMPRODUCT(({A_("A")}="{w}")*{out}*{A_("Q")})', "$#,##0", f"{t}", "13", "Action_Plan")
        for w, n, t in (("WH006", "New England hub", "Highest cost of stockouts, and all of the projected write-off"), ("WH005", "Southeast", "Second-highest unserved demand"), ("WH002", "Midwest", "Budesonide/Formoterol alone is about half of it: see step 4"),
                        ("WH001", "Northeast", "Six of its positions have been empty for more than 28 days"), ("WH003", "South", "Lower stockout cost, but the most overstock"), ("WH004", "West", "Lowest stockout cost; second-largest overstock, so mainly a donor"))])
    block("3. Why? (cause)", [
        ("Demand: fastest vs slowest group", "=Root_Cause!E9", '0.0"x"', "Demand differs several times between positions ...", "13", "Root_Cause"),
        ("Receipt size: fastest vs slowest", "=Root_Cause!D9", '0.0"x"', "... but a delivery is almost the same size: slow positions overfill, fast ones run dry", "13", "Root_Cause"),
        ("Old alert in time", "=Alert_Backtest!E5", "0%", "Share of 2024-2025 stockouts where 'under 14 days' left enough time to reorder", "13", "Alert_Backtest"),
        ("New alert in time", "=Alert_Backtest!E6", "0%", "Same stockouts, alert at the reorder point", "13", "Alert_Backtest")])
    block("4. One stockout: Budesonide/Formoterol at WH002 (position)", [
        ("Demand in the 28-day view (packs/day)", X("H", "WH002", "MED022"), "0", "Pulled down by empty days", "14", "Action_Plan"),
        ("Real demand on in-stock days", X("I", "WH002", "MED022"), "0", "What the position sells when it has stock", "14", "Action_Plan"),
        ("Real need (packs)", X("L", "WH002", "MED022"), "#,##0", "Order-up-to level on real demand", "14", "Action_Plan"),
        ("Transfer from WH003 + WH004 (packs)", X("N", "WH002", "MED022"), "#,##0", "Both hold far more than they can sell; arrives in about 3 days", "13, 14", "Transfer_Plan"),
        ("New production order (packs)", X("T", "WH002", "MED022"), "#,##0", "Only what the network cannot supply", "13, 14", "Action_Plan")])
    GL = lambda col: f'=SUMIFS(Lot_Rundown!${col}$4:${col}${LR_LAST},Lot_Rundown!$A$4:$A${LR_LAST},"WH006",Lot_Rundown!$B$4:$B${LR_LAST},"MED007")'  # noqa: E731
    block("5. One expiry risk: Insulin Glargine at WH006 (lot)", [
        ("Packs on the shelf (2 lots)", GL("H"), "#,##0", "Status is Healthy: the quantity is right, the dates are not (49 and 55 days left)", "14", "Lot_Rundown"),
        ("Packs left at expiry", GL("N"), "#,##0", "Lot WHLOT-0001225 cannot sell out in time", "11, 14", "Lot_Rundown"),
        ("Loss avoided if redirected now", GL("O"), "$#,##0", "Redirect these packs to hospitals before the lot expires", "11, 14", "Lot_Rundown")])
    block("6. What happens if the plan is carried out? (result)", [
        ("Out of stock today", K("Positions out of stock in total"), "0", "", "13", "Action_Plan"),
        ("Still empty after 4 days", f'=SUMPRODUCT({out}*({A_("S")}>4))', "0", "Transfers and the first open orders have arrived", "13", "Action_Plan"),
        ("Still empty after 14 days", f'=SUMPRODUCT({out}*({A_("S")}>14))', "0", "All open production orders have arrived", "13", "Action_Plan"),
        ("Still empty after 40 days", f'=SUMPRODUCT({out}*({A_("S")}>40))', "0", "New orders have arrived (medicine lead time + transit)", "13", "Action_Plan"),
        ("Packs moved instead of produced", K("Transfer packs"), "#,##0", "Overstock used to cure stockouts", "13", "Transfer_Plan")])
    widths(dr, [58, 16, 84, 12, 18])

    # ---------------------------------------------------------------- Problem -> solution
    ps = wb.create_sheet("Problem_Solution", 2)
    title(ps, "Business questions -> where answered -> result -> decision", width=6)
    q = [["Which warehouse is about to run out of which medicine?", "10: status bars + 'Act now' table", KR["SKUs in stockout"],
          "Order the suggested quantity, or transfer from the named overstocked warehouse first (no production lead time)."],
         ["Where are we sitting on too much stock?", "10: Overstock table, capacity utilisation", KR["SKUs overstocked"],
          "Stop replenishing overstocked SKUs; use them as transfer donors."],
         ["How much replenishment is needed now?", "10 / 13: action tables", KR["New production order needed (packs)"],
          "Transfer first, then use open orders; only the remainder goes into the next weekly MRP run."],
         ["What will really be written off in the next 90 days (worth)?", "11: lot table, projected write-off", KR["Projected write-off within 90 days"],
          "Redirect the surplus of the named lot now; the other near-expiry lots sell in time if picked first."],
         ["How many positions run dry unless we order today?", "13: Reorder now", KR["Positions to reorder now (still in stock)"],
          "Order the same day: stock no longer covers lead time + transit + safety stock."],
         ["What will expire before it is sold, and what is it worth?", "11: value-at-risk tiles, matrix", KR["Value expiring within 90 days"],
          "Move the listed lots first (FEFO), transfer short-dated lots to faster-moving warehouses, return or donate the rest."],
         ["Which stock is already unsellable to customers with a minimum remaining shelf life?", "11: below-min tile, shelf-life table", KR["Packs below min sellable shelf life"],
          "Route to channels that accept short-dated stock (hospital use-now) before it expires."],
         ["Are warehouses picking first-expired-first-out?", "12: FEFO score per warehouse, monthly trend", KR["FEFO compliance - last 3 months"],
          "Audit the warehouse whose score drops (WH004 in Q1-2026 after a WMS change) and retrain / fix the pick rule."]]
    for j, h in enumerate(["Question", "Answered by (dashboard)", "Current value", "Decision"], 1):
        c = ps.cell(3, j, h)
        c.font = Font(name=F, bold=True)
        c.fill = HEAD_FILL
        c.border = BORDER
    for i, (a, b, ref, dsc) in enumerate(q, 4):
        for j, v in enumerate((a, b), 1):
            ps.cell(i, j, v).alignment = WRAP
            ps.cell(i, j).border = BORDER
        c = fcell(ps, i, 3, f"={ref}", bold=True)
        c.number_format = "#,##0.00%" if "FEFO" in a else ("$#,##0" if "worth" in a else "#,##0")
        ps.cell(i, 4, dsc).alignment = WRAP
        ps.cell(i, 4).border = BORDER
        ps.row_dimensions[i].height = 45
    widths(ps, [52, 34, 16, 90])

    # ---------------------------------------------------------------- Refresh evidence
    re_ = wb.create_sheet("Refresh_Evidence")
    title(re_, "Refresh evidence: the mart and dashboards after R0, R1 and R2", width=12)
    rh = pg("""SELECT refresh_no, period_loaded, data_as_of::date, new_snapshot_rows, total_snapshot_rows, on_hand_packs, stock_value_usd,
                      stockout_skus, overstock_skus, value_expiring_90d_usd, fefo_compliance_quarter_pct, long_stockout_skus FROM mart_serving.inv_refresh_history ORDER BY 1""")
    last = table(re_, rh, 3, widths=[10, 20, 12, 15, 15, 14, 14, 12, 12, 16, 16, 14],
                 fmt={c: "#,##0" for c in ("new_snapshot_rows", "total_snapshot_rows", "on_hand_packs")} | {"stock_value_usd": "$#,##0", "value_expiring_90d_usd": "$#,##0"})
    label(re_, last + 1, "Change R1 vs R0")
    label(re_, last + 2, "Change R2 vs R1")
    for j in range(4, 13):
        col = get_column_letter(j)
        fcell(re_, last + 1, j, f"={col}5-{col}4", "#,##0.00" if j == 11 else "#,##0")
        fcell(re_, last + 2, j, f"={col}6-{col}5", "#,##0.00" if j == 11 else "#,##0")
    r = last + 4
    label(re_, r, "Stock status per warehouse at each refresh's data-as-of date", fill=SUB_FILL)
    st = pg("""SELECT d.warehouse_id, h.refresh_no, d.stock_status, count(*) n FROM mart_serving.inv_daily d
               JOIN mart_serving.inv_refresh_history h ON h.data_as_of = d.snapshot_date WHERE d.stock_status <> 'Inactive' GROUP BY 1,2,3""")
    pv = st.pivot_table(index="warehouse_id", columns=["refresh_no", "stock_status"], values="n", aggfunc="sum").fillna(0).astype(int)
    pv.columns = [f"R{a} {b}" for a, b in pv.columns]
    pv = pv.reset_index()
    l2 = table(re_, pv, r + 1)
    r = l2 + 3
    label(re_, r, "Scenario signals across refreshes", fill=SUB_FILL)
    sig = pg("""SELECT 0 AS ord, 'WH002 MED012+MED021 on hand (packs)' AS signal,
                       sum(on_hand_packs) FILTER (WHERE snapshot_date='2025-12-31') r0, sum(on_hand_packs) FILTER (WHERE snapshot_date='2026-03-31') r1,
                       sum(on_hand_packs) FILTER (WHERE snapshot_date='2026-06-30') r2
                FROM mart_serving.inv_daily WHERE warehouse_id='WH002' AND medicine_id IN ('MED012','MED021')
                UNION ALL
                SELECT 1, 'WH006 Semaglutide, highest stock in the quarter (R0 = Q2-2025, one year earlier)', max(available_packs) FILTER (WHERE snapshot_date BETWEEN '2025-04-01' AND '2025-06-30'),
                       max(available_packs) FILTER (WHERE snapshot_date BETWEEN '2026-01-01' AND '2026-03-31'), max(available_packs) FILTER (WHERE snapshot_date BETWEEN '2026-04-01' AND '2026-06-30')
                FROM mart_serving.inv_daily WHERE warehouse_id='WH006' AND medicine_id='MED009'
                UNION ALL
                SELECT 2, 'WH006 value expiring <= 90 days (USD)', sum(value_0_30_usd+value_31_60_usd+value_61_90_usd) FILTER (WHERE month_end='2025-12-31'),
                       sum(value_0_30_usd+value_31_60_usd+value_61_90_usd) FILTER (WHERE month_end='2026-03-31'),
                       sum(value_0_30_usd+value_31_60_usd+value_61_90_usd) FILTER (WHERE month_end='2026-06-30')
                FROM mart_serving.inv_expiry_trend WHERE warehouse_id='WH006'
                UNION ALL
                SELECT 3, 'WH004 FEFO % in the loaded quarter', 100.0*sum(compliant_lines) FILTER (WHERE quarter_name='Q4-2025')/sum(pick_lines) FILTER (WHERE quarter_name='Q4-2025'),
                       100.0*sum(compliant_lines) FILTER (WHERE quarter_name='Q1-2026')/sum(pick_lines) FILTER (WHERE quarter_name='Q1-2026'),
                       100.0*sum(compliant_lines) FILTER (WHERE quarter_name='Q2-2026')/sum(pick_lines) FILTER (WHERE quarter_name='Q2-2026')
                FROM mart_serving.inv_fefo_monthly WHERE warehouse_id='WH004'""").sort_values("ord").drop(columns="ord")
    sig.columns = ["Signal", "R0 (31-Dec-2025)", "R1 (31-Mar-2026)", "R2 (30-Jun-2026)"]
    sig = sig.fillna(0).round(2)
    l3 = table(re_, sig, r + 1, fmt={c: "#,##0.##" for c in sig.columns[1:]})
    put_img(re_, "inv_refresh_evolution.png", f"A{l3 + 3}", 1000)
    SIG0 = r + 2

    # ---------------------------------------------------------------- Scenario tests
    sc = wb.create_sheet("Scenario_Tests")
    title(sc, "Scenario tests: injected by the generator -> detected by the BI layer", width=7)
    tests = [["R1", "MRP over-plan floods WH002 with MED012 / MED021", "on hand jumps, status Overstock", f"=Refresh_Evidence!C{SIG0}", f"=Refresh_Evidence!B{SIG0}", "10"],
             ["R1", "WMS change breaks FEFO picking at WH004", "WH004 FEFO < 93 % in Q1-2026", f"=Refresh_Evidence!C{SIG0 + 3}", "=Thresholds!B9*100", "12"],
             ["R2", "Semaglutide inbound cut to 35 %", "WH006 highest Semaglutide stock is less than half of Q2-2025", f"=Refresh_Evidence!D{SIG0 + 1}", f"=Refresh_Evidence!B{SIG0 + 1}", "10"],
             ["R2", "Expiry of WH006 2-8 C lots pulled forward", "value expiring <= 90 days at WH006 jumps", f"=Refresh_Evidence!D{SIG0 + 2}", f"=Refresh_Evidence!C{SIG0 + 2}", "11"],
             ["R2", "Launch of MED064 Insulin Degludec", "new SKU in stock & expiry views", f'=COUNTIF(Stock_Status!C4:C{SS_LAST},"MED064")', "0", "10, 11"]]
    hd = ["Refresh", "Scenario injected", "Expected signal", "Observed value", "Baseline / limit", "Dashboard", "Detected?"]
    for j, h in enumerate(hd, 1):
        c = sc.cell(3, j, h)
        c.font = Font(name=F, bold=True)
        c.fill = HEAD_FILL
        c.border = BORDER
    for i, row in enumerate(tests, 4):
        for j, v in enumerate(row, 1):
            c = fcell(sc, i, j, v) if str(v).startswith("=") else sc.cell(i, j, v)
            c.alignment = WRAP
            c.border = BORDER
            if j in (4, 5):
                c.number_format = "#,##0.##"
    sc["E4"].value = "=Refresh_Evidence!B" + str(SIG0)
    fcell(sc, 4, 7, '=IF(D4>2*E4,"YES","NO")')
    fcell(sc, 5, 7, '=IF(D5<E5,"YES","NO")')
    fcell(sc, 6, 7, '=IF(D6<0.5*E6,"YES","NO")')
    fcell(sc, 7, 7, '=IF(D7>5*MAX(E7,1),"YES","NO")')
    fcell(sc, 8, 7, '=IF(D8>0,"YES","NO")')
    sc.conditional_formatting.add("G4:G8", CellIsRule(operator="equal", formula=['"YES"'], fill=GREEN))
    sc.conditional_formatting.add("G4:G8", CellIsRule(operator="equal", formula=['"NO"'], fill=RED))
    widths(sc, [9, 46, 40, 16, 16, 11, 11])

    # ---------------------------------------------------------------- Dashboard specs + images
    ds = wb.create_sheet("Dashboard_Specs")
    title(ds, "Grafana dashboards 10-14: every panel and its SQL", width=5)
    rows = []
    for fn in ("13_inv_control_tower", "10_inv_stock_status", "11_inv_near_expiry", "12_inv_fefo", "14_inv_position"):
        d = json.loads((ROOT / "grafana" / "dashboards" / f"{fn}.json").read_text())
        for p in d["panels"]:
            if not p.get("targets"):
                continue
            rows.append([d["title"], p["title"], p["type"], " ".join(p["targets"][0]["rawSql"].split())])
    table(ds, pd.DataFrame(rows, columns=["Dashboard", "Panel", "Type", "SQL (mart_serving)"]), 3, widths=[44, 60, 11, 140])
    for row in ds.iter_rows(min_row=4, min_col=4, max_col=4):
        for c in row:
            c.alignment = WRAP
    di = wb.create_sheet("Dashboard_Images")
    title(di, "Grafana screenshots (run-of-record data, after refresh R2)", width=10)
    r = 3
    for name, cap in (("gf_inv_control.png", "13 Control tower"), ("gf_inv_stock.png", "10 Stockout vs overstock"), ("gf_inv_expiry.png", "11 Near-expiry"),
                      ("gf_inv_fefo.png", "12 FEFO"), ("gf_inv_position_stockout.png", "14 Position: Budesonide/Formoterol at WH002"),
                      ("gf_inv_position.png", "14 Position: Insulin Glargine at WH006")):
        label(di, r, cap, fill=SUB_FILL)
        put_img(di, name, f"A{r + 1}", 1000)
        r += int(XLImage(str(IMG / name)).height * 1000 / XLImage(str(IMG / name)).width / 20) + 4

    # ---------------------------------------------------------------- Insights
    ins = wb.create_sheet("Insights_Decisions")
    title(ins, "Insights and decisions (as of 30-Jun-2026, after refresh R2)", width=4)
    k = pg("SELECT * FROM mart_serving.inv_kpi_snapshot").iloc[0]
    rc = pg("""SELECT demand_quintile, avg(received_packs)::float q, percentile_cont(0.5) WITHIN GROUP (ORDER BY days_of_demand_received) med_days
               FROM mart_serving.inv_receipt_cover GROUP BY 1 ORDER BY 1""")
    bt = pg("SELECT count(*) n, avg(in_time_14d_rule::int)::float o, avg(in_time_reorder_rule::int)::float w FROM mart_serving.inv_alert_backtest").iloc[0]
    ap_n = pg("SELECT alert_status, count(*) n FROM mart_serving.inv_action_plan GROUP BY 1").set_index("alert_status").n
    tp = pg("SELECT sum(transfer_packs)::float packs, sum(transfer_value_usd) usd, count(DISTINCT to_warehouse_id || medicine_id) rcv FROM mart_serving.inv_transfer_plan").iloc[0]
    waste = float(pg("SELECT sum(projected_waste_usd) FROM mart_serving.inv_expiry_lots WHERE days_to_expiry <= 90").iloc[0, 0])
    rows = [
        ["Deliveries ignore demand", f"A receipt is about {rc.q.mean():,.0f} packs whether the position sells slowly or fast: {rc.med_days.iloc[0]:.0f} days of demand for the slowest fifth, {rc.med_days.iloc[-1]:.0f} for the fastest.",
         "Size each delivery in days of demand (e.g. 60 days), not in packs."],
        ["The alert came too late", f"In 2024-2025 a 14-day alert left enough time to reorder in {100 * bt.o:.0f} % of {int(bt.n)} stockouts; a reorder-point alert would have in {100 * bt.w:.0f} %.",
         "Alert at the reorder point (dashboard 13, 'Reorder now')."],
        ["Long stockouts were invisible", f"{int(ap_n['Long stockout'])} positions have been empty for more than 28 days and dropped out of the 28-day view, on top of {int(k.stockout_skus)} visible stockouts.",
         "Show them (dashboards 10 and 13); the planner confirms whether the warehouse should still stock the medicine."],
        ["Transfers help some, production the rest", f"{tp.packs:,.0f} packs (${tp.usd:,.0f}) can move to {int(tp.rcv)} short positions now. The rest of the shortage needs open or new production orders.",
         "Work down the Action_Plan: transfer, then open orders, then new orders."],
        ["Semaglutide shortage reached the warehouse", "WH006 was already often empty of Semaglutide before the shortage. The delivery of Q2-2026 raised stock to only about a quarter of the level of Q2-2025, and it was gone before 30-Jun-2026 (same shortage the Phase-1 hospital dashboards flagged).",
         "Allocate the next batch to WH006, expedite the new supplier (SUP012), prioritise hospital patients on therapy."],
        ["Near-expiry wave at the cold-chain hub", f"${k.value_expiring_90d_usd:,.0f} of stock expires within 90 days, almost all insulin lots at WH006 after the recall notice. At current demand ${waste:,.0f} of it would be left when it expires: one lot of Insulin Glargine.",
         "Pick these lots first and redirect the Insulin Glargine surplus to hospitals; hold the next inbound of the same SKU until it is cleared."],
        ["Short-dated stock customers refuse", "A share of stock is already below the minimum remaining shelf life customers accept (see Shelf_Life).",
         "Sell through channels that use it immediately (hospital wards) or return to supplier under the agreement."],
        ["FEFO lapse found and fixed", "WH004 West fell from 96 % to 76-82 % FEFO compliance in Q1-2026 (WMS change); it recovered to 96 % in Q2-2026.",
         "Keep the FEFO pick rule locked in the WMS release checklist; alert when any warehouse < 93 %."],
        ["Overstock at Midwest", "MRP over-plan pushed MED012 / MED021 at WH002 above 300 days of cover in Q1-2026.",
         "Cap MRP proposals at 180 days of cover; transfer excess to warehouses at risk."],
    ]
    table(ins, pd.DataFrame(rows, columns=["Finding", "Evidence", "Decision"]), 3, widths=[34, 100, 80])
    for row in ins.iter_rows(min_row=4, max_row=3 + len(rows)):
        ins.row_dimensions[row[0].row].height = 48
    order = ["ReadMe"] + [n for n, _ in sheets]
    wb._sheets = sorted(wb._sheets, key=lambda x: order.index(x.title))
    return wb


if __name__ == "__main__":
    out = ROOT / "docs"
    dwh_workbook().save(out / "Phase.2.DWH.Excel.xlsx")
    print("saved Phase.2.DWH.Excel.xlsx")
    bi_workbook().save(out / "Phase.2.BI.Excel.xlsx")
    print("saved Phase.2.BI.Excel.xlsx")
