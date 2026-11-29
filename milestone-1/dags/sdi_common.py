"""Shared defaults for all SDI DAGs (retries, SLA, owner, include path)."""
import sys
from datetime import datetime, timedelta

sys.path.insert(0, "/opt/airflow/include")

DEFAULT_ARGS = {
    "owner": "sdi-team",
    "depends_on_past": False,
    "retries": 2,
    "retry_delay": timedelta(seconds=30),
    "retry_exponential_backoff": True,
    "execution_timeout": timedelta(minutes=30),
}
START = datetime(2026, 11, 1)
TAGS = ["dawh", "phase1", "sdi"]
