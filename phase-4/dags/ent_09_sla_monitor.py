"""DAG 09 - Phase 4: SLA monitor (every 2 minutes). Compares the pipeline with the promises in ops.sla_policy.

Checks how long each DAG took, how old the data is, whether the simulator threads are alive, how late the events are, whether tasks failed and
whether the marts agree. It reads the Airflow metadata database and the ops tables only, so it also works while the warehouse is busy.
"""
from datetime import timedelta

from airflow.decorators import dag, task
from sdi_common import DEFAULT_ARGS, RETRY, START


@dag(dag_id="ent_09_sla_monitor", start_date=START, schedule=timedelta(minutes=2), catchup=False, max_active_runs=1, default_args={**DEFAULT_ARGS, **RETRY["live"]}, tags=["dawh", "phase4", "observability"], doc_md=__doc__)
def ent_09_sla_monitor():
    @task
    def copy_airflow_health():
        from sdi.sla import copy_airflow_health as f
        return f()

    @task
    def check_promises():
        from sdi.sla import check_promises as f
        res = f()
        print(res)
        return res

    copy_airflow_health() >> check_promises()


dag_obj = ent_09_sla_monitor()
