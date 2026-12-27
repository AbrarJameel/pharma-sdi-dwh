"""DAG 99 - Phase 4: enterprise master. One click = a new quarter for all seven files, all marts, one plan.

    generate -> batch files -> sales stream -> sales & demand mart -> inventory mart -> sensor stream -> traceability mart
         \\-> enterprise constellation (starts at once, its cross-mart sensors wait for the three marts)
Run with refresh_no = 0, 1, 2. The marts write one after the other because DuckDB allows one writer; the sensors make the order safe
even if somebody starts a mart by hand. Every child DAG has its own retry policy, so the master itself never retries.
"""
from airflow.decorators import dag, task
from airflow.models.param import Param
from airflow.operators.trigger_dagrun import TriggerDagRunOperator
from sdi_common import DEFAULT_ARGS, RETRY, START


@dag(dag_id="ent_99_enterprise_master", start_date=START, schedule=None, catchup=False, default_args={**DEFAULT_ARGS, **RETRY["master"]}, tags=["dawh", "phase4", "master"], max_active_runs=1,
     params={"refresh_no": Param(1, type="integer", minimum=0), "test_retry": Param(False, type="boolean", description="let one task fail once, to show the retry")}, render_template_as_native_obj=True, doc_md=__doc__)
def ent_99_enterprise_master():
    kw = dict(wait_for_completion=True, poke_interval=10, reset_dag_run=True, allowed_states=["success"], failed_states=["failed"])
    run = lambda task_id, dag_id, **conf: TriggerDagRunOperator(task_id=task_id, trigger_dag_id=dag_id, **({"conf": conf} if conf else {}), **kw)  # noqa: E731
    chain = [run("generate_new_quarter", "sdi_00_data_generator", refresh_no="{{ params.refresh_no }}", force=False), run("batch_ingestion", "sdi_01_batch_ingestion"), run("stream_ingestion", "sdi_02_stream_ingestion"),
             run("sales_demand_mart", "sdi_03_transform_load"), run("inventory_mart", "inv_04_inventory_mart"), run("sensor_stream", "iot_05_sensor_stream", drain=True), run("traceability_mart", "trc_06_traceability_mart")]
    for a, b in zip(chain, chain[1:]):
        a >> b
    enterprise = run("enterprise_constellation", "ent_07_enterprise_constellation", refresh_no="{{ params.refresh_no }}", since="{{ dag_run.start_date.isoformat() }}", test_retry="{{ params.test_retry }}")

    @task
    def all_marts_agree(**ctx):
        from sdi.db import pg_query
        r = pg_query("SELECT status, count(*) n FROM mart_serving.ent_reconcile GROUP BY 1").set_index("status").n.to_dict()
        if r.get("WARN"):
            raise ValueError(f"the marts do not agree: {r}")
        return {k: int(v) for k, v in r.items()}
    [chain[-1], enterprise] >> all_marts_agree()


dag_obj = ent_99_enterprise_master()
