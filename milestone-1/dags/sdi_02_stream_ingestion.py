"""DAG 02 - Streaming Ingestion (real-time POS events, micro-batch every 5 minutes).

Each run replays pending POS events from the stream buffer for up to SDI_STREAM_MAX_SECONDS
(producer/consumer threads, ~120 events/s with a +/-35 % wave), validates each event in a
try/except block, commits micro-batches of 200 to the ODS and records throughput per second,
end-to-end latency and malformed counts (ops.stream_run_log / ops.stream_metrics_sec).
"""
from datetime import timedelta

from airflow.decorators import dag, task
from airflow.exceptions import AirflowSkipException
from airflow.operators.trigger_dagrun import TriggerDagRunOperator
from sdi_common import DEFAULT_ARGS, START, TAGS


@dag(dag_id="sdi_02_stream_ingestion", start_date=START, schedule=timedelta(minutes=5), catchup=False,
     default_args={**DEFAULT_ARGS, "retries": 1}, tags=TAGS + ["streaming"], max_active_runs=1, doc_md=__doc__)
def sdi_02_stream_ingestion():

    @task
    def check_buffer():
        from sdi.streaming import pending_buffer
        b = pending_buffer()
        if b is None:
            raise AirflowSkipException("no pending POS events")
        return b.name

    @task
    def stream_microbatch(buffer_name: str, **ctx) -> dict:
        from sdi.streaming import run_stream
        res = run_stream(ctx["run_id"])
        print(buffer_name, res)
        return res

    trigger = TriggerDagRunOperator(task_id="trigger_transformation", trigger_dag_id="sdi_03_transform_load",
                                    wait_for_completion=False)
    stream_microbatch(check_buffer()) >> trigger


dag_obj = sdi_02_stream_ingestion()
