"""Builds docs/Phase.1.BI.Report.pdf (<= 5 pages): the SDI BI dashboards and how they solve the SDI problem."""
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import cm
from reportlab.platypus import PageBreak, SimpleDocTemplate, Spacer, Table

from build_report import BODY, H1, H2, SMALL, SUB, TITLE, P, W, footer, img, tbl

ROOT = Path(__file__).resolve().parents[1]
IMG = ROOT / "docs" / "img"


def build():
    doc = SimpleDocTemplate(str(ROOT / "docs" / "Phase.1.BI.Report.pdf"), pagesize=A4, leftMargin=1.5 * cm,
                            rightMargin=1.5 * cm, topMargin=1.3 * cm, bottomMargin=1.5 * cm,
                            title="Phase.1.BI.Report", author="Abrar Jameel Khatri, Muhammad Taqi Salehi")
    s = []
    # ------------------------------------------------------------------ page 1
    s += [P("Phase.1.BI.Report - SDI Business Intelligence Layer", TITLE),
          P("Sales &amp; Demand Intelligence data mart, Milestone 2 · automated DWH + BI on Apache Airflow · DAWH Fall 2026", SUB),
          P("Group: Abrar Jameel Khatri (ERP 36241) · Muhammad Taqi Salehi (ERP 36235) · data as of 30-Jun-2026 (after refresh R2)", SUB), Spacer(1, 4),
          P("1. The SDI problem and how the BI layer solves it", H1),
          P("Pharmacy and e-commerce sales sit in the POS / order platform at transaction grain; hospital demand, consumption and stock sit in "
            "the hospital ERP at hospital × medicine × month grain; medicine master data sits in a third system. Management therefore cannot "
            "answer, in one place: <i>is hospital demand being met and forecast well? where do revenue and margin come from? which medicines "
            "move fast or slow, and which will run short?</i> Milestone 1 built the automated pipeline and a fact constellation that conforms "
            "both facts on Medicine, Pharmacy and Date. Milestone 2 adds the <b>BI layer</b>: 15 gold summary tables, a Postgres serving "
            "layer with materialized views, and <b>4 Grafana BI dashboards (57 panels)</b> that refresh automatically with every pipeline run."),
          tbl([["Business question", "Dashboard · panel", "Answer found in the data (H1-2026)", "Decision it enables"],
               ["Do hospitals forecast well? Where is demand unmet?", "A · forecast vs actual, scorecard, unfulfilled",
                "Accuracy 93.98 %; demand 1.1 % above forecast; 43 % of unmet packs at one hospital, 49 % pain medicines", "Bias correction; targeted safety stock"],
               ["Which medicines will run short next?", "Overview / A · shortage watchlist",
                "6 SKUs < 1 month cover; Semaglutide demand 1.32× forecast, cover 3.4 → 1.7 months", "Expedite cold-chain replenishment"],
               ["Where do revenue and margin come from?", "B · channel split, GM % by channel",
                "2025: Retail 61 %, Hospital 22 %, E-com 17 %; GM 23.4 % in every channel; E-com +21 % (2023→25)", "Grow e-commerce, no margin risk"],
               ["What do promotions cost?", "B · GM % by promotion", "Full price 24.2 % GM vs 15.8-20.3 % promoted; no volume uplift", "Cut ONLINE10 to 5 %"],
               ["Which medicines move fast / slow?", "C · top-10 fast &amp; slow, class velocity",
                "Colchicine 167 units/day fastest; cold-chain ranks #19, #20, #53, #64 of 64", "Stock policy per velocity class"],
               ["Is the data current?", "Overview · refresh history, data-as-of", "3 refreshes logged; 594,539 sales + 31,774 demand facts", "One trusted number"]],
              [4.2 * cm, 3.8 * cm, 6.4 * cm, W - 14.4 * cm]),
          P("2. BI layer design", H1),
          P("<b>Gold (pre-aggregated) tables.</b> After every incremental load, <font face='Courier'>sdi_03_transform_load</font> rebuilds 15 "
            "gold tables in DuckDB (&lt; 2 s), for example: <font face='Courier'>agg_hospital_scorecard</font> (hospital × year), "
            "<font face='Courier'>agg_shortage_watchlist</font> (stock cover and demand overshoot, latest 3 months), "
            "<font face='Courier'>agg_promotion_effect</font>, <font face='Courier'>agg_medicine_velocity</font> (90-day drill-across of both "
            "facts), and <font face='Courier'>agg_refresh_history</font>, which records the cumulative warehouse state after each refresh from "
            "the <font face='Courier'>etl_batch_id</font> on every fact row. Ratios (GM %, accuracy, fill rate) are always computed from additive "
            "sums, never averaged. <b>Serving.</b> The gold tables and current dimensions are published to Postgres "
            "<font face='Courier'>mart_serving</font>, indexed, and wrapped in 3 materialized views refreshed in the same task. "
            "<b>Dashboards.</b> All panels are provisioned from code (<font face='Courier'>scripts/build_bi_dashboards.py</font>): KPI tiles on top (the "
            "answer), trends in the middle (the why), breakdowns and tables at the bottom (the where). <font face='Courier'>$year</font> and "
            "<font face='Courier'>$disease</font> filters, dashboard links, and a 10-second auto-refresh, so a pipeline refresh shows up live. "
            "Every BI panel's SQL is also benchmarked by the query layer (all &lt; 50 ms on the serving layer).")]
    # ------------------------------------------------------------------ page 2
    s += [PageBreak(), P("3. Dashboard 5 - Executive overview", H1),
          img(IMG / "gf_bi_overview.png", W, 12.2 * cm),
          P("<b>Story.</b> Eight KPI tiles answer the C-suite question in one glance: $7.07M net sales, 23.38 % gross margin, 93.98 % hospital "
            "forecast accuracy, 92.65 % fill rate and 2,906 unfulfilled packs over 42 months, with data as of 30-Jun-2026 after refresh R2. The "
            "monthly trend now runs to Jun-2026, the two quarters added by refresh 1 and 2 (the December/January spikes in the source "
            "are year-end lot postings). The refresh bar chart and table prove each refresh appended a quarter (+$0.54M, +$0.56M) without touching "
            "history. Diabetes and respiratory medicines earn 51 % of revenue. The <b>shortage watchlist</b> joins sales and hospital stock: six "
            "medicines, mostly pain / cardiovascular generics, are below one month of hospital cover (red), and five are on watch (amber) because "
            "demand overshoots forecast or cover is falling fast, Semaglutide most of all (demand 1.32× forecast; cover 1.66 months vs 2.49 six months ago)."),
          P("<b>How it solves SDI:</b> the overview is the single trusted view that did not exist. It combines sales and demand on conformed "
            "keys, and it turns stock data into a ranked action list instead of a report to interpret.", BODY),
          Spacer(1, 2),
          Table([[img(IMG / "bi_master_grid.png", W * 0.6), P("<b>Automation.</b> Airflow grid of <font face='Courier'>sdi_99_master_refresh</font>: six "
                  "successful end-to-end refreshes (two full R0 → R1 → R2 cycles, 2:15-3:14 min each). Each run generates a quarter, ingests it "
                  "(file-watcher + stream), transforms it, rebuilds gold and republishes the serving layer; the dashboards pick it up within 10 s.", SMALL)]],
                colWidths=[W * 0.62, W * 0.38])]
    # ------------------------------------------------------------------ page 3
    s += [PageBreak(), P("4. Dashboard A - Hospital forecast vs actual consumption &amp; unfulfilled demand", H1),
          img(IMG / "gf_bi_a.png", W, 12.8 * cm),
          P("<b>Metrics.</b> Forecast accuracy = 1 − Σ|forecast − consumed| ÷ Σconsumed (WMAPE); actual/forecast ratio; fill rate = Σreceived ÷ "
            "Σrequested; unfulfilled packs and stockout days; emergency requests %; months of cover = closing stock ÷ monthly consumption. "
            "Filters: year, disease category. Below the charts: a hospital scorecard (accuracy, bias, fill, emergency %, wastage %, unfulfilled) "
            "and the full watchlist table."),
          P("<b>Story.</b> Hospitals forecast well and consistently (93.7-94.2 % accuracy at every hospital), but forecasts are systematically "
            "about 1 % <i>low</i> (bias −1.05 %): the yellow actual-consumption line sits just above the green forecast line almost every month. Unmet demand "
            "is small (4.4 packs per 10,000 consumed, service level 99.96 %) but highly concentrated: Pacific University Hospital accounts for "
            "43 % of unfulfilled packs and the four academic medical centres for 86 %, while four community / specialty hospitals had none. By "
            "disease, pain &amp; inflammatory medicines account for 49 %. Unfulfilled demand per quarter rose through 2025 (peak Q4-2025, 460 "
            "packs) and is lower in the two refreshed quarters. The watchlist table shows the Q2-2026 Semaglutide supply shortage injected by refresh 2: "
            "demand ran 32 % above forecast while deliveries were capped, and stock cover fell from 3.4 months (after R1) to 1.7 months. Safety stock has absorbed "
            "it so far, so the dashboard gives an <i>early</i> warning before a stockout happens."),
          P("<b>Decisions:</b> (1) apply a ~1 % upward bias correction to hospital forecasts; (2) raise safety stock for pain &amp; inflammatory "
            "SKUs at the four academic centres only, not across the network; (3) expedite and allocate Semaglutide from the new supplier.", BODY)]
    # ------------------------------------------------------------------ page 4
    s += [PageBreak(), P("5. Dashboard B - Channel revenue split &amp; gross margin", H1),
          img(IMG / "gf_bi_b.png", W, 9.4 * cm),
          P("<b>Story.</b> In 2025, Retail (chain + independent stores) earned 61 % of net sales, hospital pharmacies 22 % and e-commerce 17 %. "
            "Gross margin is 23.3-23.4 % in <i>every</i> channel and year, so channel mix does not dilute margin. E-commerce is the fastest-growing "
            "channel (+21 % 2023 → 2025), which makes it the place to invest. The real margin lever is promotions: full-price sales earn 24.2 % "
            "GM, LOYALTY5 / SEASON5 20.3 %, WELLNESS8 17.7 % and ONLINE10 only 15.8 %, while units per transaction stay at 1.19 with or without "
            "a promotion. The discounts buy no extra volume. The Northeast is the largest region (44 % of sales). <b>Decision:</b> invest in "
            "e-commerce fulfilment, cut ONLINE10 to 5 %, and A/B-test promotions before relaunching."),
          P("6. Dashboard C - Top-10 fast vs slow-moving medicines by therapeutic class", H1),
          img(IMG / "gf_bi_c.png", W, 9.0 * cm),
          P("<b>Story.</b> Velocity = (pharmacy units + hospital consumption) ÷ 90 days, refreshed with every load. The fast movers are pain and "
            "cardiovascular generics driven by hospital use (Colchicine 167, Pregabalin 139, Ipratropium 138 units/day); NSAIDs are the fastest "
            "class. These are the same SKUs that appear on the critical watchlist, so fast movers need short review cycles and high safety stock. "
            "The cold-chain portfolio is mid-to-slow (Insulin Aspart #19, Glargine #20, Semaglutide #53, the newly launched Insulin Degludec #64), "
            "so cold-chain stock must be sized for slow, lumpy demand and expiry risk, which is the input to the Phase-2 inventory mart.")]
    # ------------------------------------------------------------------ page 5
    s += [PageBreak(), P("7. Evidence that the DWH and dashboards refresh with new data (twice)", H1),
          img(IMG / "bi_refresh_evolution.png", W, 9.8 * cm),
          tbl([["After", "Data as of", "Sales facts", "Demand facts", "Net sales", "Forecast acc.", "Unfulfilled", "Watchlist (critical / watch)", "Top fast mover (90d)"],
               ["R0", "2025-12-31", "500,000", "27,216", "$5.97M", "94.14 %", "2,563", "8 / 4", "Pregabalin"],
               ["R1", "2026-03-31", "548,510", "29,477", "$6.51M", "94.04 %", "2,730", "5 / 2", "Colchicine"],
               ["R2", "2026-06-30", "594,539", "31,774", "$7.07M", "93.98 %", "2,906", "6 / 5 (Semaglutide enters)", "Colchicine"]],
              [1.0 * cm, 1.9 * cm, 1.7 * cm, 1.7 * cm, 1.6 * cm, 1.7 * cm, 1.6 * cm, 3.6 * cm, W - 14.8 * cm]),
          P("The warehouse was reset and the master DAG was run three times. After each run the serving tables were snapshotted "
            "(docs/bi_snapshots/R0-R2, also in SDI.Excel.BI → Refresh.Evidence). Every refresh appends one quarter: row counts, revenue and "
            "the trend lines grow; the watchlist and fast movers change with the new data, and the Semaglutide shortage appears only after "
            "refresh 2. The figure rebuilds the same panels per refresh from the etl_batch_id on each fact row; the demo video shows it live.", SMALL),
          P("8. Assumptions and limits", H1),
          P("(1) Channel groups: E-commerce = online channel; Hospital = in-store sales at hospital pharmacies; Retail = chain / independent "
            "stores. (2) Velocity uses a rolling 90-day window ending at the latest loaded date. (3) Months of cover uses the hospital stock in "
            "file 06; warehouse stock (file 04) is modelled in Phase 2. (4) Watchlist rules: critical &lt; 1 month cover; watch = 3-month demand "
            "&gt; 115 % of forecast or cover down &gt; 30 % in 6 months. (5) 2026 data is synthetic (oversampling generator, documented in "
            "Oversampling.Report); shortage, price-rise and launch scenarios were injected to test that the BI detects them. (6) Dashboard images "
            "are screenshots of our Grafana deployment (Docker) after refresh R2, taken on 29-Nov-2026.", BODY),
          P("<b>Deliverables:</b> SDI.Excel.BI.xlsx (40 sheets, 805 live formulas, native charts) · code repository (Airflow DAGs, gold SQL, "
            "BI dashboards as code, reset script) · demo video (link in README.md and GROUP_MEMBERS.md) · GROUP_MEMBERS.md.", SMALL)]
    doc.build(s, onFirstPage=footer, onLaterPages=footer)


if __name__ == "__main__":
    build()
    print("ok")
