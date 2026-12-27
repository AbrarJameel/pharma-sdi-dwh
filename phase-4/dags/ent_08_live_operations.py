"""DAG 08 - Phase 4: micro-batch of the 24/7 simulation (every 2 minutes): new live events -> FactLiveEvent in DuckDB.

Skips itself while the master refresh is running (DuckDB has one writer); the events wait in Postgres and nothing is lost.
"""
from datetime import timedelta

from airflow.decorators import dag, task
from airflow.exceptions import AirflowSkipException
from sdi_common import DEFAULT_ARGS, MASTER, RETRY, START


def on_sla_miss(dag, task_list, blocking_task_list, slas, blocking_tis):
    from sdi.db import pg_exec
    for s in slas:
        pg_exec("INSERT INTO ops.task_event (dag_id, task_id, run_id, event, message) VALUES (%s,%s,%s,'SLA MISS','not finished in time')", (s.dag_id, s.task_id, str(s.execution_date)))


@dag(dag_id="ent_08_live_operations", start_date=START, schedule=timedelta(minutes=2), catchup=False, max_active_runs=1, default_args={**DEFAULT_ARGS, **RETRY["live"], "sla": timedelta(minutes=5)}, sla_miss_callback=on_sla_miss,
     tags=["dawh", "phase4", "live"], doc_md=__doc__)
def ent_08_live_operations():
    @task
    def warehouse_is_free():
        from airflow.models import DagRun
        from airflow.utils.state import DagRunState
        from sdi.enterprise import mart_ready
        from sdi.pipeline import current_refresh
        if DagRun.find(dag_id=MASTER, state=DagRunState.RUNNING):
            raise AirflowSkipException("the master refresh is running, the events wait")
        if not mart_ready("enterprise", current_refresh()):
            raise AirflowSkipException("no enterprise plan yet")

    @task
    def load_live_events():
        from sdi.live_ops import load_to_warehouse
        return load_to_warehouse()

    warehouse_is_free() >> load_live_events()


dag_obj = ent_08_live_operations()
