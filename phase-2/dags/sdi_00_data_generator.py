"""DAG 00 - Data Oversampling Layer.

Generates one new quarter of business for all 7 source files (refresh_no >= 1) or drops the
2023-2025 history into the landing zone (refresh_no = 0).  Output = Excel files in landing/
(picked up by the file-watcher DAG) + a POS event buffer (replayed by the streaming DAG).
"""
from airflow.decorators import dag, task
from airflow.models.param import Param
from sdi_common import DEFAULT_ARGS, START, TAGS


@dag(dag_id="sdi_00_data_generator", start_date=START, schedule=None, catchup=False,
     default_args=DEFAULT_ARGS, tags=TAGS + ["oversampling"], max_active_runs=1,
     params={"refresh_no": Param(1, type="integer", minimum=0, description="0 = history, 1 = Q1-2026, 2 = Q2-2026 ..."),
             "force": Param(False, type="boolean")},
     doc_md=__doc__)
def sdi_00_data_generator():

    @task
    def init_infrastructure():
        from sdi import pipeline
        pipeline.init_infrastructure()

    @task
    def generate_refresh(**ctx):
        from sdi import pipeline
        p = ctx["params"]
        stats = pipeline.generate(int(p["refresh_no"]), bool(p["force"]))
        return [{k: s[k] for k in ("domain_code", "file_name", "target", "rows_generated", "bad_rows_injected")}
                for s in stats]

    @task
    def report(stats: list):
        total = sum(s["rows_generated"] for s in stats)
        print(f"generated {len(stats)} files / {total:,} rows")
        for s in stats:
            print(s)

    init = init_infrastructure()
    stats = generate_refresh()
    init >> stats
    report(stats)


dag_obj = sdi_00_data_generator()
