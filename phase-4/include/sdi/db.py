"""Database helpers: Postgres (ODS / ops / serving) and DuckDB (dimensional mart)."""
from __future__ import annotations

import io
import time
from contextlib import contextmanager
from pathlib import Path

import duckdb
import pandas as pd
import psycopg2

from sdi import config

SQL_DIR = Path(__file__).parent / "sql"


# ------------------------------------------------------------------ postgres
@contextmanager
def pg_conn():
    conn = psycopg2.connect(config.PG_DSN)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def pg_exec(sql: str, params=None) -> None:
    with pg_conn() as c, c.cursor() as cur:
        cur.execute(sql, params)


def pg_query(sql: str, params=None) -> pd.DataFrame:
    with pg_conn() as c, c.cursor() as cur:
        cur.execute(sql, params)
        cols = [d[0] for d in cur.description]
        return pd.DataFrame(cur.fetchall(), columns=cols)


def pg_run_file(name: str) -> None:
    pg_exec((SQL_DIR / name).read_text())


def pg_copy_df(df: pd.DataFrame, table: str, columns: list[str], conn=None) -> int:
    """Bulk insert with COPY FROM STDIN (10-50x faster than INSERT)."""
    buf = io.StringIO()
    df[columns].to_csv(buf, index=False, header=False)
    buf.seek(0)
    cols = ", ".join(f'"{c.lower()}"' for c in columns)
    sql = f"COPY {table} ({cols}) FROM STDIN WITH (FORMAT csv)"
    if conn is not None:
        with conn.cursor() as cur:
            cur.copy_expert(sql, buf)
    else:
        with pg_conn() as c, c.cursor() as cur:
            cur.copy_expert(sql, buf)
    return len(df)


def pg_export_csv(sql: str) -> io.StringIO:
    """Stream a query result out of Postgres as CSV (used to move ODS deltas into DuckDB)."""
    buf = io.StringIO()
    with pg_conn() as c, c.cursor() as cur:
        cur.copy_expert(f"COPY ({sql}) TO STDOUT WITH (FORMAT csv, HEADER true)", buf)
    buf.seek(0)
    return buf


# ------------------------------------------------------------------ duckdb
def duck(read_only: bool = False) -> duckdb.DuckDBPyConnection:
    config.WAREHOUSE_DIR.mkdir(parents=True, exist_ok=True)
    for attempt in range(40):       # DuckDB allows one writer process: wait up to ~2 min for the other DAG
        try:
            return duckdb.connect(str(config.DUCKDB_PATH), read_only=read_only)
        except duckdb.IOException as exc:
            if "lock" not in str(exc).lower() or attempt == 39:
                raise
            time.sleep(3)


def duck_run_file(con: duckdb.DuckDBPyConnection, name: str, **fmt) -> None:
    sql = (SQL_DIR / name).read_text()
    if fmt:
        sql = sql.format(**fmt)
    con.execute(sql)


class Timer:
    def __enter__(self):
        self.t0 = time.perf_counter()
        return self

    def __exit__(self, *exc):
        self.seconds = time.perf_counter() - self.t0
        return False
