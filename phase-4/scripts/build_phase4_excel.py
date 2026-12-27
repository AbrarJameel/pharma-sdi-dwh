"""Builds docs/Phase.4.Bonus.Excel.xlsx from the enterprise results (warehouse/sdi_mart.duckdb, read only; Postgres for the pipeline sheets)."""
import os
import sys
from pathlib import Path

import duckdb
import openpyxl
import pandas as pd
import psycopg2
from openpyxl.drawing.image import Image as XI
from openpyxl.formatting.rule import CellIsRule, FormulaRule
from openpyxl.styles import Alignment, Font, PatternFill

ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT / "scripts"))
from xl_style import label, table, title  # noqa: E402

DB = duckdb.connect(os.getenv("ENT_DUCKDB", str(ROOT / "warehouse" / "sdi_mart.duckdb")), read_only=True)
PG = psycopg2.connect(os.getenv("SDI_PG_DSN", "host=127.0.0.1 port=5436 dbname=pharma_dwh user=airflow password=airflow"))
dk, pg = lambda s: DB.execute(s).df(), lambda s: pd.read_sql(s, PG)  # noqa: E731
RED, GREEN, AMBER, INPUT = (PatternFill("solid", bgColor=c, fgColor=c) for c in ("F8CBAD", "C6E0B4", "FFE699", "DDEBF7"))
N, USD, P1 = "#,##0", "$#,##0", "0.0"


def main():
    wb = openpyxl.Workbook(); wb.remove(wb.active); toc = []

    def sheet(name, head, why, w=8):
        ws = wb.create_sheet(name); title(ws, head, width=w); ws["A2"] = why; ws["A2"].font = Font(name="Calibri", italic=True, color="555555"); toc.append((name, why)); return ws

    def formula(ws, ref, f, fmt=N):
        c = ws[ref]; c.value, c.number_format, c.font = f, fmt, Font(name="Calibri", bold=True); return c

    def img(ws, name, at, width):
        i = XI(str(ROOT / "docs" / "img" / name)); i.height, i.width = int(i.height * width / i.width), width; ws.add_image(i, at)

    pos = dk("""SELECT warehouse_id, warehouse_name, medicine_id, generic_name, therapeutic_class, book_status, stock_status, book_packs, blocked_packs, available_packs safe_packs, planning_demand demand_per_day, reorder_point_packs reorder_point,
                spare_over_60d_packs spare_packs, unit_value_usd price_usd FROM gold.ent_position_plan ORDER BY blocked_packs DESC, warehouse_id, generic_name""")
    act = dk("""SELECT rank_no, priority, warehouse_id, generic_name, root_cause, available_packs safe_packs, blocked_packs, hospital_days_left, worst_hospital_days, days_until_stock, need_packs, from_transit_packs, from_transfer_packs, transfer_from, from_open_order_packs, new_order_packs, demand_value_per_day_usd usd_per_day
                FROM gold.ent_action_plan ORDER BY rank_no""")
    ws = sheet("Story", "The story in six steps", "Every number is a live formula on the other sheets")
    rows = [("1. Paper says", "Empty shelves in the inventory mart", '=COUNTIF(Safe_Stock!F5:F999,"*tockout")', N), ("2. Cold chain says", "Packs that must be blocked after heat", "=SUM(Safe_Stock!I5:I999)", N), ("3. Reality", "Shelves that are really empty", '=COUNTIF(Safe_Stock!G5:G999,"*tockout")', N),
            ("4. Danger avoided", "Packs of blocked lots that the inventory plan alone would move", "=SUM(Unsafe_Transfers!F5:F99)", N), ("5. Patients first", "Medicines in hospitals that run out before new stock arrives", "=COUNTA(Hospital_Risk!A5:A199)", N), ("5. Patients first", "... of these covered by lending between hospitals", '=COUNTIF(Hospital_Risk!J5:J199,"yes")', N),
            ("6. Result", "Demand not served in 40 days without a plan", '=SUMIF(Forecast_40_Days!A5:A200,"1 No plan",Forecast_40_Days!D5:D200)', USD), ("6. Result", "... with the inventory plan alone", '=SUMIF(Forecast_40_Days!A5:A200,"2 Inventory plan alone",Forecast_40_Days!D5:D200)', USD), ("6. Result", "... with the enterprise plan", '=SUMIF(Forecast_40_Days!A5:A200,"3 Enterprise plan",Forecast_40_Days!D5:D200)', USD), ("6. Result", "Saved by the enterprise plan against no plan", "=C10-C12", USD)]
    table(ws, pd.DataFrame([[a, b, None] for a, b, *_ in rows], columns=["Step", "Question", "Answer"]), 3, widths=[22, 66, 18])
    for i, r in enumerate(rows, 4):
        formula(ws, f"C{i}", r[2], r[3])
    ws = sheet("Requirements", "Phase 4 requirement, solution, proof", "Each point of the project plan and where to see it")
    table(ws, pd.DataFrame([["Unify all three marts into an enterprise fact constellation", "9 facts of Phases 1-3 on shared dimensions, plus FactNetworkMonth, FactInventoryDecision, FactLiveEvent and BridgeHospitalSupply", "Constellation, Bus_Matrix"],
        ["Solve the inventory management problem", "One plan: only safe stock counts, transfers before orders, patients first", "Story, Decision_List, Forecast_40_Days"], ["Consolidate the DAGs into a master workflow", "ent_99_enterprise_master starts eight child DAGs", "Pipeline"],
        ["Cross-mart dependency sensors", "Three MartReadySensor tasks wait until each mart reports that nothing is left to load", "Pipeline"], ["Optimise multi-fact join queries", "Facts are summed to one grain first (FactNetworkMonth, sorted by month), copies with indexes in Postgres", "Query_Speed"],
        ["SLA monitoring", "14 promises, checked every 2 minutes by ent_09_sla_monitor", "SLA"], ["Retry policies", "Four policies with exponential waiting time; every retry is logged. Tested with a task that fails on purpose", "Pipeline, Retries"],
        ["24/7 multi-threaded simulation", "Container 'simulator': five producer threads, one writer, a supervisor that restarts dead threads", "Live_Events"], ["360-degree inventory dashboard", "Grafana dashboard 20", "Dashboards"], ["Unified DE observability dashboard", "Grafana dashboard 21", "Dashboards"]], columns=["Requirement", "Solution", "Where to see it"]), 3, widths=[48, 92, 38])
    ws = sheet("Constellation", "The enterprise fact constellation", "Blue, orange, green = marts of Phases 1 to 3. Purple = new in Phase 4", 12); img(ws, "ent_constellation.png", "A4", 1250)
    ws = sheet("Bus_Matrix", "Bus matrix: which fact uses which dimension", "Read from the keys in the warehouse, not typed by hand", 16)
    bm = dk("SELECT * FROM gold.ent_bus_matrix"); norm = lambda k: "date" if k.endswith(("date", "month")) else "hour" if k.endswith("hour") else "profile" if "profile" in k else k  # noqa: E731
    bm["d"] = bm.dimension_key.map(norm); order = ["date", "hour", "medicine", "warehouse", "batch", "carrier", "plant", "pharmacy", "hospital", "device", "storage_zone", "vehicle", "profile"]; mart = {"fact_pharmacy_sales": "1", "fact_hospital_demand": "1", "fact_inventory_snapshot": "2", "fact_inbound_delivery": "2", "fact_manufacturing_batch": "2", "fact_network_month": "4", "fact_inventory_decision": "4", "fact_live_event": "4"}
    facts = sorted(bm.fact.unique(), key=lambda f: (mart.get(f, "3"), f)); have = set(zip(bm.fact, bm.d))
    table(ws, pd.DataFrame([[mart.get(f, "3"), f] + ["X" if (f, d) in have else "" for d in order] for f in facts], columns=["Phase", "Fact"] + order), 3, widths=[8, 28] + [12] * 13); e = 3 + len(facts); label(ws, e + 1, "Used by")
    for j in range(3, 16):
        c = openpyxl.utils.get_column_letter(j); formula(ws, f"{c}{e + 1}", f'=COUNTIF({c}4:{c}{e},"X")').alignment = Alignment(horizontal="center")
        for i in range(4, e + 1):
            ws.cell(i, j).alignment = Alignment(horizontal="center")
    ws.conditional_formatting.add(f"C4:O{e}", CellIsRule(operator="equal", formula=['"X"'], fill=GREEN))
    ws = sheet("Tables", "New tables of Phase 4", "What one row means"); cnt = lambda t: int(dk(f"SELECT count(*) n FROM {t}").n[0])  # noqa: E731
    table(ws, pd.DataFrame([["FactNetworkMonth", "Every row of this fact table is one medicine in one warehouse in one month.", "aggregate (drill-across)", "packs delivered, received, shipped, expired, sold, used in hospitals; empty days; freight; alarms", cnt("dwh.fact_network_month")],
        ["FactInventoryDecision", "Every row of this fact table is one medicine in one warehouse after one refresh.", "periodic snapshot", "book, blocked and safe stock, need, transfer, order, priority, cause", cnt("dwh.fact_inventory_decision")], ["FactLiveEvent", "Every row of this fact table is one live event of the 24/7 simulation.", "transaction", "packs, value, temperature, delay", cnt("dwh.fact_live_event")],
        ["BridgeHospitalSupply", "Every row of this table is one warehouse that supplies one hospital.", "bridge", "share of the sales lines; main warehouse yes / no", cnt("dwh.bridge_hospital_supply")]], columns=["Table", "Grain (what one row means)", "Type", "Measures", "Rows"]), 3, widths=[26, 74, 24, 88, 12], fmt={"Rows": N})
    ws = sheet("Safe_Stock", "Safe stock = stock on paper minus blocked lots", "Column J is a live formula. Red = the shelf looks filled on paper, but is really empty", 14); d = pos.copy(); d["safe_packs"] = None; n = table(ws, d, 4, widths=[12, 28, 12, 26, 30, 15, 15, 12, 13, 12, 15, 14, 12, 11], fmt={"book_packs": N, "blocked_packs": N, "demand_per_day": P1, "reorder_point": N, "spare_packs": N, "price_usd": "$0.00"})
    for i in range(5, n + 1):
        formula(ws, f"J{i}", f"=H{i}-I{i}")
    ws.conditional_formatting.add(f"A5:N{n}", FormulaRule(formula=['AND(ISNUMBER(SEARCH("tockout",$G5)),NOT(ISNUMBER(SEARCH("tockout",$F5))))'], fill=RED))
    ws = sheet("Unsafe_Transfers", "Transfers that the cold chain stopped", "The inventory plan alone would have moved these packs"); u = dk("SELECT medicine_id, generic_name, from_warehouse_id, to_warehouse_id, transfer_packs planned_packs, unsafe_packs, unit_usd FROM gold.ent_unsafe_transfer ORDER BY unsafe_packs DESC"); u["value_usd"] = None
    n = table(ws, u, 4, widths=[13, 24, 20, 18, 16, 14, 12, 14], fmt={"planned_packs": N, "unsafe_packs": N, "unit_usd": "$0.00"})
    for i in range(5, n + 1):
        formula(ws, f"H{i}", f"=F{i}*G{i}", USD)
    ws = sheet("Decision_List", "One decision list for the whole chain", "Sorted: patients first, then the most valuable demand", 17); n = table(ws, act, 4, widths=[8, 21, 12, 26, 38, 11, 12, 12, 12, 11, 11, 11, 12, 16, 13, 12, 12], fmt={k: N for k in ("safe_packs", "blocked_packs", "need_packs", "from_transit_packs", "from_transfer_packs", "from_open_order_packs", "new_order_packs")} | {"usd_per_day": USD})
    for t, f in (("1 Patients at risk", RED), ("2 Empty shelf", AMBER)):
        ws.conditional_formatting.add(f"B5:B{n}", CellIsRule(operator="equal", formula=[f'"{t}"'], fill=f))
    ws = sheet("Hospital_Risk", "Hospitals that run out before new stock arrives", "A hospital with more than 30 days of the medicine lends packs. No pack is lent twice", 11)
    n = table(ws, dk("SELECT hospital_id, hospital_name, city, generic_name, warehouse_id, stock_packs, round(used_per_day, 1) used_per_day, days_until_stock, borrow_packs, CASE WHEN bridged THEN 'yes' ELSE 'partly' END covered, donors lend_from FROM gold.ent_patient_risk ORDER BY days_left"), 4, widths=[12, 34, 16, 24, 13, 13, 13, 16, 13, 10, 24], fmt={"stock_packs": N, "borrow_packs": N}); label(ws, 4, "days_left", col=12); label(ws, 4, "gap_packs", col=13)
    for i in range(5, n + 1):
        formula(ws, f"L{i}", f"=F{i}/G{i}", P1); formula(ws, f"M{i}", f"=ROUNDUP(MAX(H{i}-L{i},0)*G{i},0)")
    ws = sheet("Forecast_40_Days", "Three plans, day by day", "Same demand, same stock. Blocked lots help nobody", 6); fw = dk("SELECT plan, day_no, empty_positions, unserved_usd, stock_usd FROM gold.ent_forward ORDER BY 1, 2"); table(ws, fw, 4, widths=[26, 9, 16, 15, 16], fmt={"unserved_usd": USD, "stock_usd": USD})
    from openpyxl.chart import LineChart, Reference
    ch = LineChart(); ch.title, ch.height, ch.width = "Empty shelves per day", 9, 19; ch.title.overlay = False; ch.legend.position = "b"; k = len(fw) // 3
    for i, (nme, col) in enumerate((("No plan", "C00000"), ("Inventory plan alone", "ED7D31"), ("Enterprise plan", "2E8B57"))):
        ch.add_data(Reference(ws, min_col=3, min_row=5 + i * k, max_row=4 + (i + 1) * k)); s = ch.series[-1]; s.tx = openpyxl.chart.series.SeriesLabel(v=nme); s.graphicalProperties.line.solidFill = col; s.smooth = False
    ch.set_categories(Reference(ws, min_col=2, min_row=5, max_row=4 + k)); ch.y_axis.delete = ch.x_axis.delete = False; ch.x_axis.title, ch.y_axis.title = "Day", "Empty shelves"; ch.x_axis.tickLblSkip = 5; ws.add_chart(ch, "H4")
    ws = sheet("Medicine_360", "Every medicine on one line", "Last 12 months, all warehouses", 21); table(ws, dk("SELECT * EXCLUDE (best_rank) FROM gold.ent_medicine_360 ORDER BY best_rank NULLS LAST, generic_name").round(1), 4, widths=[11, 24, 30] + [12] * 20)
    ws = sheet("Refreshes", "What each refresh changed", "R0 = history, R1 = Q1-2026, R2 = Q2-2026", 12); table(ws, dk("SELECT * FROM gold.ent_refresh_history ORDER BY 1"), 4, widths=[11, 13, 11, 15, 13, 14, 13, 17, 14, 14, 14, 16], fmt={k: N for k in ("blocked_packs", "transfer_packs", "new_order_packs")} | {k: USD for k in ("blocked_usd", "unserved_usd_day", "overstock_usd")})
    ws = sheet("Mart_Checks", "Do the marts agree with each other?", "EXPLAINED = known effect of the data, see the report"); r = dk("SELECT * FROM gold.ent_reconcile"); n = table(ws, r, 4, widths=[44, 46, 13, 13], fmt={"difference": N}); label(ws, n + 2, "Passed"); formula(ws, f"C{n + 2}", f'=COUNTIF(D5:D{n},"PASS")'); ws.conditional_formatting.add(f"D5:D{n}", CellIsRule(operator="equal", formula=['"PASS"'], fill=GREEN)); ws.conditional_formatting.add(f"D5:D{n}", CellIsRule(operator="equal", formula=['"EXPLAINED"'], fill=AMBER))
    ws = sheet("Pipeline", "Master workflow, sensors and retry policies", "Times of the last refresh", 12); img(ws, "ent_architecture.png", "A4", 1100); label(ws, 24, "How long the cross-mart sensors waited")
    w = pg("SELECT refresh_no, waiting_for mart, round(waited_sec / 60, 1)::float8 waited_minutes FROM (SELECT DISTINCT ON (refresh_no, waiting_for) * FROM ops.sensor_wait ORDER BY refresh_no, waiting_for, passed_at DESC) x ORDER BY 1, 3"); n = table(ws, w, 25, widths=[26, 24, 18, 22, 22, 60])
    label(ws, n + 2, "Retry policies"); table(ws, pd.DataFrame([["default", 2, "30 s, doubles", 30, "files, streams, generator"], ["warehouse", 4, "20 s, doubles", 20, "everything that writes to DuckDB (one writer at a time)"], ["live", 1, "15 s", 2, "runs every 2 minutes, the next run comes anyway"], ["master", 0, "-", 0, "the child DAGs retry themselves"]], columns=["Policy", "Retries", "First wait", "Time limit (min)", "Used for"]), n + 3)
    ws = sheet("Retries", "Every retry and failure", "The first try of build_constellation in refresh 1 fails on purpose, to test the policy"); table(ws, pg("SELECT to_char(happened_at, 'YYYY-MM-DD HH24:MI:SS') happened_at, dag_id, task_id, try_number, event, message FROM ops.task_event ORDER BY event_id"), 4, widths=[21, 34, 28, 12, 10, 70])
    ws = sheet("SLA", "The promises of the pipeline", "Column F is a live formula: change a limit in column D and see what happens"); s = pg("SELECT c.rule, p.why, c.actual_value::float8 actual, c.limit_value::float8 \"limit\", c.unit FROM ops.sla_check c JOIN ops.sla_policy p USING (rule) WHERE c.checked_at = (SELECT max(checked_at) FROM ops.sla_check) ORDER BY 1"); s["status"] = None; n = table(ws, s, 4, widths=[38, 74, 12, 12, 10, 12])
    for i in range(5, n + 1):
        ws[f"D{i}"].fill = INPUT; formula(ws, f"F{i}", f'=IF(C{i}="","NO DATA",IF(C{i}<=D{i},"OK","BROKEN"))')
    ws.conditional_formatting.add(f"F5:F{n}", CellIsRule(operator="equal", formula=['"OK"'], fill=GREEN)); ws.conditional_formatting.add(f"F5:F{n}", CellIsRule(operator="equal", formula=['"BROKEN"'], fill=RED))
    ws = sheet("Query_Speed", "Multi-fact queries, three ways", "Median time in milliseconds"); table(ws, pg("""SELECT widget question, percentile_cont(.5) WITHIN GROUP (ORDER BY duration_ms) FILTER (WHERE query_name = 'raw') every_fact_joined_ms, percentile_cont(.5) WITHIN GROUP (ORDER BY duration_ms) FILTER (WHERE query_name = 'agg') month_table_ms,
        percentile_cont(.5) WITHIN GROUP (ORDER BY duration_ms) FILTER (WHERE query_name = 'pg') postgres_copy_ms, count(*) measurements FROM ops.query_log WHERE widget LIKE 'ENT:%' AND status = 'SUCCESS' AND run_id = (SELECT max(run_id) FROM ops.query_log WHERE widget LIKE 'ENT:%') GROUP BY 1 ORDER BY 1"""), 4, widths=[58, 24, 18, 20, 16], fmt={k: "0.0" for k in ("every_fact_joined_ms", "month_table_ms", "postgres_copy_ms")})
    ws = sheet("Live_Events", "The 24/7 simulation", "Events per area and type since the last refresh"); table(ws, pg("SELECT domain area, event_type, count(*) events, sum(qty_packs) packs, round(avg(extract(epoch FROM committed_at - created_at) * 1000))::float8 avg_delay_ms, to_char(min(sim_ts), 'YYYY-MM-DD') first_simulated_day, to_char(max(sim_ts), 'YYYY-MM-DD') last_simulated_day FROM ops.live_event WHERE session_no = (SELECT max(session_no) FROM ops.live_event) GROUP BY 1, 2 ORDER BY 1, 2"), 4, widths=[18, 26, 12, 14, 14, 20, 20], fmt={"events": N, "packs": N})
    ws = sheet("Dashboards", "The two dashboards of Phase 4 (real screenshots)", "Left: 20, inventory. Right: 21, data platform", 24); img(ws, "gf_ent_360.png", "A4", 900); img(ws, "gf_ent_de.png", "P4", 900)
    ws = sheet("Assumptions", "Assumptions and limits", "What we assumed, and why"); from build_phase4_report import ASSUMPTIONS; table(ws, pd.DataFrame(ASSUMPTIONS[1:], columns=ASSUMPTIONS[0]), 3, widths=[52, 62, 62])
    rm = wb.create_sheet("ReadMe", 0); title(rm, "Phase.4.Bonus.Excel - Enterprise Fact Constellation", width=3); rm["A2"] = "Start with the sheet Story. Bold cells are live formulas, blue cells can be changed. Click a name to jump to the sheet."; table(rm, pd.DataFrame([[i, a, b] for i, (a, b) in enumerate(toc, 1)], columns=["No", "Sheet", "What it shows"]), 4, widths=[6, 24, 96])
    for i, (a, _) in enumerate(toc, 5):
        c = rm.cell(i, 2); c.hyperlink = f"#'{a}'!A1"; c.font = Font(name="Calibri", color="0563C1", underline="single")
    for ws in wb:
        if ws.freeze_panes and int("".join(x for x in ws.freeze_panes if x.isdigit())) > 8:
            ws.freeze_panes = None
        ws.sheet_view.showGridLines = False
    wb.save(ROOT / "docs" / "Phase.4.Bonus.Excel.xlsx"); print("Excel", len(wb.sheetnames), "sheets")


if __name__ == "__main__":
    main()
