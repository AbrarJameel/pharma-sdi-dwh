"""Generates the SDI business-intelligence Grafana dashboards (05-08) from one readable spec.

    python scripts/build_bi_dashboards.py   ->  grafana/dashboards/05..08_*.json
All panels read the Postgres serving layer (mart_serving.*), which sdi_03_transform_load republishes
after every refresh; dashboards auto-refresh every 10 s, so a pipeline refresh is visible live.
Filters: $year and $disease (multi-select, default All).
"""
import json

from build_grafana_dashboards import DS, OUT, bars, dashboard, pie, stat, table, ts

M = "mart_serving"
YEAR = "year IN ($year)"
DIS = "disease_category IN ($disease)"
RED = [{"color": "green", "value": None}, {"color": "orange", "value": 500}, {"color": "red", "value": 2000}]


def variables(*names):
    spec = {"year": f"SELECT DISTINCT year::text FROM {M}.agg_channel_summary ORDER BY 1",
            "disease": f"SELECT DISTINCT disease_category FROM {M}.agg_hospital_monthly ORDER BY 1"}
    return {"list": [{"name": n, "label": n.title(), "type": "query", "datasource": DS, "query": spec[n],
                      "definition": spec[n], "multi": True, "includeAll": True, "refresh": 2, "sort": 1,
                      "current": {"selected": True, "text": ["All"], "value": ["$__all"]}} for n in names]}


def links():
    return [{"title": t, "type": "link", "url": f"/d/{u}", "keepTime": False, "targetBlank": False}
            for t, u in (("Overview", "sdi-bi"), ("A Hospital demand", "sdi-bi-a"), ("B Channels", "sdi-bi-b"),
                         ("C Fast/slow movers", "sdi-bi-c"))]


# one colour per channel on every BI panel (donut, bars, lines): Retail green, Hospital yellow, E-commerce blue
CHANNEL_COLOURS = {"Retail": "green", "pharmacy": "green", "Hospital": "yellow", "hospital": "yellow", "E-commerce": "blue"}


def style(p):
    ov = p["fieldConfig"]["overrides"]
    for name, colour in CHANNEL_COLOURS.items():
        ov.append({"matcher": {"id": "byName", "options": name},
                   "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": colour}}]})
    # year labels on the x axis are text, not currency / percent
    ov.append({"matcher": {"id": "byName", "options": "year"}, "properties": [{"id": "unit", "value": "string"}]})
    return p


def bi(uid, title, panels, vars_=(), desc=""):
    panels = [style(p) if p["type"] in ("barchart", "piechart", "timeseries") else p for p in panels]
    for p in panels:          # stat tiles also show text values (e.g. "Data as of" = '2025-12-31'), not only numbers
        if p["type"] == "stat":
            p["options"]["reduceOptions"]["fields"] = "/.*/"
    d = dashboard(uid, title, panels, time_from="now-4y", desc=desc)
    d["tags"] = ["dawh", "sdi", "phase1", "bi"]
    d["links"] = links()
    if vars_:
        d["templating"] = variables(*vars_)
    return d


OVERVIEW = bi("sdi-bi", "SDI | 5. BI - Executive overview", [
    stat(1, "Net sales (USD)", f"SELECT net_sales_usd AS \"Net sales\" FROM {M}.agg_kpi_snapshot", 0, 0, w=3, unit="currencyUSD"),
    stat(2, "Gross margin %", f"SELECT gross_margin_pct AS \"GM %\" FROM {M}.agg_kpi_snapshot", 3, 0, w=3, unit="percent"),
    stat(3, "Units sold", f"SELECT units_sold AS units FROM {M}.agg_kpi_snapshot", 6, 0, w=3),
    stat(4, "Forecast accuracy (1-WMAPE)", f"SELECT forecast_accuracy_pct AS \"accuracy %\" FROM {M}.agg_kpi_snapshot", 9, 0, w=3, unit="percent"),
    stat(5, "Hospital fill rate", f"SELECT fill_rate_pct AS \"fill %\" FROM {M}.agg_kpi_snapshot", 12, 0, w=3, unit="percent"),
    stat(6, "Unfulfilled demand (packs)", f"SELECT unfulfilled_packs AS packs FROM {M}.agg_kpi_snapshot", 15, 0, w=3, thresholds=RED),
    stat(7, "Data as of", f"SELECT to_char(data_as_of,'YYYY-MM-DD') AS \"as of\" FROM {M}.agg_kpi_snapshot", 18, 0, w=3),
    stat(8, "Refreshes loaded", f"SELECT max(refresh_no) AS \"last refresh #\" FROM {M}.agg_refresh_history", 21, 0, w=3),
    table(9, "Refresh history - warehouse state after each refresh (history is appended, never replaced)",
          f"SELECT refresh_no AS \"refresh\", period_loaded, to_char(data_as_of,'YYYY-MM-DD') AS data_as_of, new_sales_rows, new_streamed_rows, new_demand_rows, "
          f"total_sales_rows, total_demand_rows, new_net_sales_usd, total_net_sales_usd, gross_margin_pct, forecast_accuracy_pct, total_unfulfilled_packs, loaded_at FROM {M}.agg_refresh_history ORDER BY 1",
          0, 4, 16, 6, desc="One row per pipeline refresh. Watch a new row appear and the totals grow when ent_99_enterprise_master runs."),
    bars(10, "Net sales added by each refresh (USD)", f"SELECT period_loaded, new_net_sales_usd AS \"net sales added\" FROM {M}.agg_refresh_history ORDER BY refresh_no", 16, 4, 8, 6, unit="currencyUSD"),
    ts(11, "Monthly net sales by channel (USD)", f"SELECT month_start_date::timestamp AS time, channel_group AS metric, net_sales_usd AS value FROM {M}.mv_monthly_trend ORDER BY 1", 0, 10, 12, 8, unit="currencyUSD"),
    ts(12, "Hospital actual consumption / forecast (1.0 = perfect)", f"SELECT month_start_date::timestamp AS time, actual_to_forecast_ratio AS \"actual / forecast\" FROM {M}.agg_forecast_accuracy ORDER BY 1", 12, 10, 12, 8),
    bars(13, "Net sales by disease category and year (USD)",
         f"SELECT disease_category, " + ", ".join(f"sum(net_sales_usd) FILTER (WHERE year={y}) AS \"{y}\"" for y in (2023, 2024, 2025, 2026)) +
         f" FROM {M}.agg_sales_monthly GROUP BY 1 ORDER BY sum(net_sales_usd) DESC", 0, 18, 12, 9, horizontal=True, unit="currencyUSD"),
    table(14, "Shortage watchlist - medicines needing action now",
          f"SELECT risk_level, generic_name, therapeutic_class, CASE WHEN is_cold_chain THEN 'Cold chain' ELSE 'Ambient' END AS storage, months_of_cover, months_of_cover_6m_ago, "
          f"actual_to_forecast_3m, unfulfilled_3m FROM {M}.agg_shortage_watchlist WHERE risk_level < '4' ORDER BY risk_level, months_of_cover LIMIT 15", 12, 18, 12, 9,
          desc="Critical = hospital stock covers < 1 month of consumption. Watch = 3-month demand > 115 % of forecast or cover fell > 30 % in 6 months."),
], desc="One-page answer to: how are sales, hospital demand and stock moving together, and did the last refresh land?")

A = bi("sdi-bi-a", "SDI | 6. BI A - Hospital forecast vs actual & unfulfilled demand", [
    stat(1, "Forecast accuracy (1-WMAPE)", f"SELECT round(100*(1-sum(abs_error_packs)/nullif(sum(consumed_packs),0)),2) AS \"accuracy %\" FROM {M}.agg_hospital_monthly WHERE {YEAR} AND {DIS}", 0, 0, unit="percent"),
    stat(2, "Actual / forecast ratio", f"SELECT round(sum(consumed_packs)/nullif(sum(forecast_packs),0),3) AS ratio FROM {M}.agg_hospital_monthly WHERE {YEAR} AND {DIS}", 4, 0),
    stat(3, "Fill rate (received / requested)", f"SELECT round(100*sum(received_packs)/nullif(sum(requested_packs),0),2) AS \"fill %\" FROM {M}.agg_hospital_monthly WHERE {YEAR} AND {DIS}", 8, 0, unit="percent"),
    stat(4, "Unfulfilled demand (packs)", f"SELECT sum(unfulfilled_packs) AS packs FROM {M}.agg_hospital_monthly WHERE {YEAR} AND {DIS}", 12, 0, thresholds=RED),
    stat(5, "Stockout days", f"SELECT sum(stockout_days) AS days FROM {M}.agg_hospital_monthly WHERE {YEAR} AND {DIS}", 16, 0),
    stat(6, "Emergency requests % of requested", f"SELECT round(100*sum(emergency_packs)/nullif(sum(requested_packs),0),2) AS \"emergency %\" FROM {M}.agg_hospital_monthly WHERE {YEAR} AND {DIS}", 20, 0, unit="percent"),
    ts(7, "Forecast vs actual consumption (packs per month)", f"SELECT month_start_date::timestamp AS time, sum(forecast_packs) AS forecast, sum(consumed_packs) AS \"actual consumption\" FROM {M}.agg_hospital_monthly WHERE {DIS} GROUP BY 1 ORDER BY 1", 0, 4, 12, 8),
    ts(8, "Actual / forecast ratio per month", f"SELECT month_start_date::timestamp AS time, round(sum(consumed_packs)/nullif(sum(forecast_packs),0),4) AS \"actual / forecast\" FROM {M}.agg_hospital_monthly WHERE {DIS} GROUP BY 1 ORDER BY 1", 12, 4, 12, 8),
    bars(9, "Unfulfilled demand (packs) per quarter", f"SELECT quarter_name, sum(unfulfilled_packs) AS \"unfulfilled packs\" FROM {M}.agg_hospital_monthly WHERE {DIS} GROUP BY year, quarter_name ORDER BY year, quarter_name", 0, 12, 12, 8),
    bars(10, "Stockout days per quarter", f"SELECT quarter_name, sum(stockout_days) AS \"stockout days\" FROM {M}.agg_hospital_monthly WHERE {DIS} GROUP BY year, quarter_name ORDER BY year, quarter_name", 12, 12, 12, 8),
    bars(11, "Unfulfilled demand by hospital (packs)", f"SELECT hospital_name, sum(unfulfilled_packs) AS \"unfulfilled packs\" FROM {M}.agg_hospital_monthly WHERE {YEAR} AND {DIS} GROUP BY 1 ORDER BY 2 DESC", 0, 20, 8, 9, horizontal=True),
    bars(12, "Unfulfilled demand by disease category (packs)", f"SELECT disease_category, sum(unfulfilled_packs) AS \"unfulfilled packs\" FROM {M}.agg_hospital_monthly WHERE {YEAR} AND {DIS} GROUP BY 1 ORDER BY 2 DESC", 8, 20, 8, 9, horizontal=True),
    bars(13, "Top 10 medicines by unfulfilled demand (packs)", f"SELECT generic_name, sum(unfulfilled_packs) AS \"unfulfilled packs\" FROM {M}.agg_hospital_monthly WHERE {YEAR} AND {DIS} GROUP BY 1 HAVING sum(unfulfilled_packs) > 0 ORDER BY 2 DESC LIMIT 10", 16, 20, 8, 9, horizontal=True),
    table(14, "Hospital scorecard", f"SELECT hospital_name, hospital_type, region, year, forecast_packs, consumed_packs, actual_to_forecast_ratio, forecast_accuracy_pct, forecast_bias_pct, fill_rate_pct, emergency_request_pct, wastage_pct, unfulfilled_packs, stockout_days "
          f"FROM {M}.agg_hospital_scorecard WHERE {YEAR} ORDER BY unfulfilled_packs DESC, hospital_name", 0, 29, 24, 9),
    table(15, "Shortage watchlist (stock cover and demand overshoot, latest month)", f"SELECT risk_level, generic_name, therapeutic_class, disease_category, CASE WHEN is_cold_chain THEN 'Cold chain' ELSE 'Ambient' END AS storage, to_char(latest_month,'YYYY-MM') AS month, "
          f"closing_stock_packs, consumed_latest_month, months_of_cover, months_of_cover_6m_ago, actual_to_forecast_3m, unfulfilled_3m FROM {M}.agg_shortage_watchlist WHERE {DIS} ORDER BY risk_level, months_of_cover", 0, 38, 24, 10),
], vars_=("year", "disease"), desc="Do hospitals forecast well, where is demand not being met, and which medicines will run short next?")

SHARE = (f"SELECT round(100*sum(net_sales_usd) FILTER (WHERE channel_group='{{c}}')/nullif(sum(net_sales_usd),0),1) AS \"{{c}} %\" "
         f"FROM {M}.mv_channel_quarter WHERE {YEAR}")
GMY = ", ".join(f"round(100*sum(gross_margin_usd) FILTER (WHERE channel_group='{c}')/nullif(sum(net_sales_usd) FILTER (WHERE channel_group='{c}'),0),2) AS \"{c}\""
                for c in ("Retail", "Hospital", "E-commerce"))
B = bi("sdi-bi-b", "SDI | 7. BI B - Channel revenue split & gross margin", [
    stat(1, "Net sales (USD)", f"SELECT sum(net_sales_usd) AS \"Net sales\" FROM {M}.mv_channel_quarter WHERE {YEAR}", 0, 0, unit="currencyUSD"),
    stat(2, "Gross margin %", f"SELECT round(100*sum(gross_margin_usd)/nullif(sum(net_sales_usd),0),2) AS \"GM %\" FROM {M}.mv_channel_quarter WHERE {YEAR}", 4, 0, unit="percent"),
    stat(3, "Retail share of revenue", SHARE.format(c="Retail"), 8, 0, unit="percent"),
    stat(4, "Hospital share of revenue", SHARE.format(c="Hospital"), 12, 0, unit="percent"),
    stat(5, "E-commerce share of revenue", SHARE.format(c="E-commerce"), 16, 0, unit="percent"),
    stat(6, "Discount % of gross sales", f"SELECT round(100*sum(discount_usd)/nullif(sum(net_sales_usd)+sum(discount_usd),0),2) AS \"discount %\" FROM {M}.agg_promotion_effect WHERE {YEAR}", 20, 0, unit="percent"),
    pie(7, "Channel revenue split", f"SELECT channel_group AS metric, sum(net_sales_usd) AS value FROM {M}.mv_channel_quarter WHERE {YEAR} GROUP BY 1", 0, 4, 7, 9, unit="currencyUSD"),
    bars(8, "Net sales by year and channel (USD)", "SELECT year::text AS year, " + ", ".join(f"sum(net_sales_usd) FILTER (WHERE channel_group='{c}') AS \"{c}\"" for c in ("Retail", "Hospital", "E-commerce")) +
         f" FROM {M}.mv_channel_quarter GROUP BY year ORDER BY year", 7, 4, 8, 9, stacking="normal", unit="currencyUSD"),
    bars(9, "Gross margin % by channel and year", f"SELECT year::text AS year, {GMY} FROM {M}.mv_channel_quarter GROUP BY year ORDER BY year", 15, 4, 9, 9, unit="percent"),
    ts(10, "Monthly net sales by channel (USD)", f"SELECT month_start_date::timestamp AS time, channel_group AS metric, net_sales_usd AS value FROM {M}.mv_monthly_trend ORDER BY 1", 0, 13, 14, 8, unit="currencyUSD"),
    bars(11, "Average basket (USD per transaction) by channel", f"SELECT channel_group, round(sum(net_sales_usd)/nullif(sum(transactions),0),2) AS \"avg basket\" FROM {M}.agg_sales_monthly WHERE {YEAR} GROUP BY 1 ORDER BY 1", 14, 13, 10, 8, unit="currencyUSD"),
    bars(12, "Gross margin % by promotion code - what discounts cost", f"SELECT promotion_code, round(100*sum(gross_margin_usd)/nullif(sum(net_sales_usd),0),2) AS \"GM %\" FROM {M}.agg_promotion_effect WHERE {YEAR} GROUP BY 1 ORDER BY 2 DESC", 0, 21, 8, 9, unit="percent"),
    bars(13, "Net sales by region and channel (USD)", "SELECT region, " + ", ".join(f"sum(net_sales_usd) FILTER (WHERE channel_group='{c}') AS \"{c}\"" for c in ("Retail", "Hospital", "E-commerce")) +
         f" FROM {M}.agg_region_sales WHERE {YEAR} GROUP BY 1 ORDER BY sum(net_sales_usd) DESC", 8, 21, 8, 9, stacking="normal", unit="currencyUSD"),
    bars(14, "Net sales by disease category (USD)", f"SELECT disease_category, sum(net_sales_usd) AS \"net sales\" FROM {M}.agg_sales_monthly WHERE {YEAR} GROUP BY 1 ORDER BY 2 DESC", 16, 21, 8, 9, horizontal=True, unit="currencyUSD"),
    table(15, "Channel by quarter", f"SELECT year, quarter_name, channel_group, net_sales_usd, revenue_share_pct, gross_margin_usd, gross_margin_pct, units_sold, avg_basket_usd, discount_pct FROM {M}.mv_channel_quarter WHERE {YEAR} ORDER BY year DESC, quarter_name DESC, channel_group", 0, 30, 14, 9),
    table(16, "Promotion effect by channel", f"SELECT channel_group, promotion_code, sum(transactions) AS transactions, sum(net_sales_usd) AS net_sales_usd, sum(discount_usd) AS discount_usd, round(100*sum(gross_margin_usd)/nullif(sum(net_sales_usd),0),2) AS gross_margin_pct "
          f"FROM {M}.agg_promotion_effect WHERE {YEAR} GROUP BY 1,2 ORDER BY 1,2", 14, 30, 10, 9),
], vars_=("year",), desc="Where does revenue come from, is any channel diluting margin, and what do promotions cost?")

VEL = (f"SELECT velocity_rank AS rank, generic_name, therapeutic_class, disease_category, CASE WHEN is_cold_chain THEN 'Cold chain' ELSE 'Ambient' END AS storage, "
       f"total_units_per_day, pharmacy_units_per_day, round(hosp_consumed_90d/90.0,2) AS hospital_units_per_day, rank_in_class, velocity_class FROM {M}.agg_medicine_velocity WHERE {DIS} ")
C = bi("sdi-bi-c", "SDI | 8. BI C - Fast vs slow-moving medicines by therapeutic class", [
    stat(1, "Medicines ranked", f"SELECT count(*) AS skus FROM {M}.agg_medicine_velocity WHERE {DIS}", 0, 0),
    stat(2, "Fast movers (top 20 %)", f"SELECT count(*) AS skus FROM {M}.agg_medicine_velocity WHERE velocity_class LIKE 'Fast%' AND {DIS}", 4, 0),
    stat(3, "Slow movers (bottom 20 %)", f"SELECT count(*) AS skus FROM {M}.agg_medicine_velocity WHERE velocity_class LIKE 'Slow%' AND {DIS}", 8, 0),
    stat(4, "Cold-chain medicines", f"SELECT count(*) AS skus FROM {M}.agg_medicine_velocity WHERE is_cold_chain AND {DIS}", 12, 0),
    stat(5, "Best cold-chain rank", f"SELECT min(velocity_rank) AS rank FROM {M}.agg_medicine_velocity WHERE is_cold_chain", 16, 0),
    stat(6, "Velocity window ends", f"SELECT to_char(data_as_of,'YYYY-MM-DD') AS \"90 days to\" FROM {M}.agg_kpi_snapshot", 20, 0),
    bars(7, "Top 10 fast-moving medicines (units/day, last 90 days)", f"SELECT generic_name, pharmacy_units_per_day AS pharmacy, round(hosp_consumed_90d/90.0,2) AS hospital FROM {M}.agg_medicine_velocity WHERE {DIS} ORDER BY velocity_rank LIMIT 10", 0, 4, 12, 10, horizontal=True, stacking="normal"),
    bars(8, "Top 10 slow-moving medicines (units/day, last 90 days)", f"SELECT generic_name, pharmacy_units_per_day AS pharmacy, round(hosp_consumed_90d/90.0,2) AS hospital FROM {M}.agg_medicine_velocity WHERE {DIS} ORDER BY velocity_rank DESC LIMIT 10", 12, 4, 12, 10, horizontal=True, stacking="normal"),
    bars(9, "Cold-chain medicines: velocity and rank", f"SELECT '#' || velocity_rank || ' ' || generic_name || ' (' || therapeutic_class || ')' AS medicine, pharmacy_units_per_day AS pharmacy, round(hosp_consumed_90d/90.0,2) AS hospital FROM {M}.agg_medicine_velocity WHERE is_cold_chain ORDER BY velocity_rank", 0, 14, 12, 8, horizontal=True, stacking="normal"),
    bars(10, "Therapeutic classes by velocity (units/day, top 15)", f"SELECT therapeutic_class, total_units_per_day AS \"units/day\" FROM {M}.agg_class_velocity WHERE {DIS} ORDER BY 2 DESC LIMIT 15", 12, 14, 12, 8, horizontal=True),
    table(11, "Therapeutic class summary", f"SELECT therapeutic_class, disease_category, skus, fast_movers, slow_movers, CASE WHEN has_cold_chain THEN 'Yes' ELSE 'No' END AS cold_chain, total_units_per_day, net_sales_90d, fastest_medicine, slowest_medicine FROM {M}.agg_class_velocity WHERE {DIS} ORDER BY total_units_per_day DESC", 0, 22, 24, 9),
    table(12, "All medicines ranked by velocity", VEL + "ORDER BY velocity_rank", 0, 31, 24, 12),
], vars_=("disease",), desc="Which medicines move fast or slow, and where do the cold-chain products sit?")

BI = {"05_bi_overview": OVERVIEW, "06_bi_hospital_demand": A, "07_bi_channels": B, "08_bi_movers": C}

if __name__ == "__main__":
    for name, d in BI.items():
        (OUT / f"{name}.json").write_text(json.dumps(d, indent=2))
        print("wrote", name, len(d["panels"]), "panels")
