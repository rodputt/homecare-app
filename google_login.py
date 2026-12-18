"""Google sign-in (OAuth 2.0 / OpenID Connect) for Flask, as one drop-in file.

Pattern taken from Rodrigo's working apps (website_builder/wb/web/auth.py,
lemur/lemur/web/auth.py, recall/recall_alert/web/oauth.py):

* signed, expiring `state` (itsdangerous) that also carries the `next` URL
* a nonce stored in the session and compared with hmac.compare_digest, so a
  state minted for one browser can't be replayed in another
* PKCE (S256) on the code exchange
* profile read from Google's OIDC userinfo endpoint over TLS (no JWT library)
* `email_verified` must be true
* `next` limited to local paths ('/x'), never '//host' or 'https://...'

Only dependencies: Flask, requests (itsdangerous ships with Flask).

Usage:
    from google_login import GoogleLogin, login_required, current_user

    google = GoogleLogin(app)                 # or GoogleLogin(on_login=...).init_app(app)

    @app.get("/dashboard")
    @login_required
    def dashboard():
        return f"Hi {current_user()['name']}"
"""
from __future__ import annotations

import base64
import functools
import hashlib
import hmac
import logging
import os
import secrets
from typing import Any, Callable
from urllib.parse import urlencode

import requests
from flask import Blueprint, Flask, abort, current_app, flash, redirect, request, session, url_for
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

log = logging.getLogger("google_login")

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
STATE_MAX_AGE = 600  # seconds the user has to finish the Google screen
HTTP_TIMEOUT = 10
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "[::1]"})

SESSION_USER_KEY = "user"
_NONCE_KEY = "google_oauth_nonce"
_VERIFIER_KEY = "google_pkce_verifier"

# on_login(profile) may return None (default: store profile in session) or a
# Flask response / URL string to redirect to instead of `next`.
OnLogin = Callable[[dict], Any]


def _csv_env(name: str) -> set[str]:
    return {v.strip().lower() for v in (os.getenv(name) or "").split(",") if v.strip()}


def safe_next(value: str | None, default: str = "/") -> str:
    """Return `value` only if it is a local path ('/x'); otherwise `default`."""
    value = (value or "").strip()
    ok = (
        value.startswith("/")
        and not value.startswith("//")
        and "\\" not in value
        and not any(ord(ch) < 32 or ord(ch) == 127 for ch in value)
    )
    return value if ok else default


def current_user() -> dict | None:
    """The signed-in user's public profile dict, or None."""
    return session.get(SESSION_USER_KEY)


def login_required(view):
    """Redirect anonymous visitors to Google sign-in, then back here."""

    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        if not current_user():
            return redirect(url_for("google_login.start", next=request.full_path.rstrip("?")))
        return view(*args, **kwargs)

    return wrapper


def default_on_login(profile: dict) -> None:
    """Keep only public fields in the (signed) session cookie."""
    session.clear()
    session.permanent = True
    session[SESSION_USER_KEY] = {
        k: profile.get(k) for k in ("sub", "email", "name", "given_name", "family_name", "picture", "hd") if profile.get(k)
    }


class GoogleLogin:
    """Registers /auth/google, /auth/google/callback and POST /logout."""

    def __init__(
        self,
        app: Flask | None = None,
        *,
        on_login: OnLogin = default_on_login,
        login_view: str | None = None,
        after_login: str = "/",
        after_logout: str = "/",
        url_prefix: str = "",
    ):
        self.on_login = on_login
        self.login_view = login_view  # endpoint to send users to on failure; None -> after_logout
        self.after_login = after_login
        self.after_logout = after_logout
        self.url_prefix = url_prefix
        if app is not None:
            self.init_app(app)

    # ------------------------------------------------------------- config
    @staticmethod
    def client_id() -> str:
        return current_app.config.get("GOOGLE_OAUTH_CLIENT_ID") or os.getenv("GOOGLE_OAUTH_CLIENT_ID", "")

    @staticmethod
    def client_secret() -> str:
        return current_app.config.get("GOOGLE_OAUTH_CLIENT_SECRET") or os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", "")

    def configured(self) -> bool:
        return bool(self.client_id() and self.client_secret())

    def redirect_uri(self) -> str:
        """Built from BASE_URL only, never from the request's Host header (which a client controls
        and which is http behind Heroku's proxy). Without BASE_URL, only localhost works, for dev."""
        base = (current_app.config.get("BASE_URL") or os.getenv("BASE_URL") or "").rstrip("/")
        path = url_for("google_login.callback")
        if base:
            return f"{base}{path}"
        if (request.host or "").split(":")[0] in LOCAL_HOSTS:
            return url_for("google_login.callback", _external=True)
        abort(503, "Google login needs BASE_URL (e.g. https://myapp.com) outside localhost.")

    def _serializer(self) -> URLSafeTimedSerializer:
        return URLSafeTimedSerializer(current_app.secret_key, salt="google-oidc-state-v1")

    def _fail(self, message: str):
        flash(message)
        target = url_for(self.login_view) if self.login_view else self.after_logout
        return redirect(target)

    @staticmethod
    def allowed(profile: dict) -> bool:
        """Optional allow-lists: GOOGLE_ALLOWED_DOMAINS and/or GOOGLE_ALLOWED_EMAILS (comma-separated).
        Domain match uses Google's `hd` claim (Workspace) or the email domain for gmail.com."""
        emails, domains = _csv_env("GOOGLE_ALLOWED_EMAILS"), _csv_env("GOOGLE_ALLOWED_DOMAINS")
        if not emails and not domains:
            return True
        email = str(profile.get("email") or "").lower()
        if email in emails:
            return True
        dom = email.rsplit("@", 1)[-1]
        hd = str(profile.get("hd") or "").lower()
        # A non-gmail domain only counts if Google says it manages it (hd == domain).
        return dom in domains and (hd == dom or dom in ("gmail.com", "googlemail.com"))

    # ------------------------------------------------------------- routes
    def init_app(self, app: Flask) -> None:
        if not app.secret_key:
            raise RuntimeError("GoogleLogin needs app.secret_key (set SECRET_KEY).")
        bp = Blueprint("google_login", __name__, url_prefix=self.url_prefix or None)
        bp.add_url_rule("/auth/google", "start", self.start, methods=["GET"])
        bp.add_url_rule("/auth/google/callback", "callback", self.callback, methods=["GET"])
        bp.add_url_rule("/logout", "logout", self.logout, methods=["POST"])
        app.register_blueprint(bp)
        app.extensions["google_login"] = self
        app.jinja_env.globals.setdefault("current_user", current_user)
        app.jinja_env.globals.setdefault("google_login_configured", self.configured)

    def start(self):
        if not self.configured():
            abort(503, "Google login is not configured (GOOGLE_OAUTH_CLIENT_ID / GOOGLE_OAUTH_CLIENT_SECRET).")
        nonce = secrets.token_urlsafe(24)
        verifier = secrets.token_urlsafe(64)
        session[_NONCE_KEY] = nonce
        session[_VERIFIER_KEY] = verifier
        state = self._serializer().dumps({"nonce": nonce, "next": safe_next(request.args.get("next"), self.after_login)})
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        params = {
            "client_id": self.client_id(),
            "redirect_uri": self.redirect_uri(),
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "prompt": "select_account",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        return redirect(f"{GOOGLE_AUTH_URL}?{urlencode(params)}")

    def callback(self):
        if not self.configured():
            abort(503)
        try:
            state = self._serializer().loads(request.args.get("state") or "", max_age=STATE_MAX_AGE)
        except (BadSignature, SignatureExpired):
            return self._fail("Your sign-in link expired. Please try again.")
        expected = str(session.pop(_NONCE_KEY, "") or "")
        verifier = str(session.pop(_VERIFIER_KEY, "") or "")
        if not expected or not hmac.compare_digest(expected.encode(), str(state.get("nonce") or "").encode()):
            log.warning("google oauth state rejected: missing or mismatched session nonce")
            return self._fail("Your sign-in session expired. Please try again.")
        if request.args.get("error"):
            return self._fail("Google sign-in was cancelled.")
        code = request.args.get("code") or ""
        if not code:
            abort(400)

        try:
            profile = self.fetch_profile(code, verifier)
        except (requests.RequestException, ValueError, KeyError) as exc:
            log.warning("google oauth exchange failed: %s", type(exc).__name__)
            return self._fail("We couldn't verify your Google account. Please try again.")

        if not profile.get("sub") or not profile.get("email") or profile.get("email_verified") is not True:
            return self._fail("Your Google email address is not verified.")
        profile["email"] = str(profile["email"]).strip().lower()
        if not self.allowed(profile):
            log.info("google login refused for %s (not in allow-list)", profile["email"])
            return self._fail("This Google account is not allowed to sign in.")

        result = self.on_login(profile)
        if result is not None and not isinstance(result, str):
            return result  # a full response from the app's hook
        if isinstance(result, str):
            return redirect(safe_next(result, self.after_login))
        return redirect(safe_next(state.get("next"), self.after_login))

    def fetch_profile(self, code: str, verifier: str) -> dict:
        """Exchange the code (with PKCE) and read the OIDC userinfo profile."""
        token_resp = requests.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": code,
                "client_id": self.client_id(),
                "client_secret": self.client_secret(),
                "redirect_uri": self.redirect_uri(),
                "grant_type": "authorization_code",
                "code_verifier": verifier,
            },
            timeout=HTTP_TIMEOUT,
        )
        token_resp.raise_for_status()
        access_token = token_resp.json().get("access_token")
        if not access_token:
            raise ValueError("no access_token in Google response")
        info_resp = requests.get(
            GOOGLE_USERINFO_URL, headers={"Authorization": f"Bearer {access_token}"}, timeout=HTTP_TIMEOUT
        )
        info_resp.raise_for_status()
        return info_resp.json()

    def logout(self):
        session.clear()
        return redirect(self.after_logout)
