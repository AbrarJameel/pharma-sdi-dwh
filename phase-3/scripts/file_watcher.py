"""Event-driven file-watcher (watchdog).  Complements the Airflow PythonSensor (polling):
as soon as a complete Excel/CSV file lands in data/landing, the batch-ingestion DAG is triggered
through the Airflow REST API, so ingestion starts within seconds instead of at the next 2-min tick.

    python scripts/file_watcher.py --landing ./data/landing --airflow http://localhost:8080
"""
import argparse
import time
from datetime import datetime, timezone

import requests
from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

SUPPORTED = (".xlsx", ".xls", ".csv")


class Handler(FileSystemEventHandler):
    def __init__(self, api, auth, debounce=5):
        self.api, self.auth, self.debounce, self.last = api, auth, debounce, 0.0

    def _fire(self, path: str):
        name = path.replace("\\", "/").rsplit("/", 1)[-1]
        if name.startswith(".") or not name.lower().endswith(SUPPORTED):
            return                      # temp files (.name.tmp) are ignored -> no half-written loads
        if time.time() - self.last < self.debounce:
            return                      # many files in one drop -> one DAG run
        self.last = time.time()
        run_id = f"watchdog__{datetime.now(timezone.utc):%Y%m%dT%H%M%S}"
        r = requests.post(f"{self.api}/api/v1/dags/sdi_01_batch_ingestion/dagRuns", auth=self.auth,
                          json={"dag_run_id": run_id, "conf": {"trigger_file": name}}, timeout=10)
        print(f"{datetime.now():%H:%M:%S} new file {name} -> trigger {run_id}: HTTP {r.status_code}")

    def on_created(self, event):
        if not event.is_directory:
            self._fire(event.src_path)

    def on_moved(self, event):              # generator writes .tmp then renames -> 'moved' event
        if not event.is_directory:
            self._fire(event.dest_path)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--landing", default="./data/landing")
    ap.add_argument("--airflow", default="http://localhost:8080")
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password", default="admin")
    a = ap.parse_args()
    obs = Observer()
    obs.schedule(Handler(a.airflow, (a.user, a.password)), a.landing, recursive=False)
    obs.start()
    print(f"watching {a.landing} ...  (Ctrl+C to stop)")
    try:
        while True:
            time.sleep(1)
    finally:
        obs.stop(); obs.join()
