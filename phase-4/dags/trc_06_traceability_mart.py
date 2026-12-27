"""DAG 06 - Phase 3: End-to-End Traceability & Cold Chain mart (07 telemetry + 03 deliveries + 04 lots -> DuckDB -> serving).

Triggered by iot_05_sensor_stream after every micro-batch and by ent_99_enterprise_master after the inventory mart.
  dimensions_ready   short-circuit until the Phase-1 / Phase-2 dimensions and facts exist
  extract_readings   ODS delta of 07 above the watermark (batch file and stream together)
  load_dimensions    DimDevice, DimStorageZone, DimVehicle, DimTelemetryProfile, DimHour
  load_readings      FactSensorReading with the dynamic range check
  build_exposure     hourly exposure table, excursion events, exposed lots
  finalize_and_dq    watermark + 13 data-quality checks
  publish            gold tables -> 4 rules -> parquet lake + Postgres serving
"""
from airflow.decorators import dag, task, task_group
from sdi_common import DEFAULT_ARGS, RETRY, START, report_ready


def _mart(ctx):
    from sdi import pipeline
    from sdi.traceability import TraceabilityMart
    return TraceabilityMart(ctx["run_id"], pipeline.current_refresh())


@dag(dag_id="trc_06_traceability_mart", start_date=START, schedule=None, catchup=False, max_active_runs=1,
     default_args={**DEFAULT_ARGS, **RETRY["warehouse"]}, tags=["dawh", "phase3", "traceability", "dwh"], doc_md=__doc__)
def trc_06_traceability_mart():

    @task.short_circuit
    def dimensions_ready() -> bool:
        from sdi.traceability import ready
        return ready()

    def step(name):
        @task(task_id=name[0])
        def run(**ctx):
            m = _mart(ctx)
            try:
                res = getattr(m, name[1])()
            finally:
                m.close()
            print(res)
            return res
        return run()

    @task_group(group_id="publish")
    def publish():
        @task
        def build_gold():
            from sdi.traceability import build_gold as f
            return f()

        @task
        def export_lake():
            from sdi.traceability import export_lake as f
            return f()

        @task
        def publish_serving():
            from sdi.traceability import publish as f
            return f()

        build_gold() >> [export_lake(), publish_serving()]

    @task(trigger_rule="none_failed_min_one_success")
    def storage_and_queries():
        from sdi import pipeline, query_layer, storage_metrics
        n = pipeline.current_refresh()
        return {"objects": len(storage_metrics.snapshot(n)), "queries": query_layer.run_benchmark(n)}

    chain = [dimensions_ready()] + [step(s) for s in (("extract_readings", "extract"), ("load_dimensions", "load_dimensions"),
             ("load_readings", "load_readings"), ("build_exposure", "build_exposure"), ("finalize_and_dq", "finalize"))]
    for a, b in zip(chain, chain[1:]):
        a >> b
    chain[-1] >> publish() >> report_ready("traceability") >> storage_and_queries()


dag_obj = trc_06_traceability_mart()
