"""Shared helpers for the backup scripts. Every secret comes from environment variables (GitHub Actions secrets)."""
import json
import os
import pathlib
import urllib.request

import boto3
from botocore.config import Config

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORK = ROOT / "work"            # scratch folder on the runner; never committed
PRODUCTION_HOSTS = ("ep-lively-unit-befipckj",)


def s3(endpoint: str, key_id: str, secret: str, region: str = "us-east-2"):
    return boto3.client("s3", endpoint_url=endpoint, region_name=region, aws_access_key_id=key_id,
                        aws_secret_access_key=secret,
                        config=Config(s3={"addressing_style": "path"}, signature_version="s3v4",
                                      retries={"max_attempts": 5, "mode": "standard"}))


def neon_storage():
    """Read-only client for the portal's PDF bucket on Neon."""
    return s3(os.environ["S3_ENDPOINT"], os.environ["S3_ACCESS_KEY_ID"], os.environ["S3_SECRET_ACCESS_KEY"],
              os.environ.get("S3_REGION", "us-east-2"))


def b2():
    """Write-only client for the off-site Backblaze B2 bucket (the key can't list, read or delete)."""
    return s3(os.environ["B2_ENDPOINT"], os.environ["B2_KEY_ID"], os.environ["B2_APP_KEY"],
              os.environ["B2_ENDPOINT"].split(".")[1] if "backblazeb2" in os.environ["B2_ENDPOINT"] else "us-east-1")


def send_alert(subject: str, text: str) -> str:
    """Email ADMIN_NOTIFY_EMAILS through Resend. Returns a short result; never raises."""
    key, to = os.environ.get("RESEND_API_KEY", ""), [a.strip() for a in os.environ.get("ADMIN_NOTIFY_EMAILS", "").split(",") if a.strip()]
    if not key or not to:
        return "alert not sent: RESEND_API_KEY or ADMIN_NOTIFY_EMAILS secret not set"
    sender = os.environ.get("EMAIL_FROM") or "Congleton Plan Portal <onboarding@resend.dev>"
    results = []
    for addr in to:  # one message per person, so one bad address doesn't stop the other
        body = json.dumps({"from": sender, "to": [addr], "subject": subject, "text": text}).encode()
        req = urllib.request.Request("https://api.resend.com/emails", data=body, method="POST",
                                     headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                                              "User-Agent": "clc-backups"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                results.append(f"sent ({r.status})")
        except Exception as e:  # noqa: BLE001
            results.append(f"failed: {getattr(e, 'code', '')} {e}")
    return "; ".join(results)


def run_url() -> str | None:
    if os.environ.get("GITHUB_RUN_ID"):
        return f"{os.environ['GITHUB_SERVER_URL']}/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
    return None
