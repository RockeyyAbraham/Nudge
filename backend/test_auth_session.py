import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from nudge import app


class AuthSessionTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        self.auth = Mock()
        client = Mock(auth=self.auth)
        client.table.return_value.select.return_value.eq.return_value.execute.return_value.data = []
        configure = patch("routes.auth._require_supabase", return_value=None)
        session_client = patch("routes.auth._session_client", return_value=client)
        self.addCleanup(configure.stop)
        self.addCleanup(session_client.stop)
        configure.start()
        session_client.start()
        self.user = SimpleNamespace(id="student")
        self.session = SimpleNamespace(access_token="new-access", refresh_token="rotated-refresh")
        self.auth.refresh_session.return_value = SimpleNamespace(user=self.user, session=self.session)

    def test_login_issues_a_private_cookie_and_refresh_rotates_it(self):
        self.auth.sign_in_with_password.return_value = SimpleNamespace(user=self.user, session=self.session)
        login = self.client.post("/api/auth/login", base_url="https://localhost",
                                 json={"email": "student@example.test", "password": "test-password"})
        self.assertEqual(login.status_code, 200)
        cookie = login.headers["Set-Cookie"]
        for attribute in ("HttpOnly", "Secure", "SameSite=Lax", "Path=/api/auth"):
            self.assertIn(attribute, cookie)
        self.assertNotIn("refresh_token", login.json)
        self.session.refresh_token = "another-refresh-token"
        renewal = self.client.post("/api/auth/refresh", base_url="https://localhost")
        self.auth.refresh_session.assert_called_once_with("rotated-refresh")
        self.assertEqual(renewal.json["session_token"], "new-access")
        self.assertIn("nudge_refresh=another-refresh-token", renewal.headers["Set-Cookie"])
        self.assertIn("no-store", renewal.headers["Cache-Control"])

    def test_oauth_session_checks_account_and_logout_uses_local_scope(self):
        self.auth.get_user.return_value = SimpleNamespace(user=SimpleNamespace(id="other"))
        credentials = {"access_token": "from-oauth", "refresh_token": "from-oauth-refresh"}
        response = self.client.post("/api/auth/oauth-session", json=credentials)
        self.assertEqual(response.status_code, 401)
        self.assertNotIn("Set-Cookie", response.headers)
        self.auth.get_user.return_value = SimpleNamespace(user=self.user)
        self.assertEqual(self.client.post("/api/auth/oauth-session", json=credentials).status_code, 200)
        logout = self.client.post("/api/auth/logout")
        self.assertEqual(logout.status_code, 200)
        self.auth.sign_out.assert_called_once_with({"scope": "local"})
        self.assertEqual(self.client.post("/api/auth/refresh").status_code, 401)

    def test_cross_origin_refresh_is_rejected(self):
        response = self.client.post("/api/auth/refresh", headers={"Origin": "https://another.example"})
        self.assertEqual(response.status_code, 403)
        self.auth.refresh_session.assert_not_called()
