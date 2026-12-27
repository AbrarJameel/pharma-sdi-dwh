"""Phase 2: static previews of the inventory dashboards (9-12, same panel SQL; 13 and 14 are captured from Grafana by capture_grafana.py), the refresh-evolution figure,
the Phase-2 architecture and the inventory fact-constellation diagram.  Output: docs/img/inv_*.png"""
import pandas as pd
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

from render_dashboard_previews import C, GRID, INK, INK2, MUTED, arrow, box, header, q, save, tiles

M = "mart_serving"
STATUS = {"Stockout": "#e34948", "At risk": "#eb6834", "Healthy": "#1baf7a", "Overstock": "#6250d6"}
BUCKET = {"0-30 days": "#e34948", "31-60 days": "#eb6834", "61-90 days": "#eda100"}
SHORT = {"Northeast Distribution Center": "WH001 Northeast", "Midwest Distribution Center": "WH002 Midwest",
         "Southern Distribution Center": "WH003 South", "Western Distribution Center": "WH004 West",
         "Southeast Distribution Center": "WH005 Southeast", "New England Cold Chain Hub": "WH006 Cold-chain hub"}
WHC = dict(zip(SHORT.values(), [C[0], C[2], C[3], C[1], C[6], C[7]]))


def trow(fig, items, top=0.935, h=0.085):
    """KPI tiles on their own tight grid (the chart grid below keeps its own spacing)."""
    g = fig.add_gridspec(1, len(items), top=top, bottom=top - h, left=0.02, right=0.98, wspace=0.08)
    tiles(fig, [g[0, i] for i in range(len(items))], items)


def k():
    return q(f"SELECT * FROM {M}.inv_kpi_snapshot").iloc[0]


def de():
    kp = k()
    ps = q(f"SELECT * FROM {M}.inv_partition_stats ORDER BY 1")
    it = "target_table IN ('dwh.fact_inventory_snapshot','dwh.fact_inbound_delivery','dwh.fact_manufacturing_batch','dwh.dim_batch')"
    dq = q(f"""SELECT check_name, target_table, failed_rows, status FROM ops.dq_results WHERE dag_run_id = (SELECT dag_run_id FROM ops.dq_results
              WHERE {it} ORDER BY checked_at DESC LIMIT 1) AND {it} ORDER BY status DESC, check_name""")
    bl = q("""SELECT file_name, refresh_no, rows_read, rows_loaded, rows_rejected, duration_sec FROM ops.batch_load_log
              WHERE domain_code IN ('02','03','04') AND status='SUCCESS' ORDER BY started_at""")
    rej = int(bl.rows_rejected.sum())
    fig = plt.figure(figsize=(11, 6.6)); header(fig, "9 · INV - Inventory mart pipeline (data engineering)")
    gs = fig.add_gridspec(3, 6, height_ratios=[0.01, 2.0, 2.1], hspace=0.5, wspace=0.6, top=0.87)
    trow(fig, [
        ("Snapshot fact rows", f"{int(kp.snapshot_rows):,}"), ("SnapshotDate partitions", f"{len(ps)}"),
        ("Latest snapshot day", str(kp.data_as_of)), ("Inferred batch members", f"{int(kp.inferred_batches)}"),
        ("DQ checks passed", f"{(dq.status == 'PASS').sum()} / {len(dq)}"), ("Rows rejected (02/03/04)", f"{rej}")])
    ax = fig.add_subplot(gs[1, :4])
    cols = [C[0] if r == 0 else (C[1] if r == 1 else C[2]) for r in ps.loaded_in_refresh]
    ax.bar(ps.partition_month, ps.rows_in_partition, color=cols)
    ax.set_xticks(range(0, len(ps), 3)); ax.set_xticklabels(ps.partition_month[::3], rotation=45, ha="right", fontsize=6.5)
    ax.set_title("FactInventorySnapshot rows per SnapshotDate partition (month)")
    from matplotlib.patches import Patch
    ax.legend(handles=[Patch(color=c, label=f"loaded by R{r}") for r, c in ((0, C[0]), (1, C[1]), (2, C[2]))], fontsize=7, ncol=3, loc="upper left")
    ax = fig.add_subplot(gs[1, 4:]); ax.axis("off"); ax.set_title("Inventory source files (02/03/04)")
    b = bl.assign(file_name=bl.file_name.str.replace(".xlsx", "").str.replace(".csv", "").str.replace("_history_2023_2025", " hist"))
    t = ax.table(cellText=b[["file_name", "rows_loaded", "rows_rejected", "duration_sec"]].astype(str).values.tolist(),
                 colLabels=["file", "loaded", "rejected", "sec"], loc="upper center", cellLoc="left", colWidths=[0.55, 0.17, 0.16, 0.12])
    t.auto_set_font_size(False); t.set_fontsize(6); t.scale(1, 1.0)
    for (r, c), cell in t.get_celld().items():
        cell.set_edgecolor(GRID)
        if r == 0:
            cell.set_facecolor("#f3f2ee"); cell.set_text_props(weight="bold")
    ax = fig.add_subplot(gs[2, :]); ax.axis("off"); ax.set_title("Data-quality checks on the inventory mart (last run)")
    rows = dq.values.tolist()
    t = ax.table(cellText=rows, colLabels=["check", "table", "failed rows", "status"], loc="upper center", cellLoc="left", colWidths=[0.45, 0.25, 0.1, 0.08])
    t.auto_set_font_size(False); t.set_fontsize(6.5); t.scale(1, 1.05)
    for (r, c), cell in t.get_celld().items():
        cell.set_edgecolor(GRID)
        if r == 0:
            cell.set_facecolor("#f3f2ee"); cell.set_text_props(weight="bold")
        elif c == 3:
            cell.set_text_props(color="#008300" if cell.get_text().get_text() == "PASS" else "#b06d00", weight="bold")
    save(fig, "inv_de.png")


def stock():
    kp = k()
    s = q(f"""SELECT l.*, a.transfer_from transfer_from_warehouse, a.from_transfer_packs transfer_qty_packs, a.need_packs
              FROM {M}.inv_status_latest l LEFT JOIN {M}.inv_action_plan a USING (warehouse_id, medicine_id)""")
    wd = q(f"SELECT * FROM {M}.inv_warehouse_daily ORDER BY snapshot_date")
    fig = plt.figure(figsize=(11, 7.2)); header(fig, f"10 · INV - Regional warehouse stockout vs overstock (data as of {kp.data_as_of})")
    gs = fig.add_gridspec(3, 8, height_ratios=[0.01, 2.1, 2.3], hspace=0.5, wspace=1.1, top=0.87)
    n = s.stock_status.value_counts()
    trow(fig, [
        ("Stock on hand (packs)", f"{int(s.on_hand_packs.sum()):,}"), ("Stock value", f"${s.stock_value_usd.sum() / 1e6:.2f}M"),
        ("SKUs in stockout", f"{n.get('Stockout', 0)}"), ("At risk (<14 d)", f"{n.get('At risk', 0)}"),
        ("Overstock (>180 d)", f"{n.get('Overstock', 0)}"), ("Healthy", f"{n.get('Healthy', 0)}"),
        ("Replenish (packs)", f"{int(s.suggested_replenishment_packs.sum()):,}"), ("Data as of", str(kp.data_as_of))])
    ax = fig.add_subplot(gs[1, :3])
    p = s.assign(w=s.warehouse_name.map(SHORT)).pivot_table(index="w", columns="stock_status", values="medicine_id", aggfunc="count").fillna(0)
    p = p.reindex(sorted(p.index, reverse=True))
    left = pd.Series(0.0, index=p.index)
    for st, col in STATUS.items():
        if st in p:
            ax.barh(p.index, p[st], left=left, color=col, label=st); left += p[st]
    ax.set_title("SKU stock status by warehouse (latest day)"); ax.tick_params(axis="y", labelsize=6.5)
    ax.legend(fontsize=6.5, ncol=4, loc="upper center", bbox_to_anchor=(0.45, -0.07))
    ax = fig.add_subplot(gs[1, 3:])
    for w, g in wd.groupby("warehouse_name"):
        ax.plot(pd.to_datetime(g.snapshot_date), g.on_hand_packs / 1e3, lw=1.1, color=WHC[SHORT[w]], label=SHORT[w])
    ax.axvspan(pd.Timestamp("2026-01-01"), pd.Timestamp("2026-06-30"), color="#f3f2ee", zorder=0)
    ax.set_title("Stock on hand by warehouse (thousand packs per day) - shaded = refresh 1-2"); ax.legend(fontsize=6, ncol=3)
    ax = fig.add_subplot(gs[2, :]); ax.axis("off")
    a = s[s.stock_status.isin(["Stockout", "At risk"])].sort_values(["stock_status", "days_of_cover"], ascending=[False, True])
    a = a[["warehouse_name", "generic_name", "stock_status", "available_packs", "avg_daily_demand_28d", "days_of_cover",
           "reorder_point_packs", "need_packs", "transfer_from_warehouse", "transfer_qty_packs"]].head(11)
    a = a.assign(warehouse_name=a.warehouse_name.map(SHORT), avg_daily_demand_28d=a.avg_daily_demand_28d.round(1),
                 days_of_cover=a.days_of_cover.fillna(0), transfer_from_warehouse=a.transfer_from_warehouse.fillna("-"),
                 transfer_qty_packs=a.transfer_qty_packs.fillna(0).astype(int), need_packs=a.need_packs.fillna(0).astype(int))
    ax.set_title("Act now: stockout / at-risk SKUs with replenishment and transfer advice")
    t = ax.table(cellText=a.astype(str).values.tolist(), colLabels=["warehouse", "medicine", "status", "available", "daily demand",
                 "cover (d)", "reorder pt", "need (packs)", "transfer from", "transfer qty"], loc="upper center", cellLoc="left")
    t.auto_set_font_size(False); t.set_fontsize(6.2); t.scale(1, 1.05)
    for (r, c), cell in t.get_celld().items():
        cell.set_edgecolor(GRID)
        if r == 0:
            cell.set_facecolor("#f3f2ee"); cell.set_text_props(weight="bold")
        elif c == 2:
            cell.set_text_props(color=STATUS.get(cell.get_text().get_text(), INK), weight="bold")
    save(fig, "inv_stock.png")


def expiry():
    kp = k()
    e = q(f"SELECT * FROM {M}.inv_expiry_matrix")
    tr = q(f"SELECT month_end, sum(value_0_30_usd) a, sum(value_31_60_usd) b, sum(value_61_90_usd) c FROM {M}.inv_expiry_trend GROUP BY 1 ORDER BY 1")
    fig = plt.figure(figsize=(11, 7.0)); header(fig, f"11 · INV - Near-expiry risk matrix (data as of {kp.data_as_of})")
    gs = fig.add_gridspec(3, 6, height_ratios=[0.01, 2.1, 2.2], hspace=0.5, wspace=0.8, top=0.87)
    v = lambda lim: e[e.expiry_bucket <= lim].value_usd.sum()  # noqa: E731
    trow(fig, [
        ("Value expiring in 30 days", f"${v('1 0-30 days'):,.0f}"), ("... in 60 days", f"${v('2 31-60 days'):,.0f}"),
        ("... in 90 days", f"${v('3 61-90 days'):,.0f}"), ("Lots expiring in 90 d", f"{int(e[e.expiry_bucket <= '3 61-90 days'].lots.sum())}"),
        ("Below min. sellable life", f"{int(e.unsellable_packs.fillna(0).sum()):,} packs"), ("Avg days to expiry", f"{int(kp.avg_days_to_expiry)}")])
    ax = fig.add_subplot(gs[1, :2])
    p = e[e.expiry_bucket <= "3 61-90 days"].assign(w=lambda d: d.warehouse_name.map(SHORT), b=lambda d: d.expiry_bucket.str[2:])
    p = p.pivot_table(index="w", columns="b", values="value_usd", aggfunc="sum").reindex(sorted(SHORT.values(), reverse=True)).fillna(0)
    left = pd.Series(0.0, index=p.index)
    for b, col in BUCKET.items():
        if b in p:
            ax.barh(p.index, p[b] / 1e3, left=left, color=col, label=b); left += p[b] / 1e3
    ax.set_title("Value at risk by warehouse ($K, latest day)"); ax.legend(fontsize=6.5); ax.tick_params(axis="y", labelsize=6.5)
    ax = fig.add_subplot(gs[1, 2:])
    x = pd.to_datetime(tr.month_end).dt.strftime("%Y-%m")
    ax.bar(x, tr.a / 1e3, color=BUCKET["0-30 days"], label="0-30 days")
    ax.bar(x, tr.b / 1e3, bottom=tr.a / 1e3, color=BUCKET["31-60 days"], label="31-60 days")
    ax.bar(x, tr.c / 1e3, bottom=(tr.a + tr.b) / 1e3, color=BUCKET["61-90 days"], label="61-90 days")
    ax.set_xticks(range(0, len(x), 3)); ax.set_xticklabels(x[::3], rotation=45, ha="right", fontsize=6.5)
    ax.set_title("Value expiring within 90 days at each month end ($K)"); ax.legend(fontsize=6.5)
    ax = fig.add_subplot(gs[2, :]); ax.axis("off"); ax.set_title("Near-expiry risk matrix: medicine x warehouse (expiring within 90 days)")
    m = e[e.expiry_bucket <= "3 61-90 days"].copy()
    m["b"] = m.expiry_bucket.str[2:]
    t = m.pivot_table(index=["generic_name", "warehouse_name"], columns="b", values="packs", aggfunc="sum").fillna(0).astype(int)
    t["value $"] = m.groupby(["generic_name", "warehouse_name"]).value_usd.sum().round(0).astype(int)
    t["min days"] = m.groupby(["generic_name", "warehouse_name"]).min_days_to_expiry.min()
    t = t.sort_values("value $", ascending=False).head(10).reset_index()
    t["warehouse_name"] = t.warehouse_name.map(SHORT)
    tb = ax.table(cellText=t.astype(str).values.tolist(), colLabels=[c if isinstance(c, str) else c for c in t.columns], loc="upper center", cellLoc="left")
    tb.auto_set_font_size(False); tb.set_fontsize(6.5); tb.scale(1, 1.05)
    for (r, c), cell in tb.get_celld().items():
        cell.set_edgecolor(GRID)
        if r == 0:
            cell.set_facecolor("#f3f2ee"); cell.set_text_props(weight="bold")
    save(fig, "inv_expiry.png")


def fefo():
    f = q(f"SELECT * FROM {M}.inv_fefo_monthly ORDER BY month_start_date")
    last3 = f[pd.to_datetime(f.month_start_date) > pd.to_datetime(f.month_start_date).max() - pd.DateOffset(months=3)]
    by = last3.groupby("warehouse_name").agg(c=("compliant_lines", "sum"), n=("pick_lines", "sum"), nf=("non_fefo_packs", "sum"))
    by["pct"] = 100 * by.c / by.n
    fig = plt.figure(figsize=(11, 5.6)); header(fig, "12 · INV - FEFO (first-expired, first-out) compliance per warehouse")
    gs = fig.add_gridspec(2, 5, height_ratios=[0.01, 2.4], hspace=0.4, wspace=0.7, top=0.86)
    worst = by.pct.idxmin()
    trow(fig, [
        ("FEFO - last 3 months", f"{100 * by.c.sum() / by.n.sum():.2f}%"), ("FEFO - all history", f"{100 * f.compliant_lines.sum() / f.pick_lines.sum():.2f}%"),
        ("Lowest (3 months)", f"{SHORT[worst].split()[0]} {by.pct.min():.1f}%"), ("Non-FEFO packs (3 m)", f"{int(by.nf.sum()):,}"),
        ("Picking accuracy", f"{(last3.picking_accuracy_pct * last3.pick_lines).sum() / last3.pick_lines.sum():.2f}%")])
    ax = fig.add_subplot(gs[1, :2])
    b = by.sort_values("pct").rename(index=SHORT)
    ax.barh(b.index, b.pct, color=["#1baf7a" if v >= 96 else ("#eb6834" if v >= 93 else "#e34948") for v in b.pct])
    ax.axvline(96, color=INK2, lw=0.8, ls="--"); ax.text(96.05, -0.6, "target 96 %", fontsize=6, color=INK2)
    ax.set_xlim(90, 100); ax.set_title("FEFO score per warehouse - last 3 months (%)"); ax.tick_params(axis="y", labelsize=6.5)
    for i, v in enumerate(b.pct):
        ax.text(v, i, f" {v:.1f}", va="center", fontsize=6.5, color=INK2)
    ax = fig.add_subplot(gs[1, 2:])
    for w, g in f[pd.to_datetime(f.month_start_date) >= "2025-01-01"].groupby("warehouse_name"):
        ax.plot(pd.to_datetime(g.month_start_date), g.fefo_compliance_pct, marker="o", ms=2.5, lw=1.3 if w != "Western Distribution Center" else 2.2,
                color=WHC[SHORT[w]], label=SHORT[w])
    ax.axvspan(pd.Timestamp("2026-01-01"), pd.Timestamp("2026-06-30"), color="#f3f2ee", zorder=0)
    ax.set_title("Monthly FEFO compliance by warehouse (%) - shaded = refresh 1-2"); ax.legend(fontsize=6, ncol=3, loc="lower left"); ax.set_ylim(70, 100)
    save(fig, "inv_fefo.png")


def evolution():
    rh = q(f"SELECT * FROM {M}.inv_refresh_history ORDER BY refresh_no")
    d = q(f"""SELECT snapshot_date, stock_status, count(*) n FROM {M}.inv_daily WHERE snapshot_date IN
              (SELECT data_as_of FROM {M}.inv_refresh_history) AND stock_status <> 'Inactive' GROUP BY 1,2""")
    f = q(f"SELECT quarter_name, warehouse_name, 100.0*sum(compliant_lines)/sum(pick_lines) pct FROM {M}.inv_fefo_monthly GROUP BY 1,2")
    fig, axs = plt.subplots(1, 3, figsize=(11, 3.4)); fig.subplots_adjust(wspace=0.45, top=0.8)
    fig.text(0.01, 0.98, "What changed after each refresh (state at R0 = 31-Dec-2025, R1 = 31-Mar-2026, R2 = 30-Jun-2026)", fontsize=10, fontweight="bold", va="top")
    lab = [f"R{r}" for r in rh.refresh_no]
    ax = axs[0]
    p = d.pivot_table(index="snapshot_date", columns="stock_status", values="n").fillna(0).sort_index()
    bottom = pd.Series(0.0, index=p.index)
    for st, col in STATUS.items():
        if st in p:
            ax.bar(lab, p[st].values, bottom=bottom.values, color=col, label=st); bottom += p[st]
    ax.set_title("SKUs by stock status", pad=22); ax.legend(fontsize=6, ncol=4, loc="lower center", bbox_to_anchor=(0.5, 1.0))
    ax = axs[1]
    ax.bar(lab, rh.value_expiring_90d_usd / 1e3, color="#eb6834")
    for i, v in enumerate(rh.value_expiring_90d_usd):
        ax.text(i, v / 1e3, f"${v / 1e3:,.0f}K", ha="center", va="bottom", fontsize=7, color=INK2)
    ax.set_title("Value expiring within 90 days ($K)")
    ax = axs[2]
    qs = ["Q4-2025", "Q1-2026", "Q2-2026"]
    g = f[f.quarter_name.isin(qs)].pivot_table(index="quarter_name", columns="warehouse_name", values="pct").reindex(qs)
    for w in g.columns:
        ax.plot(lab, g[w].values, marker="o", lw=2.2 if w == "Western Distribution Center" else 1, color=WHC[SHORT[w]], label=SHORT[w].split()[0])
    ax.set_title("FEFO compliance in the loaded quarter (%)"); ax.legend(fontsize=6, ncol=2); ax.set_ylim(70, 100)
    save(fig, "inv_refresh_evolution.png")


def architecture():
    fig, ax = plt.subplots(figsize=(11, 4.6)); ax.axis("off"); ax.set_xlim(-0.015, 1.015); ax.set_ylim(0, 1)
    box(ax, 0.00, 0.50, 0.15, 0.45, "SOURCES", ["02 manufacturing", "03 mfr deliveries", "04 warehouse lots", "(+01 master, conformed)", "", "sdi_00 generator:", "+1 coherent quarter"], C[6])
    box(ax, 0.19, 0.50, 0.16, 0.45, "INGESTION", ["landing/*.xlsx", "sdi_01 file-watcher", "validate: dates, qty>=0,", "SKU & WH patterns", "-> COPY into ODS", "rejected_records", ""], C[0])
    box(ax, 0.39, 0.50, 0.16, 0.45, "ODS / STAGING", ["Postgres ods.src_02/03/04", "append-only, _ods_row_id", "watermark extract ->", "DuckDB stage.inv_0x", "", "ops.inv_partition_log", "ops.dq_results"], C[2])
    box(ax, 0.59, 0.50, 0.18, 0.45, "INVENTORY MART (DuckDB)", ["FactInventorySnapshot", " (lot x day, partitioned", "  by SnapshotDate month)", "FactManufacturingBatch", "FactInboundDelivery", "SCD1 dims + DimBatch", "gold.inv_* metrics"], C[1])
    box(ax, 0.81, 0.50, 0.19, 0.45, "SERVING & BI", ["Postgres mart_serving.inv_*", "+ MV status by warehouse", "lake parquet partitions", " snapshot_year/_month", "Grafana 9 DE +", "10-14 inventory BI", "(10 s auto-refresh)"], C[3])
    for x in (0.15, 0.35, 0.55, 0.77):
        arrow(ax, x + 0.003, 0.72, x + 0.037, 0.72)
    ax.add_patch(FancyBboxPatch((0.0, 0.05), 1.0, 0.33, boxstyle="round,pad=0.01,rounding_size=0.02", fc="#f3f2ee", ec=GRID))
    ax.text(0.01, 0.34, "Apache Airflow 2.10 - sdi_99_master_refresh: generate -> batch -> stream -> SDI transform -> inventory mart", fontsize=8, fontweight="bold", color=INK)
    dags = [("extract_snapshot_days", "ODS delta -> partitions", C[2]), ("load_dims_and_supply", "SCD1 / inferred / junk", C[1]),
            ("load_snapshot_partition", "mapped: 1 task / month", C[1]), ("finalize_and_dq", "watermarks + 13 DQ checks", C[7]),
            ("publish", "gold, lake, serving", C[3])]
    for i, (n, s, c) in enumerate(dags):
        x = 0.01 + i * 0.198
        ax.add_patch(FancyBboxPatch((x, 0.12), 0.185, 0.15, boxstyle="round,pad=0.005,rounding_size=0.01", fc="white", ec=c, lw=1.4))
        ax.text(x + 0.0925, 0.215, n, ha="center", fontsize=7, fontweight="bold", color=INK)
        ax.text(x + 0.0925, 0.155, s, ha="center", fontsize=6.5, color=INK2)
        if i < 4:
            arrow(ax, x + 0.186, 0.195, x + 0.197, 0.195)
    ax.text(0.5, 0.075, "DAG inv_04_inventory_mart", ha="center", fontsize=7, color=INK2)
    save(fig, "inv_architecture.png")


def star():
    fig, ax = plt.subplots(figsize=(11, 7.0)); ax.axis("off"); ax.set_xlim(0, 1); ax.set_ylim(0, 1.07)
    box(ax, 0.36, 0.30, 0.28, 0.43, "FactInventorySnapshot (periodic)", ["1 row = 1 lot in 1 warehouse on 1 day", "SnapshotDateKey, ExpiryDateKey (role)", "WarehouseKey, MedicineKey, BatchKey,", " InventoryProfileKey", "DD: SnapshotID, LotID, ShipmentID, Zone", "Opening/Closing/Available (semi-add.)", "Received/Shipped/Expired... (flows)", "DaysToExpiry, StockValueUSD"], C[1])
    box(ax, 0.02, 0.62, 0.27, 0.36, "FactManufacturingBatch (accum.)", ["1 row = 1 manufacturing order", "Order/PlannedStart/ActualStart/", " Completion/Release/Expiry dates", "MedicineKey, PlantKey, BatchKey", "Planned/Actual/Rejected/Released", "Yield%, LeadTime, Delay, Costs"], C[1])
    box(ax, 0.71, 0.62, 0.27, 0.36, "FactInboundDelivery (transaction)", ["1 row = 1 line of a shipment", "Dispatch/Promised/Delivery dates", "Medicine, Plant, Warehouse,", " Carrier, Batch keys", "Shipped/Received/Damaged/Short", "OTIF flags, Transit, Freight"], C[1])
    box(ax, 0.36, 0.78, 0.28, 0.2, "DimDate (Type 0, conformed)", ["7 roles: snapshot, expiry, order,", " release, dispatch, promised, delivery"], C[0])
    box(ax, 0.02, 0.30, 0.27, 0.26, "DimMedicine (SCD2, conformed)", ["shared with the Phase-1 SDI mart", "point-in-time key on snapshot date", "WholesalePrice -> stock value", "lead time, safety stock, min shelf life"], C[2])
    box(ax, 0.71, 0.30, 0.27, 0.26, "DimWarehouse (SCD1)", ["WarehouseID, GLN, Name", "City, State, Region", "Type: Regional DC / Cold-chain hub", "TotalCapacityPacks"], C[2])
    box(ax, 0.02, 0.02, 0.27, 0.22, "DimBatch (+ inferred members)", ["ProductionBatchID, MO, Plant", "Release / Expiry, ShelfLifeDays", "IsInferred (late-arriving)"], C[0])
    box(ax, 0.36, 0.02, 0.28, 0.22, "DimInventoryProfile (junk)", ["InventoryStatus, StorageCondition,", "Stockout / NearExpiry / FEFO /", "CycleCount flags, ActivityStatus"], C[0])
    box(ax, 0.71, 0.02, 0.27, 0.22, "DimPlant / DimCarrier (SCD1)", ["Plant: ID, GLN, Name", "Carrier: ID, Name"], C[0])
    for (x1, y1, x2, y2) in [(0.5, 0.73, 0.5, 0.78), (0.36, 0.5, 0.29, 0.45), (0.64, 0.5, 0.71, 0.45), (0.40, 0.30, 0.25, 0.24),
                             (0.5, 0.30, 0.5, 0.24), (0.29, 0.8, 0.36, 0.88), (0.71, 0.8, 0.64, 0.88), (0.15, 0.62, 0.15, 0.56),
                             (0.85, 0.62, 0.85, 0.56)]:
        ax.plot([x1, x2], [y1, y2], color=MUTED, lw=1)
    ax.text(0.5, 1.025, "FactManufacturingBatch and FactInboundDelivery also join DimBatch, DimPlant (and DimCarrier); lines show the snapshot fact", ha="center", va="top", fontsize=6.5, color=INK2)
    ax.text(0.5, 1.06, "Phase 2 fact constellation: 3 facts share conformed DimDate / DimMedicine with the Phase-1 SDI mart", ha="center", va="top", fontsize=9, fontweight="bold")
    save(fig, "inv_star_schema.png")


if __name__ == "__main__":
    for fn in (de, stock, expiry, fefo, evolution, architecture, star):
        fn()
