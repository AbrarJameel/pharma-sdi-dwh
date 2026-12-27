"""Shared defaults of all DAGs: owner, include path, retry policies and the callbacks that make every retry visible."""
import sys
from datetime import datetime, timedelta

sys.path.insert(0, "/opt/airflow/include")

START = datetime(2026, 11, 1)
TAGS = ["dawh", "phase1", "sdi"]


def _record(ctx, event):
    try:
        from sdi.db import pg_exec
        ti = ctx["task_instance"]
        pg_exec("INSERT INTO ops.task_event (dag_id, task_id, run_id, try_number, event, message) VALUES (%s,%s,%s,%s,%s,%s)",
                (ti.dag_id, ti.task_id, ti.run_id, ti.try_number, event, str(ctx.get("exception") or "")[:300]))
    except Exception as exc:                 # a problem in the log must never break the pipeline
        print("task event not written:", exc)


def on_retry(ctx):
    _record(ctx, "RETRY")


def on_failure(ctx):
    _record(ctx, "FAILED")


# One policy per kind of work. The waiting time doubles after every try (exponential backoff).
RETRY = {
    "default":   dict(retries=2, retry_delay=timedelta(seconds=30), retry_exponential_backoff=True, max_retry_delay=timedelta(minutes=5), execution_timeout=timedelta(minutes=30)),
    "warehouse": dict(retries=4, retry_delay=timedelta(seconds=20), retry_exponential_backoff=True, max_retry_delay=timedelta(minutes=3), execution_timeout=timedelta(minutes=20)),   # DuckDB has one writer
    "live":      dict(retries=1, retry_delay=timedelta(seconds=15), execution_timeout=timedelta(minutes=2)),       # the next run comes in two minutes anyway
    "master":    dict(retries=0),                                                                                 # the child DAGs retry themselves
}
DEFAULT_ARGS = {"owner": "sdi-team", "depends_on_past": False, "on_retry_callback": on_retry, "on_failure_callback": on_failure, **RETRY["default"]}
MASTER = "ent_99_enterprise_master"


def report_ready(mart: str):
    """Last task of every mart: tells the cross-mart sensors that this mart is complete."""
    from airflow.decorators import task

    @task(task_id="report_ready")
    def run(**ctx):
        from sdi import pipeline
        from sdi.enterprise import mark_ready
        res = mark_ready(mart, pipeline.current_refresh(), ctx["run_id"])
        print(res)
        return res
    return run()
