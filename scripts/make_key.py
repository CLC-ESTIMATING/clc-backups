"""Make the age key pair once, on a Congleton PC (never in GitHub Actions).
Usage: python scripts/make_key.py <file for the PRIVATE key>
Prints the PUBLIC key (goes into the BACKUP_AGE_RECIPIENT GitHub secret). The private key file is the only
way to read the backups: keep it in the password manager and a printed copy, and never put it in GitHub."""
import pathlib
import sys

import pyrage

ident = pyrage.x25519.Identity.generate()
out = pathlib.Path(sys.argv[1])
if out.exists():
    sys.exit(f"{out} already exists; not overwriting a key")
out.write_text(f"# Congleton backup PRIVATE key. Public key: {ident.to_public()}\n{ident}\n", encoding="utf-8")
print("public key:", ident.to_public())
