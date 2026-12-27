"""Builds docs/Phase.2.Report.pdf (drill-down story, dashboards, build, evidence, assumptions): Phase 2 - Inventory, Expiry & Replenishment data mart.
Numbers are read from the run of record (Postgres ops.* / mart_serving.inv_*), so the text always matches the data."""
import os
import tempfile
from pathlib import Path

import pandas as pd
import psycopg2
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import cm
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table

from build_report import BODY, CELL, H1, H2, SMALL, SUB, TITLE, P, W, img, tbl

H1.keepWithNext = H2.keepWithNext = 1
W = A4[0] - 2.4 * cm
H1.spaceBefore, H1.spaceAfter, H2.spaceBefore, H2.spaceAfter = 4, 2, 2, 1
CELL9 = ParagraphStyle("c9", parent=CELL, fontSize=8.4, leading=10.6)

ROOT = Path(__file__).resolve().parents[1]
IMG = ROOT / "docs" / "img"
PG = psycopg2.connect(os.getenv("SDI_PG_DSN", "host=localhost dbname=pharma_dwh user=airflow password=airflow"))


def q(sql):
    return pd.read_sql(sql, PG)


def pick(name, fallback):
    """Real Grafana screenshot (gf_inv_*.png) when available, else the rendered preview."""
    return IMG / name if (IMG / name).exists() else IMG / fallback


def crop(name, y0, y1, max_h, x0=0, x1=None, width=None):
    """Part of a real Grafana screenshot (pixel rows y0..y1), so the text stays readable on A4."""
    from PIL import Image as PI
    i = PI.open(IMG / name).convert("RGB")
    out = Path(tempfile.gettempdir()) / f"crop_{x0}_{y0}_{name}"
    i.crop((x0, y0, x1 or i.width, min(y1, i.height))).save(out)
    return img(out, width or W, max_h)


CAP = ParagraphStyle("cap", parent=SMALL, alignment=1, spaceBefore=0, spaceAfter=2)
BUL = ParagraphStyle("bul", parent=BODY, leftIndent=11, bulletIndent=2, spaceBefore=0, spaceAfter=1.5, fontSize=8.4, leading=10.4)
KEY = ParagraphStyle("key", parent=BODY, fontSize=9.2, leading=11.4, spaceAfter=0, textColor=colors.HexColor("#12355b"))


def key(text):
    """The one sentence to remember from a section."""
    t = Table([[P(text, KEY)]], colWidths=[W])
    t.setStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#e8f0fa")), ("LINEBEFORE", (0, 0), (0, -1), 3, colors.HexColor("#1f4e8c")),
                ("LEFTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5)])
    t.spaceAfter, t.keepWithNext = 4, 1
    return t


def bul(*items):
    return [Paragraph(x, BUL, bulletText="\u2022") for x in items]


def side(left, right, lw):
    """Picture and explanation next to each other."""
    t = Table([[left, right]], colWidths=[lw, W - lw])
    t.setStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (0, 0), 0), ("RIGHTPADDING", (0, 0), (0, 0), 4), ("LEFTPADDING", (1, 0), (1, 0), 3),
                ("RIGHTPADDING", (1, 0), (1, 0), 0), ("TOPPADDING", (0, 0), (-1, -1), 1), ("BOTTOMPADDING", (0, 0), (-1, -1), 1)])
    return t


def explain(see, means, do, width=None):
    """Same three rows under every dashboard."""
    rows = [("What you see", see, "#e8f0fa"), ("What it means", means, "#fdf3dc"), ("What to do", do, "#e4f4ea")]
    t = Table([[P(f"<b>{a}</b>", CELL), P(b, CELL9)] for a, b, _ in rows], colWidths=[1.6 * cm if width else 2.6 * cm, (width or W) - (1.6 if width else 2.6) * cm])
    t.setStyle([("BACKGROUND", (0, n), (0, n), colors.HexColor(c)) for n, (_, _, c) in enumerate(rows)] +
               [("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#c3c2b7")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)])
    t.spaceAfter = 3
    return t


def footer(c, d):
    c.saveState(); c.setFont("Helvetica", 7); c.setFillColor(colors.HexColor("#898781"))
    c.drawString(1.2 * cm, 0.55 * cm, "DAWH Fall 2026 - Phase 2: Inventory, Expiry & Replenishment Data Mart")
    c.drawRightString(A4[0] - 1.2 * cm, 0.55 * cm, f"Page {d.page}")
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
    G = "mart_serving."
    one = lambda sql: q(sql).iloc[0]  # noqa: E731
    pp = q(f"SELECT * FROM {G}inv_position_plan")
    ap = q(f"SELECT * FROM {G}inv_action_plan")
    tp = q(f"SELECT * FROM {G}inv_transfer_plan")
    xl = q(f"SELECT * FROM {G}inv_expiry_lots")
    al = pp.alert_status.value_counts()
    OUT = ["Stockout", "Long stockout"]
    emp = ap[ap.alert_status.isin(OUT)]
    lev = emp.groupby("first_lever").agg(n=("medicine_id", "count"), usd=("demand_value_per_day_usd", "sum"), a=("days_until_stock", "min"), b=("days_until_stock", "max"))
    n_out, usd_out = len(emp), emp.demand_value_per_day_usd.sum()
    ov = pp[pp.stock_status == "Overstock"]
    ov_usd = (ov.spare_over_60d_packs * ov.unit_value_usd).sum()
    near = xl[xl.days_to_expiry <= 90]
    waste = near.projected_waste_usd.sum()
    rc = q(f"""SELECT demand_quintile, count(*) n, avg(received_packs) packs, avg(demand_next_60d) dem,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY days_of_demand_received) days FROM {G}inv_receipt_cover GROUP BY 1 ORDER BY 1""")
    corr = one(f"SELECT corr(received_packs, demand_next_60d) c FROM {G}inv_receipt_cover").c
    bt = one(f"""SELECT count(*) n, sum(in_time_14d_rule::int) o, sum(in_time_reorder_rule::int) w, avg(days_needed) need,
                 percentile_cont(0.5) WITHIN GROUP (ORDER BY warning_14d_rule) mo, percentile_cont(0.5) WITHIN GROUP (ORDER BY warning_reorder_rule) mw FROM {G}inv_alert_backtest""")
    wo = one(f"SELECT count(*) n, sum(expired_value_usd) v, min(overstock_days_prev_365) a, max(overstock_days_prev_365) b, min(warning_days) w FROM {G}inv_writeoff_trace WHERE is_source_history")
    otif = one(f"SELECT 100.0*sum(lines*otif_pct/100)/sum(lines) p FROM {G}inv_carrier_otif").p
    ex = ap[(ap.warehouse_id == "WH002") & (ap.medicine_id == "MED022")].iloc[0]
    ext = tp[(tp.to_warehouse_id == "WH002") & (tp.medicine_id == "MED022")].sort_values("transfer_packs", ascending=False)
    exr = q(f"SELECT warehouse_id w, receipt_date::date d, received_packs p, demand_next_60d dem, days_of_demand_received cov FROM {G}inv_receipt_cover "
            "WHERE medicine_id = 'MED022' AND receipt_date >= '2026-01-01' ORDER BY days_of_demand_received DESC")
    gl = xl[(xl.warehouse_id == "WH006") & (xl.medicine_id == "MED007")].sort_values("days_to_expiry")
    bad = gl.sort_values("projected_waste_usd").iloc[-1]
    wh = pp.assign(un=pp.demand_value_per_day_usd.where(pp.stock_status.isin(OUT), 0), em=pp.stock_status.isin(OUT).astype(int),
                   ov=(pp.spare_over_60d_packs * pp.unit_value_usd).where(pp.stock_status == "Overstock", 0)).groupby(["warehouse_id", "warehouse_name"])[["em", "un", "ov"]].sum().reset_index()
    wh["wo"] = wh.warehouse_id.map(near.groupby("warehouse_id").projected_waste_usd.sum()).fillna(0)
    wh = wh.sort_values("un", ascending=False)
    left = lambda d: int((emp.days_until_stock > d).sum())  # noqa: E731
    fefo = q("""SELECT warehouse_id, quarter_name, round(100.0*sum(compliant_lines)/sum(pick_lines),1) p FROM mart_serving.inv_fefo_monthly
                WHERE quarter_name IN ('Q4-2025','Q1-2026','Q2-2026') GROUP BY 1,2""").pivot_table(index="warehouse_id", columns="quarter_name", values="p")
    sh = q("SELECT sum(below_min_shelf_life_packs) b, sum(packs) p FROM mart_serving.inv_shelf_life").iloc[0]
    nparts = int(q("SELECT count(*) FROM mart_serving.inv_partition_stats").iloc[0, 0])
    import duckdb
    n_profiles = duckdb.connect(os.getenv("SDI_WAREHOUSE_DIR", str(ROOT / "warehouse")) + "/sdi_mart.duckdb", read_only=True).execute(
        "SELECT count(*) FROM dwh.dim_inventory_profile WHERE inventory_profile_key > 0").fetchone()[0]

    sts = pd.read_csv(IMG / "inv_refresh_state.csv").set_index("refresh_no")
    n_emp = sts["empty"]
    days = [str(d)[:10] for d in rh.data_as_of]
    dd = q(f"SELECT snapshot_date::text d, warehouse_id w, medicine_id m, on_hand_packs h, available_packs a FROM {G}inv_daily WHERE snapshot_date::date IN "
           f"({','.join(repr(d) for d in days)}) AND (warehouse_id, medicine_id) IN (('WH002','MED012'),('WH002','MED021'),('WH006','MED009'))")
    mrp = [int(dd[(dd.d.str[:10] == d) & (dd.w == "WH002")].h.sum()) for d in days]
    sem = one(f"""SELECT max(available_packs) FILTER (WHERE snapshot_date BETWEEN '2025-04-01' AND '2025-06-30') a, max(available_packs) FILTER (WHERE snapshot_date BETWEEN '2026-04-01' AND '2026-06-30') b,
                  count(*) FILTER (WHERE snapshot_date BETWEEN '2026-01-01' AND '2026-03-31' AND available_packs > 0) q1 FROM {G}inv_daily WHERE warehouse_id = 'WH006' AND medicine_id = 'MED009'""")
    assert sem.q1 == 0, "the report says Semaglutide was empty all through Q1-2026"

    doc = SimpleDocTemplate(str(ROOT / "docs" / "Phase.2.Report.pdf"), pagesize=A4, leftMargin=1.2 * cm, rightMargin=1.2 * cm,
                            topMargin=0.8 * cm, bottomMargin=1.05 * cm, title="Phase.2.Report",
                            author="Abrar Jameel Khatri, Muhammad Taqi Salehi")
    lv = lambda k_: lev[lev.index.str.startswith(k_)].iloc[0]  # noqa: E731
    s = [P("Phase.2.Report - Inventory, Expiry &amp; Replenishment Data Mart", TITLE),
         P(f"Group: Abrar Jameel Khatri (ERP 36241) · Muhammad Taqi Salehi (ERP 36235) · DAWH Fall 2026 · data as of {k.data_as_of}", SUB)]
    # ================================================================ 1 answer
    s += [P("1. The answer in short", H1),
          key("Every warehouse has empty shelves and overfull shelves at the same time. The cause is the size of the deliveries: a slow "
              "medicine gets almost as many packs as a fast one."),
          P("The project plan asks us to <b>eliminate stockouts, overstocking and expiry waste</b>. Our mart measures them, finds the cause, and lists what to do."),
          tbl([["Problem", f"How big is it? ({k.data_as_of})", "What should we do?", "What does it achieve?"],
               ["<b>Stockout</b><br/>nothing left to ship", f"<b>{n_out} positions</b> are empty. Up to <b>${usd_out:,.0f}</b> of demand per day cannot be served.",
                f"Move {tp.transfer_packs.sum():,.0f} packs between warehouses, use open orders, and order only the rest.",
                f"Empty positions fall from {n_out} to <b>{left(4)}</b> after 4 days, <b>{left(14)}</b> after 14 days and <b>{left(40)}</b> after 40 days."],
               ["<b>Overstock</b><br/>more than 180 days of stock", f"<b>{len(ov)} positions</b> hold too much. <b>${ov_usd:,.0f}</b> is more than 60 days of demand.",
                "Send spare stock to empty warehouses. Stop deliveries where nobody needs it.",
                f"<b>${tp.transfer_value_usd.sum():,.0f}</b> of idle stock is used."],
               ["<b>Expiry waste</b><br/>stock that expires unsold", f"${near.stock_value_usd.sum():,.0f} expires within 90 days. <b>${waste:,.0f}</b> of it will not sell in time.",
                f"Redirect {bad.projected_waste_packs:,.0f} packs of one lot now. Ship the other short-dated lots first.",
                f"A loss of <b>${waste:,.0f}</b> is avoided, if customers accept short-dated stock."]],
              [3.2 * cm, 5.0 * cm, 5.0 * cm, W - 13.2 * cm]),
          P("These results are calculated from the plan. They have not been observed in practice.", SMALL),
          P("Words used in this report", H2),
          tbl([["Word", "Meaning", "Word", "Meaning"],
               ["Position", "One medicine in one warehouse", "FEFO", "First-expired, first-out: ship the lot that expires first"],
               ["Days of cover", "How many days the stock lasts at current demand", "R0, R1, R2", "First load (2023-2025), refresh 1 (Q1-2026), refresh 2 (Q2-2026)"],
               ["Reorder point", "Stock level at which we must order today, so that the delivery arrives before the shelf is empty", "Lot", "Packs of one batch with one expiry date"]],
              [2.0 * cm, 6.9 * cm, 1.8 * cm, W - 10.7 * cm]),
          Spacer(1, 2)]
    # ================================================================ 2 story
    s += [P("2. Drill-down story: from the whole network to one lot", H1),
          P("Each step answers one question. In Grafana, start on dashboard 13 and click a table row to open that position on dashboard 14."),
          P("Step 1 - How big is the problem, and where is it?", H2),
          key(f"{n_out} of {len(pp)} positions are empty, while {len(ov)} hold too much."),
          crop("gf_inv_control.png", 212, 435, 1.75 * cm), crop("gf_inv_control.png", 555, 1062, 4.1 * cm), P("Dashboard 13, control tower (real screenshot)", CAP),
          *bul(f"<b>{int(al['Long stockout'])} of the {n_out} empty positions were hidden.</b> They had been empty for over 28 days, so their recent demand was zero and a normal stock report drops them.",
               f"<b>{wh.iloc[0].warehouse_id} (New England) is hit hardest:</b> ${wh.iloc[0].un:,.0f} of unserved demand per day, and all of the expected expiry loss.",
               f"<b>WH003 (South) holds the most idle stock:</b> ${wh.set_index('warehouse_id').ov['WH003']:,.0f}."),
          P("Step 2 - Why does it happen?", H2),
          key(f"A delivery lasts {rc.days.iloc[0]:.0f} days where a medicine sells slowly, but only {rc.days.iloc[-1]:.0f} days where it sells fast."),
          crop("gf_inv_control.png", 1175, 1640, 3.0 * cm), P("Dashboard 13: delivery size, days it lasts, and how often each alert came in time (real screenshot)", CAP),
          *bul(f"<b>Same delivery, different demand.</b> The fastest group sells {rc.dem.iloc[-1] / rc.dem.iloc[0]:.1f} times as much as the slowest, but its deliveries are only {rc.packs.iloc[-1] / rc.packs.iloc[0]:.1f} times as large ({int(rc.n.sum()):,} deliveries checked).",
               f"<b>Expiry starts as overstock.</b> All {int(wo.n)} write-offs of 2025 (${wo.v:,.0f}) were overstocked first, and the first warning came at least {int(wo.w)} days before the loss.",
               f"<b>The old alert was too late.</b> A new order needs {bt.need:.0f} days on average, but the alert came at 14 days of cover. It was in time for {100 * bt.o / bt.n:.0f} % of {int(bt.n)} past stockouts. An alert at the reorder point would have been in time for <b>{100 * bt.w / bt.n:.0f} %</b>.",
               f"<b>Not the cause:</b> late carriers ({otif:.0f} % of deliveries are on time and complete), production delays (about 4-5 days), or picking errors (WH004, but the expiry risk is at WH006)."),
          P("Step 3 - One stockout: Budesonide/Formoterol at WH002", H2),
          key(f"WH002 is empty, while WH003 received more than a year of the same medicine."),
          side([crop("gf_inv_position_stockout.png", 150, 950, 9 * cm, width=9.0 * cm), P("Dashboard 14 for this position (real screenshot)", CAP)], [
          tbl([["Delivery in 2026", "Packs", "Demand/day", "It lasts"]] +
              [[f"{r.w}, {r.d}", f"{r.p:,.0f}", f"{r.dem:.0f}", f"<b>{r.cov:.0f} days</b>"] for r in exr.itertuples()], [3.4 * cm, 1.8 * cm, 2.2 * cm, W - 9.0 * cm - 7.6 * cm]),
          Spacer(1, 3),
          *bul(f"<b>The problem:</b> empty for {int(ex.days_out_now)} days, about ${ex.demand_value_per_day_usd:,.0f} of demand per day not served.",
               f"<b>Why the old report was wrong:</b> it showed a demand of {ex.demand_28d:.0f} packs per day, because empty days counted as zero. On days with stock, WH002 ships {ex.planning_demand:.0f}.",
               f"<b>The action:</b> move {ex.from_transfer_packs:,.0f} packs ({' and '.join(f'{r.transfer_packs:,.0f} from {r.from_warehouse_id}' for r in ext.itertuples())}). They arrive in about {int(ex.days_until_stock)} days and last about {ex.from_transfer_packs / ex.planning_demand:.0f} days. Order only the missing {ex.new_order_packs:,.0f} packs.")], 9.0 * cm),
          P("Step 4 - One expiry risk: Insulin Glargine at WH006, down to the lot", H2),
          key(f"The position looks healthy, but {bad.projected_waste_packs:,.0f} packs (${bad.projected_waste_usd:,.0f}) will expire before they are sold."),
          side([crop("gf_inv_position.png", 150, 385, 9 * cm, width=10.4 * cm), crop("gf_inv_position.png", 955, 1180, 9 * cm, x1=1392, width=10.4 * cm), P("Dashboard 14 for this position (real screenshot)", CAP)],
          bul(f"<b>The quantity is right, the dates are not.</b> There are {' and '.join(f'{r.packs:,.0f} packs with {int(r.days_to_expiry)} days left' for r in gl.itertuples())}, and only {bad.planning_demand:.0f} packs are sold per day.",
               f"<b>The action:</b> redirect the {bad.projected_waste_packs:,.0f} packs of lot {bad.warehouse_lot_id} to hospitals now. No other warehouse stocks this medicine, so a transfer would not help."), 10.4 * cm),
          P("Step 5 - What do we do today?", H2),
          key(f"{int(lv('2').n) + int(lv('3').n)} of the {n_out} empty positions can be refilled without a new order. {int(lv('4').n)} need one."),
          crop("gf_inv_control.png", 1735, 2142, 3.3 * cm), P("Dashboard 13: top of the two action lists (real screenshot)", CAP),
          side([tbl([["First stock comes from", "Positions", "Demand served/day", "Arrives after"]] +
              [[i[2:], int(r.n), f"${r.usd:,.0f}", f"{int(r.a)}-{int(r.b)} days"] for i, r in lev.iterrows()], [3.4 * cm, 1.6 * cm, 2.6 * cm, 1.9 * cm])],
          bul("<b>Fixed order:</b> goods already on the way, then a transfer, then an open production order, then a new order for the rest.",
               "<b>Safe for the giving warehouse:</b> it keeps 60 days of its own demand, and no pack is promised twice.",
               "<b>To stop the problem from coming back:</b> size each delivery in days of demand, and order at the reorder point."), 9.8 * cm)]
    # ================================================================ 3 refreshes
    c_ = lambda a, b: f"{a} to {b}"  # noqa: E731
    s += [P("3. What the two refreshes changed, and what it means", H1),
          key("Refresh 1: more stock did not mean fewer stockouts. Refresh 2: a supply shortage and a recall hit WH006."),
          tbl([["After", "Data up to", "Stock on hand (packs)", "Empty positions", "Overstocked positions", "Expires within 90 days", "FEFO score in the quarter"]] +
              [[f"<b>R{int(r.refresh_no)}</b>", str(r.data_as_of)[:10], f"{int(r.on_hand_packs):,}", int(n_emp[r.refresh_no]), int(r.overstock_skus), f"${r.value_expiring_90d_usd:,.0f}",
                f"{r.fefo_compliance_quarter_pct:.1f} %"] for r in rh.itertuples()], [1.4 * cm, 2.3 * cm, 3.2 * cm, 2.5 * cm, 3.0 * cm, 3.0 * cm, W - 15.4 * cm]),
          P("Empty positions = both red tiles below added together (stockout, and empty for more than 28 days).", SMALL),
          ]
    tiles = [P("The same tiles of dashboard 10 after each load", H2)]
    for n, lab in enumerate(("R0<br/>first load<br/>2023-2025", "R1<br/>refresh 1<br/>Q1-2026", "R2<br/>refresh 2<br/>Q2-2026")):
        tiles += [side([P(f"<b>{lab}</b>", SMALL)], [crop(f"gf_inv_stock_R{n}.png", 98, 325, 1.6 * cm, width=W - 2.4 * cm)], 2.3 * cm)]
    s += [KeepTogether(tiles + [P("Real screenshots, taken after each run of the Airflow pipeline", CAP)]),
          P("Refresh 1 (Q1-2026)", H2),
          side([explain(f"Stock rose by {int(rh.on_hand_packs[1] - rh.on_hand_packs[0]):,} packs, but empty positions also rose, from {c_(n_emp[0], n_emp[1])}. FEFO at WH004 fell to {fefo.loc['WH004', 'Q1-2026']:.0f} %.",
                  f"The extra stock went to the wrong place. WH002 received far too much of two medicines (Valsartan and Formoterol: {mrp[0]:,} packs before, {mrp[1]:,} after). A software change at WH004 broke the picking order.",
                  "Do not solve stockouts by producing more of everything. Correct the plan for these two medicines, and check picking at WH004.", width=12.2 * cm)],
          [crop("gf_inv_fefo_R1.png", 330, 835, 4.0 * cm, x0=1005, x1=2380, width=W - 12.6 * cm), P("Dashboard 12 after R1: WH004 drops (real screenshot)", CAP)], 12.4 * cm),
          P("Refresh 2 (Q2-2026)", H2),
          side([explain(f"Stock fell to {int(rh.on_hand_packs[2]):,} packs. Stock that expires within 90 days jumped from $0 to ${rh.value_expiring_90d_usd[2]:,.0f}. Semaglutide stock at WH006 reached only {int(sem.b):,} packs, against {int(sem.a):,} in the same quarter of 2025. FEFO at WH004 recovered to {fefo.loc['WH004', 'Q2-2026']:.0f} %.",
                  "Two outside events hit WH006. A shortage of the Semaglutide ingredient made its delivery much smaller; the shelf was already empty all through Q1, so the shortage made an old problem worse. A recall shortened the expiry dates of its cold-chain lots. The picking problem of R1 is solved.",
                  "Order Semaglutide first, because no warehouse has any to spare. Sell the short-dated insulin lots first, and redirect the one lot that cannot sell in time.", width=12.2 * cm)],
          [P("<b>Before (R1)</b>", SMALL), crop("gf_inv_expiry_R1.png", 98, 325, 3 * cm, x1=1600, width=W - 12.6 * cm), P("<b>After (R2)</b>", SMALL), crop("gf_inv_expiry_R2.png", 98, 325, 3 * cm, x1=1600, width=W - 12.6 * cm),
           P("Dashboard 11: value at risk appears (real screenshots)", CAP)], 12.4 * cm),
          P("The refreshes use generated data with five planned events (section 5). The dashboards show all five.", BODY)]
    # ================================================================ 4 dashboards
    s += [P("4. The dashboards and the story each one tells", H1),
          tbl([["Dashboard", "Question it answers", "For whom"],
               ["13 Control tower", "How big is the problem, where, why, and what do we do? (see section 2)", "Supply chain manager"],
               ["10 Stockout vs overstock", "Which warehouse runs out, and which has too much?", "Regional planner"],
               ["11 Near-expiry risk", "What expires in 30, 60 or 90 days, and what will really be lost?", "Quality and stock control"],
               ["12 FEFO compliance", "Do warehouses ship the lots that expire first?", "Warehouse manager"],
               ["14 Position drill-through", "What happened in this position, and what is the action? (explained in section 2)", "Planner"],
               ["9 Inventory pipeline", "Did the new data load completely and correctly? (explained in section 5)", "Data engineer"]], [4.2 * cm, 9.6 * cm, W - 13.8 * cm]),
          P("<b>Colours:</b> blue = neutral number, green = good, orange or yellow = watch, red = bad, purple = too much stock.", BODY),
          P("Dashboard 10 - Stockout vs overstock", H2),
          side([crop("gf_inv_stock.png", 325, 840, 9 * cm, x1=1002, width=7.6 * cm)], [explain(f"Every warehouse has red (empty) and purple (too much) at the same time. {int(al['Stockout'])} positions are empty, {int(al['At risk'])} have less than 14 days of cover and {len(ov)} have more than 180 days.",
                  "The stock is in the wrong places, and part of it is missing completely. Semaglutide at WH006 costs the most per day.",
                  "Work through the 'Act now' table from the top. It names the packs needed, the giving warehouse and the packs to order.", width=W - 7.8 * cm)], 7.6 * cm),
          crop("gf_inv_stock.png", 1295, 1618, 2.7 * cm), P("Dashboard 10, top of the list (real screenshots); its tiles are the R2 row in section 3", CAP),
          P("Dashboard 11 - Near-expiry risk", H2),
          side([crop("gf_inv_expiry.png", 325, 1290, 9 * cm, width=10.2 * cm), P("Dashboard 11 (real screenshot); its tiles are the R2 row in section 3", CAP)], [explain(f"${near.stock_value_usd.sum():,.0f} expires within 90 days, almost all of it insulin at WH006. The red row in the table is the only lot that cannot sell in time.",
                  f"The full value is not the loss. {len(near) - int((near.projected_waste_packs > 0).sum())} of the {len(near)} lots will sell if they are shipped first. The expected loss is ${waste:,.0f}.",
                  f"Redirect the red lot now and ship the others first. Also check the {int(sh.b):,} packs ({100 * sh.b / sh.p:.0f} % of stock) with less shelf life than customers normally accept.", width=W - 10.4 * cm)], 10.2 * cm),
          P("Dashboard 12 - FEFO compliance", H2),
          side([crop("gf_inv_fefo.png", 98, 838, 9 * cm, width=10.2 * cm), P("Dashboard 12 (real screenshot)", CAP)], [explain(f"The network picks {k.fefo_compliance_all_pct:.1f} % of lines in the right order; the target is 96 %. WH004 fell to {fefo.loc['WH004', 'Q1-2026']:.1f} % in Q1-2026 and is back at {fefo.loc['WH004', 'Q2-2026']:.1f} %.",
                  "When FEFO drops, older lots stay on the shelf and may expire. The fall at WH004 was short, and it did not cause today's expiry risk at WH006.",
                  "Audit a warehouse as soon as its score falls below 93 %.", width=W - 10.4 * cm)], 10.2 * cm)]
    # ================================================================ 5 how it works
    s += [P("5. How the mart is built", H1),
          key("One click in Airflow loads a new quarter, checks it, and updates all dashboards."),
          crop("inv_architecture.png", 34, 330, 3.1 * cm), P("Drawing: from the source files to the dashboards", CAP),
          P("The Airflow pipeline (DAG <font face='Courier'>inv_04_inventory_mart</font>)", H2),
          tbl([["Task", "What it does"],
               ["ready_to_run", "Lets the daily run start only when no refresh is in progress."],
               ["extract_snapshot_days", "Copies only the new rows of files 02, 03 and 04 (watermark on the ODS row number)."],
               ["load_dims_and_supply", "Updates the dimensions and the two supply facts."],
               ["load_snapshot_partition", "Loads the daily stock, one task per month (R0 = 36 tasks, each refresh = 3; dynamic task mapping)."],
               ["finalize_and_dq", "Runs 13 data-quality checks and moves the watermark only when every month is loaded."],
               ["publish", "Builds 20 gold tables and checks 4 rules, for example that no pack is promised twice. Only if they hold, it writes the parquet lake (partitioned by year and month) and the Postgres tables that Grafana reads."]],
              [4.4 * cm, W - 4.4 * cm]),
          P("The DAG runs daily and is also started by <font face='Courier'>sdi_99_master_refresh</font>. Running it twice does not create duplicates.", BODY),
          P("Data generation for the inventory sources", H2),
          *bul("Each refresh adds one quarter to files 02, 03 and 04. It is based on the same quarter of 2025, with new matching keys.",
               "Every lot balances daily: closing = opening + received + transfers in - shipped - transfers out - damaged - expired + adjustment.",
               "Five events are added on purpose, so that we can test whether the dashboards find them:"),
          tbl([["Refresh", "Scenario injected", "Signal expected on the dashboards"],
               ["R1 (Q1-2026)", "Over-planning: MED012 / MED021 receipts x2.6 at WH002", "Overstock (> 300 days of cover) at WH002"],
               ["R1 (Q1-2026)", "WMS change: 18 % of WH004 picking lines not first-expired-first-out", "WH004 FEFO drops from 96 % to below 80 %"],
               ["R2 (Q2-2026)", "Semaglutide API shortage: inbound cut to 35 % (same SKU as Phase 1)", "Small Semaglutide delivery, stockout at WH006"],
               ["R2 (Q2-2026)", "New medicine MED064; recall cuts WH006 cold lots to 25-95 days", "New medicine appears; near-expiry value jumps"]],
              [2.4 * cm, 8.6 * cm, W - 11.0 * cm]),
          P("How the action plan is calculated", H2),
          tbl([["Measure", "Definition"],
               ["Planning demand", "average shipped packs per in-stock day of the last 90 days"],
               ["Reorder point", "planning demand x (production lead time + transit + safety-stock days)"],
               ["Need", "order-up-to level (reorder point plus one review cycle) - available packs"],
               ["Transfer", "donor's stock beyond 60 days of its own demand, only lots with over 90 days to expiry, shared in proportion to need"],
               ["Projected write-off", "lots of a position sold in expiry order at planning demand; packs left when a lot expires x wholesale price"]], [3.6 * cm, W - 3.6 * cm]),
          P("Dimensional model: a fact constellation conformed with Phase 1", H2),
          side([img(IMG / "inv_star_schema.png", 9.4 * cm, 9 * cm), P("Drawing: the star schema", CAP)],
          bul("<b>Conformed dimensions:</b> DimMedicine (SCD2) and DimDate are shared with Phase 1, so stock can be compared with sales. Each stock row uses the medicine version, and its price, that was valid on that day.",
               "<b>Role-playing DimDate:</b> 7 roles (snapshot, expiry, order, release, dispatch, promised, delivery). DimWarehouse, DimPlant and DimCarrier are <b>SCD1</b>.",
               f"<b>Late-arriving keys:</b> DimBatch creates {int(k.inferred_batches)} inferred members for batches seen in stock before their manufacturing row, and completes them later.",
               f"<b>Junk dimension:</b> DimInventoryProfile holds 7 status flags ({n_profiles} combinations). Lot, snapshot and shipment IDs are <b>degenerate dimensions</b>.",
               f"<b>Partitioning:</b> the snapshot fact has {nparts} monthly partitions by SnapshotDate, so a query reads only the months it needs.",
               "<b>Days without a row count as zero stock.</b> This is what makes stockouts visible."), 9.4 * cm),
          tbl([["Fact", "Type", "Grain (what one row means)", "Rows after R2"],
               ["FactInventorySnapshot", "periodic snapshot", "Every row of this fact table is one lot in one warehouse on one day.", f"{int(k.snapshot_rows):,}"],
               ["FactManufacturingBatch", "accumulating snapshot", "Every row of this fact table is one manufacturing order.", f"{int(ld.l['02']):,}"],
               ["FactInboundDelivery", "transaction", "Every row of this fact table is one line of a shipment from a plant to a warehouse.", f"{int(ld.l['03']):,}"]],
              [3.8 * cm, 3.3 * cm, W - 9.2 * cm, 2.1 * cm]),
          P("Data-engineering dashboards", H2),
          side([crop("gf_inv_de.png", 98, 1062, 9 * cm, width=9.7 * cm), P("Dashboard 9, inventory pipeline, upper part (real screenshot)", CAP),
          tbl([["Inventory widget", "Raw (ms)", "Gold (ms)", "Postgres"]] +
              [[w.replace("INV: ", ""), f"{r.get('raw', float('nan')):.2f}", f"{r.get('agg', float('nan')):.2f}", f"{r.get('pg', float('nan')):.2f}"]
               for w, r in qp.iterrows()], [5.3 * cm, 1.4 * cm, 1.4 * cm, 1.5 * cm])], [explain("Rows loaded per month, load time, rejected rows, data-quality checks and the refresh history.",
                  f"All three loads are complete. {int(dq.get('PASS', 0))} of 13 checks pass. The {int(dq.get('WARN', 0))} warning is a real finding in the source data: for some batches in file 02, released packs are not equal to produced minus rejected packs.",
                  "Look here first after every refresh. If a check fails, do not trust the BI dashboards yet.", width=W - 10.0 * cm),
          P("Dashboards 1 to 4 from Phase 1 also cover the inventory files:", BODY),
          tbl([["Dashboard", "Evidence from this run"],
               ["1 Batch ingestion", f"04 warehouse files: {int(ld.l['04']):,} rows loaded, {int(ld.r['04'])} rejected by the new rules "
                                     f"(negative stock, blank SKU, invalid date); ~{int(ld.rps['04']):,} rows/s, {ld.s['04']} s per file"],
               ["3 Storage &amp; staging", f"ODS src_04 {sz('ods.src_04_warehouse'):.1f} MB; FactInventorySnapshot {sz('dwh.fact_inventory_snapshot'):.1f} MB in DuckDB "
                                          f"(~10x smaller); DuckDB file {sz('sdi_mart.duckdb (file)'):.0f} MB; lake {sz('lake/gold'):.0f} MB"],
               ["4 Query layer", f"{len(qp)} inventory widgets benchmarked 3 ways (raw star join / gold table / Postgres copy), see left"]],
              [1.7 * cm, W - 11.7 * cm]),
          P(f"Every widget answers in under 50 ms. The gold tables are {(qp.raw / qp['agg']).min():.1f} to {(qp.raw / qp['agg']).max():.1f} times faster than the raw star join. "
            "Grafana reads the Postgres serving copy, so a dashboard never touches the warehouse while it is written.", SMALL)], 9.8 * cm)]

    # ================================================================ 6 assumptions
    s += [
          P("6. Assumptions and limits", H1),
          tbl([["Topic", "Assumption or limit"],
               ["Grain and missing rows", "Every row of the stock table is one lot in one warehouse on one day, as in file 04. A medicine with no lot row on a day has zero stock in that warehouse."],
               ["Two demand measures", "Status (dashboard 10) uses shipped packs of the last 28 days. Orders, transfers and write-offs use in-stock days only, because an empty shelf ships nothing."],
               ["Unserved demand", "Normal daily demand x wholesale price. It is an upper bound: another warehouse may have served part of it."],
               ["Long stockouts", "Empty for more than 28 days but shipped within 90 days. The data does not say whether a warehouse stopped stocking the medicine on purpose, so a planner must confirm these before ordering."],
               ["Thresholds", "At risk below 14 days of cover, overstock above 180 days, near-expiry windows 30 / 60 / 90 days, FEFO target 96 % (norm of 2023-2025). They can be changed in the Thresholds sheet."],
               ["Write-off projection", f"Assumes that customers accept short-dated lots. All near-expiry lots are below the minimum remaining shelf life; if customers refuse them, the loss can reach the full ${near.stock_value_usd.sum():,.0f}."],
               ["Stock value", "Closing packs x wholesale price of the medicine version valid that day (SCD2)."],
               ["Transfers and orders", "Transfer time is the usual inbound transit time. Freight cost and production capacity are not in the data and are not modelled. Open orders use planned quantity and date."],
               ["Generated data", "Q1 and Q2-2026 are generated from the same quarters of 2025 with injected scenarios (Semaglutide shortage, recall, over-plan, FEFO lapse). The root cause covers all receipts; the alert replay and the write-off trace use only the provided data."],
               ["Refresh boundary", "Stockout and overstock counts spike for about four weeks after 1-Jan-2026, because the generated lot mix differs from the real stock on 31-Dec-2025. Quarter-end figures are not affected."]], [3.6 * cm, W - 3.6 * cm]),
          Spacer(1, 2),
          P("<b>Deliverables:</b> this report, Phase.2.DWH.Excel.xlsx, Phase.2.BI.Excel.xlsx, code and demo video link (README.md). Images marked \"real screenshot\" were captured from our running "
            "Grafana and cropped to stay readable; the full dashboards are in Phase.2.BI.Excel, sheet Dashboard_Images. The architecture and the star schema are drawings.", SMALL)]
    doc.build(s, onFirstPage=footer, onLaterPages=footer)


if __name__ == "__main__":
    build()
    print("ok")
