"""Nightly off-site backup of the whole Congleton Lumber Neon database and the portal's PDFs.

Runs in GitHub Actions (.github/workflows/backup.yml). Steps:
  1. pg_dump of the WHOLE database (every schema: takeoff, portal, designer, public, migration, neon_auth)
     plus an exact row count for every table.
  2. Everything is encrypted with age to the PUBLIC key in BACKUP_AGE_RECIPIENT before upload. Only the
     private key (kept off GitHub, by Congleton) can decrypt it.
  3. Upload to Backblaze B2:
       daily/YYYY-MM-DD/neondb.dump.age     B2 lifecycle hides it after 30 days, deletes a day later
       monthly/YYYY-MM/neondb.dump.age      the first good backup each month; kept 365 days (12 monthly)
       pdfs/<portal key>.<etag>.age         each plan/quote PDF once; never deleted by the job
  4. restore_check.py then restores the plain dump into an empty database and compares row counts.
The B2 key is write-only, so this job (or anyone who steals its secrets) can't delete or read backups.
What has been copied is tracked in portal.backup_file (the B2 key can't list the bucket).
"""
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
import base64

import psycopg
import pyrage

from common import WORK, b2, neon_storage

PROJECT_ID = "cool-tree-60825195"
BRANCH_ID = "br-shy-cell-berh1rdx"
LIFECYCLE = {"daily/": (30, 1), "monthly/": (365, 1)}   # prefix -> (days to hide, days hidden before delete)

summary = {"started_at": dt.datetime.now(dt.timezone.utc).isoformat(), "problems": []}


def save_summary():
    WORK.mkdir(exist_ok=True)
    (WORK / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")


def recipient():
    return pyrage.x25519.Recipient.from_str(os.environ["BACKUP_AGE_RECIPIENT"].strip())


def put(client, key: str, data: bytes, meta: dict | None = None):
    body = pyrage.encrypt(data, [recipient()])
    # Content-MD5: buckets with Object Lock may refuse uploads without it
    client.put_object(Bucket=os.environ["B2_BUCKET"], Key=key, Body=body, Metadata=meta or {},
                      ContentMD5=base64.b64encode(hashlib.md5(body).digest()).decode(),
                      ContentType="application/octet-stream")


def dump_database(url: str, today: str) -> bytes:
    out = WORK / "neondb.dump"
    subprocess.run(["pg_dump", "--format=custom", "--compress=9", "--no-owner", "--no-privileges",
                    f"--file={out}", url], check=True)
    counts = {}
    with psycopg.connect(url) as conn:
        tables = conn.execute(
            "SELECT n.nspname, c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE c.relkind IN ('r','p') AND n.nspname NOT LIKE 'pg\\_%%' AND n.nspname <> 'information_schema' "
            "AND NOT c.relispartition ORDER BY 1, 2").fetchall()
        for schema, table in tables:
            counts[f"{schema}.{table}"] = conn.execute(f'SELECT count(*) FROM "{schema}"."{table}"').fetchone()[0]
    (WORK / "neondb.counts.json").write_text(json.dumps(counts, indent=2), encoding="utf-8")
    data = out.read_bytes()
    schemas = sorted({k.split(".")[0] for k in counts})
    summary.update(db_dump_bytes=len(data), db_tables=len(counts), db_rows=sum(counts.values()),
                   db_sha256=hashlib.sha256(data).hexdigest(), schemas=schemas)
    print(f"database: {len(counts)} tables in {', '.join(schemas)}; {sum(counts.values()):,} rows; {len(data):,} bytes")
    return data


def upload_database(client, url: str, data: bytes, today: str):
    counts = (WORK / "neondb.counts.json").read_bytes()
    meta = {"sha256": summary["db_sha256"], "tables": str(summary["db_tables"]), "rows": str(summary["db_rows"])}
    put(client, f"daily/{today}/neondb.dump.age", data, meta)
    put(client, f"daily/{today}/neondb.counts.json.age", counts)
    summary["db_key"] = f"daily/{today}/neondb.dump.age"
    month = today[:7]
    with psycopg.connect(url) as conn:
        have = conn.execute("SELECT 1 FROM portal.backup_run WHERE ok AND monthly_key LIKE %s",
                            (f"monthly/{month}/%",)).fetchone()
    if not have:
        put(client, f"monthly/{month}/neondb.dump.age", data, meta)
        put(client, f"monthly/{month}/neondb.counts.json.age", counts)
        summary["monthly_key"] = f"monthly/{month}/neondb.dump.age"
        print("monthly copy:", summary["monthly_key"])


def copy_pdfs(client, url: str):
    src = neon_storage()
    bucket = os.environ.get("S3_BUCKET", "portal-plans")
    with psycopg.connect(url) as conn:
        done = {(k, e) for k, e in conn.execute("SELECT source_key, source_etag FROM portal.backup_file")}
    copied = total = 0
    for page in src.get_paginator("list_objects_v2").paginate(Bucket=bucket):
        for obj in page.get("Contents", []):
            key, etag, size = obj["Key"], obj["ETag"].strip('"'), obj["Size"]
            total += 1
            if (key, etag) in done:
                continue
            data = src.get_object(Bucket=bucket, Key=key)["Body"].read()
            dest = f"pdfs/{key}.{etag}.age"
            put(client, dest, data, {"sha256": hashlib.sha256(data).hexdigest(), "source-key": key})
            with psycopg.connect(url) as conn:
                conn.execute("INSERT INTO portal.backup_file (source_key, source_etag, bytes, b2_key) VALUES (%s,%s,%s,%s) "
                             "ON CONFLICT (source_key, source_etag) DO NOTHING", (key, etag, size, dest))
            copied += 1
    summary.update(pdfs_copied=copied, pdfs_total=total)
    print(f"pdfs: {copied} copied now, {total} in the portal bucket")


def check_lifecycle():
    """The B2 bucket must delete daily copies after 30 days and monthly after 365 (set once in the B2 web page)."""
    try:
        auth = base64.b64encode(f"{os.environ['B2_KEY_ID']}:{os.environ['B2_APP_KEY']}".encode()).decode()
        with urllib.request.urlopen(urllib.request.Request(
                "https://api.backblazeb2.com/b2api/v3/b2_authorize_account",
                headers={"Authorization": "Basic " + auth}), timeout=30) as r:
            a = json.load(r)
        api = a["apiInfo"]["storageApi"]
        body = json.dumps({"accountId": a["accountId"], "bucketName": os.environ["B2_BUCKET"]}).encode()
        with urllib.request.urlopen(urllib.request.Request(api["apiUrl"] + "/b2api/v3/b2_list_buckets", data=body,
                                                           headers={"Authorization": a["authorizationToken"]}), timeout=30) as r:
            buckets = json.load(r)["buckets"]
        rules = {x["fileNamePrefix"]: (x.get("daysFromUploadingToHiding"), x.get("daysFromHidingToDeleting"))
                 for x in (buckets[0].get("lifecycleRules", []) if buckets else [])}
        for prefix, want in LIFECYCLE.items():
            if rules.get(prefix) != want:
                summary["problems"].append(f"B2 lifecycle rule for {prefix} is {rules.get(prefix)}, should be {want}")
        if buckets and buckets[0].get("bucketType") != "allPrivate":
            summary["problems"].append("B2 bucket is not private")
    except Exception as e:  # noqa: BLE001 - a warning, not a failed backup
        summary["problems"].append(f"couldn't check the B2 lifecycle rules: {e}")


def neon_snapshot(today: str):
    key = os.environ.get("NEON_API_KEY")
    if not key:
        return
    base = f"https://console.neon.tech/api/v2/projects/{PROJECT_ID}"

    def call(method, path):
        req = urllib.request.Request(base + path, method=method,
                                     headers={"Authorization": f"Bearer {key}", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as r:
            body = r.read()
            return json.loads(body) if body else {}
    try:  # the Free plan keeps one manual snapshot: replace yesterday's with today's
        for snap in call("GET", "/snapshots").get("snapshots", []):
            if snap.get("name", "").startswith("daily-"):
                call("DELETE", f"/snapshots/{snap['id']}")
        made = call("POST", f"/branches/{BRANCH_ID}/snapshot?name=daily-{today}")
        summary["snapshot_id"] = (made.get("snapshot") or {}).get("id")
    except urllib.error.HTTPError as e:
        summary["problems"].append(f"Neon snapshot failed: HTTP {e.code}")


REQUIRED = ("BACKUP_DATABASE_URL", "BACKUP_AGE_RECIPIENT", "B2_ENDPOINT", "B2_BUCKET", "B2_KEY_ID", "B2_APP_KEY",
            "S3_ACCESS_KEY_ID", "S3_SECRET_ACCESS_KEY")


def main():
    WORK.mkdir(exist_ok=True)
    missing = [k for k in REQUIRED if not os.environ.get(k, "").strip()]
    for k in ("RESEND_API_KEY", "ADMIN_NOTIFY_EMAILS"):
        if not os.environ.get(k, "").strip():
            print(f"warning: secret {k} is not set, so failure emails can't be sent")
    if missing:
        summary["error"] = "These GitHub secrets are missing or empty: " + ", ".join(missing)
        save_summary()
        sys.exit(summary["error"])
    url = os.environ["BACKUP_DATABASE_URL"]
    today = dt.datetime.now(dt.timezone.utc).astimezone(dt.timezone(dt.timedelta(hours=-5))).date().isoformat()
    try:
        client = b2()
        data = dump_database(url, today)
        upload_database(client, url, data, today)
        copy_pdfs(client, url)
        check_lifecycle()
        neon_snapshot(today)
    except Exception as e:  # noqa: BLE001 - recorded and emailed, then the job fails
        summary["error"] = f"{type(e).__name__}: {e}"[:1500]
        save_summary()
        raise
    save_summary()
    if summary["problems"]:
        print("PROBLEMS:", *summary["problems"], sep="\n  ")


if __name__ == "__main__":
    sys.exit(main())
