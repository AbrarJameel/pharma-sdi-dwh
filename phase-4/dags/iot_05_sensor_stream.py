"""DAG 05 - Phase 3: sensor stream, a micro-batch every 2 minutes.

  check_buffer          skip when no sensor event is waiting, or while the master refresh is still loading 01-04
  stream_sensor_events  producer / consumer threads: schema check, range check against the medicine limits, alert log,
                        newest state per sensor (ops.iot_live), COPY into ods.src_07_iot
  update_mart           triggers trc_06_traceability_mart, which loads only the new readings (watermark)
Started by ent_99_enterprise_master with {"drain": true} it empties the whole buffer in one run and leaves the mart update to the master.
"""
from datetime import timedelta

from airflow.decorators import dag, task
from airflow.exceptions import AirflowSkipException
from airflow.models.param import Param
from airflow.operators.trigger_dagrun import TriggerDagRunOperator
from sdi_common import DEFAULT_ARGS, START


@dag(dag_id="iot_05_sensor_stream", start_date=START, schedule=timedelta(minutes=2), catchup=False, max_active_runs=1,
     default_args={**DEFAULT_ARGS, "retries": 1}, tags=["dawh", "phase3", "streaming", "iot"],
     params={"drain": Param(False, type="boolean", description="empty the whole buffer in one run")}, doc_md=__doc__)
def iot_05_sensor_stream():

    @task
    def check_buffer(**ctx) -> str:
        from airflow.models import DagRun
        from airflow.utils.state import DagRunState
        from sdi.iot_stream import pending_buffer
        if not ctx["params"]["drain"] and DagRun.find(dag_id="ent_99_enterprise_master", state=DagRunState.RUNNING):
            raise AirflowSkipException("the master refresh is running and will start the stream itself")
        b = pending_buffer()
        if b is None:
            raise AirflowSkipException("no pending sensor events")
        return b.name

    @task
    def stream_sensor_events(buffer_name: str, **ctx) -> dict:
        from sdi.iot_stream import run_stream
        res = run_stream(ctx["run_id"], max_seconds=900 if ctx["params"]["drain"] else None)
        print(buffer_name, res)
        return res

    @task.short_circuit
    def mart_update_needed(res: dict, **ctx) -> bool:
        return res["ingested"] > 0 and not ctx["params"]["drain"]

    update = TriggerDagRunOperator(task_id="update_mart", trigger_dag_id="trc_06_traceability_mart", wait_for_completion=False)
    mart_update_needed(stream_sensor_events(check_buffer())) >> update


dag_obj = iot_05_sensor_stream()
