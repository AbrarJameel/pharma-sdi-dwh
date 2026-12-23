"""Keeps the key figures of dashboards 15-19 after each load, so the report can compare first load, refresh 1 and refresh 2.
    SDI_PG_DSN=... python scripts/save_refresh_state.py <refresh_no>      -> docs/img/trc_refresh_state.csv"""
import os
import sys
from pathlib import Path

import pandas as pd
import psycopg2

OUT = Path(__file__).resolve().parents[1] / "docs" / "img" / "trc_refresh_state.csv"
n = int(sys.argv[1])
con = psycopg2.connect(os.getenv("SDI_PG_DSN", "host=localhost port=5433 dbname=pharma_dwh user=airflow password=airflow"))
k = pd.read_sql("SELECT * FROM mart_serving.trc_kpi", con)
last = int(pd.read_sql("SELECT max(refresh_no) n FROM mart_serving.trc_refresh_history", con).n[0])
assert last == n, f"the mart shows refresh {last}, not {n}"
k.insert(0, "refresh_no", n)
k["freight_12m_usd"] = float(pd.read_sql("SELECT sum(freight_usd) f FROM mart_serving.trc_carrier_scorecard WHERE period = 'Last 12 months'", con).f[0])
old = pd.read_csv(OUT) if OUT.exists() else pd.DataFrame()
if len(old):
    old = old[old.refresh_no != n]
pd.concat([old, k.astype({"data_as_of": str})]).sort_values("refresh_no").to_csv(OUT, index=False)
print(k.T.to_string())
