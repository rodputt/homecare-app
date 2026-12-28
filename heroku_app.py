"""Heroku-ready Flask + Postgres glue. Copy this file into your project.

    from heroku_app import HerokuApp, get_db

    heroku = HerokuApp(app)                  # or HerokuApp() + heroku.init_app(app) in create_app()

    with get_db().connection() as conn:      # pooled psycopg 3 connection, dict rows
        conn.execute("INSERT INTO notes (body) VALUES (%s)", ("hi",))

    rows = get_db().query("SELECT * FROM notes ORDER BY id DESC LIMIT %s", (10,))

What it does (all patterns from Rodrigo's running Heroku apps: website_builder/wb/db.py + wb/migrate.py,
ct-scroll, recall, hospitals, lemur-law):

- DATABASE_URL: postgres:// -> postgresql://, sslmode=require added off-localhost.
- Connection pool (psycopg_pool) sized per process type (WEB_DB_POOL_SIZE / WORKER_DB_POOL_SIZE),
  dead connections dropped at checkout, direct-connection fallback when the pool is exhausted.
- Every connection gets idle_in_transaction_session_timeout + lock_timeout; every checkout gets a
  statement_timeout, so one bad query or leaked transaction can't take the database down.
- run_migrations(): numbered .sql files applied once each, in order, under an advisory lock.
  Meant for the Procfile release phase (`release: python migrate.py`).
- Flask: ProxyFix so request.scheme is https behind Heroku's router, secure session cookies on a dyno,
  SECRET_KEY required on a dyno, http->https redirect + HSTS + basic security headers, logs to stdout,
  GET /healthz that checks the database.
"""
from __future__ import annotations

import logging
import os
import re
import secrets
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import parse_qs, urlsplit

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:  # pragma: no cover - psycopg is a hard requirement at runtime
    psycopg = None  # type: ignore[assignment]
    dict_row = None  # type: ignore[assignment]

try:
    from psycopg_pool import ConnectionPool
except ImportError:  # pragma: no cover - the pool is optional; direct connections still work
    ConnectionPool = None  # type: ignore[assignment,misc]

log = logging.getLogger("heroku_app")

LOCAL_HOSTS = {"", "localhost", "127.0.0.1", "::1"}
MIGRATION_LOCK_KEY = 727_001  # any constant bigint; one per database is enough
MIGRATION_NAME = re.compile(r"^(\d+)[_\-.].+\.sql$")


class DatabaseNotConfigured(RuntimeError):
    """DATABASE_URL is missing. On Heroku it comes from the Postgres add-on."""


# --------------------------------------------------------------------------- config helpers

def is_heroku() -> bool:
    """True inside a Heroku dyno (Heroku sets DYNO=web.1, worker.1, release.1234, run.5678...)."""
    return bool(os.environ.get("DYNO"))


def process_type() -> str:
    """'web', 'worker', 'release', 'run'... from DYNO; locally guessed from argv ('web' by default)."""
    dyno = os.environ.get("DYNO", "")
    if dyno:
        return dyno.split(".", 1)[0]
    argv = " ".join(sys.argv).lower()
    return "worker" if "worker" in argv else "web"


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc


def is_local_url(url: str) -> bool:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host in LOCAL_HOSTS:
        # empty host = unix socket (postgresql:///mydb) unless ?host= points at a TCP host
        qhost = parse_qs(parts.query).get("host", [""])[0]
        return not qhost or qhost.startswith("/") or qhost in LOCAL_HOSTS
    return False


def database_url(url: str | None = None) -> str:
    """Normalize a Postgres URL for psycopg 3 / SQLAlchemy.

    - Heroku still hands out ``postgres://``; libraries want ``postgresql://``.
    - Heroku Postgres requires TLS, so ``sslmode=require`` is added for any non-local host
      unless the URL already says something about sslmode.
    """
    url = (url if url is not None else os.environ.get("DATABASE_URL", "")).strip()
    if not url:
        raise DatabaseNotConfigured(
            "DATABASE_URL is not set. Locally: put DATABASE_URL=postgresql://localhost/<db> in .env. "
            "On Heroku: `heroku addons:create heroku-postgresql:essential-0 -a <app>` sets it for you."
        )
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if not url.startswith("postgresql://"):
        raise ValueError("DATABASE_URL must start with postgresql:// (or postgres://)")
    if not is_local_url(url) and "sslmode=" not in url:
        url += ("&" if "?" in url else "?") + "sslmode=require"
    return url


def sqlalchemy_url(url: str | None = None) -> str:
    """Same as database_url() but with the psycopg 3 driver spelled out for SQLAlchemy 2."""
    return database_url(url).replace("postgresql://", "postgresql+psycopg://", 1)


# --------------------------------------------------------------------------- database

class Database:
    """Lazy, thread-safe Postgres access. One instance per process is plenty.

    ``url``: explicit URL; default is DATABASE_URL (read at first use, so tests can set it late).
    ``pool_size``: max pooled connections; default WEB_DB_POOL_SIZE (4) for web, WORKER_DB_POOL_SIZE (3) otherwise.
    Keep (pool_size x dynos) + release/run dynos under the plan's connection limit (essential-0: 20).
    """

    def __init__(self, url: str | None = None, *, pool_size: int | None = None,
                 statement_timeout_ms: int | None = None, use_pool: bool = True):
        self._url = url
        self._pool_size = pool_size
        self._statement_timeout_ms = statement_timeout_ms
        self._use_pool = use_pool
        self._pool: Any = None
        self._lock = threading.Lock()

    # -- settings
    @property
    def url(self) -> str:
        return database_url(self._url)

    @property
    def configured(self) -> bool:
        return bool((self._url if self._url is not None else os.environ.get("DATABASE_URL", "")).strip())

    @property
    def statement_timeout_ms(self) -> int:
        if self._statement_timeout_ms is not None:
            return self._statement_timeout_ms
        return _env_int("DB_STATEMENT_TIMEOUT_MS", 15_000)

    def pool_size(self) -> int:
        if self._pool_size is not None:
            return self._pool_size
        if process_type() == "web":
            return _env_int("WEB_DB_POOL_SIZE", 4)
        return _env_int("WORKER_DB_POOL_SIZE", 3)

    # -- connections
    @staticmethod
    def _configure(conn: Any) -> None:
        # Leaked transactions self-heal after 90 s; DDL waiting on a lock gives up after 3 s instead of
        # queueing every read behind it (both learned from production outages in Rodrigo's apps).
        with conn.cursor() as cur:
            cur.execute("SET idle_in_transaction_session_timeout = '90s'")
            cur.execute("SET lock_timeout = '3s'")
        conn.commit()

    def connect(self, *, autocommit: bool = False) -> Any:
        """A new direct (unpooled) connection with dict rows. Caller closes it."""
        if psycopg is None:  # pragma: no cover
            raise RuntimeError("psycopg is not installed: pip install 'psycopg[binary,pool]'")
        conn = psycopg.connect(self.url, row_factory=dict_row, connect_timeout=10)
        self._configure(conn)
        conn.autocommit = autocommit
        return conn

    def _get_pool(self) -> Any:
        if not self._use_pool or ConnectionPool is None:
            return None
        if self._pool is None:
            with self._lock:
                if self._pool is None:
                    self._pool = ConnectionPool(
                        self.url,
                        min_size=1,
                        max_size=max(1, self.pool_size()),
                        kwargs={"row_factory": dict_row, "connect_timeout": 15},
                        configure=self._configure,
                        check=ConnectionPool.check_connection,  # drop dead connections at checkout
                        timeout=20,
                        max_lifetime=1800,
                        reconnect_timeout=60,
                        open=True,
                    )
        return self._pool

    @staticmethod
    def _set_timeout(conn: Any, ms: int) -> None:
        # SET can't take bound parameters; ms is an int we control.
        with conn.cursor() as cur:
            cur.execute(f"SET statement_timeout = {int(ms)}")

    @contextmanager
    def connection(self, statement_timeout_ms: int | None = None) -> Iterator[Any]:
        """Yield a connection inside a transaction: commit on success, rollback on error."""
        ms = self.statement_timeout_ms if statement_timeout_ms is None else statement_timeout_ms
        pool = self._get_pool()
        ctx = None
        if pool is not None:
            ctx = pool.connection()
            try:
                conn = ctx.__enter__()
            except Exception as exc:  # PoolTimeout etc.: don't fail the request, use a direct connection
                log.warning("db pool checkout failed (%s); using a direct connection", exc)
                ctx = None
                conn = None
        else:
            conn = None
        if conn is None:
            conn = self.connect()
        try:
            self._set_timeout(conn, ms)
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            if ctx is not None:
                ctx.__exit__(None, None, None)
            else:
                conn.close()

    def query(self, sql: str, params: Any = None, *, statement_timeout_ms: int | None = None) -> list[dict]:
        """Run one statement; return its rows as dicts ([] for statements without a result)."""
        with self.connection(statement_timeout_ms) as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall()) if cur.description else []

    def ping(self) -> float:
        """Round-trip `SELECT 1`; returns milliseconds. Raises on failure."""
        start = time.perf_counter()
        with self.connection(statement_timeout_ms=5_000) as conn, conn.cursor() as cur:
            cur.execute("SELECT 1 AS ok")
            cur.fetchone()
        return (time.perf_counter() - start) * 1000

    def close(self) -> None:
        with self._lock:
            if self._pool is not None:
                self._pool.close()
                self._pool = None


_default_db: Database | None = None
_default_lock = threading.Lock()


def get_db() -> Database:
    """The Database bound to the current Flask app if there is one, else a process-wide default."""
    try:
        from flask import current_app, has_app_context
        if has_app_context():
            from homecare import play_review
            if play_review.active():
                return play_review.database()
            ext = current_app.extensions.get("heroku_app")
            if ext is not None:
                return ext.db
    except ImportError:  # pragma: no cover
        pass
    global _default_db
    if _default_db is None:
        with _default_lock:
            if _default_db is None:
                _default_db = Database()
    return _default_db


# --------------------------------------------------------------------------- migrations

def migration_files(directory: str | Path) -> list[Path]:
    """Sorted migration files. Names must start with a number: 0001_init.sql, 0002_add_notes.sql."""
    directory = Path(directory)
    if not directory.is_dir():
        raise FileNotFoundError(f"migrations folder not found: {directory}")
    files = sorted(p for p in directory.glob("*.sql") if p.is_file())
    seen: dict[int, str] = {}
    for p in files:
        m = MIGRATION_NAME.match(p.name)
        if not m:
            raise ValueError(f"migration {p.name!r} must be named like 0001_description.sql")
        num = int(m.group(1))
        if num in seen:
            raise ValueError(f"two migrations share number {num}: {seen[num]} and {p.name} (renumber one)")
        seen[num] = p.name
    return sorted(files, key=lambda p: int(MIGRATION_NAME.match(p.name).group(1)))  # type: ignore[union-attr]


def run_migrations(directory: str | Path = "migrations", db: Database | None = None, *,
                   statement_timeout_ms: int | None = None, dry_run: bool = False) -> list[str]:
    """Apply every not-yet-applied migration, in order, each in its own transaction.

    Safe to run on every deploy (Heroku release phase) and from two places at once: an advisory lock
    serializes runners and applied versions are recorded in ``schema_migrations``. A failing file rolls back
    on its own and raises, which makes the Heroku release fail, so the new code never goes live on an old schema.
    Returns the versions applied (or, with dry_run, the ones that would be).
    """
    files = migration_files(directory)
    db = db or get_db()
    timeout = statement_timeout_ms if statement_timeout_ms is not None else _env_int(
        "MIGRATION_STATEMENT_TIMEOUT_MS", 300_000)
    conn = db.connect(autocommit=True)
    applied: list[str] = []
    try:
        with conn.cursor() as cur:
            cur.execute(f"SET statement_timeout = {int(timeout)}")
            cur.execute("SELECT pg_advisory_lock(%s)", (MIGRATION_LOCK_KEY,))
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "CREATE TABLE IF NOT EXISTS schema_migrations ("
                    "version TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
                )
                cur.execute("SELECT version FROM schema_migrations")
                done = {row["version"] for row in cur.fetchall()}
            for path in files:
                version = path.stem
                if version in done:
                    continue
                if dry_run:
                    applied.append(version)
                    continue
                log.info("applying migration %s", version)
                with conn.transaction(), conn.cursor() as cur:
                    cur.execute(path.read_text(encoding="utf-8"))
                    cur.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (version,))
                applied.append(version)
        finally:
            with conn.cursor() as cur:
                cur.execute("SELECT pg_advisory_unlock(%s)", (MIGRATION_LOCK_KEY,))
    finally:
        conn.close()
    log.info("migrations %s: %s", "pending" if dry_run else "applied", applied or "none")
    return applied


# --------------------------------------------------------------------------- Flask integration

class HerokuApp:
    """Make a Flask app behave correctly on Heroku.

    - ProxyFix (X-Forwarded-For/Proto/Port from Heroku's router) so url_for(..., _external=True) and
      redirects are https. On by default on a dyno; HEROKU_PROXY_FIX=1/0 forces it.
    - On a dyno: SECRET_KEY must be set (else RuntimeError at boot, never a random key per dyno),
      SESSION_COOKIE_SECURE=True, PREFERRED_URL_SCHEME=https.
    - Locally without SECRET_KEY: a random key with a warning (sessions reset on restart).
    - Root logging to stdout at LOG_LEVEL (Heroku collects stdout/stderr into `heroku logs`).
    - GET /healthz: {"ok", "db", "db_ms", "release", "commit"}; 503 when the database is down or missing.
    - On a dyno: http -> https 301 (FORCE_HTTPS, /healthz exempt). On https responses: HSTS
      (HSTS="max-age=31536000"; add "; includeSubDomains" only if every subdomain is https; "0" turns it off).
    - nosniff, X-Frame-Options SAMEORIGIN, Referrer-Policy strict-origin-when-cross-origin (SECURITY_HEADERS=0 off).
      Headers the app sets itself win.
    """

    def __init__(self, app: Any = None, *, db: Database | None = None, health_path: str | None = "/healthz",
                 require_db: bool | None = None):
        self.db = db or Database()
        self.health_path = health_path
        self.require_db = require_db
        if app is not None:
            self.init_app(app)

    def init_app(self, app: Any) -> None:
        cfg = app.config
        on_heroku = is_heroku()

        if cfg.get("DATABASE_URL") and self.db._url is None:
            self.db._url = cfg["DATABASE_URL"]

        _setup_logging(cfg.get("LOG_LEVEL") or os.environ.get("LOG_LEVEL", "INFO"))

        proxy = os.environ.get("HEROKU_PROXY_FIX", "").strip()
        if (proxy == "1") or (proxy == "" and on_heroku):
            from werkzeug.middleware.proxy_fix import ProxyFix
            if not getattr(app.wsgi_app, "_heroku_proxy_fix", False):
                app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_port=1)
                app.wsgi_app._heroku_proxy_fix = True  # type: ignore[attr-defined]

        if not cfg.get("SECRET_KEY"):
            key = os.environ.get("SECRET_KEY", "").strip()
            if key:
                cfg["SECRET_KEY"] = key
            elif on_heroku:
                raise RuntimeError(
                    "SECRET_KEY is not set on this dyno. Run: heroku config:set SECRET_KEY=$(python -c "
                    "'import secrets; print(secrets.token_hex(32))') -a <app>"
                )
            else:
                log.warning("SECRET_KEY not set; using a random development key (sessions reset on restart)")
                cfg["SECRET_KEY"] = secrets.token_hex(32)

        # Flask pre-fills these keys, so setdefault() would never fire: only replace values the app
        # left at Flask's defaults.
        defaults = getattr(app, "default_config", {})

        def soft_set(key: str, value: Any) -> None:
            if cfg.get(key) == defaults.get(key):
                cfg[key] = value

        if on_heroku:
            soft_set("SESSION_COOKIE_SECURE", True)
            soft_set("PREFERRED_URL_SCHEME", "https")
        soft_set("SESSION_COOKIE_HTTPONLY", True)
        soft_set("SESSION_COOKIE_SAMESITE", "Lax")

        force_https = _flag("FORCE_HTTPS", default=on_heroku)
        hsts = os.environ.get("HSTS", "max-age=31536000").strip()
        security_headers = _flag("SECURITY_HEADERS", default=True)
        health_path = self.health_path

        @app.before_request
        def _https_redirect():
            from flask import redirect, request
            if force_https and request.scheme == "http" and request.path != health_path:
                return redirect(request.url.replace("http://", "https://", 1), code=301)
            return None

        @app.after_request
        def _security_headers(resp):
            from flask import request
            if security_headers:
                resp.headers.setdefault("X-Content-Type-Options", "nosniff")
                resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
                resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
            if request.scheme == "https" and hsts and hsts != "0":
                resp.headers.setdefault("Strict-Transport-Security", hsts)
            return resp

        if self.health_path:
            taken = "healthz" in app.view_functions or any(
                r.rule == self.health_path for r in app.url_map.iter_rules())
            if taken:
                # The app already has its own health route: keep it rather than collide on the endpoint name.
                log.warning("%s (or endpoint 'healthz') already exists; HerokuApp is not adding its own. "
                            "Remove the old route to get the database check.", self.health_path)
            else:
                app.add_url_rule(self.health_path, "healthz", self._healthz, methods=["GET"])

        app.extensions["heroku_app"] = self

    def _healthz(self):
        from flask import jsonify
        require = self.require_db
        if require is None:
            require = os.environ.get("HEALTHZ_REQUIRE_DB", "1").strip() != "0"
        body: dict[str, Any] = {
            "ok": True,
            "release": os.environ.get("HEROKU_RELEASE_VERSION"),  # needs: heroku labs:enable runtime-dyno-metadata
            "commit": (os.environ.get("HEROKU_SLUG_COMMIT") or "")[:7] or None,
        }
        if not self.db.configured:
            body["db"] = "not_configured"
            body["ok"] = not require
        else:
            try:
                body["db_ms"] = round(self.db.ping(), 1)
                body["db"] = "ok"
            except Exception as exc:  # report the class only; messages can contain hostnames/users
                log.error("healthz: database check failed: %s", exc)
                body["db"] = f"error: {type(exc).__name__}"
                body["ok"] = False
        resp = jsonify(body)
        resp.status_code = 200 if body["ok"] else 503
        resp.headers["Cache-Control"] = "no-store"
        return resp


def _flag(name: str, *, default: bool) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    return raw not in ("0", "false", "no", "off")


def _setup_logging(level: str) -> None:
    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
        root.addHandler(handler)
    root.setLevel(getattr(logging, str(level).upper(), logging.INFO))
