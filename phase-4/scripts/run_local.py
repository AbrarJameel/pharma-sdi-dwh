"""Run the whole pipeline (Phase 1 SDI mart + Phase 2 inventory mart + Phase 3 traceability mart + Phase 4 enterprise plan) without Airflow (same task functions, same order as the DAGs).

    python scripts/run_local.py 0      # bootstrap history 2023-2025
    python scripts/run_local.py 1      # refresh 1 (Q1-2026)
    python scripts/run_local.py 2      # refresh 2 (Q2-2026)
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "include"))

from sdi import ingestion, inventory, iot_stream, enterprise, pipeline, query_layer, serving, storage_metrics, streaming, traceability  # noqa: E402


def main(n: int) -> None:
    t0 = time.time()
    pipeline.init_infrastructure()
    print("generate", json.dumps(pipeline.generate(n), default=str)[:600])
    for f in ingestion.discover_new_files():
        print("ingest", ingestion.ingest_file(f, f"local_R{n}"))
    while streaming.pending_buffer() is not None:
        print("stream", streaming.run_stream(f"local_R{n}"))
    res = pipeline.transform(f"local_R{n}", n)
    print("transform", {k: v for k, v in res.items() if k != "dq"})
    print("dq", [(d["check_name"], d["target_table"], d["failed_rows"]) for d in res["dq"] if d["failed_rows"]])
    print("gold", serving.build_gold())
    print("lake", serving.export_lake())
    print("publish", serving.publish_to_postgres())
    inv = inventory.run_all(f"local_R{n}", n)        # Phase 2: inventory, expiry & replenishment mart
    print("inventory", {k: v for k, v in inv.items() if k not in ("dq", "serving")})
    print("inventory dq", [(d["check_name"], d["failed_rows"]) for d in inv["dq"] if d["failed_rows"]])
    while iot_stream.pending_buffer() is not None:   # Phase 3: sensor stream, then the traceability mart
        print("sensor stream", iot_stream.run_stream(f"local_R{n}", max_seconds=900, eps=400))
    trc = traceability.run_all(f"local_R{n}", n)
    print("traceability", {k: v for k, v in trc.items() if k not in ("dq", "serving")})
    print("traceability dq", [(d["check_name"], d["failed_rows"]) for d in trc["dq"] if d["failed_rows"]])
    ent = enterprise.run_all(f"local_R{n}", n)        # Phase 4: one plan for the whole chain
    print("enterprise", {k: v for k, v in ent.items() if k != "serving"})
    query_layer.ensure_indexes()
    print("storage", len(storage_metrics.snapshot(n)))
    print("queries", query_layer.run_benchmark(n))
    print(f"done in {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main(int(sys.argv[1]))
