"""DAG 01 - Batch Ingestion (automated file-watcher -> ODS staging in Postgres).

Runs every 2 minutes.  A sensor (Python file-watcher, sha256 registry = idempotent) waits for new
Excel/CSV files in landing/; each file becomes one mapped task (dynamic task mapping) that reads,
validates (price > 0, valid dates, non-null SKU) and COPYs into ods.<table>, logging duration,
rows and status to ops.batch_load_log.  When files were loaded, the transformation DAG is triggered.
"""
from datetime import timedelta

from airflow.decorators import dag, task
from airflow.operators.trigger_dagrun import TriggerDagRunOperator
from airflow.sensors.python import PythonSensor
from sdi_common import DEFAULT_ARGS, START, TAGS


def _new_files(**ctx) -> bool:
    from sdi.ingestion import discover_new_files
    files = discover_new_files()
    ctx["ti"].xcom_push(key="files", value=files)
    return len(files) > 0


@dag(dag_id="sdi_01_batch_ingestion", start_date=START, schedule=timedelta(minutes=2), catchup=False,
     default_args=DEFAULT_ARGS, tags=TAGS + ["ingestion"], max_active_runs=1, doc_md=__doc__)
def sdi_01_batch_ingestion():

    watch = PythonSensor(task_id="watch_landing_zone", python_callable=_new_files, poke_interval=15,
                         timeout=100, mode="reschedule", soft_fail=True)

    @task
    def list_files(**ctx) -> list[str]:
        return ctx["ti"].xcom_pull(task_ids="watch_landing_zone", key="files") or []

    @task(max_active_tis_per_dag=4)
    def ingest(path: str, **ctx) -> dict:
        from sdi.ingestion import ingest_file
        return ingest_file(path, ctx["run_id"])

    @task
    def summarize(results: list) -> int:
        for r in results:
            print(r)
        return sum(r["rows_loaded"] for r in results)

    files = list_files()
    loaded = summarize(ingest.expand(path=files))
    trigger = TriggerDagRunOperator(task_id="trigger_transformation", trigger_dag_id="sdi_03_transform_load",
                                    wait_for_completion=False, reset_dag_run=False)
    watch >> files
    loaded >> trigger


dag_obj = sdi_01_batch_ingestion()
