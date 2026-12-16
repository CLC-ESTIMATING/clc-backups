"""Restore tonight's dump into an EMPTY scratch database and check every table's row count matches.

Usage: python scripts/restore_check.py <database url> [dump file]
Every non-system schema in the target database is DROPPED first: only ever point this at a throwaway
database (the CI Postgres container or the Neon backup-restore-test branch). Production is refused."""
import json
import pathlib
import subprocess
import sys

import psycopg

from common import PRODUCTION_HOSTS, WORK


def restore(url: str, dump: pathlib.Path, counts: dict) -> list[str]:
    if any(h in url for h in PRODUCTION_HOSTS):
        sys.exit("Refusing: that is the production database.")
    with psycopg.connect(url, autocommit=True) as conn:
        for (s,) in conn.execute("SELECT nspname FROM pg_namespace WHERE nspname NOT LIKE 'pg\\_%%' "
                                 "AND nspname <> 'information_schema'").fetchall():
            conn.execute(f'DROP SCHEMA "{s}" CASCADE')
        conn.execute("CREATE SCHEMA public")
    subprocess.run(["pg_restore", "--no-owner", "--no-privileges", "--exit-on-error", f"--dbname={url}", str(dump)],
                   check=True)
    bad = []
    with psycopg.connect(url) as conn:
        for name, n in counts.items():
            schema, table = name.split(".", 1)
            got = conn.execute(f'SELECT count(*) FROM "{schema}"."{table}"').fetchone()[0]
            if got != n:
                bad.append(f"{name}: backup says {n}, restored {got}")
    return bad


def main():
    url = sys.argv[1]
    dump = pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 else WORK / "neondb.dump"
    counts = json.loads(pathlib.Path(str(dump).replace(".dump", ".counts.json")).read_text(encoding="utf-8"))
    bad = restore(url, dump, counts)
    print(f"restored {dump.name}: {len(counts)} tables, {sum(counts.values()):,} rows")
    if bad:
        sys.exit("ROW COUNT MISMATCH:\n  " + "\n  ".join(bad))
    print("every table's row count matches")


if __name__ == "__main__":
    main()
