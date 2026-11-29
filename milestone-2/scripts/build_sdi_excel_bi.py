"""Builds docs/SDI.Excel.BI.xlsx = SDI.Excel.xlsx (23 design + DE sheets) + the BI-layer sheets:
problem -> question -> dashboard traceability, dashboard design, gold tables, KPI results (live formulas),
the data behind every BI panel (with native Excel charts), the shortage watchlist, refresh evidence after
refresh 0/1/2, insights & actions, and the demo runbook.  Run after the pipeline (needs Postgres + DuckDB)."""
import json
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

from xl_style import BORDER, F, HEAD_FILL, SUB_FILL, WRAP, label, table, title

ROOT = Path(__file__).resolve().parents[1]
SNAP = ROOT / "docs" / "bi_snapshots"
IMG = ROOT / "docs" / "img"
PG = psycopg2.connect("host=/tmp dbname=pharma_dwh user=postgres")
AF = psycopg2.connect("host=/tmp dbname=airflow user=postgres")
DK = duckdb.connect(str(ROOT / "warehouse" / "sdi_mart.duckdb"), read_only=True)
BI_TAB = "1BAF7A"
RED_FILL = PatternFill("solid", fgColor="F8CBAD")
AMBER_FILL = PatternFill("solid", fgColor="FFE699")
GREEN_FILL = PatternFill("solid", fgColor="C6EFCE")


def pgq(sql, con=PG):
    return pd.read_sql(sql, con)


def snap(n, t):
    return pd.read_csv(SNAP / f"R{n}" / f"{t}.csv")


def num(df):
    for c in df.columns:
        if df[c].dtype == object:
            try:
                df[c] = pd.to_numeric(df[c])
            except (ValueError, TypeError):
                pass
    return df


def chart_common(ch, t, xt=None, yt=None):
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
    ch.width, ch.height = 22, 9
    return ch


def put_img(ws, name, anchor, w):
    img = XLImage(str(IMG / name))
    img.height = int(w * img.height / img.width)
    img.width = w
    ws.add_image(img, anchor)


def para(ws, r, text, cols=10, h=30, bold=False):
    c = ws.cell(r, 1, text)
    c.alignment = WRAP
    c.font = Font(name=F, size=10, bold=bold)
    ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=cols)
    ws.row_dimensions[r].height = h


wb = openpyxl.load_workbook(ROOT / "docs" / "SDI.Excel.xlsx")
k = pgq("SELECT * FROM mart_serving.agg_kpi_snapshot").iloc[0]
new = []

# =================================================================== BI.ReadMe
ws = wb.create_sheet("BI.ReadMe"); new.append(ws.title)
title(ws, "SDI BI layer (Milestone 2) - how to read this workbook",
      f"Data as of {k.data_as_of} after 3 automated refreshes (R0 history 2023-25, R1 Q1-2026, R2 Q2-2026). All numbers are pulled from the "
      "warehouse by scripts/build_sdi_excel_bi.py; KPI ratios are live Excel formulas over the additive measures.", 6)
rows = [
    ("1-23 (grey/green tabs)", "Phase-1 design and data-engineering evidence: template steps 1-6, bus matrix, profiling, DQ, lineage, SCD history, DAGs, DE metrics, KPI dictionary, queries, assumptions."),
    ("BI.Problem.Solution", "The SDI problem broken into business questions, and for each: the dashboard panel that answers it, the KPI, the answer found in the data and the decision it enables."),
    ("BI.Traceability", "Stakeholder -> question -> dashboard -> panel -> KPI -> gold table -> fact/dimension -> source file."),
    ("BI.Dashboard.Design", "Every BI panel (4 Grafana dashboards, 57 panels): visual, why that visual, filters, SQL."),
    ("BI.Gold.Tables", "The 15 pre-aggregated gold tables behind the BI layer: grain, source, rows, rebuild method, consumers."),
    ("BI.KPI.Results", "Headline KPIs recomputed with Excel formulas from additive sums (change the inputs and the KPIs recalculate)."),
    ("A.* sheets", "Dashboard A data: monthly forecast vs actual, hospital scorecard, unfulfilled demand, shortage watchlist (with native charts)."),
    ("B.* sheets", "Dashboard B data: channel x quarter revenue & margin, promotions, regions (with native charts)."),
    ("C.* sheets", "Dashboard C data: 90-day velocity of all 64 medicines, therapeutic-class summary (with native charts)."),
    ("Refresh.Evidence", "The same KPIs, watchlist and fast movers after refresh 0, 1 and 2, the Airflow run log, and dashboard images per refresh - proof the DWH and BI refresh with new data."),
    ("BI.Insights.Actions", "What management should do, quantified, and which dashboard tile to monitor."),
    ("BI.Demo.Runbook", "Step-by-step script of the 5-minute demo showing two refreshes."),
    ("Colour key", "Blue tabs = Phase-1 DE evidence · green tabs = BI layer · blue font = input data from the warehouse · black = formulas · red/amber/green fills = risk levels."),
]
table(ws, pd.DataFrame(rows, columns=["Sheet", "What it contains"]), 4, [26, 130])
ws.freeze_panes = None

# =================================================================== BI.Problem.Solution
ws = wb.create_sheet("BI.Problem.Solution"); new.append(ws.title)
title(ws, "How the SDI BI dashboards solve the Sales & Demand Intelligence problem",
      "SDI problem: sales (pharmacy POS / e-commerce) and hospital demand & stock live in separate systems at different grains, so management cannot see in one place "
      "whether demand is being met, where revenue and margin come from, and which medicines need more or less stock. The mart conforms them on Medicine / Pharmacy / Date; the BI layer turns that into the answers below.", 8)
wl = pgq("SELECT * FROM mart_serving.agg_shortage_watchlist")
sema = wl[wl.medicine_id == "MED009"].iloc[0]
crit = wl[wl.risk_level.str.startswith("1")]
ch = pgq("SELECT channel_group, sum(net_sales_usd) n, sum(gross_margin_usd) g FROM mart_serving.agg_channel_summary WHERE year=2025 GROUP BY 1").set_index("channel_group")
sh = (100 * ch.n / ch.n.sum()).round(1)
gm = (100 * ch.g / ch.n).round(2)
pr = pgq("SELECT promotion_code, 100*sum(gross_margin_usd)/sum(net_sales_usd) gm FROM mart_serving.agg_promotion_effect GROUP BY 1").set_index("promotion_code").gm.round(1)
hs = pgq("SELECT hospital_name, sum(unfulfilled_packs) u FROM mart_serving.agg_hospital_scorecard GROUP BY 1 ORDER BY 2 DESC")
dis = pgq("SELECT disease_category, sum(unfulfilled_packs) u FROM mart_serving.agg_hospital_monthly GROUP BY 1 ORDER BY 2 DESC")
vel = pgq("SELECT * FROM mart_serving.agg_medicine_velocity ORDER BY velocity_rank")
cold = vel[vel.is_cold_chain]
ecom = pgq("SELECT year, sum(net_sales_usd) n FROM mart_serving.agg_channel_summary WHERE channel_group='E-commerce' GROUP BY 1").set_index("year").n
ps = [
    ["A", "Are hospitals forecasting demand accurately?", "6 · A: forecast vs actual line, actual/forecast ratio, scorecard",
     "Forecast accuracy (1-WMAPE), actual/forecast, bias", f"Yes overall: accuracy {k.forecast_accuracy_pct}%, actual/forecast 1.011 - forecasts are slightly low (consumption 1.1 % above forecast) every year.",
     "Add a ~1 % upward bias correction to the hospital forecast model; monitor ratio monthly."],
    ["A", "Where is hospital demand not being met?", "6 · A: unfulfilled by hospital / disease / medicine, stockout days",
     "Unfulfilled packs, stockout days, fill rate", f"{int(k.unfulfilled_packs):,} packs unfulfilled in 42 months, concentrated: {hs.hospital_name[0]} {int(hs.u[0]):,} packs ({100 * hs.u[0] / hs.u.sum():.0f} %); "
     f"{dis.disease_category[0]} {int(dis.u[0]):,} ({100 * dis.u[0] / dis.u.sum():.0f} %); 4 community/specialty hospitals have none.",
     "Raise safety stock for pain & inflammatory medicines at the 4 academic medical centres first."],
    ["A", "Which medicines will run short next?", "5 · Overview + 6 · A: shortage watchlist",
     "Months of cover, cover 6 months ago, 3-month actual/forecast", f"{len(crit)} medicines below 1 month of cover (critical) e.g. {', '.join(crit.sort_values('months_of_cover').generic_name.head(3))}; "
     f"Semaglutide demand {sema.actual_to_forecast_3m:.2f}x forecast, cover {sema.months_of_cover_6m_ago:.1f} -> {sema.months_of_cover:.1f} months.",
     "Expedite Semaglutide (cold-chain) replenishment from SUP012 and allocate by hospital; reorder critical SKUs."],
    ["B", "Which channel earns our revenue, and is any channel diluting margin?", "7 · B: channel split, GM % by channel & year",
     "Revenue share %, gross margin %", f"2025: Retail {sh['Retail']} %, Hospital {sh['Hospital']} %, E-commerce {sh['E-commerce']} % of revenue; GM % identical ({gm.min()}-{gm.max()} %) across channels.",
     "Channel mix is margin-neutral, so grow volume where growth is fastest without margin fear."],
    ["B", "Is e-commerce worth investing in?", "7 · B: net sales by year & channel, monthly trend",
     "E-commerce net sales growth", f"E-commerce grew ${ecom[2023] / 1e3:,.0f}K (2023) -> ${ecom[2025] / 1e3:,.0f}K (2025), +{100 * (ecom[2025] / ecom[2023] - 1):.0f} %, at the same margin.",
     "Fund e-commerce capacity (fulfilment, online promotions) - it is the fastest-growing channel."],
    ["B", "What do promotions cost us?", "7 · B: GM % by promotion code, promotion table",
     "GM % by promotion; promo GM penalty (pp)", f"Full-price sales earn {pr['No Promotion']} % GM vs ONLINE10 {pr['ONLINE10']} %, WELLNESS8 {pr['WELLNESS8']} %, LOYALTY5/SEASON5 {pr['LOYALTY5']} %; units per transaction do not rise with a promotion.",
     "Promotions give no measurable volume uplift: cap ONLINE10 or switch it to a 5 % code."],
    ["C", "Which medicines move fastest / slowest?", "8 · C: top-10 fast & slow movers (90 days), class velocity",
     "Units/day (pharmacy + hospital), velocity class", f"Fastest: {', '.join(vel.generic_name.head(3))}; slowest: {', '.join(vel.generic_name.tail(3))}. Fast movers are pain / cardiovascular generics with high hospital use.",
     "Keep fast movers on short review cycles and high safety stock; review slow movers for overstock."],
    ["C", "Where do the cold-chain medicines sit?", "8 · C: cold-chain velocity panel",
     "Velocity rank of cold-chain SKUs", f"Cold-chain SKUs rank {', '.join('#' + str(int(r)) for r in cold.velocity_rank)} of 64 - mid-to-slow movers.",
     "Size cold-chain stock to slow, lumpy demand (expiry risk) - handed to the Phase-2 inventory mart."],
    ["All", "Is the BI current - did the last refresh land?", "5 · Overview: refresh history table, data-as-of tile",
     "Data as of, rows per refresh", f"3 refreshes: data to {k.data_as_of}; {int(k.fact_sales_rows):,} sales and {int(k.fact_demand_rows):,} demand facts; history kept.",
     "Management trusts one current number instead of three siloed reports."],
]
table(ws, pd.DataFrame(ps, columns=["Dash", "Business question", "Answered by (dashboard · panel)", "KPI", "What the data says (run of record)", "Decision it enables"]),
      4, [7, 34, 36, 30, 70, 46])

# =================================================================== BI.Traceability
ws = wb.create_sheet("BI.Traceability"); new.append(ws.title)
title(ws, "Requirements traceability: stakeholder -> question -> dashboard -> KPI -> gold table -> warehouse -> source", None, 8)
tr = [
    ["COO / Supply chain", "Forecast accuracy by hospital", "6 · A", "Forecast accuracy, bias", "agg_hospital_scorecard", "FactHospitalDemand × DimHospital × DimDate", "06_hospital_demand"],
    ["Hospital pharmacy directors", "Unfulfilled demand & stockouts", "6 · A", "Unfulfilled packs, stockout days", "agg_hospital_monthly, agg_unfulfilled_by_medicine", "FactHospitalDemand × DimMedicine", "06"],
    ["Demand planning", "Shortage early warning", "5 · Overview, 6 · A", "Months of cover, actual/forecast 3m", "agg_shortage_watchlist", "FactHospitalDemand (semi-additive stock)", "06"],
    ["Demand planning", "Hospital demand by disease", "6 · A", "Actual/forecast by disease", "agg_demand_matrix", "FactHospitalDemand × DimMedicine.DiseaseCategory", "06 + 01"],
    ["CFO", "Revenue & margin by channel", "7 · B", "Revenue share, GM %", "agg_channel_summary, mv_channel_quarter", "FactPharmacySales × DimSalesProfile × DimPharmacy", "05"],
    ["CCO / e-commerce", "Channel growth trend", "7 · B", "Monthly net sales by channel", "mv_monthly_trend", "FactPharmacySales × DimDate", "05"],
    ["Marketing", "Promotion effectiveness", "7 · B", "GM % by promotion, units/txn", "agg_promotion_effect", "FactPharmacySales × DimSalesProfile (junk)", "05"],
    ["Regional managers", "Sales by region", "7 · B", "Net sales by region & channel", "agg_region_sales", "FactPharmacySales × DimPharmacy (SCD2 geography)", "05"],
    ["Product / brand managers", "Fast vs slow movers", "8 · C", "Units/day 90d, velocity class", "agg_medicine_velocity", "Both facts drill-across on DimMedicine", "05 + 06 + 01"],
    ["Product / brand managers", "Class performance", "8 · C", "Units/day by class", "agg_class_velocity", "DimMedicine.TherapeuticClass", "01"],
    ["Cold-chain / quality", "Cold-chain demand profile", "8 · C", "Velocity rank of cold-chain SKUs", "agg_medicine_velocity", "DimMedicine.IsColdChain", "01"],
    ["C-suite", "One-page status & data freshness", "5 · Overview", "KPI tiles, refresh history", "agg_kpi_snapshot, agg_refresh_history", "meta.etl_batch + both facts", "all"],
    ["C-suite", "Sales vs hospital demand together", "5 · Overview (drill-across)", "Pharmacy units vs hospital consumption", "agg_sales_vs_demand", "Drill-across on conformed DimMedicine × month", "05 + 06"],
]
table(ws, pd.DataFrame(tr, columns=["Stakeholder", "Need / question", "Dashboard", "KPI(s)", "Gold / serving table", "Warehouse objects", "Source file(s)"]),
      3, [26, 34, 20, 34, 42, 46, 16])

# =================================================================== BI.Dashboard.Design
ws = wb.create_sheet("BI.Dashboard.Design"); new.append(ws.title)
title(ws, "BI dashboard design - every panel of the 4 SDI BI dashboards (Grafana JSON provisioned from scripts/build_bi_dashboards.py)",
      "Design rules: KPI tiles on top (the answer), trend in the middle (the why), breakdown tables at the bottom (the where). Variables $year / $disease filter every panel; dashboards are linked; auto-refresh 10 s so a pipeline refresh appears live.", 8)
WHY = {"stat": "single headline number - fastest to read", "timeseries": "change over time / trend after each refresh",
       "barchart": "compare magnitude across categories", "piechart": "part-of-whole share (3 slices only)",
       "table": "exact values, drill-down and ranking"}
rows = []
for f in sorted((ROOT / "grafana" / "dashboards").glob("0[5-8]_*.json")):
    d = json.loads(f.read_text())
    filt = ", ".join("$" + v["name"] for v in d.get("templating", {}).get("list", [])) or "none"
    for p in d["panels"]:
        rows.append([d["title"].replace("SDI | ", ""), p["id"], p["title"], p["type"], WHY.get(p["type"], ""),
                     filt if "$" in p["targets"][0]["rawSql"] else "none", p["targets"][0]["rawSql"]])
table(ws, pd.DataFrame(rows, columns=["Dashboard", "#", "Panel", "Visual", "Why this visual", "Filters", "SQL (serving layer)"]),
      4, [40, 5, 58, 12, 34, 16, 110])

# =================================================================== BI.Gold.Tables
ws = wb.create_sheet("BI.Gold.Tables"); new.append(ws.title)
title(ws, "Gold (pre-aggregated) tables feeding the BI layer - rebuilt by sdi_03_transform_load after every refresh, published to Postgres mart_serving", None, 7)
GOLD = {
    "agg_sales_monthly": ("month × medicine × channel group × region", "FactPharmacySales + 4 dims", "B, C, overview"),
    "agg_channel_summary": ("year × quarter × channel group", "agg_sales_monthly", "B"),
    "agg_hospital_monthly": ("month × hospital × medicine", "FactHospitalDemand + 3 dims", "A"),
    "agg_forecast_accuracy": ("month", "agg_hospital_monthly", "A, overview"),
    "agg_unfulfilled_by_medicine": ("year × quarter × medicine", "agg_hospital_monthly", "A"),
    "agg_medicine_velocity": ("medicine (90-day window)", "both facts (drill-across)", "C"),
    "agg_sales_vs_demand": ("month × medicine", "both facts (full outer join)", "overview"),
    "agg_kpi_snapshot": ("1 row", "everything", "overview tiles"),
    "agg_hospital_scorecard": ("hospital × year", "agg_hospital_monthly", "A"),
    "agg_demand_matrix": ("hospital × disease × year", "agg_hospital_monthly", "A"),
    "agg_shortage_watchlist": ("medicine (latest 3 months)", "agg_hospital_monthly", "A, overview"),
    "agg_promotion_effect": ("year × channel × promotion", "vw_sales_enriched", "B"),
    "agg_region_sales": ("year × region × state × channel", "vw_sales_enriched", "B"),
    "agg_class_velocity": ("therapeutic class", "agg_medicine_velocity", "C"),
    "agg_refresh_history": ("refresh", "meta.etl_batch + both facts (cumulative window)", "overview, refresh evidence"),
}
gr = []
for t, (grain, src, used) in GOLD.items():
    n = DK.execute(f"SELECT count(*) FROM gold.{t}").fetchone()[0]
    cols = [c[0] for c in DK.execute(f"DESCRIBE gold.{t}").fetchall()]
    gr.append([t, grain, src, n, "CREATE OR REPLACE TABLE … AS SELECT (full rebuild, < 2 s)", used, ", ".join(cols)])
gr += [["mv_channel_quarter (Postgres MV)", "year × quarter × channel", "agg_channel_summary", None, "REFRESH MATERIALIZED VIEW", "B", ""],
       ["mv_forecast_vs_actual_hospital (MV)", "hospital × year", "agg_hospital_monthly", None, "REFRESH MATERIALIZED VIEW", "A", ""],
       ["mv_monthly_trend (MV)", "month × channel", "agg_sales_monthly", None, "REFRESH MATERIALIZED VIEW", "B, overview", ""]]
last = table(ws, pd.DataFrame(gr, columns=["Table", "Grain", "Built from", "Rows (run of record)", "Refresh method", "Used by dashboard", "Columns"]),
             3, [34, 34, 34, 14, 40, 18, 120], fmt={"Rows (run of record)": "#,##0"})

# =================================================================== BI.KPI.Results (formulas)
ws = wb.create_sheet("BI.KPI.Results"); new.append(ws.title)
title(ws, "Headline BI KPIs - inputs are additive sums from the warehouse (blue); KPIs are Excel formulas (black)",
      "Non-additive KPIs (ratios) must be computed from additive sums, never averaged - which is exactly what these formulas do.", 5)
s = pgq("""SELECT sum(net_sales_usd) net, sum(gross_sales_usd) gross, sum(discount_usd) disc, sum(cogs_usd) cogs, sum(gross_margin_usd) gm,
           sum(units_sold) units, sum(units_returned) ret, sum(transactions) txn, sum(streamed_transactions) streamed FROM mart_serving.agg_sales_monthly""").iloc[0]
h = pgq("""SELECT sum(forecast_packs) f, sum(consumed_packs) c, sum(abs_error_packs) ae, sum(signed_error_packs) se, sum(requested_packs) rq,
           sum(approved_packs) ap, sum(received_packs) rc, sum(emergency_packs) em, sum(dispensed_packs) dp, sum(unfulfilled_packs) uf,
           sum(stockout_days) so, sum(wastage_packs) w FROM mart_serving.agg_hospital_monthly""").iloc[0]
inputs = [("Net sales (USD)", s.net, "$#,##0"), ("Gross sales (USD)", s.gross, "$#,##0"), ("Discount (USD)", s.disc, "$#,##0"),
          ("COGS (USD)", s.cogs, "$#,##0"), ("Gross margin (USD)", s.gm, "$#,##0"), ("Units sold", s.units, "#,##0"),
          ("Units returned", s.ret, "#,##0"), ("Transactions", s.txn, "#,##0"), ("Streamed transactions", s.streamed, "#,##0"),
          ("Hospital forecast (packs)", h.f, "#,##0"), ("Hospital consumption (packs)", h.c, "#,##0"), ("Σ |forecast - consumed|", h.ae, "#,##0"),
          ("Σ (forecast - consumed)", h.se, "#,##0"), ("Requested (packs)", h.rq, "#,##0"), ("Approved (packs)", h.ap, "#,##0"),
          ("Received (packs)", h.rc, "#,##0"), ("Emergency requested (packs)", h.em, "#,##0"), ("Dispensed (packs)", h.dp, "#,##0"),
          ("Unfulfilled (packs)", h.uf, "#,##0"), ("Stockout days", h.so, "#,##0"), ("Wastage (packs)", h.w, "#,##0")]
label(ws, 4, "Inputs (from mart_serving, data as of " + str(k.data_as_of) + ")", fill=SUB_FILL)
ref = {}
for i, (n, v, f) in enumerate(inputs, 5):
    ws.cell(i, 1, n).font = Font(name=F)
    c = ws.cell(i, 2, float(v)); c.number_format = f; c.font = Font(name=F, color="0000FF"); c.border = BORDER
    ref[n] = f"B{i}"
r = 5 + len(inputs) + 1
label(ws, r, "KPIs (formulas)", fill=SUB_FILL)
R = ref
kpis = [("Gross margin %", f"={R['Gross margin (USD)']}/{R['Net sales (USD)']}", "0.00%", "ΣGM ÷ ΣNet"),
        ("Discount rate %", f"={R['Discount (USD)']}/{R['Gross sales (USD)']}", "0.00%", "ΣDiscount ÷ ΣGross"),
        ("Average basket (USD)", f"={R['Net sales (USD)']}/{R['Transactions']}", "$0.00", "ΣNet ÷ Σtransactions"),
        ("Average selling price per pack (USD)", f"={R['Net sales (USD)']}/{R['Units sold']}", "$0.00", "ΣNet ÷ Σunits"),
        ("Return rate %", f"={R['Units returned']}/{R['Units sold']}", "0.00%", "Σreturned ÷ Σsold"),
        ("Share of transactions ingested by streaming", f"={R['Streamed transactions']}/{R['Transactions']}", "0.00%", "Σstreamed ÷ Σtxn"),
        ("Forecast accuracy (1 - WMAPE)", f"=1-{R['Σ |forecast - consumed|']}/{R['Hospital consumption (packs)']}", "0.00%", "1 - Σ|err| ÷ Σconsumed"),
        ("Forecast bias %", f"={R['Σ (forecast - consumed)']}/{R['Hospital consumption (packs)']}", "0.00%", "Σ(F-C) ÷ ΣC (negative = under-forecast)"),
        ("Actual / forecast ratio", f"={R['Hospital consumption (packs)']}/{R['Hospital forecast (packs)']}", "0.000", "ΣC ÷ ΣF"),
        ("Approval rate %", f"={R['Approved (packs)']}/{R['Requested (packs)']}", "0.00%", "Σapproved ÷ Σrequested"),
        ("Fill rate %", f"={R['Received (packs)']}/{R['Requested (packs)']}", "0.00%", "Σreceived ÷ Σrequested"),
        ("Emergency request ratio %", f"={R['Emergency requested (packs)']}/{R['Requested (packs)']}", "0.00%", "Σemergency ÷ Σrequested"),
        ("Service level %", f"={R['Dispensed (packs)']}/({R['Dispensed (packs)']}+{R['Unfulfilled (packs)']})", "0.000%", "Σdispensed ÷ (Σdispensed + Σunfulfilled)"),
        ("Unfulfilled per 10,000 packs consumed", f"={R['Unfulfilled (packs)']}/{R['Hospital consumption (packs)']}*10000", "0.00", "Σunfulfilled ÷ ΣC × 10k"),
        ("Wastage rate %", f"={R['Wastage (packs)']}/{R['Received (packs)']}", "0.000%", "Σwastage ÷ Σreceived")]
for i, (n, f, nf, d) in enumerate(kpis, r + 1):
    ws.cell(i, 1, n).font = Font(name=F, bold=True)
    c = ws.cell(i, 2, f); c.number_format = nf; c.font = Font(name=F, bold=True); c.border = BORDER
    ws.cell(i, 3, d).font = Font(name=F, italic=True, color="595959")
ws.column_dimensions["A"].width = 44; ws.column_dimensions["B"].width = 18; ws.column_dimensions["C"].width = 46

# =================================================================== A.Forecast.Monthly (+ line chart)
ws = wb.create_sheet("A.Forecast.Monthly"); new.append(ws.title)
title(ws, "Dashboard A - monthly hospital forecast vs actual consumption (all hospitals)", "Ratio, accuracy and fill rate are formulas over the monthly sums.", 10)
fa = pgq("""SELECT to_char(month_start_date,'YYYY-MM') AS month, sum(forecast_packs) forecast, sum(consumed_packs) consumed,
            sum(abs_error_packs) abs_error, sum(requested_packs) requested, sum(received_packs) received,
            sum(unfulfilled_packs) unfulfilled, sum(stockout_days) stockout_days FROM mart_serving.agg_hospital_monthly GROUP BY 1 ORDER BY 1""")
last = table(ws, num(fa), 4, [10, 13, 13, 12, 13, 13, 12, 13, 14, 14, 12], fmt={c: "#,##0" for c in fa.columns[1:]})
for j, hname in [(9, "Actual / forecast"), (10, "Accuracy (1-APE)"), (11, "Fill rate")]:
    ws.cell(4, j, hname).font = Font(name=F, bold=True); ws.cell(4, j).fill = HEAD_FILL; ws.cell(4, j).border = BORDER
for i in range(5, last + 1):
    ws.cell(i, 9, f"=C{i}/B{i}").number_format = "0.000"
    ws.cell(i, 10, f"=1-D{i}/C{i}").number_format = "0.0%"
    ws.cell(i, 11, f"=F{i}/E{i}").number_format = "0.0%"
ws.cell(last + 1, 1, "Total").font = Font(name=F, bold=True)
for col in "BCDEFGH":
    ws[f"{col}{last + 1}"] = f"=SUM({col}5:{col}{last})"; ws[f"{col}{last + 1}"].number_format = "#,##0"
ws[f"I{last + 1}"] = f"=C{last + 1}/B{last + 1}"; ws[f"I{last + 1}"].number_format = "0.000"
ws[f"J{last + 1}"] = f"=1-D{last + 1}/C{last + 1}"; ws[f"J{last + 1}"].number_format = "0.00%"
ws[f"K{last + 1}"] = f"=F{last + 1}/E{last + 1}"; ws[f"K{last + 1}"].number_format = "0.00%"
lc = chart_common(LineChart(), "Forecast vs actual consumption (packs / month)", None, "packs")
lc.add_data(Reference(ws, min_col=2, max_col=3, min_row=4, max_row=last), titles_from_data=True)
lc.set_categories(Reference(ws, min_col=1, min_row=5, max_row=last))
ws.add_chart(lc, "M4")
bc = chart_common(BarChart(), "Unfulfilled demand (packs) per month", None, "packs")
bc.add_data(Reference(ws, min_col=7, min_row=4, max_row=last), titles_from_data=True)
bc.set_categories(Reference(ws, min_col=1, min_row=5, max_row=last))
ws.add_chart(bc, "M24")

# =================================================================== A.Hospital.Scorecard
ws = wb.create_sheet("A.Hospital.Scorecard"); new.append(ws.title)
title(ws, "Dashboard A - hospital scorecard (hospital × year) with colour scales", None, 14)
sc = pgq("""SELECT hospital_name, hospital_type, region, year, forecast_packs, consumed_packs, actual_to_forecast_ratio, forecast_accuracy_pct,
            forecast_bias_pct, fill_rate_pct, emergency_request_pct, wastage_pct, unfulfilled_packs, stockout_days
            FROM mart_serving.agg_hospital_scorecard ORDER BY hospital_name, year""")
last = table(ws, num(sc), 3, [32, 24, 12, 7, 13, 13, 11, 11, 11, 10, 11, 10, 12, 10], fmt={"forecast_packs": "#,##0", "consumed_packs": "#,##0", "unfulfilled_packs": "#,##0"})
ws.conditional_formatting.add(f"M4:M{last}", ColorScaleRule(start_type="min", start_color="FFFFFF", end_type="max", end_color="F8696B"))
ws.conditional_formatting.add(f"H4:H{last}", ColorScaleRule(start_type="min", start_color="F8696B", mid_type="percentile", mid_value=50, mid_color="FFEB84", end_type="max", end_color="63BE7B"))
r = last + 2
label(ws, r, "Totals by hospital (all years) - formulas over the table above", fill=SUB_FILL)
hosp = sorted(sc.hospital_name.unique())
for j, hname in enumerate(["Hospital", "Forecast", "Consumed", "Actual/forecast", "Unfulfilled", "Stockout days"], 1):
    c = ws.cell(r + 1, j, hname); c.font = Font(name=F, bold=True); c.fill = HEAD_FILL; c.border = BORDER
for i, hname in enumerate(hosp, r + 2):
    ws.cell(i, 1, hname)
    ws.cell(i, 2, f'=SUMIFS($E$4:$E${last},$A$4:$A${last},A{i})').number_format = "#,##0"
    ws.cell(i, 3, f'=SUMIFS($F$4:$F${last},$A$4:$A${last},A{i})').number_format = "#,##0"
    ws.cell(i, 4, f"=C{i}/B{i}").number_format = "0.000"
    ws.cell(i, 5, f'=SUMIFS($M$4:$M${last},$A$4:$A${last},A{i})').number_format = "#,##0"
    ws.cell(i, 6, f'=SUMIFS($N$4:$N${last},$A$4:$A${last},A{i})')
end = r + 1 + len(hosp)
ws.conditional_formatting.add(f"E{r + 2}:E{end}", DataBarRule(start_type="min", end_type="max", color="E34948"))
bc = chart_common(BarChart(), "Unfulfilled demand by hospital (packs, 2023 - H1 2026)")
bc.type = "bar"
bc.add_data(Reference(ws, min_col=5, min_row=r + 1, max_row=end), titles_from_data=True)
bc.set_categories(Reference(ws, min_col=1, min_row=r + 2, max_row=end))
ws.add_chart(bc, f"H{r}")

# =================================================================== A.Unfulfilled.Demand
ws = wb.create_sheet("A.Unfulfilled.Demand"); new.append(ws.title)
title(ws, "Dashboard A - unfulfilled demand by quarter, disease category, hospital × disease, and medicine", None, 10)
uq = pgq("SELECT quarter_name, sum(unfulfilled_packs) unfulfilled_packs, sum(stockout_days) stockout_days FROM mart_serving.agg_hospital_monthly GROUP BY year, quarter_name ORDER BY year, quarter_name")
lq = table(ws, num(uq), 3, [34, 16, 14, 14, 14, 14, 14, 14, 14])
bc = chart_common(BarChart(), "Unfulfilled demand per quarter (packs)")
bc.add_data(Reference(ws, min_col=2, min_row=3, max_row=lq), titles_from_data=True)
bc.set_categories(Reference(ws, min_col=1, min_row=4, max_row=lq))
ws.add_chart(bc, "F3")
r = lq + 3
label(ws, r, "Hospital × disease category matrix (unfulfilled packs, all years)", fill=SUB_FILL)
dm = pgq("SELECT hospital_name, disease_category, sum(unfulfilled_packs) u FROM mart_serving.agg_demand_matrix GROUP BY 1,2")
pv = dm.pivot(index="hospital_name", columns="disease_category", values="u").fillna(0)
pv.columns = [c.replace(" Conditions", "").replace(" Disease", "") for c in pv.columns]
pv = pv.reset_index().rename(columns={"hospital_name": "Hospital"})
lm = table(ws, pv, r + 1)
ws.conditional_formatting.add(f"B{r + 2}:{get_column_letter(pv.shape[1])}{lm}", ColorScaleRule(start_type="min", start_color="FFFFFF", end_type="max", end_color="F8696B"))
r = lm + 3
label(ws, r, "Medicines with unfulfilled demand (all years)", fill=SUB_FILL)
um = pgq("""SELECT generic_name, therapeutic_class, disease_category, CASE WHEN bool_or(is_cold_chain) THEN 'Cold chain' ELSE 'Ambient' END storage,
            sum(unfulfilled_packs) unfulfilled_packs, sum(stockout_days) stockout_days, max(hospitals_affected) max_hospitals_in_a_quarter,
            round(sum(consumed_packs)/sum(forecast_packs),3) actual_to_forecast FROM mart_serving.agg_unfulfilled_by_medicine
            GROUP BY 1,2,3 HAVING sum(unfulfilled_packs) > 0 ORDER BY 5 DESC""")
table(ws, num(um), r + 1)
ws.freeze_panes = None

# =================================================================== A.Shortage.Watchlist
ws = wb.create_sheet("A.Shortage.Watchlist"); new.append(ws.title)
title(ws, "Shortage watchlist (latest 3 months) - months of cover = closing stock ÷ latest-month consumption",
      "Rules: 1 Critical = cover < 1 month · 2 Watch = 3-month demand > 115 % of forecast OR cover fell > 30 % in 6 months · 3 = any unfulfilled demand in the last 3 months · 4 OK. "
      "Cover is recomputed here with a formula; risk fills are conditional formats.", 14)
w = pgq("""SELECT risk_level, medicine_id, generic_name, therapeutic_class, disease_category, CASE WHEN is_cold_chain THEN 'Cold chain' ELSE 'Ambient' END storage,
           to_char(latest_month,'YYYY-MM') latest_month, closing_stock_packs, consumed_latest_month, months_of_cover_6m_ago, consumed_3m, forecast_3m,
           unfulfilled_3m FROM mart_serving.agg_shortage_watchlist ORDER BY risk_level, months_of_cover""")
last = table(ws, num(w), 4, [40, 10, 22, 26, 30, 11, 10, 12, 12, 12, 12, 12, 11, 12, 14],
             fmt={"closing_stock_packs": "#,##0", "consumed_latest_month": "#,##0", "consumed_3m": "#,##0", "forecast_3m": "#,##0"})
for j, hname in [(14, "Months of cover"), (15, "Actual/forecast 3m")]:
    c = ws.cell(4, j, hname); c.font = Font(name=F, bold=True); c.fill = HEAD_FILL; c.border = BORDER
for i in range(5, last + 1):
    ws.cell(i, 14, f"=H{i}/I{i}").number_format = "0.00"
    ws.cell(i, 15, f"=K{i}/L{i}").number_format = "0.000"
ws.conditional_formatting.add(f"A5:A{last}", FormulaRule(formula=['LEFT($A5,1)="1"'], fill=RED_FILL))
ws.conditional_formatting.add(f"A5:A{last}", FormulaRule(formula=['LEFT($A5,1)="2"'], fill=AMBER_FILL))
ws.conditional_formatting.add(f"A5:A{last}", FormulaRule(formula=['LEFT($A5,1)="4"'], fill=GREEN_FILL))
ws.conditional_formatting.add(f"N5:N{last}", CellIsRule(operator="lessThan", formula=["1"], fill=RED_FILL))
ws.conditional_formatting.add(f"O5:O{last}", CellIsRule(operator="greaterThan", formula=["1.15"], fill=AMBER_FILL))
r = last + 2
label(ws, r, "Count by risk level", fill=SUB_FILL)
for i, lv in enumerate(["1 Critical (<1 month cover)", "2 Watch (demand over forecast / cover falling)", "3 Unfulfilled demand in last 3 months", "4 OK"], r + 1):
    ws.cell(i, 1, lv); ws.cell(i, 2, f'=COUNTIF($A$5:$A${last},A{i})')
ws.freeze_panes = "D5"

# =================================================================== B.Channel.Quarter
ws = wb.create_sheet("B.Channel.Quarter"); new.append(ws.title)
title(ws, "Dashboard B - channel revenue split & gross margin by quarter (Retail vs Hospital vs E-commerce)", "Share and GM % are formulas.", 12)
cq = pgq("""SELECT year, quarter_name, channel_group, net_sales_usd, gross_margin_usd, units_sold, transactions, discount_usd
            FROM mart_serving.agg_channel_summary ORDER BY year, quarter_name, channel_group""")
last = table(ws, num(cq), 3, [7, 10, 13, 14, 14, 11, 12, 12, 12, 12, 12], fmt={"net_sales_usd": "$#,##0", "gross_margin_usd": "$#,##0", "discount_usd": "$#,##0", "units_sold": "#,##0", "transactions": "#,##0"})
for j, hname in [(9, "GM %"), (10, "Revenue share in quarter"), (11, "Avg basket")]:
    c = ws.cell(3, j, hname); c.font = Font(name=F, bold=True); c.fill = HEAD_FILL; c.border = BORDER
for i in range(4, last + 1):
    ws.cell(i, 9, f"=E{i}/D{i}").number_format = "0.00%"
    ws.cell(i, 10, f"=D{i}/SUMIFS($D$4:$D${last},$B$4:$B${last},B{i})").number_format = "0.0%"
    ws.cell(i, 11, f"=D{i}/G{i}").number_format = "$0.00"
r = last + 2
label(ws, r, "Net sales by year × channel (formulas) - chart data", fill=SUB_FILL)
hdr = ["Year", "Retail", "Hospital", "E-commerce", "Total", "Retail GM %", "Hospital GM %", "E-commerce GM %", "E-com growth YoY"]
for j, hname in enumerate(hdr, 1):
    c = ws.cell(r + 1, j, hname); c.font = Font(name=F, bold=True); c.fill = HEAD_FILL; c.border = BORDER
for i, y in enumerate([2023, 2024, 2025, 2026], r + 2):
    ws.cell(i, 1, str(y))
    for j, chn in enumerate(["Retail", "Hospital", "E-commerce"], 2):
        ws.cell(i, j, f'=SUMIFS($D$4:$D${last},$A$4:$A${last},{y},$C$4:$C${last},"{chn}")').number_format = "$#,##0"
        ws.cell(i, j + 4, f'=SUMIFS($E$4:$E${last},$A$4:$A${last},{y},$C$4:$C${last},"{chn}")/{get_column_letter(j)}{i}').number_format = "0.00%"
    ws.cell(i, 5, f"=SUM(B{i}:D{i})").number_format = "$#,##0"
    ws.cell(i, 9, "" if y == 2023 else (f"=D{i}/D{i - 1}-1" if y < 2026 else "H1 only")).number_format = "0.0%"
yr_end = r + 5
bc = chart_common(BarChart(), "Net sales by year and channel (USD; 2026 = H1)")
bc.grouping = "stacked"; bc.overlap = 100
bc.add_data(Reference(ws, min_col=2, max_col=4, min_row=r + 1, max_row=yr_end), titles_from_data=True)
bc.set_categories(Reference(ws, min_col=1, min_row=r + 2, max_row=yr_end))
ws.add_chart(bc, "M3")
lc2 = chart_common(BarChart(), "Gross margin % by channel and year")
lc2.add_data(Reference(ws, min_col=6, max_col=8, min_row=r + 1, max_row=yr_end), titles_from_data=True)
lc2.set_categories(Reference(ws, min_col=1, min_row=r + 2, max_row=yr_end))
lc2.y_axis.scaling.min = 0.2; lc2.y_axis.scaling.max = 0.25; lc2.y_axis.number_format = "0%"
ws.add_chart(lc2, "M23")

# =================================================================== B.Promotion.Region
ws = wb.create_sheet("B.Promotion.Region"); new.append(ws.title)
title(ws, "Dashboard B - promotion effect on margin and sales by region", None, 10)
pe = pgq("""SELECT promotion_code, channel_group, sum(transactions) transactions, sum(units_sold) units_sold, sum(net_sales_usd) net_sales_usd,
            sum(discount_usd) discount_usd, sum(gross_margin_usd) gross_margin_usd FROM mart_serving.agg_promotion_effect GROUP BY 1,2 ORDER BY 1,2""")
last = table(ws, num(pe), 3, [18, 14, 13, 12, 14, 13, 14, 11, 11, 13], fmt={"net_sales_usd": "$#,##0", "discount_usd": "$#,##0", "gross_margin_usd": "$#,##0", "transactions": "#,##0", "units_sold": "#,##0"})
for j, hname in [(8, "GM %"), (9, "Units / txn"), (10, "Discount % of gross")]:
    c = ws.cell(3, j, hname); c.font = Font(name=F, bold=True); c.fill = HEAD_FILL; c.border = BORDER
for i in range(4, last + 1):
    ws.cell(i, 8, f"=G{i}/E{i}").number_format = "0.00%"
    ws.cell(i, 9, f"=D{i}/C{i}").number_format = "0.000"
    ws.cell(i, 10, f"=F{i}/(E{i}+F{i})").number_format = "0.00%"
ws.conditional_formatting.add(f"H4:H{last}", ColorScaleRule(start_type="min", start_color="F8696B", end_type="max", end_color="63BE7B"))
r = last + 2
label(ws, r, "Net sales by region × channel × year", fill=SUB_FILL)
rg = pgq("""SELECT region, year, channel_group, sum(pharmacies) pharmacies, sum(transactions) transactions, sum(net_sales_usd) net_sales_usd, sum(gross_margin_usd) gross_margin_usd
            FROM mart_serving.agg_region_sales GROUP BY 1,2,3 ORDER BY 1,2,3""")
table(ws, num(rg), r + 1, fmt={"net_sales_usd": "$#,##0", "gross_margin_usd": "$#,##0", "transactions": "#,##0"})
ws.freeze_panes = None

# =================================================================== C.Medicine.Velocity
ws = wb.create_sheet("C.Medicine.Velocity"); new.append(ws.title)
title(ws, f"Dashboard C - 90-day velocity of all {len(vel)} medicines (pharmacy units + hospital consumption, window ending {k.data_as_of})",
      "Units/day are formulas over the 90-day totals; data bars show velocity; cold-chain rows highlighted.", 12)
vv = vel[["velocity_rank", "generic_name", "therapeutic_class", "disease_category", "is_cold_chain", "units_90d", "hosp_consumed_90d", "net_sales_90d", "rank_in_class", "velocity_class"]].copy()
vv["is_cold_chain"] = vv.is_cold_chain.map({True: "Cold chain", False: "Ambient"})
vv.columns = ["Rank", "Medicine", "Therapeutic class", "Disease category", "Storage", "Pharmacy units 90d", "Hospital consumed 90d", "Net sales 90d (USD)", "Rank in class", "Velocity class"]
last = table(ws, num(vv.fillna(0)), 3, [7, 24, 30, 32, 11, 13, 14, 14, 9, 22, 13, 13], fmt={"Net sales 90d (USD)": "$#,##0", "Pharmacy units 90d": "#,##0", "Hospital consumed 90d": "#,##0"})
for j, hname in [(11, "Total units/day"), (12, "Pharmacy share")]:
    c = ws.cell(3, j, hname); c.font = Font(name=F, bold=True); c.fill = HEAD_FILL; c.border = BORDER
for i in range(4, last + 1):
    ws.cell(i, 11, f"=(F{i}+G{i})/90").number_format = "0.0"
    ws.cell(i, 12, f"=F{i}/(F{i}+G{i})").number_format = "0.0%"
ws.conditional_formatting.add(f"K4:K{last}", DataBarRule(start_type="num", start_value=0, end_type="max", color="2A78D6"))
ws.conditional_formatting.add(f"A4:L{last}", FormulaRule(formula=['$E4="Cold chain"'], fill=PatternFill("solid", fgColor="FCE4D6")))
ws.conditional_formatting.add(f"J4:J{last}", FormulaRule(formula=['LEFT($J4,4)="Fast"'], fill=GREEN_FILL))
ws.conditional_formatting.add(f"J4:J{last}", FormulaRule(formula=['LEFT($J4,4)="Slow"'], fill=AMBER_FILL))
bc = chart_common(BarChart(), "Top-10 fast movers (units/day)")
bc.type = "bar"
bc.add_data(Reference(ws, min_col=11, min_row=3, max_row=13), titles_from_data=True)
bc.set_categories(Reference(ws, min_col=2, min_row=4, max_row=13))
bc.y_axis.title = "units/day"; bc.width, bc.height = 16, 9
ws.add_chart(bc, "N3")
bc2 = chart_common(BarChart(), "Top-10 slow movers (units/day)")
bc2.type = "bar"
bc2.add_data(Reference(ws, min_col=11, min_row=last - 9, max_row=last), titles_from_data=False)
bc2.set_categories(Reference(ws, min_col=2, min_row=last - 9, max_row=last))
bc2.legend = None; bc2.width, bc2.height = 16, 9
ws.add_chart(bc2, "N23")
ws.freeze_panes = "C4"

# =================================================================== C.Class.Velocity
ws = wb.create_sheet("C.Class.Velocity"); new.append(ws.title)
title(ws, "Dashboard C - velocity by therapeutic class", None, 10)
cv = pgq("""SELECT therapeutic_class, disease_category, skus, fast_movers, slow_movers, CASE WHEN has_cold_chain THEN 'Yes' ELSE 'No' END cold_chain,
            total_units_per_day, net_sales_90d, fastest_medicine, slowest_medicine FROM mart_serving.agg_class_velocity ORDER BY total_units_per_day DESC""")
last = table(ws, num(cv), 3, [32, 34, 7, 10, 10, 10, 14, 14, 22, 22], fmt={"net_sales_90d": "$#,##0", "total_units_per_day": "0.0"})
ws.conditional_formatting.add(f"G4:G{last}", DataBarRule(start_type="num", start_value=0, end_type="max", color="1BAF7A"))
r = last + 2
label(ws, r, "By disease category (formulas)", fill=SUB_FILL)
for j, hname in enumerate(["Disease category", "SKUs", "Fast movers", "Slow movers", "Units/day"], 1):
    c = ws.cell(r + 1, j, hname); c.font = Font(name=F, bold=True); c.fill = HEAD_FILL; c.border = BORDER
for i, dname in enumerate(sorted(cv.disease_category.unique()), r + 2):
    ws.cell(i, 1, dname)
    for j, col in [(2, "C"), (3, "D"), (4, "E"), (5, "G")]:
        ws.cell(i, j, f'=SUMIFS(${col}$4:${col}${last},$B$4:$B${last},A{i})').number_format = "0.0" if col == "G" else "0"

# =================================================================== Refresh.Evidence
ws = wb.create_sheet("Refresh.Evidence"); new.append(ws.title)
title(ws, "Refresh evidence - DWH and BI dashboards after refresh 0, 1 and 2 (snapshots of mart_serving taken by the pipeline run of 17-Nov-2026)",
      "The warehouse was reset, then sdi_99_master_refresh was triggered three times (refresh_no 0, 1, 2). After each run the BI serving tables were snapshotted (docs/bi_snapshots/R0-R2). "
      "Deltas are formulas. History is never overwritten: every refresh appends one quarter and the KPIs move.", 12)
rh = num(snap(2, "agg_refresh_history"))
rh = rh[["refresh_no", "period_loaded", "loaded_at", "data_as_of", "new_sales_rows", "new_streamed_rows", "new_demand_rows", "total_sales_rows", "total_demand_rows",
         "new_net_sales_usd", "total_net_sales_usd", "gross_margin_pct", "forecast_accuracy_pct", "fill_rate_pct", "total_unfulfilled_packs"]]
rh["loaded_at"] = rh.loaded_at.astype(str).str[:19]
last = table(ws, rh, 4, [9, 18, 20, 12, 13, 13, 13, 14, 14, 15, 15, 11, 12, 10, 13],
             fmt={"total_net_sales_usd": "$#,##0", "new_net_sales_usd": "$#,##0", "new_sales_rows": "#,##0", "total_sales_rows": "#,##0", "total_demand_rows": "#,##0", "new_demand_rows": "#,##0"})
for j, hname in [(16, "Sales growth vs previous refresh"), (17, "Net sales growth")]:
    c = ws.cell(4, j, hname); c.font = Font(name=F, bold=True); c.fill = HEAD_FILL; c.border = BORDER
for i in range(6, last + 1):
    ws.cell(i, 16, f"=H{i}/H{i - 1}-1").number_format = "0.0%"
    ws.cell(i, 17, f"=K{i}/K{i - 1}-1").number_format = "0.0%"
ws.column_dimensions["P"].width = 16; ws.column_dimensions["Q"].width = 14
r = last + 2
label(ws, r, "KPI tiles of the Overview dashboard after each refresh", fill=SUB_FILL)
kk = pd.concat([num(snap(n, "agg_kpi_snapshot")).assign(refresh=f"R{n}") for n in (0, 1, 2)])
kk = kk[["refresh", "data_as_of", "fact_sales_rows", "fact_demand_rows", "net_sales_usd", "gross_margin_pct", "units_sold", "forecast_accuracy_pct", "fill_rate_pct", "unfulfilled_packs"]]
lk = table(ws, kk, r + 1, fmt={"net_sales_usd": "$#,##0", "fact_sales_rows": "#,##0", "units_sold": "#,##0"})
r = lk + 2
label(ws, r, "Shortage watchlist after each refresh (critical + watch) - the list changes with the data; Semaglutide appears only after R2", fill=SUB_FILL)
wls = []
for n in (0, 1, 2):
    x = snap(n, "agg_shortage_watchlist")
    x = x[x.risk_level < "3"].sort_values(["risk_level", "months_of_cover"])
    for t in x.itertuples():
        wls.append([f"R{n}", t.latest_month, t.risk_level, t.generic_name, t.months_of_cover, t.months_of_cover_6m_ago, t.actual_to_forecast_3m])
lw = table(ws, pd.DataFrame(wls, columns=["After", "Latest month", "Risk level", "Medicine", "Months of cover", "Cover 6m ago", "Actual/forecast 3m"]), r + 1)
ws.conditional_formatting.add(f"C{r + 2}:C{lw}", FormulaRule(formula=[f'LEFT($C{r + 2},1)="1"'], fill=RED_FILL))
ws.conditional_formatting.add(f"C{r + 2}:C{lw}", FormulaRule(formula=[f'LEFT($C{r + 2},1)="2"'], fill=AMBER_FILL))
r = lw + 2
label(ws, r, "Top-5 fast movers and cold-chain ranks after each refresh (90-day window moves with the data)", fill=SUB_FILL)
tm = []
for n in (0, 1, 2):
    x = snap(n, "agg_medicine_velocity").sort_values("velocity_rank")
    cc = x[x.is_cold_chain.astype(str).str.lower().isin(["t", "true"])]
    tm.append([f"R{n}", ", ".join(x.generic_name.head(5)), ", ".join(f"{g} #{int(v)}" for g, v in zip(cc.generic_name, cc.velocity_rank))])
lt = table(ws, pd.DataFrame(tm, columns=["After", "Top-5 fast movers", "Cold-chain ranks"]), r + 1)
r = lt + 2
label(ws, r, "Airflow run log - sdi_99_master_refresh and its child DAGs (airflow metadata DB)", fill=SUB_FILL)
ar = pgq("""SELECT dag_id, run_id, state, to_char(start_date,'YYYY-MM-DD HH24:MI:SS') started, round(extract(epoch FROM end_date-start_date)::numeric,1) seconds,
            conf::text AS conf FROM dag_run WHERE dag_id LIKE 'sdi%%' AND start_date > now() - interval '1 day' ORDER BY start_date""", AF)
ar["conf"] = ar.conf.astype(str).str.replace(r"\\x[0-9a-f]+", "", regex=True).str[:60]
la = table(ws, ar, r + 1)
ws.freeze_panes = None
put_img(ws, "bi_refresh_evolution.png", f"A{la + 3}", 980)
ws.cell(la + 2, 1, "Same panels reconstructed per refresh from the etl_batch_id on every fact row:").font = Font(name=F, bold=True)
img_row = la + 3 + 34
ws.cell(img_row, 1, "Overview dashboard after refresh 0 (left) and after refresh 2 (right):").font = Font(name=F, bold=True)
for n, col in ((0, "A"), (2, "H")):
    im = XLImage(str(SNAP / f"R{n}" / "bi_overview.png")); im.height = int(560 * im.height / im.width); im.width = 560
    ws.add_image(im, f"{col}{img_row + 1}")

# =================================================================== BI.Insights.Actions
ws = wb.create_sheet("BI.Insights.Actions"); new.append(ws.title)
title(ws, "Insights and recommended actions from the SDI BI layer (what management should do on Monday)", None, 6)
ins = [
    [1, "Replenishment", f"Semaglutide (cold chain) demand is {sema.actual_to_forecast_3m:.2f}× forecast in Q2-2026 and cover fell {sema.months_of_cover_6m_ago:.1f} → {sema.months_of_cover:.1f} months while deliveries were capped.",
     "Expedite replenishment from the new supplier SUP012; allocate by hospital; raise its safety stock.", "Overview watchlist, A watchlist", "High"],
    [2, "Replenishment", f"{len(crit)} medicines are below 1 month of hospital cover: {', '.join(crit.generic_name)}.", "Place reorders now; shorten review cycle from 7 to 3 days for these SKUs.", "A watchlist", "High"],
    [3, "Hospital service", f"{hs.hospital_name[0]} alone accounts for {100 * hs.u[0] / hs.u.sum():.0f} % of unfulfilled packs; pain & inflammatory medicines {100 * dis.u[0] / dis.u.sum():.0f} %.",
     "Targeted safety-stock increase at the 4 academic medical centres for pain & inflammatory SKUs instead of a blanket increase.", "A unfulfilled by hospital / disease", "High"],
    [4, "Forecasting", "Hospital consumption has been ~1 % above forecast every year (bias −1 %).", "Apply a bias correction; track actual/forecast ratio monthly (target 0.98-1.02).", "A ratio line", "Medium"],
    [5, "Channel strategy", f"E-commerce +{100 * (ecom[2025] / ecom[2023] - 1):.0f} % 2023→2025 at the same {gm['E-commerce']} % margin as stores.", "Invest in e-commerce fulfilment; margin is not at risk.", "B channel & margin", "Medium"],
    [6, "Pricing / promotions", f"Promoted sales earn {pr.drop('No Promotion').min():.1f}-{pr.drop('No Promotion').max():.1f} % GM vs {pr['No Promotion']:.1f} % at full price, with no rise in units per transaction.",
     "Cut ONLINE10 to 5 %, test promotions with a control group before re-launching.", "B promotion panel", "Medium"],
    [7, "Assortment / stock", "Slow movers (bottom 20 %) are mostly CNS / anti-infective SKUs with small pharmacy volume.", "Reduce pharmacy stock levels for slow movers; keep hospital supply.", "C slow movers", "Low"],
    [8, "Cold chain", f"Cold-chain SKUs rank {', '.join('#' + str(int(x)) for x in cold.velocity_rank)} of 64 - slow, lumpy demand with expiry risk.", "Size cold-chain stock on lead time and expiry, not on average sales (Phase-2 inventory mart).", "C cold-chain panel", "Medium"],
]
table(ws, pd.DataFrame(ins, columns=["#", "Area", "Insight (from the data)", "Recommended action", "Monitor on", "Priority"]), 3, [4, 18, 80, 64, 30, 10])

# =================================================================== BI.Demo.Runbook
ws = wb.create_sheet("BI.Demo.Runbook"); new.append(ws.title)
title(ws, "Demo runbook - showing the DWH and BI dashboards refreshed twice (≤ 5 minutes)", None, 4)
rb = [
    ["Prep", "docker compose up -d; reset_pipeline.py; trigger sdi_99_master_refresh {refresh_no: 0}; wait for success", "Warehouse holds 2023-2025 history only; overview shows data as of 2025-12-31, 1 refresh row", "before recording"],
    ["0:00", "Architecture slide / README", "Pipeline: generator → file-watcher + stream → Postgres ODS → DuckDB star → gold → Grafana BI", "20 s"],
    ["0:20", "Grafana Overview (R0 state)", "Note: data as of 2025-12-31, net sales $5.97M, 500,000 sales rows, refresh table has 1 row", "30 s"],
    ["0:50", "Airflow: trigger sdi_99_master_refresh {refresh_no: 1}", "Grid shows generate → batch → stream → transform turning green", "15 s"],
    ["1:05", "Grafana Batch + Streaming dashboards", "New R1 bars, live throughput line while the stream runs", "35 s"],
    ["1:40", "Grafana Overview (R1)", "Data as of 2026-03-31, net sales $6.51M, 548,510 rows, refresh table row 2, line extends to Mar-26", "30 s"],
    ["2:10", "Airflow: trigger {refresh_no: 2}", "Second refresh starts", "10 s"],
    ["2:20", "SDI.Excel.BI walkthrough while it runs", "BI.Problem.Solution, KPI formulas, Refresh.Evidence", "40 s"],
    ["3:00", "Grafana Overview (R2)", "Data as of 2026-06-30, $7.07M, 594,539 rows, 3 refresh rows; Semaglutide joins the watchlist", "30 s"],
    ["3:30", "Dashboard A", "Forecast accuracy 94 %, unfulfilled concentration, Semaglutide cover 3.4 → 1.7", "30 s"],
    ["4:00", "Dashboard B", "Channel split 61/22/17, flat 23.4 % margin, promotion margin penalty", "25 s"],
    ["4:25", "Dashboard C", "Fast/slow movers, cold-chain ranks", "20 s"],
    ["4:45", "Close", "Two refreshes, DWH + dashboards updated automatically; links in GitHub", "10 s"],
]
table(ws, pd.DataFrame(rb, columns=["Time", "Screen / action", "What the viewer sees", "Duration"]), 3, [10, 60, 90, 16])

# =================================================================== finish
order = wb.sheetnames
for n in new:
    wb[n].sheet_properties.tabColor = BI_TAB
rm = wb["ReadMe"]
rm["A3"] = rm["A3"].value + "\n\nMilestone 2 (BI layer): green tabs from BI.ReadMe onwards."
wb.active = wb.sheetnames.index("BI.ReadMe")
for s_ in wb.worksheets:
    s_.sheet_view.tabSelected = s_.title == "BI.ReadMe"
out = ROOT / "docs" / "SDI.Excel.BI.xlsx"
wb.save(out)
print("saved", out, len(wb.sheetnames), "sheets;", len(new), "BI sheets")
