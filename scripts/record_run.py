"""Write one row to portal.backup_run so the portal's admin page can show "Last backup".
Usage: python scripts/record_run.py <success|failure>"""
import json
import os
import pathlib
import sys

import psycopg

ROOT = pathlib.Path(__file__).resolve().parent.parent


def main():
    ok = sys.argv[1] == "success"
    path = ROOT / "summary.json"
    s = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if not s.get("started_at"):
        from datetime import datetime, timezone
        s["started_at"] = datetime.now(timezone.utc).isoformat()
    problems = list(s.get("problems", []))
    if s.get("error"):
        problems.insert(0, s["error"])
    if not ok and not problems:
        problems.append("The backup job failed; see the run log.")
    detail = "; ".join(problems + ([f"snapshot: {s['snapshot']}"] if s.get("snapshot") else []))[:2000] or None
    run_url = None
    if os.environ.get("GITHUB_RUN_ID"):
        run_url = f"{os.environ['GITHUB_SERVER_URL']}/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
    with psycopg.connect(os.environ["BACKUP_DATABASE_URL"]) as conn:
        conn.execute(
            "INSERT INTO portal.backup_run (started_at, ok, destination, db_dump_bytes, db_tables, db_rows, "
            "pdfs_copied, pdfs_total, snapshot_id, detail, run_url) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (s["started_at"], ok, f"github:{os.environ.get('GITHUB_REPOSITORY', 'local')}", s.get("db_dump_bytes"),
             s.get("db_tables"), s.get("db_rows"), s.get("pdfs_copied"), s.get("pdfs_total"), s.get("snapshot_id"),
             detail, run_url))
    print("recorded", "success" if ok else "FAILURE")


if __name__ == "__main__":
    main()
