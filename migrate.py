"""Heroku release-phase entrypoint (Procfile: `release: python migrate.py`).

Runs every migrations/NNNN_*.sql not yet applied. Exit code != 0 fails the release, so Heroku keeps the old
code running instead of shipping new code onto an old schema.

    python migrate.py            # apply
    python migrate.py --dry-run  # list what would be applied
"""
import logging
import os
import sys
from pathlib import Path

try:
    from dotenv import load_dotenv  # local runs read .env; on Heroku config vars are already in the env
    load_dotenv()
except ImportError:
    pass

from heroku_app import run_migrations

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    dry = "--dry-run" in sys.argv
    versions = run_migrations(Path(__file__).with_name("migrations"), dry_run=dry)
    print(("pending: " if dry else "applied: ") + (", ".join(versions) or "none"))
    if os.getenv("PLAY_REVIEW_ENABLED") == "1":
        from heroku_app import Database, database_url
        from homecare.play_review import SCHEMA, schema_url
        review = Database(schema_url(database_url()), use_pool=False)
        if review.query("SELECT current_schema() AS schema")[0]["schema"] != SCHEMA:
            raise RuntimeError("Play review schema not provisioned; refusing fallback.")
        review_versions = run_migrations(Path(__file__).with_name("migrations"), db=review, dry_run=dry)
        print("Play review migrations: " + (", ".join(review_versions) or "none"))
