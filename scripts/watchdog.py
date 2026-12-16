"""Midday check: email the admins if there hasn't been a successful backup in 26 hours
(catches a nightly job that never started). Usage: python scripts/watchdog.py"""
import os

import psycopg

from common import run_url, send_alert

LIMIT_HOURS = 26


def main():
    with psycopg.connect(os.environ["BACKUP_DATABASE_URL"]) as conn:
        row = conn.execute("SELECT max(finished_at) AS at, extract(epoch FROM now() - max(finished_at)) / 3600 AS h "
                           "FROM portal.backup_run WHERE ok").fetchone()
    at, hours = row
    if at is not None and hours <= LIMIT_HOURS:
        print(f"OK: last good backup {hours:.1f} hours ago")
        return
    when = f"{hours:.0f} hours ago ({at:%b %d %H:%M} UTC)" if at else "never"
    print(f"STALE: last good backup {when}")
    print(send_alert("Congleton backup hasn't run in 26 hours",
                     f"There has been no successful off-site backup in over {LIMIT_HOURS} hours. Last good backup: {when}.\n\n"
                     "Check the Actions tab of CLC-ESTIMATING/clc-backups on GitHub (the nightly job may be failing "
                     f"or turned off).\n\nThis check: {run_url() or '(local run)'}\n"))
    raise SystemExit(1)


if __name__ == "__main__":
    main()
