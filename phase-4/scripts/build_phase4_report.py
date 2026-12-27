"""Builds docs/Phase.4.Bonus.Report.pdf from the enterprise results and real screenshots."""
import os
import sys
from pathlib import Path

import duckdb
import pandas as pd
import psycopg2
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import cm
from reportlab.platypus import SimpleDocTemplate, Spacer

ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT / "scripts"))
from pdf_style import CAP, CELL, H1, H2, SMALL, SUB, TITLE, P, W, bul, crop, explain, key, side, tbl  # noqa: E402

ASSUMPTIONS = [["Assumption or limit", "Why", "Effect on the results"],
    ["A lot on the QA list of Phase 3 is not usable.", "Only quality (QA) may release it.", "Six more shelves count as empty. If QA releases a lot, it counts again after the next refresh."],
    ["The main warehouse of a hospital is the one that ships most of its sales lines.", "No file says it directly; the sales lineage shows it clearly (93 % or more of the lines).", "Links hospital demand to a warehouse."],
    ["A hospital may lend what it has above 30 days.", "It keeps a safe month for itself.", "A proposal: the hospitals must agree."],
    ["Demand in the next 40 days stays as it is today.", "Same rule as in Phase 2: average of the days with stock.", "The forecast compares plans; it is not a promise."],
    ["Deliveries of January 2026 that were sent in 2025 are not booked in the warehouse file.", "The original stock file ends on 31 December 2025.", "One cross-mart check shows a difference. It is explained, not hidden."],
    ["We did not replay past years with the new plan.", "When a shelf is empty, the data does not show how much customers wanted.", "We show a forecast and facts from the past, but claim no past savings."],
    ["Live events are simulated and stay in their own fact table.", "They must not change the history.", "History dashboards show loaded quarters only."]]


def footer(c, d):
    c.saveState(); c.setFont("Helvetica", 7); c.setFillColor(colors.HexColor("#898781"))
    c.drawString(1.2 * cm, .55 * cm, "DAWH Fall 2026 - Phase 4 bonus: Enterprise Fact Constellation"); c.drawRightString(A4[0] - 1.2 * cm, .55 * cm, f"Page {d.page}"); c.restoreState()


def build():
    db = duckdb.connect(os.getenv("ENT_DUCKDB", str(ROOT / "warehouse" / "sdi_mart.duckdb")), read_only=True); dk = lambda s: db.execute(s).df()  # noqa: E731
    con = psycopg2.connect(os.getenv("SDI_PG_DSN", "host=127.0.0.1 port=5436 dbname=pharma_dwh user=airflow password=airflow")); pg = lambda s: pd.read_sql(s, con)  # noqa: E731
    k, h = dk("SELECT * FROM gold.ent_kpi").iloc[0], dk("SELECT * FROM gold.ent_refresh_history ORDER BY 1")
    u, a, r = dk("SELECT * FROM gold.ent_unsafe_transfer"), dk("SELECT * FROM gold.ent_action_plan ORDER BY rank_no"), dk("SELECT * FROM gold.ent_patient_risk ORDER BY days_left, gap_packs DESC")
    f = dk("SELECT plan, max(unserved_usd_cum) usd, arg_max(empty_positions, day_no) last FROM gold.ent_forward GROUP BY 1 ORDER BY 1"); rec = dk("SELECT status, count(*) n FROM gold.ent_reconcile GROUP BY 1").set_index("status").n
    med = " and ".join(u.groupby("generic_name").unsafe_packs.sum().sort_values(ascending=False).index); n = lambda v: f"{int(round(float(v))):,}"; usd = lambda v: "$" + n(v)  # noqa: E731
    more = int(k.empty_really - k.empty_on_paper); worst = r.iloc[0]
    q = pg("SELECT widget, percentile_cont(.5) WITHIN GROUP (ORDER BY duration_ms) FILTER (WHERE query_name='raw') raw, percentile_cont(.5) WITHIN GROUP (ORDER BY duration_ms) FILTER (WHERE query_name='agg') agg, percentile_cont(.5) WITHIN GROUP (ORDER BY duration_ms) FILTER (WHERE query_name='pg') pg FROM ops.query_log WHERE widget LIKE 'ENT:%' AND status='SUCCESS' AND run_id = (SELECT max(run_id) FROM ops.query_log WHERE widget LIKE 'ENT:%') GROUP BY 1").set_index("widget")
    q5, q4 = q[q.index.str.contains("5 facts")].iloc[0], q[q.index.str.contains("4 facts")].iloc[0]
    ev = pg("SELECT sum(events) n, sum(malformed) bad, count(DISTINCT minute_ts) m, sum(avg_latency_ms * (events + malformed)) / sum(events + malformed) lat FROM ops.live_minute").iloc[0]
    rt = pg("SELECT count(*) n FROM ops.task_event WHERE event = 'RETRY'").n[0]; w = pg("SELECT refresh_no, max(waited_sec) / 60 m FROM ops.sensor_wait GROUP BY 1 ORDER BY 1").m.astype(float).round(1).tolist()
    asof = pd.Timestamp(k.data_as_of).strftime("%d %B %Y"); cause = a[a.alert_status.isin(["Stockout", "Long stockout"])].root_cause.value_counts()
    # the story of one medicine: the largest transfer that was stopped, followed from paper to action
    t = u.sort_values("unsafe_packs", ascending=False).iloc[0]; M, F, T = t.medicine_id, t.from_warehouse_id, t.to_warehouse_id
    pos = dk(f"SELECT * FROM gold.ent_position_plan WHERE medicine_id = '{M}'").set_index("warehouse_id"); lot = dk(f"SELECT * FROM gold.ent_blocked_lot WHERE medicine_id = '{M}' AND warehouse_id = '{F}'").iloc[0]
    old, new = (dk(f"SELECT from_warehouse_id f, from_warehouse w, transfer_packs q FROM gold.{x}_transfer_plan WHERE medicine_id = '{M}' AND to_warehouse_id = '{T}' ORDER BY q DESC") for x in ("inv", "ent"))
    act = a[(a.medicine_id == M) & (a.warehouse_id == T)].iloc[0]; lim = dk(f"SELECT storage_max_temp_c FROM dwh.dim_medicine WHERE medicine_id = '{M}' AND is_current").iloc[0, 0]
    both = dk("SELECT count(*) FILTER (WHERE empty_shelves > 0 AND overfull_shelves > 0) n, count(*) t FROM gold.ent_medicine_360")
    short = lambda s: s.replace(" Distribution Center", "")  # noqa: E731
    story = [["Step", "Which mart knows it?", f"What happens with {t.generic_name}"],
             ["1. On paper", "Inventory", f"The {short(pos.warehouse_name[F])} warehouse has {n(pos.book_packs[F])} packs, enough for {n(pos.book_packs[F] / pos.planning_demand[F])} days. The {short(pos.warehouse_name[T])} shelf needs {n(pos.planning_demand[T])} packs a day, and has been empty for {int(pos.days_out_now[T])} days."],
             ["2. The old plan", "Inventory", f"Move {n(old.q.sum())} packs to the {short(pos.warehouse_name[T])} shelf; {n(t.unsafe_packs)} of them come from the {short(pos.warehouse_name[F])} warehouse. This looks perfect."],
             ["3. The danger", "Cold chain", f"The {short(pos.warehouse_name[F])} packs belong to lot {lot.warehouse_lot_id}. It was too warm for {lot.hours_out_of_range:.0f} hours, up to {lot.peak_c:.1f} °C (limit {lim:.0f} °C). Quality (QA) must block it."],
             ["4. The new plan", "All together", f"<b>Stop the {n(t.unsafe_packs)} packs.</b> " + (f"Move {n(new.q.sum())} safe packs from the {' and the '.join(short(x) for x in new.w)} warehouse: they arrive in {int(act.days_until_stock)} days. " if len(new) else "") + f"Order {n(act.new_order_packs)} new packs for the rest."]]
    doc = SimpleDocTemplate(str(ROOT / "docs" / "Phase.4.Bonus.Report.pdf"), pagesize=A4, leftMargin=1.2 * cm, rightMargin=1.2 * cm, topMargin=.8 * cm, bottomMargin=1.05 * cm, title="Phase.4.Bonus.Report", author="Abrar Jameel Khatri, Muhammad Taqi Salehi")
    s = [P("Phase.4.Bonus.Report - Enterprise Fact Constellation", TITLE), P(f"Group: Abrar Jameel Khatri (ERP 36241) · Muhammad Taqi Salehi (ERP 36235) · DAWH Fall 2026 · data as of {asof}", SUB),
         P("1. The inventory problem, solved with all three marts", H1), key(f"Each mart alone gives a wrong answer. Joined, they give one plan that uses only safe stock and puts patients first."),
         P(f"The inventory mart says that <b>{k.empty_on_paper} shelves</b> are empty and proposes transfers. The cold-chain mart knows that some of that stock was too warm. The sales and demand mart knows which hospitals will run out. Nobody sees all three at once - until they are joined."),
         tbl([["Question", "One mart alone", "All marts together", "Why it matters"],
              ["How many shelves are empty?", f"{k.empty_on_paper} (inventory)", f"<b>{k.empty_really}</b>", f"On {more} more shelves, all stock must be blocked after heat ({usd(k.blocked_usd)} in total)."],
              ["Which stock can we move?", f"{n(u.transfer_packs.sum())} packs of {med} are planned (inventory)", f"<b>{n(k.unsafe_packs)} of them are stopped</b>", "They come from blocked lots. The plan of Phase 2 would have sent heat-damaged medicine to other warehouses."],
              ["Who needs it first?", "The most expensive demand (inventory)", f"<b>{int(k.patients_first)} shelves first</b>", f"{int(k.hospital_items_at_risk)} medicines in {int(k.hospitals_at_risk)} hospitals run out before new stock arrives. {int(k.bridged)} can be covered by lending between hospitals."],
              ["What do we lose in 40 days?", f"{usd(f.usd[0])} without a plan", f"<b>{usd(f.usd[2])}</b>", f"The enterprise plan saves {usd(f.usd[0] - f.usd[2])}. The inventory plan alone would leave {usd(f.usd[1])}."]], [3.7 * cm, 4.4 * cm, 3.6 * cm, W - 11.7 * cm]),
         P(f"This danger is real, not theoretical: since 2023, <b>{int(k.lots_sent_after_alarm)} lots</b> ({n(k.packs_sent_after_alarm)} packs) left a warehouse after an alarm that needed a decision by quality (QA). Lost demand is measured at wholesale price, at today's demand.", SMALL),
         P(f"The story of one medicine: {t.generic_name}", H2), tbl(story, [2.6 * cm, 3.4 * cm, W - 6 * cm]), Spacer(1, 2),
         P(f"Without the cold-chain mart, heat-damaged {t.generic_name} would now be on its way to customers, and every dashboard would show a solved problem.", SMALL),
         P("2. Dashboard 20: 360-degree inventory intelligence", H1), crop("gf_ent_360.png", 95, 1060, 11.2 * cm), P("Dashboard 20, parts 1 and 2 (real screenshot after refresh 2)", CAP),
         explain("Part 1 compares paper and reality. Part 2 shows the chain from the plant to the patient, every shelf by warehouse, and the next 40 days under three plans. Red = act now, orange = watch, green = good, purple = too much stock.",
                 f"Production comes in waves, but hospitals use almost the same every quarter. So shelves are empty and overfull at the same time. Without a plan, {f['last'][0]} shelves are empty after 40 days; with the enterprise plan, {f['last'][2]}.", "Trust the red tile, not the blue one. Then work through the decision list in part 3."),
         crop("gf_ent_360.png", 1085, 2378, 11.8 * cm), P("Dashboard 20, part 3: decisions (real screenshot)", CAP),
         explain(f"One list for the whole chain. The lists below show the hospitals that run out first and the transfers that were stopped.", f"The first rows are not the most expensive ones: there, patients are waiting. Example: {worst.generic_name} in {worst.hospital_name} lasts {worst.days_left:.0f} days, but new stock needs {int(worst.days_until_stock)} days. {worst.donors or 'No hospital'} can lend {n(worst.borrow_packs)} packs. "
                 f"Main reason for empty shelves: {cause.index[0].lower()} ({cause.iloc[0]} of {int(cause.sum())}).", "Lend between hospitals today, move safe stock this week, order the rest. Click a medicine to open its shelf on dashboard 14."),
         crop("gf_ent_360.png", 2395, 3290, 9.6 * cm), P("Dashboard 20, part 4: the live simulation carries out the plan (real screenshot; the clock ran eight times faster for this picture)", CAP),
         explain("The simulated clock, the shelves right now, and the newest events. One simulated day takes four minutes.", "This is the plan at work: transfers fill the first shelves after three to four days, production orders later.", "Watch the red line. If it does not fall after transfers arrive, the plan is not being carried out."),
         crop("gf_ent_360.png", 3300, 4095, 6.6 * cm), P("Dashboard 20, part 5: one line per medicine (real screenshot)", CAP),
         explain("The whole chain of each medicine on one line: delivered, on time and in full, safe stock, empty and overfull shelves, hospital stock and new orders. The most urgent medicines come first.",
                 f"{both.n[0]} of {both.t[0]} medicines have an empty shelf in one warehouse and too much stock in another. This list shows both sides at once.", "Start with medicines that have empty and overfull shelves: moving safe stock is faster than producing more."),
         P("3. What the two refreshes changed", H1), key("Both refreshes ran through the new master DAG. Every refresh changes the plan, because the marts change together."),
         tbl([["After", "Data until", "Empty on paper", "Really empty", "Blocked after heat", "Not served per day", "Too much stock", "Patients first", "Packs moved", "Packs ordered"]] + [[f"<b>R{x.refresh_no}</b>", pd.Timestamp(x.data_as_of).strftime("%d %b %Y"), x.empty_on_paper, f"<b>{x.empty_really}</b>", usd(x.blocked_usd), usd(x.unserved_usd_day), usd(x.overstock_usd), x.patients_first, n(x.transfer_packs), n(x.new_order_packs)] for x in h.itertuples()], [1.1 * cm, 2 * cm, 1.7 * cm, 1.7 * cm, 2.1 * cm, 2 * cm, 2.1 * cm, 1.7 * cm, 1.9 * cm, W - 16.3 * cm]),
         P(f"Blocked stock grew with every refresh: a cooling failure in refresh 1, a heat wave in refresh 2 (both added on purpose as a test in Phase 3). The joined plan reacts by itself: blocked lots leave the transfers and their shelves join the decision list."),
         P("4. The enterprise fact constellation", H1), crop("ent_constellation.png", 0, 9999, 7.6 * cm), P("Nine facts of Phases 1 to 3 on shared dimensions, and three new facts (drawing)", CAP),
         *bul("<b>FactNetworkMonth:</b> every row is one medicine in one warehouse in one month. Supply, stock, demand and cold chain stand side by side.", "<b>FactInventoryDecision:</b> every row is one medicine in one warehouse after one refresh. Old decisions stay, so refreshes can be compared.", "<b>FactLiveEvent:</b> every row is one live event of the simulation.",
              "<b>No double counting:</b> each fact is first summed to the shared grain and only then joined (drill-across). Two big facts are never joined row by row.",
              f"<b>The marts must agree:</b> {int(rec.sum())} cross-mart checks run after every refresh. {int(rec.get('PASS', 0))} pass, {int(rec.get('EXPLAINED', 0))} is explained in section 6. Six safety rules must hold, for example \"no blocked pack in a transfer\", or nothing is published.",
              f"<b>Speed of multi-fact queries:</b> the whole chain per quarter needs {q5.raw:.0f} ms when five facts are joined, but only {q5['agg']:.1f} ms from the month table. For a single medicine there is no gain ({q4.raw:.0f} and {q4['agg']:.0f} ms), because the indexes of the big facts already help."),
         P("5. The platform behind it", H1), key("One master DAG, sensors between the marts, promises that are checked every two minutes, and a simulation that never stops."), crop("ent_architecture.png", 0, 9999, 5.2 * cm), P("The master workflow (drawing)", CAP),
         *bul(f"<b>Cross-mart sensors.</b> The enterprise DAG starts together with the refresh; three sensors hold it back until each mart reports \"ready\". A mart may only report when no file, event or row is waiting. In the last refresh the longest wait was {w[-1]:.1f} minutes.",
              f"<b>Retry policies.</b> Four policies, with a waiting time that doubles. In refresh 1 we let a task fail on purpose: its second try repaired it. {'It was the only retry.' if rt == 1 else str(int(rt)) + ' retries were needed in total, and every one succeeded.'}",
              "<b>SLA monitoring.</b> 14 promises (run time, freshness, delay, dead threads, failed tasks, agreement of the marts) are checked every two minutes.",
              f"<b>24/7 simulation.</b> Five producer threads (manufacturing, shipments, warehouse, sales, sensors), one writer and a supervisor that restarts a dead thread (tested by crashing one). In {int(ev.m)} minutes it wrote {n(ev.n)} events, stopped {n(ev.bad)} broken ones, and needed {ev.lat:.0f} ms on average from event to database."),
         crop("gf_ent_de.png", 95, 1580, 12.4 * cm), P("Dashboard 21: health of the whole data platform, upper part (real screenshot)", CAP),
         explain("Promises kept or broken, every DAG with its last run, and the live stream per minute.", "Green means: today's plan is based on complete and fresh data.", "Look here first. If a promise is broken, repair it before you trust dashboard 20."),
         crop("gf_ent_de.png", 1580, 2712, 8.6 * cm), P("Dashboard 21, middle part: sensors, query speed, threads, agreement of the marts, retries (real screenshot)", CAP),
         explain("Top: how long each sensor waited, the same question answered in three ways, and every simulator thread. Below: the cross-mart checks and the log of all retries.",
                 f"The enterprise plan really waits for the slowest mart (cold chain, {w[-1]:.1f} minutes). The marts agree: only one check shows a difference, {n(dk('SELECT max(difference) d FROM gold.ent_reconcile').d[0])} deliveries that were never booked in (see section 6).", "A check with the status WARN means that two marts tell different stories. Find out which one is wrong before anybody uses the plan."),
         P("6. Assumptions and limits", H1), tbl(ASSUMPTIONS, [6.6 * cm, 5.8 * cm, W - 12.4 * cm]), P("<b>Files:</b> Phase.4.Bonus.Excel (live formulas; start with the sheet Story), dashboards 20 and 21, code and DAGs are in the GitHub folder phase-4.", SMALL)]
    doc.build(s, onFirstPage=footer, onLaterPages=footer); print("pages", doc.page)


if __name__ == "__main__":
    build()
