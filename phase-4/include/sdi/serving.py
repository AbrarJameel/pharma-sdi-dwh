"""Gold build, lake export (partitioned parquet) and publication to the Postgres serving layer."""
from __future__ import annotations

import shutil
import time

from sdi import config
from sdi.db import duck, duck_run_file, pg_conn, pg_run_file

GOLD_TABLES = ["agg_sales_monthly", "agg_channel_summary", "agg_hospital_monthly", "agg_forecast_accuracy",
               "agg_unfulfilled_by_medicine", "agg_medicine_velocity", "agg_sales_vs_demand", "agg_kpi_snapshot",
               "agg_hospital_scorecard", "agg_demand_matrix", "agg_shortage_watchlist", "agg_promotion_effect",
               "agg_region_sales", "agg_class_velocity", "agg_refresh_history"]
DIM_TABLES = ["dim_medicine", "dim_pharmacy", "dim_hospital", "dim_sales_profile"]
MVS = ["mv_channel_quarter", "mv_forecast_vs_actual_hospital", "mv_monthly_trend"]

_TYPE_MAP = {"VARCHAR": "text", "BOOLEAN": "boolean", "DATE": "date", "TIMESTAMP": "timestamp",
             "TIMESTAMP WITH TIME ZONE": "timestamptz", "DOUBLE": "double precision", "FLOAT": "real",
             "TINYINT": "smallint", "SMALLINT": "smallint", "INTEGER": "integer", "BIGINT": "bigint",
             "HUGEINT": "numeric", "UBIGINT": "numeric"}


def _pg_type(t: str) -> str:
    return "numeric" if t.startswith("DECIMAL") else _TYPE_MAP.get(t, "text")


def build_gold() -> dict:
    con = duck()
    t0 = time.perf_counter()
    duck_run_file(con, "gold.sql")
    rows = {t: con.execute(f"SELECT count(*) FROM gold.{t}").fetchone()[0] for t in GOLD_TABLES}
    con.close()
    return {"seconds": round(time.perf_counter() - t0, 2), "rows": rows}


def export_lake() -> dict:
    """Medallion 'gold' zone on disk: Hive-partitioned parquet (year/month) = table partitioning."""
    con = duck(read_only=True)
    out = config.LAKE_DIR / "gold"
    fact_dir = out / "fact_pharmacy_sales"
    if fact_dir.exists():
        shutil.rmtree(fact_dir)
    out.mkdir(parents=True, exist_ok=True)
    con.execute(f"""COPY (SELECT f.*, d.year AS sales_year, d.month_no AS sales_month
                         FROM dwh.fact_pharmacy_sales f JOIN dwh.dim_date d ON d.date_key = f.sales_date_key)
                    TO '{fact_dir}' (FORMAT PARQUET, PARTITION_BY (sales_year, sales_month), COMPRESSION ZSTD)""")
    con.execute(f"COPY dwh.fact_hospital_demand TO '{out / 'fact_hospital_demand.parquet'}' (FORMAT PARQUET)")
    for t in GOLD_TABLES:
        con.execute(f"COPY gold.{t} TO '{out / (t + '.parquet')}' (FORMAT PARQUET)")
    con.close()
    return {"partitions": len(list(fact_dir.glob("sales_year=*/sales_month=*")))}


def publish_to_postgres() -> dict:
    """Copy gold + current dimension rows into Postgres mart_serving and refresh materialized views."""
    published = publish_tables([("gold", x) for x in GOLD_TABLES] + [("dwh", x) for x in DIM_TABLES])
    pg_run_file("serving_postgres.sql")
    with pg_conn() as pg, pg.cursor() as cur:
        for mv in MVS:
            cur.execute(f"REFRESH MATERIALIZED VIEW mart_serving.{mv}")
    return published


def publish_tables(pairs: list[tuple[str, str]]) -> dict:
    """Copy DuckDB tables to Postgres mart_serving (create on first publish, truncate + COPY afterwards)."""
    con = duck(read_only=True)
    published = {}
    with pg_conn() as pg:
        cur = pg.cursor()
        for schema, t in pairs:
            desc = con.execute(f"DESCRIBE {schema}.{t}").fetchall()
            cols = [(r[0], _pg_type(r[1])) for r in desc]
            tmp = config.WAREHOUSE_DIR / f".publish_{t}.csv"
            con.execute(f"COPY (SELECT * FROM {schema}.{t}) TO '{tmp}' (FORMAT CSV, HEADER false)")
            cur.execute("""SELECT column_name FROM information_schema.columns WHERE table_schema = 'mart_serving'
                           AND table_name = %s ORDER BY ordinal_position""", (t,))
            existing = [r[0] for r in cur.fetchall()]
            if existing and existing != [c for c, _ in cols]:       # the model changed: recreate (views are rebuilt after publish)
                cur.execute(f"DROP TABLE mart_serving.{t} CASCADE")
                existing = []
            if not existing:
                ddl = ", ".join(f'"{c}" {ty}' for c, ty in cols)
                cur.execute(f"CREATE TABLE mart_serving.{t} ({ddl})")
            else:
                cur.execute(f"TRUNCATE mart_serving.{t}")
            with open(tmp) as fh:
                cur.copy_expert(f"COPY mart_serving.{t} FROM STDIN WITH (FORMAT csv)", fh)
            published[t] = cur.rowcount
            tmp.unlink()
        pg.commit()
    con.close()
    return published
