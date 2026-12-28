"""Provision a synthetic review schema on the configured PostgreSQL server.

Never seeds public or copies production rows. Explicit --apply required. Run from
repository root on the release host after the normal schema's migrations succeed.
"""
from __future__ import annotations
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from heroku_app import Database, database_url, run_migrations
from homecare.play_review import SCHEMA, schema_url


def main():
    if sys.argv[1:] != ["--apply"]:
        raise SystemExit("usage: python scripts/prepare_play_review.py --apply")
    url = database_url()
    db = Database(url, use_pool=False)
    # Identifier is fixed in source; no user input and never DROP/alter public.
    db.query(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
    review_url = schema_url(url)
    review_db = Database(review_url, use_pool=False)
    scope = review_db.query("SELECT current_schema() AS schema, current_setting('search_path') AS path")[0]
    if scope != {"schema": SCHEMA, "path": SCHEMA}:
        raise RuntimeError("review search_path not isolated")
    run_migrations(ROOT / "migrations", db=review_db)
    # Process-local environment only; strip all overrides that could select real
    # contacts or third-party credentials. Never seed the operating database.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SEED_", "WA_", "ASAAS_", "ANTHROPIC_", "OPENAI_", "ELEVENLABS_", "SMTP_", "AWS_", "S3_", "PLAY_REVIEW_"))}
    env.update(DATABASE_URL=review_url, AGENCY_NAME="Eça Review (synthetic)", GEOCODER="off",
               DEMO_MODE="0", S3_BACKEND="memory", PLAY_REVIEW_ENABLED="0")
    subprocess.run([sys.executable, str(ROOT / "seed.py")], cwd=ROOT, env=env, check=True)
    rows = review_db.query("SELECT count(*) AS total FROM users WHERE email LIKE '%@homecare.test'")
    if rows[0]["total"] < 3:
        raise RuntimeError("synthetic reviewer accounts missing")
    print("Isolated Play review workspace ready; no real accounts copied.")


if __name__ == "__main__":
    main()
