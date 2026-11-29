"""Builds docs/Phase.1.Report.pdf (<= 5 pages) and docs/Oversampling.Report.pdf (2 pages) with reportlab."""
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import (Image, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
                                TableStyle)

ROOT = Path(__file__).resolve().parents[1]
IMG = ROOT / "docs" / "img"
SHOTS = Path("/home/claude/shots")
W = A4[0] - 3.0 * cm

ss = getSampleStyleSheet()
BODY = ParagraphStyle("b", parent=ss["BodyText"], fontName="Helvetica", fontSize=8.6, leading=11.2, spaceAfter=3)
SMALL = ParagraphStyle("s", parent=BODY, fontSize=7.4, leading=9.2, textColor=colors.HexColor("#52514e"))
H1 = ParagraphStyle("h1", parent=BODY, fontName="Helvetica-Bold", fontSize=11.5, leading=14, spaceBefore=5, spaceAfter=3,
                    textColor=colors.HexColor("#1f4e8c"))
H2 = ParagraphStyle("h2", parent=BODY, fontName="Helvetica-Bold", fontSize=9.4, leading=12, spaceBefore=3, spaceAfter=2)
TITLE = ParagraphStyle("t", parent=BODY, fontName="Helvetica-Bold", fontSize=15, leading=18, alignment=TA_CENTER)
SUB = ParagraphStyle("st", parent=BODY, alignment=TA_CENTER, textColor=colors.HexColor("#52514e"))
CELL = ParagraphStyle("c", parent=BODY, fontSize=7.3, leading=8.9, spaceAfter=0)


def P(t, st=BODY):
    return Paragraph(t, st)


def img(path, width, max_h=None):
    from reportlab.lib.utils import ImageReader
    iw, ih = ImageReader(str(path)).getSize()
    h = width * ih / iw
    if max_h and h > max_h:
        width, h = max_h * iw / ih, max_h
    return Image(str(path), width=width, height=h)


def tbl(rows, widths, head=True):
    data = [[P(str(c), CELL) for c in r] for r in rows]
    t = Table(data, colWidths=widths, repeatRows=1)
    st = [("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#c3c2b7")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
          ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
          ("TOPPADDING", (0, 0), (-1, -1), 1.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5)]
    if head:
        st += [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#d9e1f2"))]
    t.setStyle(TableStyle(st))
    return t


def footer(c, d):
    c.saveState(); c.setFont("Helvetica", 7); c.setFillColor(colors.HexColor("#898781"))
    c.drawString(1.5 * cm, 1.0 * cm, "DAWH Fall 2026 - Phase 1: Sales & Demand Intelligence (SDI) Data Mart")
    c.drawRightString(A4[0] - 1.5 * cm, 1.0 * cm, f"Page {d.page}")
    c.restoreState()


def report():
    doc = SimpleDocTemplate(str(ROOT / "docs" / "Phase.1.Report.pdf"), pagesize=A4, leftMargin=1.5 * cm,
                            rightMargin=1.5 * cm, topMargin=1.3 * cm, bottomMargin=1.5 * cm,
                            title="Phase.1.Report", author="SDI group")
    s = []
    # ---------------------------------------------------------------- page 1
    s += [P("Phase.1.Report - Sales &amp; Demand Intelligence (SDI) Data Mart", TITLE),
          P("Milestone 1 (up to the analytical query layer) · automated DWH pipeline on Apache Airflow · Pharmaceutical Cold Supply Chain · DAWH Fall 2026", SUB),
          P("Group: Abrar Jameel Khatri (ERP 36241) · Muhammad Taqi Salehi (ERP 36235) · Run of record: 16-Nov-2026", SUB), Spacer(1, 4)]
    s += [P("1. What we built", H1),
          P("An end-to-end, fully automated pipeline that keeps the SDI data mart and its dashboards current as new data arrives. "
            "A Python <b>oversampling generator</b> produces a new calendar quarter for all 7 source files; a <b>file-watcher</b> "
            "ingests the Excel batches and a <b>stream consumer</b> ingests real-time POS events into a <b>Postgres ODS</b>; an "
            "incremental <b>transformation</b> loads a <b>DuckDB fact constellation</b> (2 facts, SCD-2 conformed dimensions, junk and "
            "role-playing dimensions); a <b>gold</b> layer of pre-aggregates is published to a parquet lake and to Postgres materialized "
            "views form the analytical query layer; and <b>Grafana</b> shows 4 data-engineering dashboards (batch, streaming, storage, query) that auto-refresh every 10 s. "
            "Five Airflow DAGs orchestrate everything; one click on the master DAG performs a complete, observable refresh."),
          img(IMG / "architecture.png", W),
          P("2. Run of record (what the dashboards show)", H1),
          tbl([["Refresh", "Business period", "New sales facts", "New demand facts", "Rows ingested (all 7 files)", "Scenario exercised"],
               ["R0", "2023-01 → 2025-12 (history)", "500,000", "27,216", "934,448 (CSV)", "baseline"],
               ["R1", "Q1-2026", "48,510 (incl. 3,284 streamed)", "2,261", "89,223 batch + 3,284 stream", "price rise 5 SKUs (SCD-2), HOSP005 +120 beds"],
               ["R2", "Q2-2026", "46,029 (incl. 3,552 streamed)", "2,297", "81,500 batch + 3,552 stream", "new cold-chain SKU, Semaglutide shortage, PHR030 relocates"],
               ["Total", "42 months", "594,539", "31,774", "1,105,171 loaded, 278 + 99 rejected", "all DQ checks PASS"]],
              [1.2 * cm, 3.5 * cm, 3.6 * cm, 2.4 * cm, 4.2 * cm, W - 14.9 * cm]),
          P("All refreshes ran through Airflow (master DAG ≈ 3 min per refresh). History is never truncated: every refresh is appended "
            "by watermark, so the warehouse and the storage dashboard visibly extend from Dec-2025 to Jun-2026 across the two refreshes.", SMALL)]
    # ---------------------------------------------------------------- page 2 - Airflow design
    s += [PageBreak(), P("3. Design approach of the Airflow pipeline", H1),
          P("<b>Principles.</b> (1) <i>Thin DAGs, fat modules</i> - DAG files only wire tasks; all logic sits in <font face='Courier'>include/sdi/</font>, "
            "one module per pillar (generator, ingestion, validation, streaming, transform, serving, storage_metrics, query_layer), "
            "so it is unit-testable and reusable by the watchdog script and the FastAPI ingestion API. (2) <i>Event-driven + scheduled</i> - "
            "the batch DAG polls the landing zone every 2 min with a PythonSensor (reschedule mode, frees the worker slot) and can also be "
            "triggered instantly by a watchdog file-watcher through the Airflow REST API. (3) <i>Idempotent and incremental</i> - "
            "files are fingerprinted with sha256 (re-dropped files are archived, not reloaded); ODS rows carry a monotonically increasing "
            "<font face='Courier'>_ods_row_id</font> that the transformation uses as a watermark; fact inserts anti-join on business keys, "
            "so any task can be retried safely. (4) <i>Observable by construction</i> - every task writes its own metrics to "
            "<font face='Courier'>ops.*</font> tables that are exactly what the DE dashboards read. (5) <i>Resilient</i> - retries 2 with "
            "exponential back-off, 30-min execution timeout, max_active_runs 1 on the transform DAG so concurrent triggers queue instead of "
            "colliding, and the whole dimension+fact load runs in one DuckDB transaction (all-or-nothing)."),
          tbl([["DAG", "Schedule", "Tasks (operator)", "Writes"],
               ["sdi_00_data_generator", "manual / master (param refresh_no)", "init_infrastructure → generate_refresh → report (TaskFlow)", "landing/*.xlsx, stream buffer, ops.generation_log"],
               ["sdi_01_batch_ingestion", "every 2 min + watchdog", "watch_landing_zone (PythonSensor) → list_files → ingest (dynamic task mapping, 1 task per file, 4 parallel) → summarize → TriggerDagRun", "ods.src_01..07, ops.batch_load_log, ods.rejected_records"],
               ["sdi_02_stream_ingestion", "every 5 min (micro-batch)", "check_buffer (skip if empty) → stream_microbatch (producer/consumer threads) → TriggerDagRun", "ods.src_05 (_ingest_mode=stream), ops.stream_*"],
               ["sdi_03_transform_load", "triggered", "load_dimensions_and_facts → TaskGroup publish [build_gold → export_lake, publish_serving] → storage_snapshot → query_benchmark", "DuckDB dwh/gold, lake parquet, mart_serving + MVs, ops.dq/storage/query"],
               ["sdi_99_master_refresh", "manual (demo)", "4 × TriggerDagRunOperator (wait_for_completion) in a chain", "-"]],
              [3.4 * cm, 3.0 * cm, 7.4 * cm, W - 13.8 * cm]),
          Spacer(1, 4),
          Table([[img(SHOTS / "airflow_transform_graph.png", W * 0.495), img(SHOTS / "airflow_home.png", W * 0.495)]],
                colWidths=[W * 0.5, W * 0.5]),
          P("Left: graph of sdi_03_transform_load. Right: the 5 SDI DAGs in the Airflow UI after the run of record (all green).", SMALL),
          P("<b>Transformation &amp; dimensional modelling.</b> Two facts share conformed dimensions: <b>FactPharmacySales</b> "
            "(transactional, 3 role-playing date keys, degenerate lot/batch IDs for recall traceability) and <b>FactHospitalDemand</b> "
            "(monthly periodic snapshot; stock balances semi-additive). <b>DimMedicine, DimPharmacy, DimHospital</b> are SCD-2 (hash "
            "compare, expire + new version, point-in-time lookup BETWEEN EffectiveFrom AND EffectiveTo), with Type-1 overwrite for "
            "descriptive columns; <b>DimSalesProfile</b> is a junk dimension of 11 flags (2,889 combinations); unknown/not-applicable "
            "members are key −1. The corrupted master GTIN (9.506E+12) is repaired from the transaction files. 14 DQ checks run after "
            "every load (money identities, stock identity, duplicate grain, SCD overlap, RI) - all passed in every refresh.")]
    # ---------------------------------------------------------------- page 3 - batch + stream dashboards
    s += [PageBreak(), P("4. Data-engineering dashboards and the story they tell", H1),
          P("Four Grafana dashboards, provisioned from code (scripts/build_grafana_dashboards.py), read the ops.* tables in Postgres and "
            "refresh every 10 s, so they change live while a refresh runs. Screenshots: our Docker deployment after refresh 2 (20-Nov-2026).", SMALL),
          P("4.1 Batch ingestion dashboard", H2),
          img(IMG / "gf_batch.png", W, 9.0 * cm),
          P("<b>Metrics:</b> load duration = end timestamp − start timestamp of read + validate + COPY per file, split by phase; rows "
            "processed per batch (len(df), loaded vs rejected); success rate = successful ÷ attempted runs. <b>Story:</b> 21/21 loads "
            "succeeded (100 %) and 1.11 M rows were loaded, 5.3 s per file on average. The 500k-row sales history is the slowest load "
            "(≈25 s, mostly the COPY into Postgres), yet a 45k-row Excel quarter takes 13-22 s almost entirely in parsing: CSV loads run at "
            "≈22.6k rows/s against ≈2.6k rows/s for Excel, so <i>Excel parsing, not Postgres, is the bottleneck</i>. Validation stopped 278 bad "
            "rows (null SKU, price ≤ 0, invalid sales date or demand month, negative forecast) before they reached staging."),
          P("4.2 Streaming ingestion dashboard", H2),
          img(IMG / "gf_stream.png", W, 9.2 * cm),
          P("<b>Metrics:</b> throughput = events ingested ÷ stream seconds (and per second, line chart); end-to-end latency = DB commit "
            "time − event creation time; malformed/dropped = try/except counter in the consumer. <b>Story:</b> two stream runs (refresh 1 "
            "and 2) ingested 6,836 POS events at ≈142 events/s with no back-pressure. Average latency is 305 ms and p95 571 ms, set by the "
            "micro-batch flush (200 events or 0.5 s): a fraction of a second traded for ~200x fewer commits. 99 malformed events (1.4 %) were "
            "quarantined with their reason: missing SalesTransactionID 30, null MedicineID 29, non-numeric price 22, unparsable date 18.")]
    # ---------------------------------------------------------------- page 4 - storage + query
    s += [PageBreak(), P("4.3 Storage &amp; staging dashboard", H2),
          img(IMG / "gf_storage.png", W, 8.7 * cm),
          P("<b>Metrics:</b> row count (COUNT(*)) per table, footprint in MB (pg_total_relation_size for Postgres, os.path.getsize for "
            "the DuckDB file and the parquet lake), date-coverage span (MAX − MIN date and distinct year-months) per domain; donuts = share "
            "of ODS rows and MB by the 7 source domains. <b>Story:</b> the ODS stages 1,112,007 rows (581 MB) from all 7 domains; pharmacy "
            "sales are 53 % of the rows but 62 % of the MB. The DuckDB mart holds 626,313 fact rows plus dimensions in 73.9 MB, about 5x less "
            "than the ≈360 MB the same sales rows take as raw TEXT in staging, and the partitioned parquet lake needs only 28.5 MB: that is "
            "why OLAP belongs in a columnar store. Every time-based table covers 42 months (Jan-2023 → Jun-2026), and the cumulative-rows "
            "chart steps up at each refresh and never drops: the warehouse is append-only."),
          P("4.4 Analytical query layer dashboard", H2),
          img(IMG / "gf_query.png", W, 9.7 * cm),
          P("<b>Metrics:</b> execution time per dashboard widget (time.perf_counter wrapper), daily active query count, error rate. Each "
            "widget is implemented three ways and timed 3x after every load: raw star join on DuckDB, pre-aggregated gold table, and "
            "Postgres materialized view / indexed table. <b>Story:</b> 750 queries ran today, all sub-second (average 12.9 ms, p95 41.8 ms). "
            "Pre-aggregation makes the KPI tiles ≈25x and the channel split ≈12x faster than the raw star join. On the small hospital fact "
            "(32k rows) the raw join already takes ≈7 ms and the monthly pre-aggregate is no faster, so that widget keeps the raw join: "
            "optimisation is targeted, not blanket. The 1.78 % error rate is deliberate fault injection (a missing column) that proves the "
            "error panel and the failed-query log work.")]
    # ---------------------------------------------------------------- page 5 - query layer + assumptions
    s += [PageBreak(), P("5. Analytical query layer - dimensional queries the mart answers", H1),
          P("Stakeholders query the mart with dimensional SQL: star joins of a fact with its conformed dimensions, roll-up along the "
            "hierarchies (Year &gt; Quarter &gt; Month, Disease &gt; Class &gt; Medicine, Region &gt; State &gt; Pharmacy) and "
            "<b>drill-across</b> the two facts on the conformed DimMedicine and DimDate. The queries below run on the refreshed mart "
            "(results 2023-2025 unless noted); every one returns in well under a second. They are also the queries the Milestone-2 BI "
            "dashboards will read."),
          tbl([["Query (business question)", "Dimensional technique", "Result from the mart"],
               ["Q1 For 2025, by disease category: pharmacy units and net sales next to hospital consumption, unfulfilled demand and stockout days",
                "Drill-across FactPharmacySales + FactHospitalDemand on DimMedicine.DiseaseCategory × DimDate.Year",
                "Pain &amp; Inflammatory has the highest hospital consumption (368,704 packs), the most unfulfilled demand (498 packs) and "
                "stockout days (30), but the lowest pharmacy revenue ($133.9K). Diabetes earns the most pharmacy revenue ($583.5K)."],
               ["Q2 Net sales and gross margin % by year and channel group",
                "Roll-up on DimDate.Year; channel derived from DimSalesProfile (junk) + DimPharmacy.PharmacyType; GM % = ΣGM ÷ ΣNet",
                "Net sales $1.84M → $1.96M → $2.16M (+17 % in two years); GM 23.35-23.41 % in every channel and year"],
               ["Q3 Which medicines had the most hospital stockout days (2023-2025)?",
                "FactHospitalDemand by DimMedicine; semi-additive stock not summed over time",
                "Diclofenac Sodium 17 days / 275 packs; Ipratropium Bromide 15 days at 3 hospitals; Risperidone 14; Celecoxib 13"],
               ["Q4 Do sales use the price that was valid on the sale date?",
                "SCD-2 point-in-time join: sale date BETWEEN EffectiveFrom AND EffectiveTo",
                "MED005 v1 $17.42 (to 2025-12-31, 4,998 sales) and v2 $18.47 (from 2026-01-01, 864 sales): each fact joins its own version"],
               ["Q5 Recall / drill-through: one transaction with its lot and batch",
                "Degenerate dimensions on the fact; point lookup on SalesTransactionID", "Single row with WarehouseLotID and ProductionBatchID for traceability"]],
              [5.2 * cm, 5.2 * cm, W - 10.4 * cm]),
          Spacer(1, 3),
          P("<font face='Courier' size='7'>WITH s AS (SELECT m.disease_category, SUM(f.quantity_sold_packs) units, SUM(f.net_sales_amount_usd) net "
            "FROM dwh.fact_pharmacy_sales f JOIN dwh.dim_date d ON d.date_key = f.sales_date_key JOIN dwh.dim_medicine m USING (medicine_key) "
            "WHERE d.year = 2025 GROUP BY 1), h AS (SELECT m.disease_category, SUM(consumed_quantity_packs) cons, SUM(unfulfilled_demand_packs) unf, "
            "SUM(stockout_days) so FROM dwh.fact_hospital_demand f JOIN dwh.dim_date d ON d.date_key = f.demand_month_key JOIN dwh.dim_medicine m "
            "USING (medicine_key) WHERE d.year = 2025 GROUP BY 1) SELECT * FROM s JOIN h USING (disease_category) ORDER BY net DESC;</font>", SMALL),
          P("Q1 SQL: drill-across = aggregate each fact to the shared grain first, then join on the conformed attribute (never join facts row to row).", SMALL),
          P("<b>Optimisation.</b>", H2),
          tbl([["Technique", "Where", "Effect"],
               ["Columnar storage + vectorised execution", "DuckDB mart", "Raw star joins over 595k facts stay sub-second"],
               ["Pre-aggregated summary tables (materialised after each load)", "DuckDB gold.agg_*", "KPI tiles ≈25x and channel split ≈12x faster than the raw join"],
               ["Materialized views + B-tree indexes", "Postgres mart_serving", "What dashboards read; refreshed by sdi_03 after each load"],
               ["Date-ordered inserts → zone-map pruning (partition-like)", "fact_pharmacy_sales", "Date-filtered scans skip row groups"],
               ["Hive-partitioned parquet (year / month)", "lake/gold", "Partition pruning for archive and external tools"],
               ["ART index on SalesTransactionID", "fact_pharmacy_sales", "Drill-through point lookups in ~3 ms; idempotent loads"]],
              [6.2 * cm, 4.0 * cm, W - 10.2 * cm]),
          P("6. Key assumptions", H1),
          P("(1) Phase-1 mart scope = files 01, 05, 06; files 02/03/04/07 are still generated, ingested and stored (storage dashboard covers "
            "all 7) and are modelled in Phases 2-3. (2) Each refresh = one new calendar quarter (≈9 % of history): sales volume = 2025 "
            "monthly average × 8 % yearly growth (2023-25 CAGR) × a seasonal index from hospital consumption, because the POS January spikes "
            "are lot-posting artefacts. (3) The last 7 days of each quarter's sales arrive as stream events. (4) 0.3 % invalid batch rows, "
            "1.5 % malformed events and 2 % failing queries are injected on purpose to make the DE metrics demonstrable. (5) Channel groups: "
            "E-commerce = online channel; Hospital = in-store sales at hospital pharmacies; Retail = chain/independent stores. (6) Timings come "
            "from one laptop-class container; ratios, not absolutes, are the point. (7) The BI dashboards are Milestone 2. Full list: "
            "SDI.Excel → Assumptions; SCD rules → Dim.Tables / SCD.History.", BODY),
          P("<b>Deliverables:</b> SDI.Excel.xlsx (23 sheets) · code repository (5 DAGs, 9 modules, 4 SQL files, Grafana-as-code, docker-compose) "
            "· Oversampling.Report.pdf · demo video (script in docs/Demo.Video.Script.md) · GROUP_MEMBERS.md.", SMALL)]
    doc.build(s, onFirstPage=footer, onLaterPages=footer)


def oversampling():
    doc = SimpleDocTemplate(str(ROOT / "docs" / "Oversampling.Report.pdf"), pagesize=A4, leftMargin=1.6 * cm,
                            rightMargin=1.6 * cm, topMargin=1.4 * cm, bottomMargin=1.5 * cm, title="Oversampling Report")
    s = [P("Data Oversampling Layer - Generation Methodology &amp; Statistics", TITLE),
         P("SDI pipeline · DAG sdi_00_data_generator · include/sdi/generator.py", SUB), Spacer(1, 6),
         P("1. Why we generate data", H1),
         P("The DWH must be shown absorbing new data over time, twice, without being emptied. The generator therefore simulates the source "
           "systems running on: each <b>refresh adds one new calendar quarter</b> to all 7 files (R1 = Q1-2026, R2 = Q2-2026, R3 … continues). "
           "Refresh 0 drops the provided 2023-2025 files into the landing zone as the initial historical load."),
         P("2. How much and why", H1),
         P("One quarter ≈ <b>9 % of the 3-year history per refresh</b> (≈ 92k sales and 2.3k hospital rows). This is (a) realistic - the "
           "same business volume a real quarter would bring, (b) large enough to visibly move every KPI and chart and to stress the batch "
           "loader (45k-row Excel files are the slowest loads), and (c) small enough that a full refresh finishes in ~3 minutes inside a "
           "5-minute live demo. Volume per month = 15,000 transactions (2025 average) × 1.08<sup>t</sup> (2023→2025 CAGR: revenue +8.4 %, "
           "transactions +7.8 %) × seasonal index × N(1, 0.03). The seasonal index comes from hospital consumption by calendar month "
           "(Jan 1.13 … Sep 0.89) because POS month counts contain year-end lot-posting spikes (Jan-2025 alone = 95k rows) that are not "
           "real demand."),
         P("3. Method per file", H1),
         tbl([["File", "Method", "Integrity rules kept"],
              ["05 Pharmacy sales", "Seasonal bootstrap: resample rows of the same calendar month of 2024-25 (keeps medicine, channel, segment, "
               "payer and promotion mix); new SALE/RX/order IDs; weekday-weighted new dates; re-priced from the current master price list. Last 7 "
               "days of the quarter → stream buffer.", "Gross = Qty × Price; Net = Gross − promo %; Tax = 6 % of Net; COGS = Qty × Wholesale; "
               "GM = Net − COGS; expiry = date + days-to-expiry"],
              ["06 Hospital demand", "Full grid 12 hospitals × SKUs × 3 months from the same month of 2025 × 1.04 growth; stock rolled forward; "
               "requests self-correct toward target stock; scenario shocks applied.", "Opening(m) = Closing(m−1); Closing = Opening + Received − "
               "Dispensed − Wastage; service level = Dispensed ÷ (Dispensed + Unfulfilled)"],
              ["01 Master", "Full snapshot each refresh with scenario changes (price rises, new SKU, supplier change).", "Same ERP text formats; drives SCD-2"],
              ["02/03/04/07", "Structural bootstrap of the same quarter of 2025 × 1.08, all date/timestamp columns +1 year, new business keys.", "Unique keys, valid dates"]],
             [2.8 * cm, 8.6 * cm, A4[0] - 3.2 * cm - 11.4 * cm]),
         P("4. Statistics of the generated data (run of 16-Nov-2026)", H1),
         tbl([["Domain", "R0 history", "R1 batch", "R1 stream", "R2 batch", "R2 stream", "Bad rows injected", "New rows R1+R2", "Growth"],
              ["01 Master Data", "63", "63", "-", "64", "-", "0", "127 (snapshots)", "-"],
              ["02 Manufacturing", "561", "62", "-", "33", "-", "0", "95", "16.9 %"],
              ["03 Manufacturer Delivery", "999", "114", "-", "57", "-", "0", "171", "17.1 %"],
              ["04 Warehouse Inventory", "112,184", "13,823", "-", "12,541", "-", "0", "26,364", "23.5 %"],
              ["05 Pharmacy Sales", "500,000", "45,362", "3,332", "42,605", "3,603", "264", "94,902", "19.0 %"],
              ["06 Hospital Demand", "27,216", "2,268", "-", "2,304", "-", "14", "4,572", "16.8 %"],
              ["07 IoT Telemetry", "293,425", "27,674", "-", "24,031", "-", "0", "51,705", "17.6 %"],
              ["Total", "934,448", "89,366", "3,332", "81,635", "3,603", "278", "177,936", "19.0 %"]],
             [3.6 * cm, 1.7 * cm, 1.5 * cm, 1.5 * cm, 1.5 * cm, 1.5 * cm, 1.9 * cm, 2.3 * cm, 1.4 * cm]),
         P("Format: batch files are written as Excel (.xlsx, atomic temp-file + rename so the watcher never reads half-written files); "
           "R0 history stays CSV. Data-quality injection: 0.3 % of batch rows are made invalid (negative price, null SKU, 2026-02-30, "
           "negative forecast) and ~1.5 % of stream events malformed - all were caught (278 rejected rows, 99 dropped events).", SMALL),
         P("5. Business scenarios injected", H1),
         tbl([["Refresh", "Scenario", "Visible as"],
              ["R1", "List price +4-7 % on MED005, MED012, MED021, MED040, MED055", "DimMedicine SCD-2 versions effective 2026-01-01"],
              ["R1", "HOSP005 adds 120 licensed beds; demand drivers +5 %", "DimHospital SCD-2 (bed band Small → Medium)"],
              ["R2", "Launch of cold-chain SKU MED064 Insulin Degludec", "New dimension member; slowest mover"],
              ["R2", "Semaglutide shortage: demand +35 %, deliveries capped at 72 %, supplier → SUP012", "Actual/forecast 1.33, stock cover 3.4 → 1.7 months"],
              ["R2", "Pharmacy PHR030 relocates Los Angeles → Austin", "DimPharmacy SCD-2, region West → South"]],
             [1.4 * cm, 8.5 * cm, A4[0] - 3.2 * cm - 9.9 * cm]),
         P("Reproducibility: fixed random seed (SDI_SEED=42 + refresh number); generator state (last IDs, closing stock, current master) "
           "is persisted in data/generator_state.json so refresh n+1 continues exactly where refresh n stopped.", SMALL)]
    doc.build(s, onFirstPage=footer, onLaterPages=footer)


if __name__ == "__main__":
    report(); oversampling(); print("ok")
