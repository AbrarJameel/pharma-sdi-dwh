"""Cross-mart dependency sensor: waits until another mart reports that it is complete for the wanted refresh."""
from datetime import datetime, timezone

import sdi_common  # noqa: F401  (adds the include path)
from airflow.sensors.base import BaseSensorOperator


class MartReadySensor(BaseSensorOperator):
    """mode='reschedule': the sensor gives its worker slot back between two looks, so waiting costs nothing."""
    template_fields = ("refresh_no", "since")
    ui_color = "#cfe3ff"

    def __init__(self, mart: str, refresh_no="{{ params.refresh_no }}", since="{{ params.since }}", **kw):
        super().__init__(mode="reschedule", poke_interval=15, timeout=60 * 60, **kw)
        self.mart, self.refresh_no, self.since = mart, refresh_no, since

    def poke(self, context) -> bool:
        from sdi.db import pg_exec
        from sdi.enterprise import mart_ready
        since = datetime.fromisoformat(self.since) if str(self.since) not in ("", "None") else None
        ok = mart_ready(self.mart, int(self.refresh_no), since)
        self.log.info("%s for refresh %s: %s", self.mart, self.refresh_no, "ready" if ok else "not ready yet")
        if ok:
            waited = (datetime.now(timezone.utc) - context["dag_run"].start_date).total_seconds()
            pg_exec("INSERT INTO ops.sensor_wait (run_id, sensor, waiting_for, refresh_no, waited_sec) VALUES (%s,%s,%s,%s,%s)", (context["run_id"], self.task_id, self.mart, int(self.refresh_no), round(waited, 1)))
        return ok
