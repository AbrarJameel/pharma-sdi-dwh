"""Builds docs/Phase.3.Report.pdf (at most 5 pages): Traceability & IoT Telemetry data mart.
All numbers are read from the finished run (Postgres ops.* / mart_serving.trc_* and docs/img/trc_refresh_state.csv)."""
import os
import warnings

os.environ.setdefault("SDI_PG_DSN", "host=localhost port=5433 dbname=pharma_dwh user=airflow password=airflow")
from reportlab.lib.pagesizes import A4  # noqa: E402
from reportlab.lib.units import cm  # noqa: E402
from reportlab.lib import colors  # noqa: E402
from reportlab.platypus import KeepTogether, SimpleDocTemplate, Spacer  # noqa: E402

import pandas as pd  # noqa: E402
from build_phase2_report import BUL, CAP, CELL, H1, H2, IMG, ROOT, SMALL, SUB, TITLE, W, P, bul, crop, explain, key, q, side, tbl  # noqa: E402,F401
from build_phase3_excels import ASSUMPTIONS  # noqa: E402

warnings.filterwarnings("ignore")
G = "mart_serving."


def footer(c, d):
    c.saveState(); c.setFont("Helvetica", 7); c.setFillColor(colors.HexColor("#898781"))
    c.drawString(1.2 * cm, 0.55 * cm, "DAWH Fall 2026 - Phase 3: Traceability & IoT Telemetry Data Mart")
    c.drawRightString(A4[0] - 1.2 * cm, 0.55 * cm, f"Page {d.page}")
    c.restoreState()


def build():
    k = q(f"SELECT * FROM {G}trc_kpi").iloc[0]
    st = pd.read_csv(IMG / "trc_refresh_state.csv").set_index("refresh_no")
    a, b, c = (st.loc[i] for i in (0, 1, 2))
    trip = q(f"SELECT * FROM {G}trc_shipment WHERE hours_out_of_range > 0 ORDER BY hours_out_of_range DESC LIMIT 1").iloc[0]
    lot = q(f"SELECT * FROM {G}trc_lot_exposure WHERE shipment_id = '{trip.shipment_id}' AND event_type = 'Temperature' LIMIT 1").iloc[0]
    sc = q(f"SELECT * FROM {G}trc_carrier_scorecard WHERE period = 'Last 12 months' ORDER BY otif_pct DESC")
    air_c, low = sc[sc.transport_mode == "Air"].iloc[0], sc.iloc[-1]
    road = sc[sc.transport_mode == "Road"]
    plan = q(f"SELECT * FROM {G}trc_sensor_plan ORDER BY priority")
    fail = q(f"SELECT * FROM {G}trc_events WHERE refresh_no = 1 AND event_type = 'Temperature' AND warehouse_id = 'WH006' AND storage_zone_id IS NOT NULL ORDER BY duration_hours DESC LIMIT 1").iloc[0]
    heat = q(f"SELECT count(*) n, sum(duration_hours) h, count(DISTINCT storage_zone_id) z, min(start_ts)::date a FROM {G}trc_events WHERE refresh_no = 2 AND event_type = 'Temperature' AND warehouse_id = 'WH004' AND start_ts >= '2026-06-15' AND storage_zone_id LIKE '%%-AMB-%%'").iloc[0]
    sil = q(f"SELECT * FROM {G}trc_events WHERE event_type = 'Sensor silent' ORDER BY duration_hours DESC LIMIT 1").iloc[0]
    rh = q(f"SELECT * FROM {G}trc_refresh_history ORDER BY refresh_no").set_index("refresh_no")
    s_ = q("SELECT refresh_no, events_ingested n, events_malformed m, p95_latency_ms p FROM ops.stream_run_log WHERE stream_name = 'IoT sensors' AND events_emitted > 0 ORDER BY refresh_no")
    dq = q("SELECT status, count(*) n FROM (SELECT DISTINCT ON (check_name) * FROM ops.dq_results WHERE dag_run_id LIKE 'trc:%%' ORDER BY check_name, dq_id DESC) x GROUP BY 1").set_index("status").n
    ql = q("SELECT query_name, avg(duration_ms) ms FROM ops.query_log WHERE widget LIKE 'TRC%%' AND status = 'SUCCESS' GROUP BY 1").set_index("query_name").ms.astype(float)
    cov = q(f"SELECT extract(year FROM month_start_date) y, 100.0 * sum(covered_lot_days) / sum(lot_days) p FROM {G}trc_coverage_monthly GROUP BY 1 ORDER BY 1").p.astype(float)
    lowall = q(f"SELECT carrier_name FROM {G}trc_delivery_line d JOIN (SELECT DISTINCT carrier_id, carrier_name FROM {G}trc_carrier_scorecard) c USING (carrier_id) GROUP BY 1 ORDER BY avg(d.otif::int) LIMIT 1").carrier_name[0]
    p_, n_ = (sc.otif_pct * sc.lines).sum() / sc.lines.sum() / 100, sc.lines.mean()
    margin = 196 * (2 * p_ * (1 - p_) / n_) ** .5     # 95 % margin for the gap between two carriers, same as in Power BI
    empty25 = float(q(f"SELECT 100.0 * avg((NOT stock_at_risk)::int) p FROM {G}trc_events WHERE event_type = 'Temperature' AND place = 'Warehouse' AND start_ts >= '2025-01-01'").p[0])
    asof = f"{pd.to_datetime(k.data_as_of):%d %B %Y}"
    empty = 100 * (1 - k.temperature_alarms_with_stock / k.temperature_alarms)
    n_ev = int(q("SELECT count(*) n FROM ops.iot_alert_log").n[0])

    doc = SimpleDocTemplate(str(ROOT / "docs" / "Phase.3.Report.pdf"), pagesize=A4, leftMargin=1.2 * cm, rightMargin=1.2 * cm, topMargin=.8 * cm, bottomMargin=1.05 * cm,
                            title="Phase.3.Report", author="Abrar Jameel Khatri, Muhammad Taqi Salehi")
    # ================================================================ 1
    s = [P("Phase.3.Report - Traceability &amp; IoT Telemetry Data Mart", TITLE), P(f"Group: Abrar Jameel Khatri (ERP 36241) · Muhammad Taqi Salehi (ERP 36235) · DAWH Fall 2026 · data as of {asof}", SUB),
         P("<b>How to read this report:</b> sections 1 to 4 are written for the management of the company: what we found and what to do. Sections 5 and 6 are for the technical reader: how we built it. The table on page 4 shows where each requirement of the project plan is answered.", SMALL),
         P("1. The answer in short", H1), key(f"We can prove the right temperature for only {k.stock_watched_pct:.1f} % of the stock value. The sensors work, but most of them hang in the wrong rooms."),
         P("The project plan asks for <b>regulatory compliance, cold-chain integrity of every batch, and alarms when a limit is broken</b>. Our mart links every alarm to the lots that were in the room or on the trip, and lists what to do."),
         tbl([["Problem", f"How big is it? ({asof})", "What should we do?", "What does it achieve?"],
              ["<b>No proof</b><br/>rooms without a sensor", f"<b>${k.stock_unwatched_usd:,.0f}</b> of ${k.stock_value_usd:,.0f} stock is not watched. {int(k.idle_sensors)} of {int(k.fixed_sensors)} sensors hang in cold rooms that never held stock.", f"Move the {len(plan)} idle sensors to the rooms with the most valuable stock.", f"Watched stock rises from {k.stock_watched_pct:.1f} % to <b>{k.stock_watched_after_plan_pct:.1f} %</b>, without buying a sensor."],
              ["<b>Heat damage</b><br/>lots with a serious alarm", f"<b>{int(k.hold_lots)} lots (${k.hold_value_usd:,.0f})</b> are still on the shelf. {int(k.recall_lots)} more left the warehouse in the last 90 days (${k.recall_value_usd:,.0f}).", "Block the lots today. Quality (QA) decides, and checks if a recall is needed.", "No doubtful pack is sold."],
              ["<b>Carriers</b><br/>late, incomplete, expensive", f"Only <b>{k.otif_pct_12m:.1f} %</b> of the deliveries are on time and complete (target 95 %). ${k.air_extra_cost_12m_usd:,.0f} extra was paid for air freight that was not needed.", f"Agree on a target with each carrier, first with {low.carrier_name}. Check the stock days before booking a plane.", f"Up to <b>${k.air_extra_cost_12m_usd:,.0f}</b> less freight per year."]],
             [3.0 * cm, 5.6 * cm, 5.2 * cm, W - 13.8 * cm]),
         P("The effects are calculated. They have not been observed in practice. <b>Colours in the dashboard:</b> red = act now, orange = warning or avoidable cost, teal = good, indigo = neutral.", SMALL),
         tbl([["Word", "Meaning", "Word", "Meaning"], ["Alarm, excursion", "Period in which a sensor measured a value outside the limit", "R0, R1, R2", "First load (2023-2025), refresh 1 (Q1-2026), refresh 2 (Q2-2026)"],
              ["Lot", "Packs of one batch in one warehouse", "OTIF", "On time and in full: delivered on the promised day, and complete"],
              ["MKT", "Mean kinetic temperature: one number for the total heat a lot received", "Pack-mile", "One pack moved one mile. Makes short and long trips comparable"]], [2.3 * cm, 6.6 * cm, 1.8 * cm, W - 10.7 * cm]),
         # ============================================================ 2
         P("2. Drill-down story: from the whole network to one lot", H1),
         P("Step 1 - Are our alarms useful?", H2), key(f"{empty:.0f} % of all temperature alarms since 2023 came from rooms without any stock ({empty25:.0f} % since 2025, see the picture)."),
         crop("pbi_summary.png", *BOX["summary"], 10.4 * cm), P("Power BI, page 1: summary (real screenshot after refresh 2)", CAP),
         explain(f"Each headline states the finding. Left: teal = watched stock, orange = the largest gap. Right: red = the month with the most alarms while stock was in the room; light = empty rooms. Table: lots that need a decision.", f"The sensors watch empty rooms, and the full rooms are not watched. A quiet dashboard does not mean that the stock is safe.", "Start with the table: block these lots. Then move the sensors (page 4)."),
         P("Step 2 - Where and when was it too warm?", H2), key("The heat map shows two real problems: a cooling failure at WH006 and a heat wave at WH004."),
         crop("pbi_heatmap.png", *BOX["heatmap"], 10.0 * cm), P("Power BI, page 2: hours outside the limits per room and month; humidity; warm trips (real screenshot)", CAP),
         explain("One row per room, one column per month. Red = more than 24 hours outside the limits, orange = more than 6 hours. Right: highest humidity as % of the limit, and the trip that got too warm.",
                 f"Short alarms happen everywhere. The red cells matter: {fail.storage_zone_id} in March 2026 (one failure of {fail.duration_hours:.0f} hours, {int(fail.lots_exposed)} lots) and WH004 in June 2026 ({heat.h:.0f} hours in {int(heat.z)} rooms). One trip was too warm, and its delivery paper says 'N' (no excursion).",
                 "Repair the cooling at WH006. Add air conditioning at WH004 before the next summer. Read the logger when a truck arrives."),
         P(f"Step 3 - One lot: {lot.generic_name}, {lot.warehouse_lot_id}", H2), key(f"The truck was too warm for {trip.hours_out_of_range:.0f} hours, the paper said everything was fine, and all {int(lot.packs_shipped_after):,} packs were sent out."),
         side([crop("gf_trc_lot.png", 950, 1460, 9 * cm, x0=20, x1=1200, width=8.6 * cm), P("Grafana 18, lot passport: the trip hour by hour (real screenshot)", CAP)],
              bul(f"<b>What happened:</b> trip {trip.shipment_id} with {trip.carrier_name} reached {trip.max_c:.1f} °C. The limit is {trip.max_allowed_c:.0f} °C.", f"<b>How serious:</b> value ${lot.value_exposed_usd:,.0f}. The MKT of the whole trip is {lot.mean_kinetic_temp_c:.1f} °C, which is inside 2-8 °C. This is a good sign, but only QA can release the lot.",
                  "<b>Why nobody saw it:</b> the flag on the paper was wrong, and the storage room has no sensor.", f"<b>What to do:</b> find the receivers. File 05 shows only {k.packs_traced_to_pharmacy_pct:.1f} % of the packs that left the warehouses, so the contact list is not complete."), 8.8 * cm),
         P("Step 4 - Which carrier keeps its promise, and at what price?", H2), key(f"No carrier reaches 95 %. Air is the most reliable, but costs {air_c.freight_per_1000_pack_miles_usd / road.freight_per_1000_pack_miles_usd.mean():.1f} times as much per pack-mile as normal road."),
         crop("pbi_carriers.png", *BOX["carriers"], 9.2 * cm), P("Power BI, page 3: carriers, last 12 months (real screenshot; the Period filter shows all years)", CAP),
         explain(f"Left: OTIF by carrier; orange = lowest ({low.carrier_name}; over all years {lowall}). Middle: freight per 1,000 pack-miles. Right: extra cost of air freight; orange = a truck would have been fast enough. Dashed line = goal 95 %. Below: trend and score of each carrier.",
                 f"Last 12 months: {sc.iloc[0].carrier_name} {sc.iloc[0].otif_pct:.1f} %, {low.carrier_name} only {low.otif_pct:.1f} %. {low.carrier_name} carries the cold products, so its delays hurt most. With about {sc.lines.mean():.0f} lines per carrier, a gap under {margin:.0f} points can still be chance. {int(k.air_lines_avoidable_12m)} of {int(k.air_lines_12m)} air lines were not needed: the stock would have lasted until a truck arrived.",
                 f"Put 95 % in the next contracts. Use road when the stock lasts longer than the road trip plus 7 days."),
         P("Step 5 - What do we do on Monday?", H2), key(f"Moving {len(plan)} sensors raises the watched stock from {k.stock_watched_pct:.1f} % to {k.stock_watched_after_plan_pct:.1f} %."),
         crop("pbi_actions.png", *BOX["actions"], 8.8 * cm), P("Power BI, page 4: action lists (real screenshot)", CAP),
         explain("List 1: lots to block, and one lot to check for a recall. List 2: which idle sensor goes to which room. List 3: deliveries that could go by road. The chart shows how many lots have a temperature reading; the goal is 100 %.", f"The proof hardly improves: {cov.iloc[0]:.0f} % of the lot-days had a reading in 2023, and {cov.iloc[-1]:.0f} % in 2026. The sensors do not follow the stock.", "Work through the lists in this order. Check list 2 again each quarter, because the stock moves.")]
    # ================================================================ 3
    f = lambda v: f"${v:,.0f}"  # noqa: E731
    s += [P("3. What the two refreshes changed, and what it means", H1), key("Refresh 1: one room and one truck lost their cooling. Refresh 2: a heat wave, and a sensor that went silent."),
          tbl([["After", "Data up to", "Sensor readings", "Stock watched", "Alarms, last 90 days (with stock)", "Lots to block", "Sent out, check recall", "OTIF"]] +
              [[f"<b>R{i}</b>", str(t.data_as_of)[:10], f"{int(t.readings):,}", f"{t.stock_watched_pct:.1f} %", f"{int(t.temperature_alarms_90d)} ({int(t.temperature_alarms_with_stock_90d)})", f"{int(t.hold_lots)} ({f(t.hold_value_usd)})", f"{int(t.recall_lots)} ({f(t.recall_value_usd)})", f"{t.otif_pct_12m:.1f} %"] for i, t in st.iterrows()],
              [1.1 * cm, 2.0 * cm, 2.4 * cm, 2.1 * cm, 3.5 * cm, 2.6 * cm, 3.2 * cm, W - 16.9 * cm])]
    tiles = []
    for n, lab in enumerate(("R0", "R1", "R2")):
        tiles += [side([P(f"<b>{lab}</b>", SMALL)], [crop(f"gf_trc_control_R{n}.png", 98, 322, 1.7 * cm, width=W - 1.4 * cm)], 1.2 * cm)]
    s += [KeepTogether(tiles + [P("Grafana 15, the same tiles after each run of the Airflow pipeline (real screenshots)", CAP)]),
          tbl([["", "Refresh 1 (Q1-2026)", "Refresh 2 (Q2-2026)"],
               ["<b>What changed</b>", f"{int(b.readings - a.readings):,} new readings. {fail.storage_zone_id} was too warm for {fail.duration_hours:.0f} hours with {int(fail.lots_exposed)} lots inside. One insulin trip reached {trip.max_c:.1f} °C. The value to block rose from {f(a.hold_value_usd)} to {f(b.hold_value_usd)}.",
                f"{int(c.readings - b.readings):,} new readings. The heat wave at WH004 caused {int(heat.n)} alarms in {int(heat.z)} rooms. {sil.storage_zone_id} sent no data for {sil.duration_hours:.0f} hours. The value to block rose to {f(c.hold_value_usd)}."],
               ["<b>What it means</b>", "The most expensive case was not found by a warehouse sensor or by the paper, but only by the logger on the truck. The stock moved to rooms without sensors, so the watched share fell.", f"Watched stock rose to {c.stock_watched_pct:.1f} % although no sensor was moved: the stock moved. The proof depends on luck. More alarms now have stock in the room ({int(c.temperature_alarms_with_stock_90d)} of {int(c.temperature_alarms_90d)})."],
               ["<b>What to do</b>", "Check the logger before the goods are booked in. Repair the cooling.", "Protect WH004 against heat. Treat a silent sensor like an alarm."]], [2.4 * cm, (W - 2.4 * cm) / 2, (W - 2.4 * cm) / 2]),
          P("OTIF stays at 89 %, because the generated quarters copy the pattern of 2025. This is an effect of our data, not a business result.", SMALL)]
    # ================================================================ 4
    s += [P("4. All dashboards of Phase 3", H1),
          tbl([["Dashboard", "Question and story", "For whom"], ["<b>Power BI</b> pages 1 to 4 (final dashboard)", "Summary, heat maps, carriers, actions: explained in section 2", "Management, QA, logistics"],
               ["Grafana 15 Control tower", "What must QA do now? A click on a lot opens its passport", "QA"], ["Grafana 16 Live heat maps", "What happens right now in rooms and vehicles? New values every 10 seconds", "Warehouse shift"], ["Grafana 17 Carriers", "OTIF and freight per warehouse, with the list of air lines", "Logistics"],
               ["Grafana 18 Lot passport", "What happened to this lot from the plant to the pharmacy? (step 3)", "QA, auditor"], ["Grafana 19 Pipeline", "Did the new data arrive complete and on time?", "Data engineer"]], [5.4 * cm, W - 9.4 * cm, 4.0 * cm]),
          P("<b>Why two tools?</b> Grafana refreshes itself every 10 seconds, so it fits live sensors. Power BI fits business questions and filters. Both read the same result tables, so they show the same numbers.")]
    s += [side([crop("gf_trc_live.png", *LIVE, 9 * cm, x0=15, x1=1200, width=9.6 * cm), P("Grafana 16 after R2: rooms by day, last 12 days (real screenshot)", CAP)],
               [explain("Each row is a room, each column a day. The number is the worst distance from the limit in °C. Red = 3 °C or more.", f"The red block is the heat wave at WH004. The blank cells are the days on which {sil.storage_zone_id} was silent: no reading means no proof.", "The shift leader looks for red and blank cells, then opens the alarm list below.", width=W - 9.9 * cm),
                P("<b>Where is each requirement of the project plan answered?</b>", CELL), Spacer(1, 2),
                tbl([["Requirement", "Answer in"], ["Compliance, batch integrity, alarms", "Section 1, steps 1 and 3"], ["Heat maps of rooms and vehicles", "Step 2, Grafana 16"], ["Carrier OTIF and freight cost", "Step 4, Grafana 17"],
                     ["Two refreshes with new data", "Section 3"], ["Each dashboard and its story", "Sections 2 and 4"], ["Files 03, 04, 07; shared dimensions", "Section 5, star schema"],
                     ["Micro-batch, range check, hourly table", "Section 5"], ["All assumptions", "Section 6"]], [4.75 * cm, W - 9.9 * cm - 4.75 * cm])], 9.8 * cm),
          # ============================================================ 5
          P("5. How the mart is built", H1), key("One click in Airflow creates a new quarter, loads it as files and as a live stream, checks it, and updates all dashboards."),
          P("The details are in <b>Phase.3.DWH.Excel</b>: every table and column, the mapping from source to target, quality checks, loads and query speed.", SMALL),
          crop("trc_architecture.png", 0, 900, 3.8 * cm), P("From the source files to the dashboards (drawing)", CAP),
          *bul(f"<b>Micro-batches every 2 minutes</b> (DAG <font face='Courier'>iot_05_sensor_stream</font>). The two refreshes streamed {int(s_.n.sum()):,} readings, rejected {int(s_.m.sum())} broken ones and raised {n_ev} alerts. 95 % of the readings were stored within {s_.p.max() / 1000:.1f} seconds.",
               "<b>Dynamic range check.</b> Each reading is compared with the limits of the medicine in that room or truck, not with one fixed number.",
               "<b>Hourly exposure table.</b> Per sensor and hour: lowest, average and highest temperature, minutes outside, degree-hours.",
               f"<b>Quality:</b> {int(dq.get('PASS', 0))} of {int(dq.sum())} checks pass. The other one is the wrong delivery paper from step 3, a real finding. Four rules must hold, or nothing is published. New data is only appended; a second run adds nothing.",
               f"<b>Speed:</b> the result tables answer a dashboard query in {ql['pg']:.0f} ms on average in Postgres. The full star join needs {ql['raw']:.0f} ms in DuckDB."),
          P("<b>Generated data.</b> All 7 files get a new quarter, copied from the same quarter of 2025 with new matching keys. We put in four events on purpose, to test the dashboards: the cooling failure and the warm insulin trip in R1, the heat wave and the silent sensor in R2. <b>The dashboards found all four.</b>"),
          crop("trc_star_report.png", 0, 9999, 5.4 * cm), P("Star schema (drawing). Grey line = key; a line to the dashed frame counts for all three facts inside. Orange arrow = source of a fact", CAP),
          P("<b>Every row of these fact tables is</b> one reading from one sensor, one sensor in one hour, one alarm of one sensor, or one lot affected by one alarm. Nothing is counted twice, and QA can go from an alarm to the lots. The shared dimensions connect this mart to Phases 1 and 2."),
          P("6. Assumptions", H1), tbl([["Assumption", "Why", "Effect on the results"]] + ASSUMPTIONS, [6.7 * cm, 5.7 * cm, W - 12.4 * cm]),
          P("<b>Files:</b> Phase.3.DWH.Excel, Phase.3.BI.Excel, powerbi/ColdChain.pbix, code and DAGs are in the GitHub folder phase-3; demo video: see README.", SMALL)]
    doc.build(s, onFirstPage=footer, onLaterPages=footer)
    print("pages", doc.page)


BOX = {n: (0, 9999) for n in ("summary", "heatmap", "carriers", "actions")}     # the page pictures hold only the report canvas
LIVE = (330, 1680)

if __name__ == "__main__":
    build()
