import hmac
import os
import secrets
import uuid
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

from authlib.integrations.base_client.errors import OAuthError
from authlib.integrations.flask_client import OAuth
from cachelib.file import FileSystemCache
from dotenv import load_dotenv
from flask import (
    Flask,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_session import Session
from joserfc.errors import JoseError
from requests.exceptions import RequestException
from werkzeug.exceptions import SecurityError


PROVIDERS = {
    "google": "Google",
    "microsoft": "Microsoft",
    "naver": "네이버",
}


class IdentityError(ValueError):
    """The provider did not return a usable authenticated identity."""


def normalize_profile(provider, identity):
    if not isinstance(identity, dict):
        raise IdentityError("Missing identity")
    subject = identity.get("id" if provider == "naver" else "sub")
    if not isinstance(subject, str) or not subject:
        raise IdentityError("Missing subject")
    profile = {"id": subject, "provider": provider}
    for field in ("name", "email"):
        value = identity.get(field)
        if value is not None and not isinstance(value, str):
            raise IdentityError("Invalid profile field")
        profile[field] = value
    return profile


def create_app(test_config=None):
    load_dotenv(Path(__file__).with_name(".env"))
    app = Flask(__name__, instance_relative_config=True)
    azure_hostname = os.getenv("WEBSITE_HOSTNAME")
    default_base_url = (
        f"https://{azure_hostname}" if azure_hostname else "http://localhost:5000"
    )
    app.config.from_mapping(
        SECRET_KEY=secrets.token_hex(32),
        PUBLIC_BASE_URL=os.getenv("PUBLIC_BASE_URL", default_base_url),
        SESSION_TYPE="cachelib",
        SESSION_USE_SIGNER=True,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_PERMANENT=False,
        PERMANENT_SESSION_LIFETIME=timedelta(minutes=30),
        SESSION_REFRESH_EACH_REQUEST=False,
        MICROSOFT_TENANT_ID=os.getenv("MICROSOFT_TENANT_ID", ""),
    )
    for provider in PROVIDERS:
        for suffix in ("CLIENT_ID", "CLIENT_SECRET"):
            key = f"{provider.upper()}_{suffix}"
            app.config[key] = os.getenv(key, "")
    if test_config:
        app.config.update(test_config)
    base_url = app.config["PUBLIC_BASE_URL"].rstrip("/")
    parsed = urlsplit(base_url)
    if (
        not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.path
        or parsed.query
        or parsed.fragment
        or (
            parsed.scheme != "https"
            and not (
                parsed.scheme == "http"
                and parsed.hostname in ("localhost", "127.0.0.1")
            )
        )
    ):
        raise RuntimeError("PUBLIC_BASE_URL must be an HTTPS origin (HTTP on localhost only).")
    app.config["PUBLIC_BASE_URL"] = base_url
    app.config["SESSION_COOKIE_SECURE"] = parsed.scheme == "https"
    app.config["TRUSTED_HOSTS"] = [parsed.hostname]
    if parsed.hostname in ("localhost", "127.0.0.1"):
        app.config["TRUSTED_HOSTS"] = ["localhost", "127.0.0.1"]

    if "SESSION_CACHELIB" not in app.config:
        session_dir = Path(app.instance_path) / "sessions"
        session_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        app.config["SESSION_CACHELIB"] = FileSystemCache(
            str(session_dir), threshold=500, mode=0o600
        )
    Session(app)
    oauth = OAuth(app)
    app.extensions["oauth_clients"] = oauth
    enabled = {}
    for provider in PROVIDERS:
        prefix = provider.upper()
        enabled[provider] = bool(
            app.config[f"{prefix}_CLIENT_ID"]
            and app.config[f"{prefix}_CLIENT_SECRET"]
            and (provider != "microsoft" or app.config["MICROSOFT_TENANT_ID"])
        )
        if not enabled[provider]:
            continue
        options = {
            "client_id": app.config[f"{prefix}_CLIENT_ID"],
            "client_secret": app.config[f"{prefix}_CLIENT_SECRET"],
            "client_kwargs": {"scope": "openid email profile", "default_timeout": 10},
        }
        if provider == "google":
            options["server_metadata_url"] = (
                "https://accounts.google.com/.well-known/openid-configuration"
            )
        elif provider == "microsoft":
            tenant = app.config["MICROSOFT_TENANT_ID"]
            # A concrete tenant keeps OIDC issuer validation tenant-specific.
            try:
                tenant = str(uuid.UUID(tenant))
            except ValueError as exc:
                raise RuntimeError("MICROSOFT_TENANT_ID must be a directory tenant UUID.") from exc
            options["server_metadata_url"] = (
                f"https://login.microsoftonline.com/{tenant}/v2.0/"
                ".well-known/openid-configuration"
            )
        else:
            options.update(
                authorize_url="https://nid.naver.com/oauth2.0/authorize",
                access_token_url="https://nid.naver.com/oauth2.0/token",
                api_base_url="https://openapi.naver.com/",
                client_kwargs={"token_endpoint_auth_method": "client_secret_post", "default_timeout": 10},
            )
        oauth.register(provider, **options)

    @app.after_request
    def protect_response(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self'; img-src 'self'; "
            "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        if app.config["SESSION_COOKIE_SECURE"]:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    @app.context_processor
    def template_context():
        return {"provider_names": PROVIDERS}

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/login")
    def login():
        if session.get("user"):
            return redirect(url_for("profile"))
        return render_template("login.html", enabled=enabled)

    @app.get("/login/<provider>")
    def authorize(provider):
        if provider not in PROVIDERS:
            abort(404)
        if not enabled[provider]:
            abort(503, description="이 로그인 공급자는 아직 설정되지 않았습니다.")
        if session.get("user"):
            return redirect(url_for("profile"))
        session.permanent = True
        callback = app.config["PUBLIC_BASE_URL"] + url_for("callback", provider=provider)
        try:
            return oauth.create_client(provider).authorize_redirect(callback)
        except (OAuthError, RequestException, ValueError) as exc:
            app.logger.warning("OAuth authorization failed for %s (%s)", provider, type(exc).__name__)
            flash("로그인 서비스에 연결할 수 없습니다. 잠시 후 다시 시도해 주세요.", "error")
            return redirect(url_for("login"))

    @app.get("/auth/<provider>/callback")
    def callback(provider):
        if provider not in PROVIDERS:
            abort(404)
        if not enabled[provider]:
            abort(503, description="이 로그인 공급자는 아직 설정되지 않았습니다.")
        client = oauth.create_client(provider)
        try:
            # Authlib validates state and, for OIDC, the ID token and nonce.
            token = client.authorize_access_token()
            if provider == "naver":
                response = client.get("v1/nid/me", token=token)
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict) or payload.get("resultcode") != "00":
                    raise IdentityError("Naver profile request failed")
                identity = payload.get("response")
            else:
                identity = token.get("userinfo")
            user = normalize_profile(provider, identity)
        except (OAuthError, JoseError, RequestException, ValueError) as exc:
            app.logger.warning("OAuth callback failed for %s (%s)", provider, type(exc).__name__)
            flash("로그인에 실패했거나 취소되었습니다. 다시 시도해 주세요.", "error")
            return redirect(url_for("login"))
        session.clear()
        session["user"] = user
        session["csrf_token"] = secrets.token_urlsafe(32)
        session.permanent = True
        app.session_interface.regenerate(session)
        return redirect(url_for("profile"))

    @app.get("/me")
    def profile():
        if not session.get("user"):
            return redirect(url_for("login"))
        return render_template("profile.html", user=session["user"])

    @app.post("/logout")
    def logout():
        expected = session.get("csrf_token")
        submitted = request.form.get("csrf_token", "")
        if not expected or not hmac.compare_digest(
            expected.encode("utf-8"), submitted.encode("utf-8")
        ):
            abort(400, description="잘못된 로그아웃 요청입니다. 페이지를 새로고침해 주세요.")
        session.clear()
        return redirect(url_for("index"))

    @app.errorhandler(400)
    @app.errorhandler(404)
    @app.errorhandler(503)
    def error_page(error):
        if isinstance(error, SecurityError):
            return error.get_response()
        return render_template("error.html", error=error), error.code

    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=5000)
