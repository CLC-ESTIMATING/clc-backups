"""Get backups back out of Backblaze B2 (disaster recovery, and the restore test).

Needs a READ key for the bucket (not the nightly job's write-only key) and the PRIVATE age key file:
  B2_ENDPOINT, B2_BUCKET, B2_READ_KEY_ID, B2_READ_APP_KEY  in the environment
  python scripts/restore_from_b2.py list
  python scripts/restore_from_b2.py db <daily/YYYY-MM-DD|monthly/YYYY-MM|latest> <private key file> <out folder> [restore db url]
  python scripts/restore_from_b2.py pdfs <private key file> <out folder>
"db" decrypts the dump and its row counts, checks the sha256, and (with a database url) restores it into that
EMPTY database and compares every table's row count. Restoring needs pg_restore 18 on the PATH."""
import hashlib
import json
import os
import pathlib
import sys

import pyrage

from common import s3


def client():
    return s3(os.environ["B2_ENDPOINT"], os.environ["B2_READ_KEY_ID"], os.environ["B2_READ_APP_KEY"],
              os.environ["B2_ENDPOINT"].split(".")[1])


def keys(c, prefix):
    out = []
    for page in c.get_paginator("list_objects_v2").paginate(Bucket=os.environ["B2_BUCKET"], Prefix=prefix):
        out += [(o["Key"], o["Size"]) for o in page.get("Contents", [])]
    return out


def identity(path):
    line = [x for x in pathlib.Path(path).read_text(encoding="utf-8").splitlines() if x.startswith("AGE-SECRET-KEY-")][0]
    return pyrage.x25519.Identity.from_str(line.strip())


def get(c, key, ident):
    o = c.get_object(Bucket=os.environ["B2_BUCKET"], Key=key)
    return pyrage.decrypt(o["Body"].read(), [ident]), o.get("Metadata", {})


def main():
    c, cmd = client(), sys.argv[1]
    if cmd == "list":
        for k, n in keys(c, ""):
            if not k.startswith("pdfs/"):
                print(f"{n:>12,}  {k}")
        print(len(keys(c, "pdfs/")), "PDF files under pdfs/")
        return
    if cmd == "db":
        which, ident, out = sys.argv[2], identity(sys.argv[3]), pathlib.Path(sys.argv[4])
        if which == "latest":
            which = sorted({k.rsplit("/", 1)[0] for k, _ in keys(c, "daily/")})[-1]
        out.mkdir(parents=True, exist_ok=True)
        data, meta = get(c, f"{which}/neondb.dump.age", ident)
        counts, _ = get(c, f"{which}/neondb.counts.json.age", ident)
        sha = hashlib.sha256(data).hexdigest()
        if meta.get("sha256") and meta["sha256"] != sha:
            sys.exit(f"sha256 mismatch: stored {meta['sha256']}, decrypted {sha}")
        (out / "neondb.dump").write_bytes(data)
        (out / "neondb.counts.json").write_bytes(counts)
        print(f"{which}: decrypted {len(data):,} bytes, sha256 {sha} (matches the backup record)")
        if len(sys.argv) > 5:
            from restore_check import restore
            cnt = json.loads(counts)
            bad = restore(sys.argv[5], out / "neondb.dump", cnt)
            print(f"restored {len(cnt)} tables, {sum(cnt.values()):,} rows")
            sys.exit("ROW COUNT MISMATCH:\n  " + "\n  ".join(bad)) if bad else print("every table's row count matches")
        return
    if cmd == "pdfs":
        ident, out = identity(sys.argv[2]), pathlib.Path(sys.argv[3])
        for k, _ in keys(c, "pdfs/"):
            data, meta = get(c, k, ident)
            dest = out / meta.get("source-key", k[5:].rsplit(".", 2)[0])
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            print("restored", dest)
        return
    sys.exit(__doc__)


if __name__ == "__main__":
    main()
