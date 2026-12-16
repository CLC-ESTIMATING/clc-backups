# clc-backups

Nightly off-site backup of the Congleton Lumber Neon database (every schema: takeoff, portal, designer,
public, migration, neon_auth) and the Plan Portal's PDFs, to a private Backblaze B2 bucket. This repo
holds only code; backups never go into it.

| | |
|---|---|
| When | `backup.yml` nightly at 07:00 UTC (2 AM Eastern, 3 AM in summer); "Run workflow" on the Actions tab runs it now |
| What | `pg_dump` of the whole database + exact row counts; new or changed PDFs from bucket `portal-plans` |
| Encryption | [age](https://age-encryption.org), to the public key in `BACKUP_AGE_RECIPIENT`. Only the private key (kept by Congleton, never in GitHub) can read a backup |
| Where | B2: `daily/YYYY-MM-DD/`, `monthly/YYYY-MM/` (first good run each month), `pdfs/<key>.<etag>.age` |
| Keeps | 30 daily + 12 monthly, deleted by the bucket's lifecycle rules (`daily/` 30+1 days, `monthly/` 365+1 days). PDFs are kept |
| Checked | Every run restores the dump into an empty Postgres 18 and compares every table's row count; also into the Neon `backup-restore-test` branch when `RESTORE_TEST_DATABASE_URL` is set |
| Recorded | One row per run in `portal.backup_run`; the portal admin page shows "Last backup: date, OK/FAILED" |
| Alerts | A failed run emails `ADMIN_NOTIFY_EMAILS`. `watchdog.yml` (noon Eastern) and the portal itself email if there's been no good backup in 26 hours |

The B2 key the job uses is **write-only**: it can't list, read or delete, so a leaked secret can't erase or read backups.

## Secrets (Settings > Secrets and variables > Actions)
`BACKUP_DATABASE_URL` (portal_backup: reads everything, writes only backup records), `BACKUP_AGE_RECIPIENT`,
`B2_ENDPOINT`, `B2_BUCKET`, `B2_KEY_ID`, `B2_APP_KEY`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` (read-only on
portal-plans), `RESEND_API_KEY`, `ADMIN_NOTIFY_EMAILS`; optional `RESTORE_TEST_DATABASE_URL`, `EMAIL_FROM`, `NEON_API_KEY`.

## Getting data back
Needs the private key file and a **Read Only** B2 key for the bucket (make one in Backblaze when needed):

    pip install -r requirements.txt
    set B2_ENDPOINT=...  B2_BUCKET=...  B2_READ_KEY_ID=...  B2_READ_APP_KEY=...
    python scripts/restore_from_b2.py list
    python scripts/restore_from_b2.py db latest <private key file> restore-out [empty database url]
    python scripts/restore_from_b2.py pdfs <private key file> restore-out/pdfs

`db` decrypts, checks the sha256, and with a database URL restores into that **empty** database and compares
every table's row count (needs `pg_restore` 18). Restoring over production is refused; restore into a new
Neon branch, check it, then switch the apps over.
