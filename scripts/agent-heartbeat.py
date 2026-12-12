"""Report only when both local maintenance schedules are healthy."""

import json
import os
from datetime import datetime, timedelta
from pathlib import Path
import re
import subprocess
import sys


def require(ok, reason):
    if not ok:
        sys.exit(reason)


def status(unit, field):
    return subprocess.check_output(
        ["systemctl", "--user", "show", unit, "--property", field, "--value"],
        text=True, timeout=10).strip()


def daily(now):
    require(status("hermes-gateway.service", "ActiveState") == "active", "Hermes is down")
    # Ask Hermes for the job record. A direct run also updates the CLI version log.
    result = subprocess.check_output(["hermes-python"], text=True, timeout=20, input="""
import json
from cron.jobs import list_jobs
job, = [j for j in list_jobs(include_disabled=True) if j.get("name") == "update-agent-clis"]
print(json.dumps([job["enabled"], job["schedule"]["expr"], job["last_status"], job["last_run_at"]]))
""")
    enabled, schedule, outcome, last = json.loads(result)
    require(enabled and schedule == "0 3 * * *", "Daily CLI schedule disabled or changed")
    require(outcome == "ok" and last, "Daily CLI job failed or never ran")
    due = now.replace(hour=3, minute=0, second=0, microsecond=0)
    if now < due + timedelta(hours=1):
        due -= timedelta(days=1)
    require(due.timestamp() <= datetime.fromisoformat(last).timestamp() <= now.timestamp(),
            "Daily CLI update overdue")


def weekly(now, directory):
    timer = "agent-maintenance.timer"
    require(status(timer, "ActiveState") == "active" and status(timer, "UnitFileState") == "enabled",
            "Weekly timer disabled or inactive")
    require(status("agent-maintenance.service", "Result") == "success", "Weekly maintenance failed")
    due = now.replace(hour=4, minute=0, second=0, microsecond=0)
    due -= timedelta(days=(now.weekday() + 1) % 7)
    if now < due + timedelta(hours=4):
        due -= timedelta(days=7)
    # A newly enrolled machine has no weekly result until its first Sunday.
    enrolled = directory / "heartbeat-start"
    if not enrolled.exists():
        enrolled.touch(exist_ok=False)
    if enrolled.stat().st_mtime > due.timestamp():
        return
    data = Path(os.getenv("XDG_DATA_HOME", Path.home() / ".local/share"))
    trigger = data / "systemd/timers/stamp-agent-maintenance.timer"
    success = directory / "weekly-success"
    require(trigger.stat().st_mtime >= due.timestamp(), "Weekly timer missed its run")
    require(success.exists() and success.stat().st_mtime >= due.timestamp(),
            "Weekly maintenance overdue")


def report():
    url = subprocess.check_output(
        ["with-op", "bash", "-c", 'op read "op://$OP_VAULT/Honeybadger - Maintenance check-in/credential"'],
        text=True, timeout=20).strip()
    require(re.fullmatch(r"https://api\.honeybadger\.io/v1/check_in/[A-Za-z0-9_-]+", url),
            "Invalid Honeybadger check-in URL")
    # Pass the URL on stdin so process listings and errors contain no token.
    response = subprocess.check_output(
        ["curl", "-q", "--silent", "--max-time", "15", "--output", "/dev/null",
         "--write-out", "%{http_code}", "--config", "-"],
        input=f'url = "{url}"\n', text=True)
    require(response.startswith("2"), f"Honeybadger returned HTTP {response}")
    print("Daily and weekly checks passed. Honeybadger accepted the check-in.")


if __name__ == "__main__":
    state = Path(os.getenv("XDG_STATE_HOME", Path.home() / ".local/state")) / "agent-maintenance"
    state.mkdir(parents=True, mode=0o700, exist_ok=True)
    current = datetime.now()
    daily(current)
    weekly(current, state)
    report()
