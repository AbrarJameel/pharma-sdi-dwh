"""DAG 07 - Phase 4: Enterprise Fact Constellation (joins the sales, inventory and cold-chain marts into one plan).

The master DAG starts it together with the refresh; three cross-mart sensors hold it back until each mart reports "ready".
  wait_for_*            MartReadySensor: sales & demand, inventory, traceability complete for THIS refresh (not an older one)
  build_constellation   BridgeHospitalSupply, FactNetworkMonth (each fact summed first, then joined)
  build_decisions       usable stock -> transfers and orders -> patients first -> FactInventoryDecision
  simulate_40_days      no plan / inventory plan alone / enterprise plan
  cross_mart_checks     14 checks: the marts must agree with each other
  guard_rules           a broken rule (for example a blocked pack in a transfer) stops the run: nothing is published
  publish               parquet lake + Postgres, then the live simulation starts again from the new plan
Params: test_retry = true lets the first try of build_constellation fail on purpose, to show the retry policy.
"""
from airflow.decorators import dag, task, task_group
from airflow.models.param import Param
from ent_sensors import MartReadySensor
from sdi_common import DEFAULT_ARGS, RETRY, START, report_ready


@dag(dag_id="ent_07_enterprise_constellation", start_date=START, schedule=None, catchup=False, max_active_runs=1, default_args={**DEFAULT_ARGS, **RETRY["warehouse"]}, tags=["dawh", "phase4", "enterprise"], doc_md=__doc__,
     params={"refresh_no": Param(2, type="integer", minimum=0), "since": Param("", type="string", description="only accept marts that finished after this time"), "test_retry": Param(False, type="boolean")}, render_template_as_native_obj=False)
def ent_07_enterprise_constellation():
    waits = [MartReadySensor(task_id=f"wait_for_{m}", mart=m) for m in ("sales_demand", "inventory", "traceability")]

    def step(task_id, *methods):
        @task(task_id=task_id)
        def run(**ctx):
            from sdi.enterprise import Enterprise
            if task_id == "build_constellation" and ctx["params"]["test_retry"] and ctx["ti"].try_number == 1:
                raise RuntimeError("test of the retry policy: this first try fails on purpose")
            e = Enterprise(ctx["run_id"], int(ctx["params"]["refresh_no"]))
            try:
                res = {m: getattr(e, m)() for m in methods}
            finally:
                e.close()
            print(res)
            return str(res)[:900]
        return run()

    @task_group(group_id="publish")
    def publish():
        @task
        def export_lake():
            from sdi.enterprise import export_lake as f
            return f()

        @task
        def publish_serving():
            from sdi.enterprise import publish as f
            return f()
        [export_lake(), publish_serving()]

    @task(trigger_rule="none_failed_min_one_success")
    def storage_and_queries(**ctx):
        from sdi import query_layer, storage_metrics
        n = int(ctx["params"]["refresh_no"])
        return {"objects": len(storage_metrics.snapshot(n)), "queries": query_layer.run_benchmark(n)}

    chain = [step("build_constellation", "build_constellation"), step("build_decisions", "build_decisions"), step("simulate_40_days", "simulate"), step("cross_mart_checks", "reconcile"), step("guard_rules", "check_rules")]
    waits >> chain[0]
    for a, b in zip(chain, chain[1:]):
        a >> b
    chain[-1] >> publish() >> report_ready("enterprise") >> storage_and_queries()


dag_obj = ent_07_enterprise_constellation()
