"""DAG 03 - Transformation & Dimensional Modelling (ODS -> DuckDB star schema -> gold -> serving).

Triggered by the ingestion DAGs (max_active_runs=1 queues concurrent triggers).
  extract deltas (watermark)  -> SCD2 dims + junk dim + facts (one DuckDB transaction)
  -> data-quality checks -> gold aggregates -> partitioned parquet lake + Postgres serving/MVs
  -> storage metrics snapshot -> query-layer benchmark (dashboards then refresh themselves)
"""
from airflow.decorators import dag, task, task_group
from sdi_common import DEFAULT_ARGS, RETRY, START, TAGS, report_ready


@dag(dag_id="sdi_03_transform_load", start_date=START, schedule=None, catchup=False,
     default_args={**DEFAULT_ARGS, **RETRY["warehouse"]}, tags=TAGS + ["transformation", "dwh"], max_active_runs=1, doc_md=__doc__)
def sdi_03_transform_load():

    @task
    def load_dimensions_and_facts(**ctx) -> dict:
        from sdi import pipeline
        res = pipeline.transform(ctx["run_id"], pipeline.current_refresh())
        bad = [d for d in res["dq"] if d["failed_rows"]]
        print({k: v for k, v in res.items() if k != "dq"})
        if bad:
            print("DQ warnings:", bad)
        return {"sales_inserted": res["sales_inserted"], "demand_inserted": res["demand_inserted"]}

    @task_group(group_id="publish")
    def publish():
        @task
        def build_gold():
            from sdi.serving import build_gold as f
            return f()

        @task
        def export_lake():
            from sdi.serving import export_lake as f
            return f()

        @task
        def publish_serving():
            from sdi.serving import publish_to_postgres as f
            return f()

        g = build_gold()
        g >> [export_lake(), publish_serving()]

    @task(trigger_rule="all_done")
    def storage_snapshot():
        from sdi import pipeline, storage_metrics
        return len(storage_metrics.snapshot(pipeline.current_refresh()))

    @task
    def query_benchmark():
        from sdi import pipeline, query_layer
        query_layer.ensure_indexes()
        return query_layer.run_benchmark(pipeline.current_refresh())

    load_dimensions_and_facts() >> publish() >> report_ready("sales_demand") >> storage_snapshot() >> query_benchmark()


dag_obj = sdi_03_transform_load()
