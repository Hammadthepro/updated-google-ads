#!/usr/bin/env python3
"""Create or repair .env so the stack can start and save credentials. Standard library only (runs before any dependency exists).

    python3 scripts/ensure_env.py [--root DIR]

- No .env: copied from .env.example.
- Variables in .env.example that .env does not set are appended with the template's value (blank = the application default).
  Values already set are never changed, except the two keys below when they are unusable.
- APP_SECRET_KEY blank / development default / shorter than 32 characters: a random one is generated (this signs sessions out).
- TOKEN_ENCRYPTION_KEY (encrypts credentials saved on the Integrations page):
    * valid Fernet key: kept.
    * blank, with a strong APP_SECRET_KEY: set to the key the application was already deriving from APP_SECRET_KEY, so credentials
      saved before stay readable.
    * blank with a weak APP_SECRET_KEY (the application refused to save credentials in that state), or set but NOT a valid Fernet
      key (Fernet refused it, so nothing was ever encrypted with it): replaced by the APP_SECRET_KEY-derived key when APP_SECRET_KEY
      is strong, otherwise by a new random key.
- Before any change the previous file is copied to .env.backup-<timestamp> (git-ignored, mode 600).
Only variable NAMES are printed, never values.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import os
import re
import secrets
import shutil
import stat
import sys
import time
from pathlib import Path

LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")
COMMENTED = re.compile(r"^\s*#+\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")


def clean(raw: str) -> str:
    v = raw.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1].strip()
    return re.split(r"\s+#", v, maxsplit=1)[0].strip()  # unquoted: an inline " # comment" is not part of the value


def parse(lines: list[str], rx=LINE) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in lines:
        m = rx.match(line)
        if m:
            out[m.group(1)] = clean(m.group(2))  # the last occurrence wins, as in python-dotenv and Compose
    return out


def strong_secret(v: str) -> bool:
    return bool(v) and not v.startswith("dev-") and len(v) >= 32


def valid_fernet(v: str) -> bool:
    """The same test cryptography's Fernet() applies: URL-safe base64 that decodes to exactly 32 bytes."""
    try:
        return len(base64.urlsafe_b64decode(v.encode())) == 32
    except (binascii.Error, ValueError):
        return False


def derived_key(app_secret: str) -> str:
    """What app/adapters/ads_oauth derives when TOKEN_ENCRYPTION_KEY is blank. Keep in sync."""
    return base64.urlsafe_b64encode(hashlib.sha256(("token-key|" + app_secret).encode()).digest()).decode()


def set_value(lines: list[str], key: str, value: str) -> list[str]:
    out, done = [], False
    for line in lines:
        m = LINE.match(line)
        if m and m.group(1) == key:
            if not done:
                out.append(f"{key}={value}\n")
                done = True
            continue  # duplicates collapse into one line
        out.append(line)
    if not done:
        out.append(f"{key}={value}\n")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent.parent))
    root = Path(ap.parse_args(argv).root)
    env, example = root / ".env", root / ".env.example"
    if not example.exists():
        print(f"ERROR: {example} not found.", file=sys.stderr)
        return 1
    created = not env.exists()
    original = "" if created else env.read_text(encoding="utf-8")
    lines = (example.read_text(encoding="utf-8") if created else original).splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    template_lines = example.read_text(encoding="utf-8").splitlines()
    template = parse(template_lines)
    notes: list[str] = []

    active = parse(lines)
    missing = [k for k in template if k not in active]
    if missing:
        lines.append("\n# ---- Added by scripts/ensure_env.py from .env.example (blank = application default)\n")
        for k in missing:
            raw = next(LINE.match(x).group(2) for x in reversed(template_lines) if LINE.match(x) and LINE.match(x).group(1) == k)
            lines.append(f"{k}={raw.strip()}\n")
        notes.append(f"added {len(missing)} variable(s) missing from .env (template values)")

    active = parse(lines)
    app_secret, tek = active.get("APP_SECRET_KEY", ""), active.get("TOKEN_ENCRYPTION_KEY", "")
    if not tek or not valid_fernet(tek):
        if tek:
            notes.append("TOKEN_ENCRYPTION_KEY was set but is NOT a valid Fernet key (nothing can have been encrypted with it): replaced")
        if strong_secret(app_secret):
            new_tek = derived_key(app_secret)
            notes.append("TOKEN_ENCRYPTION_KEY set to the key the app derives from the current APP_SECRET_KEY "
                         "(credentials saved before stay readable)")
        else:
            new_tek = base64.urlsafe_b64encode(os.urandom(32)).decode()
            notes.append("TOKEN_ENCRYPTION_KEY generated (new random Fernet key)")
        lines = set_value(lines, "TOKEN_ENCRYPTION_KEY", new_tek)
    if not strong_secret(app_secret):
        lines = set_value(lines, "APP_SECRET_KEY", secrets.token_urlsafe(48))
        notes.append("APP_SECRET_KEY generated (was blank or a development default)")

    # Values left in comments are never activated automatically (e.g. a Supabase URL someone commented out): report them.
    now = parse(lines)
    for k, v in parse(lines, COMMENTED).items():
        if k.endswith("DATABASE_URL") and v and v != template.get(k, "") and not now.get(k):
            notes.append(f"NOTE: .env has a commented-out {k} with a value; it is NOT active. Uncomment it if it is your database.")

    new = "".join(lines)
    if new == original:
        print(".env is complete and valid — no changes.")
        return 0
    if not created:
        backup = root / f".env.backup-{time.strftime('%Y%m%d-%H%M%S')}"
        shutil.copy2(env, backup)
        os.chmod(backup, stat.S_IRUSR | stat.S_IWUSR)
        notes.insert(0, f"previous .env saved as {backup.name}")
    env.write_text(new, encoding="utf-8")
    os.chmod(env, stat.S_IRUSR | stat.S_IWUSR)
    print(("Created .env from .env.example" if created else "Repaired .env") + " (GOOGLE_ADS_WRITES_ENABLED stays as set; values not printed):")
    for n in notes:
        print(f"  - {n}")
    print("Back up TOKEN_ENCRYPTION_KEY: stored integration credentials cannot be decrypted without it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
