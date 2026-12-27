"""DAG 04 - Phase 2: Inventory, Expiry & Replenishment mart (daily warehouse snapshots -> DuckDB -> gold -> serving).

Runs daily (@daily) and is also triggered by ent_99_enterprise_master after sdi_03 (DimMedicine / DimDate are conformed
with the SDI mart).
  ready_to_run            short-circuit: a scheduled daily run only goes ahead when no refresh is in flight and the
                          conformed DimMedicine exists (a triggered run always goes ahead)
  extract_snapshot_days   ODS deltas of 02 manufacturing, 03 deliveries, 04 warehouse lot snapshots (watermark)
                          -> returns the SnapshotDate partitions (months) that received new days
  load_dims_and_supply    DimWarehouse / DimPlant / DimCarrier (SCD1), DimBatch (+ inferred members),
                          DimInventoryProfile (junk), FactManufacturingBatch, FactInboundDelivery
  load_snapshot_partition dynamic task mapping: one task per SnapshotDate month -> FactInventorySnapshot
  finalize_and_dq         watermarks + 13 data-quality checks
  publish                 gold metrics (stockout risk, FEFO %, shelf life, near-expiry) -> partitioned lake + Postgres
  storage + queries       storage snapshot and query-layer benchmark (inventory widgets included)
"""
from airflow.decorators import dag, task, task_group
from sdi_common import DEFAULT_ARGS, RETRY, START, TAGS, report_ready


@dag(dag_id="inv_04_inventory_mart", start_date=START, schedule="@daily", catchup=False,
     default_args={**DEFAULT_ARGS, **RETRY["warehouse"]}, tags=[t for t in TAGS if t != "phase1"] + ["phase2", "inventory"],
     max_active_runs=1, doc_md=__doc__)
def inv_04_inventory_mart():

    @task.short_circuit
    def ready_to_run(**ctx) -> bool:
        from airflow.models import DagRun
        from airflow.utils.state import DagRunState
        from airflow.utils.types import DagRunType
        if ctx["dag_run"].run_type != DagRunType.SCHEDULED:
            return True                                   # triggered by the master refresh (or by hand)
        for dag_id in ("ent_99_enterprise_master", "sdi_03_transform_load"):
            for state in (DagRunState.RUNNING, DagRunState.QUEUED):
                if DagRun.find(dag_id=dag_id, state=state):
                    print(f"{dag_id} is {state}: the daily run skips, the refresh will trigger this DAG itself")
                    return False
        try:
            from sdi.db import duck
            con = duck(read_only=True)
            ok = con.execute("SELECT count(*) FROM duckdb_tables() WHERE schema_name = 'dwh' AND table_name = 'dim_medicine'").fetchone()[0] > 0
            con.close()
        except Exception as e:                            # no warehouse yet (before refresh 0)
            print("warehouse not ready:", e)
            return False
        print("daily run: extracting any snapshot days that arrived since the last load" if ok else "DimMedicine not loaded yet")
        return ok

    @task
    def extract_snapshot_days(**ctx) -> list[str]:
        from sdi import pipeline
        from sdi.inventory import InventoryMart
        m = InventoryMart(ctx["run_id"], pipeline.current_refresh())
        try:
            months = m.extract()
        finally:
            m.close()
        print("snapshot partitions with new days:", months)
        return months

    @task
    def load_dims_and_supply(**ctx) -> dict:
        from sdi import pipeline
        from sdi.inventory import InventoryMart
        m = InventoryMart(ctx["run_id"], pipeline.current_refresh())
        try:
            return m.load_dimensions_and_facts()
        finally:
            m.close()

    @task(max_active_tis_per_dag=1)          # DuckDB has a single writer: partitions load one after another
    def load_snapshot_partition(month: str, **ctx) -> dict:
        from sdi import pipeline
        from sdi.inventory import InventoryMart
        m = InventoryMart(ctx["run_id"], pipeline.current_refresh())
        try:
            return m.load_partition(month)
        finally:
            m.close()

    @task(trigger_rule="none_failed")
    def finalize_and_dq(**ctx) -> dict:
        from sdi import pipeline
        from sdi.inventory import InventoryMart
        m = InventoryMart(ctx["run_id"], pipeline.current_refresh())
        try:
            res = m.finalize()
        finally:
            m.close()
        warn = [d for d in res["dq"] if d["failed_rows"]]
        if warn:
            print("DQ warnings:", warn)
        return {k: v for k, v in res.items() if k != "dq"}

    @task_group(group_id="publish")
    def publish():
        @task
        def build_gold():
            from sdi.inventory import build_gold as f
            return f()

        @task
        def export_lake():
            from sdi.inventory import export_lake as f
            return f()

        @task
        def publish_serving():
            from sdi.inventory import publish as f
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
        return query_layer.run_benchmark(pipeline.current_refresh())

    gate = ready_to_run()
    months = extract_snapshot_days()
    gate >> months
    dims = load_dims_and_supply()
    parts = load_snapshot_partition.expand(month=months)
    months >> dims >> parts >> finalize_and_dq() >> publish() >> report_ready("inventory") >> storage_snapshot() >> query_benchmark()


dag_obj = inv_04_inventory_mart()
