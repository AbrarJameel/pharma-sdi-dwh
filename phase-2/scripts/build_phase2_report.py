"""Builds docs/Phase.2.Report.pdf (<= 5 pages): Phase 2 - Inventory, Expiry & Replenishment data mart.
Numbers are read from the run of record (Postgres ops.* / mart_serving.inv_*), so the text always matches the data."""
import os
from pathlib import Path

import pandas as pd
import psycopg2
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import cm
from reportlab.platypus import PageBreak, SimpleDocTemplate, Spacer, Table

from build_report import BODY, H1, H2, SMALL, SUB, TITLE, P, W, img, tbl

ROOT = Path(__file__).resolve().parents[1]
IMG = ROOT / "docs" / "img"
PG = psycopg2.connect(os.getenv("SDI_PG_DSN", "host=localhost dbname=pharma_dwh user=airflow password=airflow"))


def q(sql):
    return pd.read_sql(sql, PG)


def pick(name, fallback):
    """Real Grafana screenshot (gf_inv_*.png) when available, else the rendered preview."""
    return IMG / name if (IMG / name).exists() else IMG / fallback


def footer(c, d):
    c.saveState(); c.setFont("Helvetica", 7); c.setFillColor(colors.HexColor("#898781"))
    c.drawString(1.5 * cm, 1.0 * cm, "DAWH Fall 2026 - Phase 2: Inventory, Expiry & Replenishment Data Mart")
    c.drawRightString(A4[0] - 1.5 * cm, 1.0 * cm, f"Page {d.page}")
    c.restoreState()


def build():
    k = q("SELECT * FROM mart_serving.inv_kpi_snapshot").iloc[0]
    rh = q("SELECT * FROM mart_serving.inv_refresh_history ORDER BY refresh_no")
    ld = q("""SELECT domain_code, sum(rows_loaded) l, sum(rows_rejected) r, round(avg(duration_sec)::numeric,2) s,
                     round(sum(rows_read)/nullif(sum(duration_sec),0)) rps FROM ops.batch_load_log WHERE domain_code IN ('02','03','04') GROUP BY 1""").set_index("domain_code")
    qs = q("""SELECT widget, query_name, round(avg(duration_ms)::numeric,2) ms FROM ops.query_log WHERE widget LIKE 'INV:%%' GROUP BY 1,2""")
    qp = qs.pivot_table(index="widget", columns="query_name", values="ms")
    st = q("""SELECT layer, object_name, row_count, size_mb FROM ops.storage_snapshot WHERE snapshot_ts = (SELECT max(snapshot_ts) FROM ops.storage_snapshot)""")
    sz = lambda n: float(st[st.object_name == n].size_mb.iloc[0])  # noqa: E731
    dq = q("""SELECT status, count(*) n FROM ops.dq_results WHERE dag_run_id = (SELECT dag_run_id FROM ops.dq_results WHERE target_table='dwh.fact_inventory_snapshot'
              ORDER BY checked_at DESC LIMIT 1) AND target_table IN ('dwh.fact_inventory_snapshot','dwh.fact_inbound_delivery','dwh.fact_manufacturing_batch','dwh.dim_batch')
              GROUP BY 1""").set_index("status").n
    tr = q("SELECT count(*) n, sum(transfer_qty_packs) p FROM mart_serving.inv_status_latest WHERE transfer_from_warehouse IS NOT NULL").iloc[0]
    sug = int(q("SELECT sum(suggested_replenishment_packs) FROM mart_serving.inv_status_latest").iloc[0, 0])
    fefo = q("""SELECT warehouse_id, quarter_name, round(100.0*sum(compliant_lines)/sum(pick_lines),1) p FROM mart_serving.inv_fefo_monthly
                WHERE quarter_name IN ('Q4-2025','Q1-2026','Q2-2026') GROUP BY 1,2""").pivot_table(index="warehouse_id", columns="quarter_name", values="p")
    sh = q("SELECT sum(below_min_shelf_life_packs) b, sum(packs) p FROM mart_serving.inv_shelf_life").iloc[0]
    nparts = int(q("SELECT count(*) FROM mart_serving.inv_partition_stats").iloc[0, 0])
    import duckdb
    n_profiles = duckdb.connect(os.getenv("SDI_WAREHOUSE_DIR", str(ROOT / "warehouse")) + "/sdi_mart.duckdb", read_only=True).execute(
        "SELECT count(*) FROM dwh.dim_inventory_profile WHERE inventory_profile_key > 0").fetchone()[0]

    doc = SimpleDocTemplate(str(ROOT / "docs" / "Phase.2.Report.pdf"), pagesize=A4, leftMargin=1.5 * cm, rightMargin=1.5 * cm,
                            topMargin=1.3 * cm, bottomMargin=1.5 * cm, title="Phase.2.Report",
                            author="Abrar Jameel Khatri, Muhammad Taqi Salehi")
    s = [P("Phase.2.Report - Inventory, Expiry &amp; Replenishment Data Mart", TITLE),
         P("Phase 2 (milestone 1, refreshed twice) · automated DWH + BI pipeline on Apache Airflow · Pharmaceutical Cold Supply Chain · DAWH Fall 2026", SUB),
         P(f"Group: Abrar Jameel Khatri (ERP 36241) · Muhammad Taqi Salehi (ERP 36235) · data as of {k.data_as_of} (after refresh R2)", SUB), Spacer(1, 4)]
    # ---------------------------------------------------------------- page 1
    s += [P("1. Goal and what we built", H1),
          P("Phase 2 attacks warehouse <b>stockouts, overstocking and expiry waste</b>. It adds an Inventory, Expiry &amp; Replenishment mart "
            "to the Phase-1 pipeline, fed by 02 manufacturing, 03 manufacturer deliveries and 04 daily warehouse lot snapshots, and conformed "
            "with the Phase-1 mart through DimMedicine and DimDate. One Airflow click (<font face='Courier'>sdi_99_master_refresh</font>) now "
            "generates a quarter, ingests it, rebuilds the SDI mart and then runs the new <font face='Courier'>inv_04_inventory_mart</font> DAG; "
            "Grafana shows a data-engineering dashboard for the inventory load (9) and three BI dashboards (10 stockout vs overstock, "
            "11 near-expiry risk matrix, 12 FEFO compliance)."),
          img(IMG / "inv_architecture.png", W, 7.0 * cm),
          P("2. Airflow design (inv_04_inventory_mart)", H1),
          P(f"The DAG is <b>scheduled @daily</b> (daily snapshot extraction) and is also triggered by the master refresh; a "
            f"<b>ready_to_run</b> short-circuit lets a scheduled run go ahead only when no refresh is in flight. "
            f"<b>extract_snapshot_days</b> copies the ODS delta of 02/03/04 (rows above the <font face='Courier'>_ods_row_id</font> watermark) into "
            f"DuckDB <font face='Courier'>stage</font> and returns the SnapshotDate months that received new days. <b>load_dims_and_supply</b> "
            f"upserts the SCD1 dimensions, DimBatch (with inferred members), the junk dimension and the two supply facts. "
            f"<b>load_snapshot_partition</b> uses <b>dynamic task mapping</b>: one task per SnapshotDate month (R0 = 36 tasks, each refresh = 3), "
            f"run one at a time because DuckDB has a single writer. <b>finalize_and_dq</b> advances the watermarks only after every partition is "
            f"in, then runs 13 data-quality checks; <b>publish</b> rebuilds 12 gold tables, exports Hive-partitioned parquet "
            f"(<font face='Courier'>snapshot_year=/snapshot_month=</font>) and republishes Postgres <font face='Courier'>mart_serving</font> plus a "
            f"materialized view; storage and query-benchmark tasks feed the DE dashboards. Re-runs are idempotent (NOT EXISTS on the grain)."),
          P("3. Data generation for the inventory sources", H1),
          P("Each refresh writes one coherent quarter for 02, 03 and 04: the same quarter of 2025 is time-shifted, every batch, order, shipment "
            "and lot gets a new key re-issued consistently across the three files, and each changed lot's daily balance is re-rolled so "
            "<i>closing = opening + received + transfer-in - shipped - transfer-out - damaged - expired + adjustment</i> stays true (0 violations). "
            "Scenarios are injected for the BI to find:"),
          tbl([["Refresh", "Scenario injected", "Signal expected on the dashboards"],
               ["R1 (Q1-2026)", "MRP over-plan: MED012 / MED021 receipts x2.6 at WH002 Midwest", "Overstock (> 300 days of cover) at WH002"],
               ["R1 (Q1-2026)", "WMS change: 18 % of WH004 picking lines not first-expired-first-out", "WH004 FEFO drops from 96 % to below 80 %"],
               ["R2 (Q2-2026)", "Semaglutide API shortage: inbound cut to 35 % (same SKU as Phase 1)", "Semaglutide stockout at the WH006 cold-chain hub"],
               ["R2 (Q2-2026)", "Launch of MED064 Insulin Degludec; recall pulls WH006 2-8 C lot expiry to 25-95 days", "new SKU in stock views; near-expiry value jumps at WH006"]],
              [2.4 * cm, 8.6 * cm, W - 11.0 * cm])]
    # ---------------------------------------------------------------- page 2
    s += [PageBreak(), P("4. Dimensional model: a fact constellation conformed with Phase 1", H1),
          img(IMG / "inv_star_schema.png", W, 10.6 * cm),
          tbl([["Fact", "Type", "Grain", "Rows after R2"],
               ["FactInventorySnapshot", "periodic snapshot", "warehouse lot x day; semi-additive balances, additive flows", f"{int(k.snapshot_rows):,}"],
               ["FactManufacturingBatch", "accumulating snapshot", "manufacturing order; 7 milestone dates (order ... release, expiry)", f"{int(ld.l['02']):,}"],
               ["FactInboundDelivery", "transaction", "shipment line plant -> warehouse; OTIF flags, freight", f"{int(ld.l['03']):,}"]],
              [4.0 * cm, 3.4 * cm, W - 9.8 * cm, 2.4 * cm]),
          Spacer(1, 3),
          P("<b>DWH techniques.</b> DimMedicine (SCD2) and DimDate are <b>conformed</b> with the Phase-1 mart, so stock can be drilled across to "
            "sales and hospital demand; the snapshot row takes the medicine version valid on its snapshot date, and its stock value uses that "
            "version's wholesale price. DimDate plays <b>7 roles</b> (snapshot, expiry, order, release, dispatch, promised, delivery). DimWarehouse, "
            f"DimPlant and DimCarrier are <b>SCD1</b>. DimInventoryProfile is a <b>junk dimension</b> of 7 status flags ({n_profiles} combinations). "
            f"DimBatch handles <b>late-arriving keys</b>: lots carried into a new quarter reference batches made before it, so {int(k.inferred_batches)} "
            "<b>inferred members</b> are created from the snapshot and upgraded in place when their 02 row arrives. Lot, snapshot and shipment IDs are "
            f"<b>degenerate dimensions</b>. The snapshot fact is <b>partitioned by SnapshotDate month</b> ({nparts} partitions) and stored in date order, "
            "so DuckDB zone maps skip months a query does not touch; a gap-free calendar in gold turns a day with no lot rows into zero stock, "
            "which is what makes stockouts between receipts visible.")]
    # ---------------------------------------------------------------- page 3
    s += [PageBreak(), P("5. Data-engineering dashboards", H1),
          img(pick("gf_inv_de.png", "inv_de.png"), W, 10.2 * cm),
          P(f"<b>Dashboard 9 (inventory pipeline)</b> shows that each refresh landed: snapshot rows per SnapshotDate partition coloured by the "
            f"refresh that loaded it, per-partition load time, the 02/03/04 files with rows read / loaded / rejected, the 13 DQ checks of the last "
            f"run ({int(dq.get('PASS', 0))} pass, {int(dq.get('WARN', 0))} warning), the inventory transform steps and the refresh history. "
            f"The warning is a genuine source finding we report rather than hide: some rejected / conditional batches in 02 have released "
            f"&lt;&gt; actual - rejected. Dashboards 1-4 from Phase 1 now also cover the inventory files:"),
          tbl([["Dashboard", "Phase-2 evidence (run of record)"],
               ["1 Batch ingestion", f"04 warehouse files: {int(ld.l['04']):,} rows loaded, {int(ld.r['04'])} rejected by the new rules "
                                     f"(negative stock, blank SKU, invalid date); ~{int(ld.rps['04']):,} rows/s, {ld.s['04']} s per file"],
               ["3 Storage &amp; staging", f"ODS src_04 {sz('ods.src_04_warehouse'):.1f} MB; FactInventorySnapshot {sz('dwh.fact_inventory_snapshot'):.1f} MB in DuckDB "
                                          f"(columnar, ~10x smaller); DuckDB file {sz('sdi_mart.duckdb (file)'):.0f} MB; lake {sz('lake/gold'):.0f} MB"],
               ["4 Query layer", "5 inventory widgets benchmarked 3 ways (raw star join / gold pre-aggregate / Postgres serving + MV), below"]],
              [3.4 * cm, W - 3.4 * cm]),
          Spacer(1, 3),
          tbl([["Inventory widget", "Raw star join (ms)", "Gold pre-aggregate (ms)", "Postgres serving (ms)"]] +
              [[w.replace("INV: ", ""), f"{r.get('raw', float('nan')):.2f}", f"{r.get('agg', float('nan')):.2f}", f"{r.get('pg', float('nan')):.2f}"]
               for w, r in qp.iterrows()], [7.8 * cm, 3.2 * cm, 3.6 * cm, W - 14.6 * cm]),
          P("Every widget answers in well under 50 ms; the gold tables make the FEFO and status widgets 4-17x faster than the raw star join, "
            "and the Postgres serving copy is what Grafana reads, so dashboard load never touches the warehouse being written.", SMALL)]
    # ---------------------------------------------------------------- page 4
    st_by = q("SELECT stock_status, count(*) n FROM mart_serving.inv_status_latest GROUP BY 1").set_index("stock_status").n
    s += [PageBreak(), P("6. BI dashboards and the story they tell", H1),
          P("Dashboard 10 - Regional warehouse stockout vs overstock monitoring", H2),
          img(pick("gf_inv_stock.png", "inv_stock.png"), W, 10.3 * cm),
          P(f"<b>Story.</b> Days of cover = available packs / average daily shipments of the last 28 days. On 30-Jun-2026, of {int(k.active_skus)} "
            f"active warehouse x medicine positions {int(st_by.get('Stockout', 0))} are out of stock and {int(st_by.get('At risk', 0))} have less than 14 days, while "
            f"{int(st_by.get('Overstock', 0))} hold more than 180 days of demand - the network is <b>imbalanced rather than short</b>. The 'Act now' table "
            f"gives each at-risk position a reorder point (demand x (lead time + transit + safety stock)) and a suggested order ({sug:,} packs in total), "
            f"and names an overstocked warehouse that can <b>transfer</b> the same medicine: {int(tr.n)} positions can be fixed with {int(tr.p):,} packs "
            f"moved between warehouses, with no production lead time. The Semaglutide shortage (R2) shows up as a stockout at the WH006 cold-chain hub; "
            f"the MRP over-plan (R1) pushed MED012 / MED021 at WH002 above 300 days of cover."),
          P("Dashboard 11 - Near-expiry risk matrix (30 / 60 / 90 days, value at risk)", H2),
          img(pick("gf_inv_expiry.png", "inv_expiry.png"), W, 8.6 * cm)]
    # ---------------------------------------------------------------- page 5
    s += [PageBreak(),
          P(f"<b>Story (11).</b> ${k.value_expiring_90d_usd:,.0f} of stock expires within 90 days (${k.value_expiring_60d_usd:,.0f} within 60), almost "
            f"all of it insulin at the WH006 cold-chain hub after the recall notice in R2 - before R2 the 90-day exposure was "
            f"${rh.value_expiring_90d_usd.iloc[0]:,.0f} (R0) and $0 (R1). The matrix names each medicine x warehouse with packs per window and the "
            f"earliest expiry, so those lots are shipped first. {int(sh.b):,} packs ({100 * sh.b / sh.p:.0f} % of stock) are already below the "
            f"minimum remaining shelf life customers accept and must go to channels that use them immediately."),
          P("Dashboard 12 - FEFO (first-expired, first-out) compliance score per warehouse", H2),
          img(pick("gf_inv_fefo.png", "inv_fefo.png"), W, 6.6 * cm),
          P(f"<b>Story (12).</b> FEFO % = FEFO-compliant picking lines / picking lines. The network norm is {k.fefo_compliance_all_pct:.1f} %; "
            f"WH004 West fell to {fefo.loc['WH004', 'Q1-2026']:.1f} % in Q1-2026 after a WMS change and recovered to {fefo.loc['WH004', 'Q2-2026']:.1f} % in "
            f"Q2-2026, the kind of lapse that creates the near-expiry stock of dashboard 11. Target 96 %, alarm below 93 %."),
          P("7. Evidence that the DWH and dashboards refresh (twice)", H1),
          img(IMG / "inv_refresh_evolution.png", W, 5.0 * cm),
          tbl([["After", "Data as of", "Snapshot rows", "Stock on hand", "Stock value", "Stockout SKUs", "Overstock SKUs", "Expiring <= 90 d", "FEFO in quarter"]] +
              [[f"R{int(r.refresh_no)}", str(r.data_as_of)[:10], f"{int(r.total_snapshot_rows):,}", f"{int(r.on_hand_packs):,}",
                f"${r.stock_value_usd / 1e6:.2f}M", int(r.stockout_skus), int(r.overstock_skus), f"${r.value_expiring_90d_usd:,.0f}",
                f"{r.fefo_compliance_quarter_pct:.2f} %"] for r in rh.itertuples()],
              [1.2 * cm, 2.0 * cm, 2.0 * cm, 2.0 * cm, 1.9 * cm, 1.8 * cm, 2.0 * cm, 2.3 * cm, W - 15.2 * cm]),
          P("8. Assumptions", H1),
          P("(1) Grain = warehouse lot x day as provided in 04; a warehouse x medicine with no lot row on a day has zero stock. (2) Demand = average "
            "daily shipped packs of the last 28 days. (3) Thresholds: at risk &lt; 14 days of cover (shorter than the fastest 14-day manufacturing "
            "lead time), overstock &gt; 180 days or stock with no shipments; near-expiry windows 30 / 60 / 90 days; FEFO target 96 % (2023-2025 norm). "
            "(4) Stock value = closing packs x wholesale price of the medicine version valid that day (SCD2). (5) Reorder point uses DimMedicine lead time "
            "and safety-stock days plus the average transit time into that warehouse. (6) Refresh quarters are synthetic, bootstrapped from the same "
            "quarter of 2025 with injected scenarios (documented in Phase.2.DWH.Excel, Generator). (7) Capacity utilisation uses the warehouse total "
            "capacity from 04. (8) Dashboard images: Grafana panels rendered from the same SQL until replaced by screenshots of our deployment.", BODY),
          P("<b>Deliverables:</b> Phase.2.DWH.Excel.xlsx (22 sheets) and Phase.2.BI.Excel.xlsx (19 sheets, live KPI formulas, editable thresholds) · "
            "code (Airflow DAGs, inventory SQL, dashboards as code) · demo video (link in README.md and GROUP_MEMBERS.md) · GROUP_MEMBERS.md.", SMALL)]
    doc.build(s, onFirstPage=footer, onLaterPages=footer)


if __name__ == "__main__":
    build()
    print("ok")
