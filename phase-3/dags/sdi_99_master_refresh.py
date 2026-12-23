"""DAG 99 - Master refresh (demo button): one click = one full, observable pipeline refresh.

generate quarter  ->  batch ingestion (file-watcher)  ->  streaming micro-batch  ->  SDI transform/load
                  ->  Phase-2 inventory mart (warehouse snapshots, expiry, FEFO, replenishment)
                  ->  sensor stream (07)  ->  Phase-3 traceability & cold-chain mart
Each child DAG is triggered and awaited, so the Airflow Graph view shows the whole lineage and the
Grafana dashboards (auto-refresh 10 s) visibly move while it runs.  Run with refresh_no = 0, 1, 2.
"""
from airflow.decorators import dag
from airflow.models.param import Param
from airflow.operators.trigger_dagrun import TriggerDagRunOperator
from sdi_common import DEFAULT_ARGS, START, TAGS


@dag(dag_id="sdi_99_master_refresh", start_date=START, schedule=None, catchup=False,
     default_args={**DEFAULT_ARGS, "retries": 0}, tags=TAGS + ["master"], max_active_runs=1,
     params={"refresh_no": Param(1, type="integer", minimum=0)}, render_template_as_native_obj=True,
     doc_md=__doc__)
def sdi_99_master_refresh():
    kw = dict(wait_for_completion=True, poke_interval=10, reset_dag_run=True,
              allowed_states=["success"], failed_states=["failed"])
    gen = TriggerDagRunOperator(task_id="generate_new_quarter", trigger_dag_id="sdi_00_data_generator",
                                conf={"refresh_no": "{{ params.refresh_no }}", "force": False}, **kw)
    batch = TriggerDagRunOperator(task_id="batch_ingestion", trigger_dag_id="sdi_01_batch_ingestion", **kw)
    stream = TriggerDagRunOperator(task_id="stream_ingestion", trigger_dag_id="sdi_02_stream_ingestion", **kw)
    transform = TriggerDagRunOperator(task_id="transform_and_load", trigger_dag_id="sdi_03_transform_load", **kw)
    inventory = TriggerDagRunOperator(task_id="inventory_mart", trigger_dag_id="inv_04_inventory_mart", **kw)
    sensors = TriggerDagRunOperator(task_id="sensor_stream", trigger_dag_id="iot_05_sensor_stream", conf={"drain": True}, **kw)
    trace = TriggerDagRunOperator(task_id="traceability_mart", trigger_dag_id="trc_06_traceability_mart", **kw)
    gen >> batch >> stream >> transform >> inventory >> sensors >> trace


dag_obj = sdi_99_master_refresh()
