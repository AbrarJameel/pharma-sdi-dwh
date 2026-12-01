"""Renders static previews of the 4 Grafana data-engineering dashboards (same SQL as the panels) + architecture and
star-schema diagrams, for the report and the Excel workbook.  Output: docs/img/*.png"""
import os
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyBboxPatch  # noqa: E402
import pandas as pd  # noqa: E402
import psycopg2  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "docs" / "img"
OUT.mkdir(parents=True, exist_ok=True)
DSN = os.getenv("SDI_PG_DSN", "host=localhost dbname=pharma_dwh user=airflow password=airflow")
C = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"]
INK, INK2, MUTED, GRID, SURF = "#0b0b0b", "#52514e", "#898781", "#e1e0d9", "#fcfcfb"
plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 8, "axes.edgecolor": "#c3c2b7",
                     "axes.labelcolor": INK2, "xtick.color": MUTED, "ytick.color": MUTED, "axes.grid": True,
                     "grid.color": GRID, "grid.linewidth": 0.6, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.titlesize": 9, "axes.titleweight": "bold", "axes.titlecolor": INK, "axes.titlelocation": "left",
                     "figure.facecolor": "white", "axes.facecolor": SURF, "legend.frameon": False})


def q(sql):
    with psycopg2.connect(DSN) as c:
        return pd.read_sql(sql, c)


def tiles(fig, gs_row, items):
    for i, (label, value) in enumerate(items):
        ax = fig.add_subplot(gs_row[i]); ax.axis("off")
        ax.add_patch(FancyBboxPatch((0.02, 0.05), 0.96, 0.9, boxstyle="round,pad=0.01,rounding_size=0.06",
                                    fc="#f3f2ee", ec=GRID, transform=ax.transAxes))
        ax.text(0.5, 0.58, value, ha="center", va="center", fontsize=14, fontweight="bold", color=INK, transform=ax.transAxes)
        ax.text(0.5, 0.2, label, ha="center", va="center", fontsize=7, color=INK2, transform=ax.transAxes)


def header(fig, title):
    fig.text(0.01, 0.985, title, fontsize=11, fontweight="bold", color=INK, va="top")
    fig.text(0.99, 0.985, "Grafana dashboard preview - same panel SQL, pipeline run data", fontsize=7, color=MUTED, ha="right", va="top")


def save(fig, name):
    fig.savefig(OUT / name, dpi=170, bbox_inches="tight"); plt.close(fig); print("saved", name)


def batch():
    k = q("""SELECT round(100.0*count(*) FILTER (WHERE status='SUCCESS')/count(*),1) s, count(*) n, sum(rows_loaded) r,
             sum(rows_rejected) rej, round(avg(duration_sec),2) d FROM ops.batch_load_log""").iloc[0]
    fig = plt.figure(figsize=(11, 6.2)); header(fig, "1 · Batch ingestion (file-watcher -> Postgres ODS)")
    gs = fig.add_gridspec(3, 5, height_ratios=[0.55, 2, 2], hspace=0.55, wspace=1.1, top=0.93)
    tiles(fig, [gs[0, i] for i in range(5)], [("Batch success rate", f"{k.s}%"), ("Files loaded", f"{int(k.n)}"),
          ("Rows loaded", f"{int(k.r):,}"), ("Rows rejected", f"{int(k.rej):,}"), ("Avg load duration", f"{k.d}s")])
    d = q("""SELECT DISTINCT ON (domain_code) domain_code||' '||domain_name src, file_type, duration_sec, refresh_no
             FROM ops.batch_load_log WHERE status='SUCCESS' AND refresh_no=2 ORDER BY domain_code, load_id DESC""")
    d0 = q("SELECT domain_code||' '||domain_name src, duration_sec FROM ops.batch_load_log WHERE refresh_no=0 ORDER BY domain_code")
    ax = fig.add_subplot(gs[1:, 0:2])
    y = range(len(d))
    ax.barh([i + 0.2 for i in y], d0.duration_sec, 0.38, color=C[0], label="Refresh 0 - CSV history")
    ax.barh([i - 0.2 for i in y], d.duration_sec, 0.38, color=C[1], label="Refresh 2 - Excel quarter")
    ax.set_yticks(list(y)); ax.set_yticklabels(d.src); ax.invert_yaxis(); ax.set_xlabel("seconds")
    ax.set_title("Load duration (s) per source file"); ax.legend(loc="lower right", fontsize=7); ax.grid(axis="y", visible=False)
    r = q("SELECT 'R'||refresh_no||'-'||domain_code b, rows_loaded, rows_rejected FROM ops.batch_load_log WHERE refresh_no>0 ORDER BY refresh_no, domain_code")
    ax = fig.add_subplot(gs[1, 2:])
    ax.bar(r.b, r.rows_loaded, color=C[0], label="loaded"); ax.bar(r.b, r.rows_rejected, bottom=r.rows_loaded, color=C[7], label="rejected")
    ax.set_title("Rows processed per batch (refresh 1-2)"); ax.legend(fontsize=7); ax.tick_params(axis="x", rotation=45); ax.grid(axis="x", visible=False)
    rr = q("SELECT reason, count(*) n FROM ods.rejected_records WHERE source='batch' GROUP BY 1 ORDER BY 2")
    ax = fig.add_subplot(gs[2, 3:])
    ax.barh(rr.reason, rr.n, color=C[7]); ax.set_title("Rejected rows by validation rule"); ax.grid(axis="y", visible=False)
    for i, v in enumerate(rr.n):
        ax.text(v + 1, i, str(v), va="center", fontsize=7, color=INK2)
    save(fig, "dash1_batch.png")


def stream():
    k = q("SELECT sum(events_ingested) e, sum(events_malformed) m, round(avg(throughput_eps),1) t, round(avg(avg_latency_ms)) l, round(avg(p95_latency_ms)) p FROM ops.stream_run_log").iloc[0]
    fig = plt.figure(figsize=(11, 5.6)); header(fig, "2 · Streaming ingestion (real-time POS events, micro-batch)")
    gs = fig.add_gridspec(3, 5, height_ratios=[0.55, 2.2, 1.8], hspace=0.6, wspace=0.45, top=0.93)
    tiles(fig, [gs[0, i] for i in range(5)], [("Throughput (events/s)", f"{k.t}"), ("Avg latency", f"{int(k.l)} ms"),
          ("p95 latency", f"{int(k.p)} ms"), ("Events ingested", f"{int(k.e):,}"), ("Malformed / dropped", f"{int(k.m)}")])
    s = q("SELECT stream_run_id r, second_ts t, events_ingested e, avg_latency_ms l, max_latency_ms mx FROM ops.stream_metrics_sec ORDER BY 2")
    ax = fig.add_subplot(gs[1, :])
    for i, (rid, g) in enumerate(s.groupby("r")):
        x = (g.t - g.t.min()).dt.total_seconds()
        ax.plot(x, g.e, color=C[i], lw=2, label=f"Run {rid} (refresh {rid})")
    ax.set_title("Stream throughput (events committed per second) over the simulation"); ax.set_xlabel("seconds since run start"); ax.legend(fontsize=7)
    ax = fig.add_subplot(gs[2, 0:3])
    for i, (rid, g) in enumerate(s.dropna().groupby("r")):
        x = (g.t - g.t.min()).dt.total_seconds()
        ax.plot(x, g.l, color=C[i], lw=1.6, label=f"Run {rid} avg")
    ax.set_title("End-to-end latency (ms) = DB commit - event creation"); ax.legend(fontsize=7)
    m = q("SELECT left(reason,32) r, count(*) n FROM ods.rejected_records WHERE source='stream' GROUP BY 1 ORDER BY 2")
    ax = fig.add_subplot(gs[2, 3:]); ax.barh(m.r, m.n, color=C[7]); ax.set_title("Malformed events by reason"); ax.grid(axis="y", visible=False)
    save(fig, "dash2_stream.png")


def storage():
    last = "(SELECT max(snapshot_ts) FROM ops.storage_snapshot)"
    o = q(f"SELECT domain_name, row_count, size_mb FROM ops.storage_snapshot WHERE snapshot_ts={last} AND layer='ODS (Postgres)' ORDER BY row_count DESC")
    f = q(f"SELECT size_mb FROM ops.storage_snapshot WHERE snapshot_ts={last} AND object_type='file' AND layer='DWH (DuckDB)'").size_mb[0]
    lake = q(f"SELECT size_mb FROM ops.storage_snapshot WHERE snapshot_ts={last} AND layer='Lake (Parquet)'").size_mb[0]
    fig = plt.figure(figsize=(11, 5.8)); header(fig, "3 · Storage & staging (ODS, DuckDB mart, lake)")
    gs = fig.add_gridspec(2, 5, height_ratios=[0.55, 3], hspace=0.45, wspace=0.5, top=0.93)
    tiles(fig, [gs[0, i] for i in range(5)], [("ODS rows (7 domains)", f"{int(o.row_count.sum()):,}"), ("ODS footprint", f"{o.size_mb.sum():.0f} MB"),
          ("DuckDB mart file", f"{f:.0f} MB"), ("Parquet lake (gold)", f"{lake:.0f} MB"), ("Months covered", "42")])
    ax = fig.add_subplot(gs[1, 0:2])
    w, _ = ax.pie(o.row_count, colors=C[:len(o)], startangle=90, counterclock=False,
                  wedgeprops=dict(width=0.38, edgecolor="white", linewidth=2))
    ax.legend(w, [f"{a}  {100*b/o.row_count.sum():.1f}%" for a, b in zip(o.domain_name, o.row_count)], loc="center left",
              bbox_to_anchor=(0.95, 0.5), fontsize=7); ax.set_title("Storage breakdown: % of ODS rows by source domain")
    g = q("""SELECT refresh_no, object_name, max(row_count) n FROM ops.storage_snapshot
             WHERE object_name IN ('ods.src_05_pharmacy_sales','dwh.fact_pharmacy_sales','ods.src_07_iot','ods.src_04_warehouse')
             GROUP BY 1,2 ORDER BY 1""")
    ax = fig.add_subplot(gs[1, 3:])
    for i, (nm, gg) in enumerate(g.groupby("object_name")):
        ax.plot(gg.refresh_no, gg.n / 1000, marker="o", ms=5, lw=2, color=C[i], label=nm)
    ax.set_xticks([0, 1, 2]); ax.set_xticklabels(["R0 history", "R1 Q1-26", "R2 Q2-26"]); ax.set_ylabel("rows (thousands)")
    ax.set_title("Cumulative rows per refresh (append-only history)"); ax.legend(fontsize=7)
    save(fig, "dash3_storage.png")


def query():
    d = q("""SELECT widget, variant, avg(duration_ms) ms FROM ops.query_log WHERE status='SUCCESS' GROUP BY 1,2""")
    p = d.pivot(index="widget", columns="variant", values="ms")[["raw star join", "pre-aggregated", "materialized view / indexed"]]
    k = q("SELECT count(*) n, round(100.0*sum((status='FAILED')::int)/count(*),2) e, round(avg(duration_ms) FILTER (WHERE status='SUCCESS'),1) a, round(max(duration_ms)::numeric,1) mx FROM ops.query_log").iloc[0]
    fig = plt.figure(figsize=(11, 5.6)); header(fig, "4 · Analytical query layer & optimisation")
    gs = fig.add_gridspec(2, 4, height_ratios=[0.55, 3], hspace=0.45, top=0.93)
    tiles(fig, [gs[0, i] for i in range(4)], [("Daily active queries", f"{int(k.n)}"), ("Query error rate", f"{k.e}%"),
          ("Avg execution time", f"{k.a} ms"), ("Slowest single query", f"{k.mx} ms")])
    ax = fig.add_subplot(gs[1, :])
    x = range(len(p)); w = 0.27
    for i, col in enumerate(p.columns):
        ax.bar([j + (i - 1) * w for j in x], p[col].fillna(0), w * 0.92, color=C[i], label=col)
    ax.set_xticks(list(x)); ax.set_xticklabels([t.replace(" (", "\n(").replace(": ", ":\n") for t in p.index], fontsize=6.5)
    ax.set_ylabel("avg execution time (ms)"); ax.set_title("Average query execution time per dashboard widget - raw star join vs pre-aggregated vs MV")
    ax.legend(fontsize=7); ax.grid(axis="x", visible=False)
    save(fig, "dash4_query.png")


def box(ax, x, y, w, h, title, lines, color):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.01,rounding_size=0.015", fc="white", ec=color, lw=1.6))
    ax.add_patch(FancyBboxPatch((x, y + h - 0.055), w, 0.055, boxstyle="round,pad=0.01,rounding_size=0.015", fc=color, ec=color))
    ax.text(x + w / 2, y + h - 0.028, title, ha="center", va="center", color="white", fontsize=7.5, fontweight="bold")
    for i, l in enumerate(lines):
        ax.text(x + 0.008, y + h - 0.085 - i * 0.042, l, fontsize=6.4, color=INK, va="top")


def arrow(ax, x1, y1, x2, y2, label=""):
    ax.annotate("", (x2, y2), (x1, y1), arrowprops=dict(arrowstyle="-|>", color=INK2, lw=1.2))
    if label:
        ax.text((x1 + x2) / 2, (y1 + y2) / 2 + 0.015, label, fontsize=6, color=INK2, ha="center")


def architecture():
    fig, ax = plt.subplots(figsize=(11, 4.6)); ax.axis("off"); ax.set_xlim(0, 1); ax.set_ylim(0, 1)
    box(ax, 0.00, 0.50, 0.15, 0.45, "SOURCES", ["7 csv files 2023-25", "01 master  05 sales", "06 hospital demand", "02/03/04/07 supply", "", "sdi_00 generator:", "+1 quarter / refresh"], C[6])
    box(ax, 0.19, 0.50, 0.16, 0.45, "INGESTION", ["landing/*.xlsx  (batch)", "sdi_01 file-watcher", "sensor + watchdog/API", "validate -> COPY", "", "stream_buffer (POS)", "sdi_02 micro-batch"], C[0])
    box(ax, 0.39, 0.50, 0.16, 0.45, "ODS / STAGING", ["Postgres  ods.src_01..07", "bronze, append-only", "_load_id/_ods_row_id", "rejected_records", "", "ops.* metrics", "(batch/stream/DQ)"], C[2])
    box(ax, 0.59, 0.50, 0.18, 0.45, "DWH (DuckDB)", ["sdi_03 transform", "SCD2 dim_medicine/", " pharmacy/hospital", "junk dim_sales_profile", "fact_pharmacy_sales", "fact_hospital_demand", "gold.agg_* (pre-agg)"], C[1])
    box(ax, 0.81, 0.50, 0.19, 0.45, "QUERY & SERVING", ["Postgres mart_serving", "+ materialized views", "lake/gold parquet", " (year/month parts)", "Grafana: 4 DE", "dashboards, 10s", "auto-refresh"], C[3])
    for x in (0.15, 0.35, 0.55, 0.77):
        arrow(ax, x + 0.003, 0.72, x + 0.037, 0.72)
    ax.add_patch(FancyBboxPatch((0.0, 0.05), 1.0, 0.33, boxstyle="round,pad=0.01,rounding_size=0.02", fc="#f3f2ee", ec=GRID))
    ax.text(0.01, 0.34, "Apache Airflow 2.10 (LocalExecutor) - orchestration", fontsize=8, fontweight="bold", color=INK)
    dags = [("sdi_00_data_generator", "manual / master", C[6]), ("sdi_01_batch_ingestion", "every 2 min", C[0]),
            ("sdi_02_stream_ingestion", "every 5 min", C[0]), ("sdi_03_transform_load", "triggered", C[1]),
            ("sdi_99_master_refresh", "demo: 1 click", C[3])]
    for i, (n, s, c) in enumerate(dags):
        x = 0.01 + i * 0.198
        ax.add_patch(FancyBboxPatch((x, 0.12), 0.185, 0.15, boxstyle="round,pad=0.005,rounding_size=0.01", fc="white", ec=c, lw=1.4))
        ax.text(x + 0.0925, 0.215, n, ha="center", fontsize=7, fontweight="bold", color=INK)
        ax.text(x + 0.0925, 0.155, s, ha="center", fontsize=6.5, color=INK2)
    save(fig, "architecture.png")


def star():
    fig, ax = plt.subplots(figsize=(11, 6.8)); ax.axis("off"); ax.set_xlim(0, 1); ax.set_ylim(0, 1.07)
    box(ax, 0.06, 0.30, 0.22, 0.42, "FactPharmacySales (transaction)", ["SalesDateKey / DeliveryDateKey /", " BatchExpiryDateKey (role-play)", "MedicineKey, PharmacyKey,", "HospitalKey, SalesProfileKey", "DD: SalesTransactionID, RxID, Lot", "Qty, Returned, NetQty, TxnCount", "Gross, Discount, Net, Tax, COGS,", "GrossMargin, DaysToExpiry"], C[1])
    box(ax, 0.72, 0.30, 0.24, 0.42, "FactHospitalDemand (snapshot)", ["DemandMonthKey, HospitalKey,", "PharmacyKey, MedicineKey", "DD: RecordID, RequestStatus", "Forecast, Requested, Approved,", "Received, Emergency, Dispensed,", "Consumed, Wastage, Unfulfilled,", "StockoutDays, Opening/Closing*", "AbsError, ServiceLevel%"], C[1])
    box(ax, 0.39, 0.74, 0.22, 0.24, "DimDate (Type 0)", ["DateKey yyyymmdd, Day/Week/", "Month/Quarter/Year, Season", "4 role-playing views"], C[0])
    box(ax, 0.39, 0.40, 0.22, 0.27, "DimMedicine (SCD2) conformed", ["MedicineID, GTIN (repaired)", "Disease > Class > Generic", "ATC group, ColdChain, Storage", "Prices/Supplier/Pack = Type 2", "EffectiveFrom/To, IsCurrent"], C[2])
    box(ax, 0.39, 0.08, 0.22, 0.25, "DimPharmacy (SCD2) conformed", ["PharmacyID, Brand, Type", "Region > State > City", "LinkedHospitalID (outrigger)", "EffectiveFrom/To, IsCurrent"], C[2])
    box(ax, 0.02, 0.02, 0.26, 0.22, "DimSalesProfile (junk)", ["Channel, Segment, Payer,", "Payment, Promotion(type,%),", "Rx/OTC, eCom status, Return, OTIF"], C[0])
    box(ax, 0.72, 0.02, 0.24, 0.22, "DimHospital (SCD2)", ["HospitalID, Type, Beds, ICU,", "BedBand, Trauma, Catchment", "Region > State > City"], C[0])
    for (x1, y1, x2, y2) in [(0.28, 0.6, 0.39, 0.85), (0.28, 0.52, 0.39, 0.53), (0.28, 0.4, 0.39, 0.2), (0.15, 0.30, 0.15, 0.24),
                             (0.72, 0.6, 0.61, 0.85), (0.72, 0.52, 0.61, 0.53), (0.72, 0.4, 0.61, 0.2), (0.84, 0.30, 0.84, 0.24)]:
        ax.plot([x1, x2], [y1, y2], color=MUTED, lw=1)
    ax.text(0.5, 0.20 - 0.17, "FactPharmacySales.HospitalKey -> DimHospital (-1 = non-hospital pharmacy)", ha="center", fontsize=6.5, color=INK2)
    ax.text(0.5, 1.06, "SDI fact constellation: 2 facts share conformed DimDate / DimMedicine / DimPharmacy (+ DimHospital)", ha="center", va="top", fontsize=9, fontweight="bold")
    save(fig, "star_schema.png")


if __name__ == "__main__":
    for f in (batch, stream, storage, query, architecture, star):
        f()
