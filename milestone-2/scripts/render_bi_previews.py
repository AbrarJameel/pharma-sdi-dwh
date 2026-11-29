"""Static previews of the SDI BI dashboards (05-08) + a refresh-evolution figure that rebuilds the
dashboard state after refresh 0, 1 and 2 from the etl_batch_id stamped on every fact row.
Output: docs/img/bi_*.png"""
import os
from pathlib import Path

import duckdb
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402
import psycopg2  # noqa: E402

from render_dashboard_previews import C, GRID, INK, INK2, MUTED, header, tiles  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "img"
DSN = os.getenv("SDI_PG_DSN", "host=localhost dbname=pharma_dwh user=airflow password=airflow")
DUCK = os.getenv("SDI_DUCKDB", str(ROOT / "warehouse" / "sdi_mart.duckdb"))
CH = ["Retail", "Hospital", "E-commerce"]


def q(sql):
    with psycopg2.connect(DSN) as c:
        return pd.read_sql(sql, c)


def save(fig, name):
    fig.savefig(OUT / name, dpi=170, bbox_inches="tight"); plt.close(fig); print("saved", name)


def hbar(ax, labels, values, color, title, fmt="{:,.0f}"):
    ax.barh(labels, values, color=color); ax.invert_yaxis(); ax.set_title(title); ax.grid(axis="y", visible=False)
    ax.set_xlim(0, max(values) * 1.22 if len(values) and max(values) > 0 else 1)
    for i, v in enumerate(values):
        ax.text(v, i, " " + fmt.format(v), va="center", fontsize=6.5, color=INK2)


def overview():
    k = q("SELECT * FROM mart_serving.agg_kpi_snapshot").iloc[0]
    rh = q("SELECT * FROM mart_serving.agg_refresh_history ORDER BY refresh_no")
    fig = plt.figure(figsize=(11, 7.4)); header(fig, f"5 · SDI BI - Executive overview (data as of {k.data_as_of})")
    gs = fig.add_gridspec(3, 8, height_ratios=[0.5, 2, 2.2], hspace=0.6, wspace=1.2, top=0.94)
    gs2 = fig.add_gridspec(3, 9, height_ratios=[0.5, 2, 2.2], hspace=0.6, wspace=1.2, top=0.94)
    tiles(fig, [gs[0, i] for i in range(8)], [
        ("Net sales", f"${k.net_sales_usd / 1e6:.2f}M"), ("Gross margin", f"{k.gross_margin_pct}%"),
        ("Units sold", f"{int(k.units_sold):,}"), ("Forecast accuracy", f"{k.forecast_accuracy_pct}%"),
        ("Fill rate", f"{k.fill_rate_pct}%"), ("Unfulfilled packs", f"{int(k.unfulfilled_packs):,}"),
        ("Data as of", str(k.data_as_of)), ("Refreshes", f"R0-R{int(rh.refresh_no.max())}")])
    t = q("SELECT month_start_date m, channel_group c, net_sales_usd n FROM mart_serving.mv_monthly_trend ORDER BY 1")
    ax = fig.add_subplot(gs[1, 0:5])
    for i, c in enumerate(CH):
        g = t[t.c == c]; ax.plot(pd.to_datetime(g.m), g.n / 1e3, color=C[i], lw=1.8, label=c)
    ax.axvspan(pd.Timestamp("2026-01-01"), pd.Timestamp("2026-06-30"), color="#f3f2ee", zorder=0)
    ax.text(pd.Timestamp("2026-01-15"), ax.get_ylim()[1] * 0.95, "loaded by\nrefresh 1-2", fontsize=6.5, color=MUTED, va="top")
    ax.set_title("Monthly net sales by channel ($K)"); ax.legend(fontsize=7, ncol=3)
    ax = fig.add_subplot(gs[1, 5:8])
    ax.bar(rh.period_loaded, rh.new_net_sales_usd / 1e6, color=[C[0], C[1], C[2]][:len(rh)])
    for i, v in enumerate(rh.total_net_sales_usd):
        ax.text(i, rh.new_net_sales_usd.iloc[i] / 1e6, f"total\n${v / 1e6:.2f}M", ha="center", va="bottom", fontsize=6.5, color=INK2)
    ax.set_title("Net sales added per refresh ($M)"); ax.set_ylim(0, rh.new_net_sales_usd.max() / 1e6 * 1.3); ax.grid(axis="x", visible=False)
    d = q("SELECT disease_category d, sum(net_sales_usd) n FROM mart_serving.agg_sales_monthly GROUP BY 1 ORDER BY 2 DESC")
    hbar(fig.add_subplot(gs2[2, 0:3]), d.d.str.replace(" Conditions", "").str.replace(" Disease", ""), d.n / 1e6, C[0], "Net sales by disease category ($M)", "{:.2f}")
    w = q("""SELECT risk_level, generic_name, months_of_cover, months_of_cover_6m_ago, actual_to_forecast_3m
             FROM mart_serving.agg_shortage_watchlist WHERE risk_level < '3' ORDER BY risk_level, months_of_cover""")
    ax = fig.add_subplot(gs2[2, 4:9])
    col = [C[7] if r.startswith("1") else C[3] for r in w.risk_level]
    ax.barh(w.generic_name, w.months_of_cover, color=col, label="cover now")
    ax.scatter(w.months_of_cover_6m_ago, range(len(w)), color=INK, s=14, zorder=3, label="cover 6 months ago")
    ax.axvline(1, color=MUTED, ls="--", lw=1); ax.invert_yaxis(); ax.grid(axis="y", visible=False)
    ax.set_title("Shortage watchlist: hospital stock cover in months (red = critical <1, amber = watch)"); ax.legend(fontsize=6.5, loc="upper right")
    save(fig, "bi_overview.png")


def dash_a():
    h = q("SELECT * FROM mart_serving.agg_hospital_monthly")
    agg = h.agg({"forecast_packs": "sum", "consumed_packs": "sum", "abs_error_packs": "sum", "received_packs": "sum",
                 "requested_packs": "sum", "unfulfilled_packs": "sum", "stockout_days": "sum", "emergency_packs": "sum"})
    fig = plt.figure(figsize=(11, 7.4)); header(fig, "6 · BI A - Hospital forecast vs actual consumption & unfulfilled demand")
    gs = fig.add_gridspec(3, 6, height_ratios=[0.5, 2, 2.2], hspace=0.6, wspace=2.6, top=0.94)
    tiles(fig, [gs[0, i] for i in range(6)], [
        ("Forecast accuracy", f"{100 * (1 - agg.abs_error_packs / agg.consumed_packs):.2f}%"),
        ("Actual / forecast", f"{agg.consumed_packs / agg.forecast_packs:.3f}"),
        ("Fill rate", f"{100 * agg.received_packs / agg.requested_packs:.2f}%"),
        ("Unfulfilled packs", f"{int(agg.unfulfilled_packs):,}"), ("Stockout days", f"{int(agg.stockout_days)}"),
        ("Emergency requests", f"{100 * agg.emergency_packs / agg.requested_packs:.2f}%")])
    m = h.groupby("month_start_date")[["forecast_packs", "consumed_packs"]].sum().reset_index()
    ax = fig.add_subplot(gs[1, 0:3]); x = pd.to_datetime(m.month_start_date)
    ax.plot(x, m.forecast_packs / 1e3, color=C[0], lw=1.8, label="forecast"); ax.plot(x, m.consumed_packs / 1e3, color=C[1], lw=1.8, label="actual consumption")
    ax.set_title("Forecast vs actual consumption (thousand packs / month)"); ax.legend(fontsize=7)
    qq = h.groupby(["year", "quarter_name"])[["unfulfilled_packs", "stockout_days"]].sum().reset_index()
    ax = fig.add_subplot(gs[1, 3:6])
    ax.bar(qq.quarter_name, qq.unfulfilled_packs, color=[C[1] if y == 2026 else C[0] for y in qq.year])
    ax.set_title("Unfulfilled demand (packs) per quarter - orange = refreshed quarters"); ax.tick_params(axis="x", rotation=60, labelsize=6); ax.grid(axis="x", visible=False)
    hs = h.groupby("hospital_name").unfulfilled_packs.sum().sort_values(ascending=False)
    hbar(fig.add_subplot(gs[2, 0:2]), hs.index.str.replace(" Medical Center", " MC").str.replace(" Hospital", "").str.replace("Teaching", "Teach."), hs.values, C[0], "Unfulfilled by hospital (packs)")
    ds = h.groupby("disease_category").unfulfilled_packs.sum().sort_values(ascending=False)
    hbar(fig.add_subplot(gs[2, 2:4]), ds.index.str.replace(" Conditions", "").str.replace(" Disease", "").str.replace("Neurological and Mental Health", "Neuro / mental"), ds.values, C[0], "Unfulfilled by disease (packs)")
    s = h[h.medicine_id == "MED009"].groupby("year_month")[["forecast_packs", "consumed_packs", "closing_stock_packs"]].sum()
    s = s[s.index >= "2025-07"]
    ax = fig.add_subplot(gs[2, 4:6])
    ax.bar(s.index, s.closing_stock_packs / s.consumed_packs, color=[C[1] if i >= "2026-04" else C[0] for i in s.index])
    ax.set_title("Semaglutide stock cover (months)"); ax.tick_params(axis="x", rotation=60, labelsize=6); ax.grid(axis="x", visible=False)
    save(fig, "bi_a_hospital.png")


def dash_b():
    ch = q("SELECT * FROM mart_serving.mv_channel_quarter")
    pr = q("SELECT promotion_code, sum(net_sales_usd) n, sum(gross_margin_usd) g FROM mart_serving.agg_promotion_effect GROUP BY 1")
    rg = q("SELECT region, channel_group, sum(net_sales_usd) n FROM mart_serving.agg_region_sales GROUP BY 1,2")
    tot = ch.net_sales_usd.sum()
    fig = plt.figure(figsize=(11, 7.0)); header(fig, "7 · BI B - Channel revenue split & gross margin (Retail vs Hospital vs E-commerce)")
    gs = fig.add_gridspec(3, 6, height_ratios=[0.5, 2, 2], hspace=0.6, wspace=1.2, top=0.94)
    sh = ch.groupby("channel_group").net_sales_usd.sum() / tot * 100
    tiles(fig, [gs[0, i] for i in range(6)], [("Net sales", f"${tot / 1e6:.2f}M"),
          ("Gross margin", f"{100 * ch.gross_margin_usd.sum() / tot:.2f}%"), ("Retail share", f"{sh['Retail']:.1f}%"),
          ("Hospital share", f"{sh['Hospital']:.1f}%"), ("E-commerce share", f"{sh['E-commerce']:.1f}%"),
          ("Promo GM penalty", f"{100 * (pr[pr.promotion_code == 'No Promotion'].g.sum() / pr[pr.promotion_code == 'No Promotion'].n.sum() - pr[pr.promotion_code != 'No Promotion'].g.sum() / pr[pr.promotion_code != 'No Promotion'].n.sum()):.1f} pp")])
    y = ch.groupby(["year", "channel_group"])[["net_sales_usd", "gross_margin_usd"]].sum().reset_index()
    ax = fig.add_subplot(gs[1, 0:2]); bottom = None
    for i, c in enumerate(CH):
        g = y[y.channel_group == c].set_index("year").net_sales_usd / 1e6
        ax.bar(g.index.astype(str), g, bottom=bottom, color=C[i], label=c, edgecolor="white", linewidth=1.2)
        bottom = g if bottom is None else bottom + g
    ax.set_title("Net sales by year & channel ($M)"); ax.legend(fontsize=6.5, ncol=3, loc="upper center", bbox_to_anchor=(0.5, -0.08)); ax.grid(axis="x", visible=False)
    ax = fig.add_subplot(gs[1, 2:4]); w = 0.27
    for i, c in enumerate(CH):
        g = y[y.channel_group == c]
        ax.bar([j + (i - 1) * w for j in range(len(g))], 100 * g.gross_margin_usd / g.net_sales_usd, w * 0.92, color=C[i], label=c)
    ax.set_xticks(range(4)); ax.set_xticklabels(["2023", "2024", "2025", "2026"]); ax.set_ylim(20, 25)
    ax.set_title("Gross margin % by channel"); ax.grid(axis="x", visible=False)
    pr["gm"] = 100 * pr.g / pr.n; pr = pr.sort_values("gm", ascending=False)
    hbar(fig.add_subplot(gs[1, 4:6]), pr.promotion_code, pr.gm, C[3], "Gross margin % by promotion", "{:.1f}%")
    t = q("SELECT month_start_date m, channel_group c, net_sales_usd n FROM mart_serving.mv_monthly_trend ORDER BY 1")
    ax = fig.add_subplot(gs[2, 0:4])
    for i, c in enumerate(CH):
        g = t[t.c == c]; ax.plot(pd.to_datetime(g.m), g.n / 1e3, color=C[i], lw=1.8, label=c)
    ax.set_title("Monthly net sales by channel ($K)"); ax.legend(fontsize=7, ncol=3)
    ax = fig.add_subplot(gs[2, 4:6]); p = rg.pivot(index="region", columns="channel_group", values="n")[CH]
    p = p.loc[p.sum(axis=1).sort_values().index]; left = 0
    for i, c in enumerate(CH):
        ax.barh(p.index, p[c] / 1e6, left=left, color=C[i], edgecolor="white", linewidth=1.2); left = left + p[c] / 1e6
    ax.set_title("Net sales by region ($M)"); ax.grid(axis="y", visible=False)
    save(fig, "bi_b_channels.png")


def dash_c():
    v = q("SELECT * FROM mart_serving.agg_medicine_velocity ORDER BY velocity_rank")
    cv = q("SELECT * FROM mart_serving.agg_class_velocity ORDER BY total_units_per_day DESC")
    fig = plt.figure(figsize=(11, 7.4)); header(fig, "8 · BI C - Top-10 fast vs slow-moving medicines by therapeutic class (last 90 days)")
    gs = fig.add_gridspec(3, 6, height_ratios=[0.5, 2.2, 2.2], hspace=0.6, wspace=3.2, top=0.94)
    cold = v[v.is_cold_chain]
    tiles(fig, [gs[0, i] for i in range(6)], [("Medicines ranked", f"{len(v)}"), ("Fast movers", f"{(v.velocity_class.str.startswith('Fast')).sum()}"),
          ("Slow movers", f"{(v.velocity_class.str.startswith('Slow')).sum()}"), ("Cold-chain SKUs", f"{len(cold)}"),
          ("Best cold-chain rank", f"#{int(cold.velocity_rank.min())}"), ("Fastest", v.generic_name.iloc[0])])

    def stacked(ax, d, title):
        lab = [f"{g[:16]} ({c[:12]})" for g, c in zip(d.generic_name, d.therapeutic_class)]
        ax.barh(lab, d.pharmacy_units_per_day, color=C[0], label="pharmacy")
        ax.barh(lab, d.hosp_consumed_90d / 90, left=d.pharmacy_units_per_day, color=C[2], label="hospital")
        ax.invert_yaxis(); ax.set_title(title); ax.grid(axis="y", visible=False); ax.tick_params(axis="y", labelsize=6.5)
        ax.set_xlim(0, (d.pharmacy_units_per_day + d.hosp_consumed_90d / 90).max() * 1.08)
    stacked(fig.add_subplot(gs[1, 0:3]), v.head(10), "Top-10 fast movers (units/day)")
    ax = fig.add_subplot(gs[1, 3:6]); stacked(ax, v.tail(10).iloc[::-1], "Top-10 slow movers (units/day)"); ax.legend(fontsize=6.5, loc="upper center", bbox_to_anchor=(0.5, -0.1), ncol=2)
    lab = [f"#{r} {g}" for r, g in zip(cold.velocity_rank, cold.generic_name)]
    hbar(fig.add_subplot(gs[2, 0:3]), lab, cold.total_units_per_day, C[1], "Cold-chain medicines: units/day and rank of 64", "{:.1f}")
    c15 = cv.head(10)
    hbar(fig.add_subplot(gs[2, 3:6]), c15.therapeutic_class, c15.total_units_per_day, C[0], "Fastest therapeutic classes (units/day)", "{:.0f}")
    save(fig, "bi_c_movers.png")


def evolution():
    """Dashboard state after each refresh, reconstructed from the etl_batch_id stamped on every fact row."""
    con = duckdb.connect(DUCK, read_only=True)
    batches = con.execute("SELECT refresh_no, max(etl_batch_id) b FROM meta.etl_batch GROUP BY 1 ORDER BY 1").df()
    sales, kpi, sema, top = [], [], [], {}
    for r in batches.itertuples():
        s = con.execute(f"""SELECT d.month_start_date m, sum(f.net_sales_amount_usd) n FROM dwh.fact_pharmacy_sales f
              JOIN dwh.dim_date d ON d.date_key=f.sales_date_key WHERE f.etl_batch_id <= {r.b} GROUP BY 1 ORDER BY 1""").df()
        s["refresh"] = r.refresh_no; sales.append(s)
        k = con.execute(f"""SELECT (SELECT count(*) FROM dwh.fact_pharmacy_sales WHERE etl_batch_id <= {r.b}) rows_,
              (SELECT sum(net_sales_amount_usd) FROM dwh.fact_pharmacy_sales WHERE etl_batch_id <= {r.b}) net,
              (SELECT 100*(1-sum(forecast_abs_error_packs)/sum(consumed_quantity_packs)) FROM dwh.fact_hospital_demand WHERE etl_batch_id <= {r.b}) acc,
              (SELECT sum(unfulfilled_demand_packs) FROM dwh.fact_hospital_demand WHERE etl_batch_id <= {r.b}) unf""").df()
        k["refresh"] = r.refresh_no; kpi.append(k)
        m = con.execute(f"""SELECT d.year_month, sum(closing_stock_packs)/sum(consumed_quantity_packs) cover
              FROM dwh.fact_hospital_demand f JOIN dwh.dim_date d ON d.date_key=f.demand_month_key
              JOIN dwh.dim_medicine m USING (medicine_key) WHERE m.medicine_id='MED009' AND f.etl_batch_id <= {r.b}
              AND d.year_month >= '2025-07' GROUP BY 1 ORDER BY 1""").df()
        m["refresh"] = r.refresh_no; sema.append(m)
        top[r.refresh_no] = con.execute(f"""SELECT m.generic_name, sum(f.quantity_sold_packs) u FROM dwh.fact_pharmacy_sales f
              JOIN dwh.dim_medicine m USING (medicine_key) JOIN dwh.dim_date d ON d.date_key=f.sales_date_key
              WHERE f.etl_batch_id <= {r.b} AND d.full_date > (SELECT max(dd.full_date) FROM dwh.fact_pharmacy_sales ff
              JOIN dwh.dim_date dd ON dd.date_key=ff.sales_date_key WHERE ff.etl_batch_id <= {r.b}) - 90
              GROUP BY 1 ORDER BY 2 DESC LIMIT 5""").df()
    con.close()
    sales, kpi, sema = pd.concat(sales), pd.concat(kpi), pd.concat(sema)
    kpi.to_csv(OUT / "refresh_evolution_kpi.csv", index=False)
    fig = plt.figure(figsize=(11, 6.2)); fig.text(0.01, 0.985, "Refresh evidence - the same BI panels after refresh 0, 1 and 2 (history kept, quarters appended)", fontsize=11, fontweight="bold", color=INK, va="top")
    gs = fig.add_gridspec(2, 3, hspace=0.55, wspace=0.35, top=0.92)
    ax = fig.add_subplot(gs[0, 0:2]); lab = {0: "after R0 (to Dec-25)", 1: "after R1 (to Mar-26)", 2: "after R2 (to Jun-26)"}
    for i, rr in enumerate(sorted(sales.refresh.unique(), reverse=True)):
        g = sales[(sales.refresh == rr) & (pd.to_datetime(sales.m) >= pd.Timestamp("2025-02-01"))]
        ax.plot(pd.to_datetime(g.m), g.n / 1e3, color=C[rr], lw=3.2 - i * 0.9, label=lab[rr], alpha=0.9)
    ax.set_title("Monthly net sales ($K, from Feb-25) - each refresh adds one quarter"); ax.legend(fontsize=7)
    ax = fig.add_subplot(gs[0, 2]); ax.axis("off")
    rows = [[f"R{int(k.refresh)}", f"{int(k.rows_):,}", f"${k.net / 1e6:.2f}M", f"{k.acc:.2f}%", f"{int(k.unf):,}"] for k in kpi.itertuples()]
    tb = ax.table(cellText=rows, colLabels=["", "Sales\nrows", "Net\nsales", "Forecast\naccuracy", "Unfulfilled\npacks"], loc="center", cellLoc="center", colWidths=[0.12, 0.24, 0.2, 0.22, 0.22])
    tb.auto_set_font_size(False); tb.set_fontsize(7.5); tb.scale(1.15, 2.0)
    for (i, j), c in tb.get_celld().items():
        c.set_edgecolor(GRID)
        if i == 0:
            c.set_facecolor("#d9e1f2")
    ax.set_title("KPI tiles after each refresh", fontsize=9, fontweight="bold", loc="left")
    ax = fig.add_subplot(gs[1, 0:2]); w = 0.27; months = sorted(sema.year_month.unique())
    for i, rr in enumerate(sorted(sema.refresh.unique())):
        g = sema[sema.refresh == rr].set_index("year_month").reindex(months)
        ax.bar([j + (i - 1) * w for j in range(len(months))], g.cover, w * 0.92, color=C[rr], label=lab[rr])
    ax.set_xticks(range(len(months))); ax.set_xticklabels(months, rotation=45, fontsize=6.5)
    ax.set_title("Semaglutide stock cover (months): the shortage only appears after refresh 2"); ax.legend(fontsize=7); ax.grid(axis="x", visible=False)
    ax = fig.add_subplot(gs[1, 2]); ax.axis("off")
    txt = "\n".join(f"after R{rr}: " + ", ".join(t.generic_name.head(3)) for rr, t in top.items())
    ax.text(0, 0.9, "Top-3 fast movers (pharmacy units, 90 days)", fontsize=9, fontweight="bold", va="top")
    ax.text(0, 0.72, txt, fontsize=7.5, va="top", color=INK, linespacing=1.8)
    save(fig, "bi_refresh_evolution.png")
    return kpi


if __name__ == "__main__":
    for f in (overview, dash_a, dash_b, dash_c):
        f()
    print(evolution())
