"""Reset the SDI pipeline to an empty state (for a clean demo recording).

    docker compose exec airflow-scheduler python /opt/airflow/scripts/reset_pipeline.py
then trigger ent_99_enterprise_master with {"refresh_no": 0}, then 1, then 2.

Drops the Postgres schemas ods / ops / mart_serving, deletes the DuckDB mart, the generator state and
everything in landing / archive / rejected / stream_buffer / lake.  The 7 source CSVs are kept.
"""
import shutil
import sys
from pathlib import Path

sys.path.insert(0, "/opt/airflow/include")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "include"))

from sdi import config  # noqa: E402
from sdi.db import pg_exec  # noqa: E402

if __name__ == "__main__":
    pg_exec("DROP SCHEMA IF EXISTS ods CASCADE; DROP SCHEMA IF EXISTS ops CASCADE; DROP SCHEMA IF EXISTS mart_serving CASCADE;")
    for p in (config.DUCKDB_PATH, Path(str(config.DUCKDB_PATH) + ".wal"), config.STATE_FILE):
        p.unlink(missing_ok=True)
    for p in [*config.DATA_DIR.glob("iot_in_transit_R*.csv"), *config.DATA_DIR.glob("lot_days_R*.csv")]:
        p.unlink()
    for d in (config.LANDING_DIR, config.ARCHIVE_DIR, config.REJECTED_DIR, config.STREAM_BUFFER_DIR, config.LAKE_DIR):
        if d.exists():
            for child in d.iterdir():
                if child.name != ".gitkeep":
                    shutil.rmtree(child) if child.is_dir() else child.unlink()
    print("pipeline reset - run ent_99_enterprise_master with refresh_no 0, 1, 2")
