# CLC backups (private)

Daily backups of the Congleton Lumber company system, made by the **Daily backup** GitHub Action
(`.github/workflows/backup.yml`) at 3:30 AM Eastern.

| Folder | What | Kept |
|---|---|---|
| `db/neondb-YYYY-MM-DD.dump` | `pg_dump` (custom format) of the Neon `portal` and `takeoff` schemas, production branch | 35 days in the folder; every day stays in git history |
| `db/neondb-YYYY-MM-DD.counts.json` | Exact row count of every table that day, for checking a restore | same |
| `pdfs/projects/<id>/...` | Every plan and quote PDF from the `portal-plans` bucket | Never deleted, even after the portal deletes a project |
| `pdfs/manifest.json` | Size, ETag and SHA-256 of each PDF copy | |

Each run also writes a row to `portal.backup_run`; the portal admin page shows **Last backup** from it
(red when the last good backup is over 2 days old). A failed run emails the repo owner.

**Secrets** (Settings → Secrets and variables → Actions), never in this repo:
`BACKUP_DATABASE_URL` (Neon login `portal_backup`, read-only), `S3_ACCESS_KEY_ID` / `S3_SECRET_ACCESS_KEY`
(Neon storage credential `clc-backups-github-readonly`, read-only), and optionally `NEON_API_KEY`
(project-scoped; rotates the one free Neon snapshot to today's state).

## Restore the database

Into a **new Neon branch**, never straight over production:

```
# 1. Neon console: create a branch, then on that branch:  DROP SCHEMA portal CASCADE; DROP SCHEMA takeoff CASCADE;
# 2. Restore (PostgreSQL 18 client):
pg_restore --no-owner --no-privileges --dbname "<owner connection string of the new branch>" db/neondb-YYYY-MM-DD.dump
# 3. Compare row counts with db/neondb-YYYY-MM-DD.counts.json
```

Then point the portal at that branch (Render → Environment → `DATABASE_URL`) or copy rows back as needed.
Faster options inside Neon for recent mistakes: instant restore (last 6 hours) or the daily snapshot.

## Restore PDFs

Copy files from `pdfs/` back to the `portal-plans` bucket under the same key (the path after `pdfs/`).

## Planned move

On January 8, 2027 the off-site copy moves to Backblaze B2 (10 GB free), which handles large PDFs better
than a git repo. GitHub refuses single files over 100 MB; such files are reported in the run's `detail`.
