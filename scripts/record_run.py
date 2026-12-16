"""Record the run in portal.backup_run (the portal's "Last backup" line) and email the admins if it failed.
Usage: python scripts/record_run.py <success|failure>"""
import datetime as dt
import json
import os
import sys

import psycopg

from common import WORK, run_url, send_alert


def main():
    ok = sys.argv[1] == "success"
    path = WORK / "summary.json"
    s = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    s.setdefault("started_at", dt.datetime.now(dt.timezone.utc).isoformat())
    problems = list(s.get("problems", []))
    if s.get("error"):
        problems.insert(0, s["error"])
    if not ok and not problems:
        problems.append("A step of the backup job failed (often the restore check); see the run log.")
    detail = "; ".join(problems)[:2000] or None
    try:
        if not os.environ.get("BACKUP_DATABASE_URL"):
            raise RuntimeError("the BACKUP_DATABASE_URL secret is missing")
        with psycopg.connect(os.environ["BACKUP_DATABASE_URL"]) as conn:
            conn.execute(
                "INSERT INTO portal.backup_run (started_at, ok, destination, db_dump_bytes, db_tables, db_rows, pdfs_copied, "
                "pdfs_total, snapshot_id, detail, run_url, monthly_key, db_sha256, db_key) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (s["started_at"], ok, f"b2:{os.environ.get('B2_BUCKET', '?')}", s.get("db_dump_bytes"), s.get("db_tables"),
                 s.get("db_rows"), s.get("pdfs_copied"), s.get("pdfs_total"), s.get("snapshot_id"), detail, run_url(),
                 s.get("monthly_key") if ok else None, s.get("db_sha256"), s.get("db_key")))
        recorded = "recorded"
    except Exception as e:  # noqa: BLE001 - still send the alert
        recorded = f"could not record the run: {e}"
        ok = False
        detail = f"{detail or ''}; {recorded}"
    print(recorded, "success" if ok else "FAILURE")
    if not ok:
        print(send_alert("Congleton backup FAILED",
                         "Last night's off-site backup of the Neon database and portal PDFs failed.\n\n"
                         f"What went wrong: {detail}\n\nRun log: {run_url() or '(local run)'}\n\n"
                         "Nothing needs to be done in the portal. The next nightly run will try again; "
                         "if it fails twice, look at the run log or ask Claude.\n"))


if __name__ == "__main__":
    main()
