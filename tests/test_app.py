import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from authlib.integrations.base_client.errors import OAuthError
from cachelib.file import FileSystemCache
from dotenv import load_dotenv
from joserfc.errors import BadSignatureError

from app import create_app


class EnvironmentConfigTests(unittest.TestCase):
    def test_environment_variables_work_without_dotenv_file(self):
        values = {
            "PUBLIC_BASE_URL": "https://app.example.test",
            "GOOGLE_CLIENT_ID": "google-client",
            "GOOGLE_CLIENT_SECRET": "google-secret",
            "MICROSOFT_CLIENT_ID": "microsoft-client",
            "MICROSOFT_CLIENT_SECRET": "microsoft-secret",
            "MICROSOFT_TENANT_ID": "11111111-2222-3333-4444-555555555555",
            "NAVER_CLIENT_ID": "naver-client",
            "NAVER_CLIENT_SECRET": "naver-secret",
        }
        with tempfile.TemporaryDirectory() as directory:
            dotenv_path = Path(directory) / ".env"
            with patch.dict("os.environ", values, clear=True), patch(
                "app.load_dotenv", side_effect=lambda _: load_dotenv(dotenv_path)
            ):
                application = create_app({
                    "TESTING": True,
                    "SESSION_CACHELIB": FileSystemCache(directory),
                })

            for key, value in values.items():
                with self.subTest(key=key):
                    self.assertEqual(application.config[key], value)
            self.assertTrue(application.config["SESSION_COOKIE_SECURE"])
            client = application.test_client()
            page = client.get("/login", base_url=values["PUBLIC_BASE_URL"])
            for provider in ("google", "microsoft", "naver"):
                with self.subTest(provider=provider):
                    self.assertIn(f'href="/login/{provider}"'.encode(), page.data)
                    oauth_client = application.extensions["oauth_clients"].create_client(provider)
                    self.assertEqual(oauth_client.client_id, values[f"{provider.upper()}_CLIENT_ID"])
                    self.assertEqual(
                        oauth_client.client_secret, values[f"{provider.upper()}_CLIENT_SECRET"]
                    )
            response = client.get("/login/naver", base_url=values["PUBLIC_BASE_URL"])
            self.assertEqual(
                parse_qs(urlsplit(response.location).query)["redirect_uri"],
                ["https://app.example.test/auth/naver/callback"],
            )

    def test_environment_variables_take_precedence_over_dotenv(self):
        with tempfile.TemporaryDirectory() as directory:
            dotenv_path = Path(directory) / ".env"
            dotenv_path.write_text(
                "PUBLIC_BASE_URL=http://localhost:5000\n"
                "NAVER_CLIENT_ID=file-client\n"
                "NAVER_CLIENT_SECRET=file-secret\n",
                encoding="utf-8",
            )
            with patch.dict("os.environ", {
                "PUBLIC_BASE_URL": "https://app.example.test",
                "NAVER_CLIENT_ID": "environment-client",
            }, clear=True), patch(
                "app.load_dotenv", side_effect=lambda _: load_dotenv(dotenv_path)
            ):
                application = create_app({
                    "TESTING": True,
                    "SESSION_CACHELIB": FileSystemCache(directory),
                })

        self.assertEqual(application.config["PUBLIC_BASE_URL"], "https://app.example.test")
        self.assertEqual(application.config["NAVER_CLIENT_ID"], "environment-client")
        self.assertEqual(application.config["NAVER_CLIENT_SECRET"], "file-secret")


class AppTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        config = {
            "TESTING": True,
            "PUBLIC_BASE_URL": "http://localhost:5000",
            "SESSION_CACHELIB": FileSystemCache(self.directory.name),
            "MICROSOFT_TENANT_ID": "11111111-2222-3333-4444-555555555555",
        }
        for provider in ("GOOGLE", "MICROSOFT", "NAVER"):
            config[f"{provider}_CLIENT_ID"] = "test-client"
            config[f"{provider}_CLIENT_SECRET"] = "test-secret"
        self.app = create_app(config)
        self.client = self.app.test_client()
        self.oauth = self.app.extensions["oauth_clients"]

    def complete_login(self, client, provider="google", subject="alice", **fields):
        remote = Mock()
        remote.authorize_access_token.return_value = {
            "access_token": "do-not-store-this-token",
            "userinfo": {"sub": subject, "name": "Alice", "email": "alice@example.test", **fields},
        }
        remote.get.return_value.json.return_value = {
            "resultcode": "00",
            "response": {"id": subject, "name": "Alice", "email": "alice@example.test", **fields},
        }
        with patch.object(self.oauth, "create_client", return_value=remote):
            response = client.get(f"/auth/{provider}/callback")
        return response, remote

    def test_home_login_and_private_page(self):
        self.assertIn(b'href="/login"', self.client.get("/").data)
        response = self.client.get("/login")
        for provider in ("google", "microsoft", "naver"):
            self.assertIn(f'href="/login/{provider}"'.encode(), response.data)
        response = self.client.get("/me")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, "/login")

    def test_authorize_creates_state_and_correct_callback(self):
        response = self.client.get("/login/naver")
        self.assertEqual(response.status_code, 302)
        url = urlsplit(response.location)
        self.assertEqual(url.hostname, "nid.naver.com")
        query = parse_qs(url.query)
        self.assertEqual(query["redirect_uri"], ["http://localhost:5000/auth/naver/callback"])
        self.assertTrue(query["state"][0])
        self.assertIn("HttpOnly", response.headers["Set-Cookie"])
        self.assertIn("SameSite=Lax", response.headers["Set-Cookie"])

    def test_all_providers_store_only_profile_and_rotate_session(self):
        for provider in ("google", "microsoft", "naver"):
            with self.subTest(provider=provider):
                client = self.app.test_client()
                with client.session_transaction() as state:
                    state["pre_login_marker"] = "old-session"
                    old_sid = state.sid
                old_cookie = client.get_cookie("session").value
                response, remote = self.complete_login(client, provider)
                self.assertEqual(response.location, "/me")
                with client.session_transaction() as state:
                    self.assertNotEqual(state.sid, old_sid)
                    self.assertNotIn("pre_login_marker", state)
                    self.assertEqual(state["user"]["provider"], provider)
                    self.assertNotIn("access_token", state)
                page = client.get("/me")
                self.assertIn(b"alice@example.test", page.data)
                self.assertNotIn(b"do-not-store-this-token", page.data)
                self.assertNotIn("alice", client.get_cookie("session").value)
                stale = self.app.test_client()
                stale.set_cookie("session", old_cookie)
                self.assertEqual(stale.get("/me").location, "/login")
                if provider == "naver":
                    remote.get.return_value.raise_for_status.assert_called_once()

    def test_sessions_cannot_read_other_users_profiles(self):
        bob = self.app.test_client()
        self.complete_login(self.client)
        self.complete_login(bob, subject="bob", name="Bob", email="bob@example.test")
        alice_page = self.client.get("/me?user_id=bob").data
        bob_page = bob.get("/me?user_id=alice").data
        self.assertIn(b"alice@example.test", alice_page)
        self.assertNotIn(b"bob@example.test", alice_page)
        self.assertIn(b"bob@example.test", bob_page)
        self.assertNotIn(b"alice@example.test", bob_page)
        self.assertEqual(self.client.get("/users/bob").status_code, 404)

    def test_missing_optional_profile_and_html_escaping(self):
        self.complete_login(self.client, name="<script>alert(1)</script>", email=None)
        page = self.client.get("/me").data
        self.assertIn(b"&lt;script&gt;", page)
        self.assertNotIn(b"<script>", page)
        self.assertIn("제공되지 않음".encode(), page)

    def test_invalid_identity_does_not_authenticate(self):
        for subject in ("", None):
            with self.subTest(subject=subject):
                response, _ = self.complete_login(self.client, subject=subject)
                self.assertEqual(response.location, "/login")
                self.assertEqual(self.client.get("/me").location, "/login")

    def test_naver_profile_failure_does_not_authenticate(self):
        remote = Mock()
        remote.authorize_access_token.return_value = {"access_token": "token"}
        remote.get.return_value.json.return_value = {"resultcode": "024"}
        with patch.object(self.oauth, "create_client", return_value=remote):
            self.assertEqual(self.client.get("/auth/naver/callback").location, "/login")
        self.assertEqual(self.client.get("/me").location, "/login")

    def test_failed_or_cancelled_authentication_is_visible(self):
        remote = Mock()
        remote.authorize_access_token.side_effect = OAuthError(error="access_denied")
        with patch.object(self.oauth, "create_client", return_value=remote):
            response = self.client.get("/auth/google/callback", follow_redirects=True)
        self.assertIn("로그인에 실패했거나 취소되었습니다".encode(), response.data)
        self.assertEqual(self.client.get("/me").location, "/login")

    def test_real_oauth_callback_rejects_missing_or_wrong_state(self):
        self.client.get("/login/naver")
        for query in ("code=untrusted", "code=untrusted&state=wrong"):
            with self.subTest(query=query):
                response = self.client.get(f"/auth/naver/callback?{query}")
                self.assertEqual(response.location, "/login")
                self.assertEqual(self.client.get("/me").location, "/login")

    def test_invalid_oidc_token_is_reported_without_authenticating(self):
        remote = Mock()
        remote.authorize_access_token.side_effect = BadSignatureError()
        with patch.object(self.oauth, "create_client", return_value=remote):
            response = self.client.get("/auth/google/callback", follow_redirects=True)
        self.assertIn("로그인에 실패했거나 취소되었습니다".encode(), response.data)
        self.assertEqual(self.client.get("/me").location, "/login")

    def test_logout_requires_csrf_and_invalidates_cookie(self):
        self.complete_login(self.client)
        cookie = self.client.get_cookie("session").value
        with self.client.session_transaction() as state:
            csrf_token = state["csrf_token"]
        self.assertEqual(self.client.get("/logout").status_code, 405)
        self.assertEqual(self.client.post("/logout").status_code, 400)
        self.assertEqual(self.client.post("/logout", data={"csrf_token": "wrong"}).status_code, 400)
        self.assertEqual(self.client.post("/logout", data={"csrf_token": "잘못됨"}).status_code, 400)
        self.assertEqual(self.client.get("/me").status_code, 200)
        self.assertEqual(
            self.client.post("/logout", data={"csrf_token": csrf_token}).location, "/"
        )
        self.client.set_cookie("session", cookie)
        self.assertEqual(self.client.get("/me").location, "/login")

    def test_expired_session_is_rejected(self):
        from datetime import timedelta

        self.app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(seconds=-1)
        self.complete_login(self.client)
        self.assertEqual(self.client.get("/me").location, "/login")

    def test_restart_generates_new_key_and_invalidates_existing_session(self):
        self.complete_login(self.client)
        cookie = self.client.get_cookie("session").value
        self.assertEqual(self.client.get("/me").status_code, 200)

        with patch.dict("os.environ", {"SECRET_KEY": "ignored-environment-key"}):
            restarted_app = create_app({
                "TESTING": True,
                "PUBLIC_BASE_URL": "http://localhost:5000",
                "SESSION_CACHELIB": self.app.config["SESSION_CACHELIB"],
            })

        self.assertNotEqual(self.app.secret_key, restarted_app.secret_key)
        self.assertNotEqual(restarted_app.secret_key, "ignored-environment-key")
        self.assertEqual(len(restarted_app.secret_key), 64)
        restarted_client = restarted_app.test_client()
        restarted_client.set_cookie("session", cookie)
        self.assertEqual(restarted_client.get("/me").location, "/login")

    def test_disabled_and_unknown_provider(self):
        with patch.dict(self.app.config, {"NAVER_CLIENT_SECRET": ""}):
            config = dict(self.app.config)
        disabled = create_app(config).test_client()
        self.assertIn("네이버 · 설정 필요".encode(), disabled.get("/login").data)
        self.assertEqual(disabled.get("/login/naver").status_code, 503)
        self.assertEqual(disabled.get("/auth/naver/callback").status_code, 503)
        self.assertEqual(disabled.get("/login/unknown").status_code, 404)

    def test_cache_headers_and_host_validation(self):
        response = self.client.get("/")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
        self.assertEqual(self.client.get("/", base_url="http://attacker.test").status_code, 400)


if __name__ == "__main__":
    unittest.main()
