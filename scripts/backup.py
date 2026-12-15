"""Daily backup of the Congleton Lumber Neon database and portal PDFs into this repo.

Runs in GitHub Actions (see .github/workflows/backup.yml). Everything secret comes from
environment variables set from GitHub Actions secrets; nothing secret is written to the repo.

  BACKUP_DATABASE_URL   portal_backup login (read-only on portal + takeoff, may insert portal.backup_run)
  S3_ENDPOINT, S3_REGION, S3_BUCKET, S3_ACCESS_KEY_ID, S3_SECRET_ACCESS_KEY   read-only on portal-plans
  NEON_API_KEY          optional: rotates the one free Neon snapshot to today's state

What it writes (then the workflow commits and pushes it):
  db/neondb-YYYY-MM-DD.dump         pg_dump custom format of the portal and takeoff schemas
  db/neondb-YYYY-MM-DD.counts.json  exact row count of every table, for restore checks
  pdfs/<bucket key>                 every plan/quote PDF; new or changed files are added, nothing is ever deleted
  pdfs/manifest.json                size and ETag of each copied PDF
  summary.json                      read by record_run.py (not committed)
"""
import datetime as dt
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import urllib.error
import urllib.request

import boto3
import psycopg
from botocore.config import Config

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCHEMAS = ("portal", "takeoff")
KEEP_DUMP_DAYS = 35          # dumps older than this leave the working tree (they stay in git history)
GITHUB_FILE_LIMIT = 95 * 1024 * 1024  # GitHub refuses files over 100 MB
PROJECT_ID = "cool-tree-60825195"
BRANCH_ID = "br-shy-cell-berh1rdx"

summary = {"started_at": dt.datetime.now(dt.timezone.utc).isoformat(), "problems": []}


def save_summary():
    (ROOT / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")


def dump_database(today: str):
    url = os.environ["BACKUP_DATABASE_URL"]
    out = ROOT / "db" / f"neondb-{today}.dump"
    cmd = ["pg_dump", "--format=custom", "--compress=9", "--no-owner", "--no-privileges",
           *[f"--schema={s}" for s in SCHEMAS], f"--file={out}", url]
    subprocess.run(cmd, check=True)
    counts = {}
    with psycopg.connect(url) as conn:
        tables = conn.execute(
            "SELECT table_schema, table_name FROM information_schema.tables "
            "WHERE table_schema = ANY(%s) AND table_type = 'BASE TABLE' ORDER BY 1, 2", (list(SCHEMAS),)).fetchall()
        for schema, table in tables:
            counts[f"{schema}.{table}"] = conn.execute(f'SELECT count(*) FROM "{schema}"."{table}"').fetchone()[0]
    (ROOT / "db" / f"neondb-{today}.counts.json").write_text(json.dumps(counts, indent=2), encoding="utf-8")
    summary.update(db_file=out.name, db_dump_bytes=out.stat().st_size, db_tables=len(counts),
                   db_rows=sum(counts.values()), db_sha256=hashlib.sha256(out.read_bytes()).hexdigest())
    print(f"database: {len(counts)} tables, {sum(counts.values())} rows, {out.stat().st_size:,} bytes")


def prune_old_dumps(today: dt.date):
    for f in (ROOT / "db").glob("neondb-*.*"):
        try:
            day = dt.date.fromisoformat(f.name[7:17])
        except ValueError:
            continue
        if (today - day).days > KEEP_DUMP_DAYS:
            f.unlink()
            print("pruned from working tree (still in git history):", f.name)


def copy_pdfs():
    s3 = boto3.client("s3", endpoint_url=os.environ["S3_ENDPOINT"], region_name=os.environ.get("S3_REGION", "us-east-2"),
                      aws_access_key_id=os.environ["S3_ACCESS_KEY_ID"],
                      aws_secret_access_key=os.environ["S3_SECRET_ACCESS_KEY"],
                      config=Config(s3={"addressing_style": "path"}, signature_version="s3v4"))
    bucket = os.environ.get("S3_BUCKET", "portal-plans")
    manifest_path = ROOT / "pdfs" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    copied = total = 0
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket):
        for obj in page.get("Contents", []):
            key, size, etag = obj["Key"], obj["Size"], obj["ETag"].strip('"')
            total += 1
            dest = ROOT / "pdfs" / key
            known = manifest.get(key)
            if known and known["etag"] == etag and known["size"] == size and dest.exists():
                continue
            if size > GITHUB_FILE_LIMIT:
                summary["problems"].append(f"{key} is {size / 1e6:.0f} MB, too big for GitHub; not copied")
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            s3.download_file(bucket, key, str(dest))
            manifest[key] = {"size": size, "etag": etag, "sha256": hashlib.sha256(dest.read_bytes()).hexdigest(),
                             "copied_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                             "last_modified": obj["LastModified"].isoformat()}
            copied += 1
    # A key that has disappeared from the portal stays here: backups are never deleted.
    for k in manifest:
        if not (ROOT / "pdfs" / k).exists():
            summary["problems"].append(f"{k} is in the manifest but missing from the backup folder")
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    summary.update(pdfs_copied=copied, pdfs_total=total)
    print(f"pdfs: {copied} copied, {total} in the bucket, {len(manifest)} kept in the backup")


def neon_snapshot(today: str):
    key = os.environ.get("NEON_API_KEY")
    if not key:
        summary["snapshot"] = "skipped (no NEON_API_KEY secret)"
        return
    base = f"https://console.neon.tech/api/v2/projects/{PROJECT_ID}"

    def call(method, path):
        req = urllib.request.Request(base + path, method=method,
                                     headers={"Authorization": f"Bearer {key}", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as r:
            body = r.read()
            return json.loads(body) if body else {}
    try:
        # The Free plan keeps one manual snapshot: replace yesterday's with today's.
        for snap in call("GET", "/snapshots").get("snapshots", []):
            if snap.get("name", "").startswith("daily-"):
                call("DELETE", f"/snapshots/{snap['id']}")
        made = call("POST", f"/branches/{BRANCH_ID}/snapshot?name=daily-{today}")
        summary["snapshot_id"] = (made.get("snapshot") or {}).get("id")
        summary["snapshot"] = f"daily-{today}"
    except urllib.error.HTTPError as e:
        summary["problems"].append(f"Neon snapshot failed: HTTP {e.code} {e.read()[:200]!r}")


def main():
    today_d = dt.datetime.now(dt.timezone.utc).date()
    today = today_d.isoformat()
    (ROOT / "db").mkdir(exist_ok=True)
    (ROOT / "pdfs").mkdir(exist_ok=True)
    try:
        dump_database(today)
        prune_old_dumps(today_d)
        copy_pdfs()
        neon_snapshot(today)
    except Exception as e:  # noqa: BLE001 - recorded, then the job fails
        summary["error"] = f"{type(e).__name__}: {e}"
        save_summary()
        raise
    save_summary()
    if summary["problems"]:
        print("PROBLEMS:", *summary["problems"], sep="\n  ")


if __name__ == "__main__":
    sys.exit(main())
