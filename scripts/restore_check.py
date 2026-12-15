"""Restore a dump into an empty database and check every table's row count matches the counts file.

Usage: python scripts/restore_check.py <database url> [db/neondb-YYYY-MM-DD.dump]
The target database's portal and takeoff schemas are DROPPED first: only ever point this at a
throwaway database (the CI Postgres container or the Neon restore-test branch), never production."""
import json
import pathlib
import subprocess
import sys

import psycopg

ROOT = pathlib.Path(__file__).resolve().parent.parent
PRODUCTION_HOSTS = ("ep-lively-unit-befipckj",)


def main():
    url = sys.argv[1]
    if any(h in url for h in PRODUCTION_HOSTS):
        sys.exit("Refusing: that is the production database.")
    dump = pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 else sorted((ROOT / "db").glob("neondb-*.dump"))[-1]
    expected = json.loads(dump.with_suffix(".counts.json").read_text(encoding="utf-8"))
    with psycopg.connect(url, autocommit=True) as conn:
        for s in ("portal", "takeoff"):
            conn.execute(f"DROP SCHEMA IF EXISTS {s} CASCADE")
    subprocess.run(["pg_restore", "--no-owner", "--no-privileges", "--exit-on-error", f"--dbname={url}", str(dump)],
                   check=True)
    bad = []
    with psycopg.connect(url) as conn:
        for name, n in expected.items():
            schema, table = name.split(".")
            got = conn.execute(f'SELECT count(*) FROM "{schema}"."{table}"').fetchone()[0]
            if got != n:
                bad.append(f"{name}: backup says {n}, restored {got}")
    print(f"restored {dump.name}: {len(expected)} tables, {sum(expected.values())} rows")
    if bad:
        sys.exit("MISMATCH:\n  " + "\n  ".join(bad))
    print("every table's row count matches")


if __name__ == "__main__":
    main()
