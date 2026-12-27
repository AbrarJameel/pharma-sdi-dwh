"""Thin task functions shared by the Airflow DAGs and scripts/run_local.py (one function = one task)."""
from __future__ import annotations

from sdi import config
from sdi.db import pg_exec, pg_run_file


def init_infrastructure() -> None:
    config.ensure_dirs()
    pg_run_file("ddl_postgres.sql")


def set_current_refresh(n: int) -> None:
    pg_exec("UPDATE ops.pipeline_state SET v=%s WHERE k='current_refresh_no'", (str(n),))


def generate(refresh_no: int, force: bool = False) -> list[dict]:
    from sdi.generator import RefreshGenerator, bootstrap_history, log_generation
    stats = bootstrap_history() if refresh_no == 0 else RefreshGenerator(refresh_no).run(force=force)
    if stats:
        log_generation(stats)
    set_current_refresh(refresh_no)
    return stats


def transform(dag_run_id: str, refresh_no: int | None) -> dict:
    from sdi.transform import Transformer
    t = Transformer(dag_run_id, refresh_no)
    try:
        res = t.run_dimensions_and_facts()
        res["dq"] = t.data_quality()
    finally:
        t.close()
    return res


def current_refresh() -> int:
    from sdi.db import pg_query
    return int(pg_query("SELECT v FROM ops.pipeline_state WHERE k='current_refresh_no'").v[0])
