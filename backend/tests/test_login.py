"""User name + password sign-in for the web app."""
import json
import os
import re
import time
import types
import unittest
from unittest import mock

import _env  # noqa: F401

from app import config
from app.api import accounts, auth, server
from test_api import MASTER, Base

PW = re.compile(r"^[a-zA-Z2-9]{4}(-[a-zA-Z2-9]{4}){3}$")


class Login(Base):
    @classmethod
    def tearDownClass(cls):
        from app import store
        store.update({"approvals": {"mode": "manual", "timeout": 120, "cron_mode": "deny"}})      # Base.setUp turns approvals off; put it back
        super().tearDownClass()

    def setUp(self):
        super().setUp()
        for f in (config.DATA_DIR / "admin.json", config.DATA_DIR / "sessions.json"):
            f.unlink(missing_ok=True)
        accounts._fails.clear()

    def tearDown(self):
        for f in (config.DATA_DIR / "admin.json", config.DATA_DIR / "sessions.json"):
            f.unlink(missing_ok=True)

    def login(self, user, pw):
        return self.req("/api/login", "POST", {"username": user, "password": pw}, key=None)

    def made(self):
        st, d = self.req("/api/account/reset", "POST", {})
        self.assertEqual(st, 200)
        return d["username"], d["password"]

    def test_no_account_yet_points_to_the_command(self):
        st, d = self.login("admin", "whatever-it-is")
        self.assertEqual(st, 401)
        self.assertIn("titia password", d["error"])
        self.assertFalse(self.req("/api/account")[1]["has_password"])

    def test_reset_makes_a_readable_password_that_signs_in(self):
        user, pw = self.made()
        self.assertEqual(user, "admin")
        self.assertRegex(pw, PW)
        self.assertEqual(len(pw), 19)
        st, d = self.login("admin", pw)
        self.assertEqual(st, 200)
        self.assertTrue(d["token"].startswith("titias_"))
        st, a = self.req("/api/account", key=d["token"])
        self.assertEqual((st, a["username"], a["has_password"]), (200, "admin", True))
        self.assertEqual(self.login("ADMIN", pw)[0], 200)             # user name is not case sensitive

    def test_a_session_is_a_full_admin(self):
        _, pw = self.made()
        tok = self.login("admin", pw)[1]["token"]
        self.assertEqual(self.req("/api/keys", key=tok)[0], 200)
        self.assertEqual(self.req("/v1/status", key=tok)[0], 200)

    def test_wrong_password_and_wrong_user_are_refused_the_same_way(self):
        _, pw = self.made()
        a = self.login("admin", "not-the-password")
        b = self.login("someone", pw)
        self.assertEqual((a[0], b[0]), (401, 401))
        self.assertEqual(a[1]["error"], b[1]["error"])

    def test_api_still_needs_a_key_or_session(self):
        self.made()
        self.assertEqual(self.req("/api/account", key=None)[0], 401)
        self.assertEqual(self.req("/api/account", key="titias_forged-token")[0], 401)
        self.assertEqual(self.req("/api/account", key="not-a-key")[0], 401)

    def test_too_many_wrong_passwords_lock_that_address_out_for_a_while(self):
        _, pw = self.made()
        for _ in range(accounts.LIMIT):
            self.assertEqual(self.login("admin", "nope-nope-nope")[0], 401)
        st, d = self.login("admin", pw)                                # even the right one waits
        self.assertEqual(st, 429)
        self.assertIn("wait", d["error"])
        self.assertEqual(self.req("/v1/status")[0], 200)               # the API key is not affected

    def test_files_hold_no_clear_secrets_and_are_private(self):
        _, pw = self.made()
        tok = self.login("admin", pw)[1]["token"]
        for name, secret in (("admin.json", pw), ("sessions.json", tok)):
            f = config.DATA_DIR / name
            self.assertEqual(f.stat().st_mode & 0o777, 0o600, name)
            self.assertNotIn(secret, f.read_text(), name)

    def test_reset_needs_the_master_key_not_a_session_or_chat_key(self):
        _, pw = self.made()
        tok = self.login("admin", pw)[1]["token"]
        self.assertEqual(self.req("/api/account/reset", "POST", {}, key=tok)[0], 403)
        ck = self.req("/api/keys", "POST", {"name": "c", "scope": "chat"})[1]["key"]
        self.assertEqual(self.req("/api/account/reset", "POST", {}, key=ck)[0], 403)
        self.assertEqual(self.req("/api/account", key=ck)[0], 403)

    def test_reset_signs_everyone_out_and_the_old_password_dies(self):
        _, pw1 = self.made()
        tok = self.login("admin", pw1)[1]["token"]
        _, pw2 = self.made()
        self.assertNotEqual(pw1, pw2)
        self.assertEqual(self.req("/api/account", key=tok)[0], 401)
        self.assertEqual(self.login("admin", pw1)[0], 401)
        self.assertEqual(self.login("admin", pw2)[0], 200)

    def test_change_password_from_the_web_app(self):
        _, pw = self.made()
        tok = self.login("admin", pw)[1]["token"]
        st, d = self.req("/api/account/password", "POST", {"current": "wrong", "new": "a-new-password-1"}, key=tok)
        self.assertEqual(st, 400)
        self.assertIn("current password", d["error"])
        st, d = self.req("/api/account/password", "POST", {"current": pw, "new": "short"}, key=tok)
        self.assertEqual(st, 400)
        self.assertIn("10 characters", d["error"])
        st, d = self.req("/api/account/password", "POST", {"current": pw, "new": "a-new-password-1", "username": "alice"}, key=tok)
        self.assertEqual((st, d["username"]), (200, "alice"))
        self.assertEqual(self.req("/api/account", key=tok)[0], 401)     # signed out everywhere
        self.assertEqual(self.login("admin", "a-new-password-1")[0], 401)
        self.assertEqual(self.login("alice", "a-new-password-1")[0], 200)

    def test_bad_user_names_are_refused(self):
        self.made()
        st, d = self.req("/api/account/reset", "POST", {"username": "a b<script>"})
        self.assertEqual(st, 400)

    def test_logout_ends_only_that_session(self):
        _, pw = self.made()
        t1 = self.login("admin", pw)[1]["token"]
        t2 = self.login("admin", pw)[1]["token"]
        self.assertEqual(self.req("/api/logout", "POST", {}, key=t1)[0], 200)
        self.assertEqual(self.req("/api/account", key=t1)[0], 401)
        self.assertEqual(self.req("/api/account", key=t2)[0], 200)

    def test_sessions_expire(self):
        _, pw = self.made()
        tok = self.login("admin", pw)[1]["token"]
        f = config.DATA_DIR / "sessions.json"
        rows = json.loads(f.read_text())
        rows[0]["expires"] = time.time() - 1
        f.write_text(json.dumps(rows))
        self.assertEqual(self.req("/api/account", key=tok)[0], 401)

    def test_the_master_key_still_works_as_the_way_back_in(self):
        self.made()
        self.assertEqual(self.req("/api/account", key=MASTER)[0], 200)

    def test_doctor_reports_the_account_and_plain_http(self):
        ids = {c["id"]: c for c in self.req("/api/doctor")[1]["checks"]}
        self.assertEqual(ids["account"]["status"], "warn")
        self.made()
        ids = {c["id"]: c for c in self.req("/api/doctor")[1]["checks"]}
        self.assertEqual(ids["account"]["status"], "ok")
        with mock.patch.object(config, "HOST", "0.0.0.0"), mock.patch.object(config, "TRUST_PROXY", False):
            ids = {c["id"]: c for c in self.req("/api/doctor")[1]["checks"]}
            self.assertEqual(ids["plainhttp"]["status"], "warn")
        with mock.patch.object(config, "HOST", "0.0.0.0"), mock.patch.object(config, "TRUST_PROXY", True):
            self.assertNotIn("plainhttp", {c["id"] for c in self.req("/api/doctor")[1]["checks"]})

    def test_logins_are_written_to_the_audit_log(self):
        _, pw = self.made()
        self.login("admin", "nope-nope-nope")
        self.login("admin", pw)
        from app import governance
        got = [r["kind"] for r in governance.tail(40)]
        self.assertIn("login_failed", got)
        self.assertIn("login", got)

    def test_set_password_rules(self):
        with self.assertRaises(ValueError):
            accounts.set_password("123456789")
        with self.assertRaises(ValueError):
            accounts.set_password("x" * 201)


class ClientAddress(unittest.TestCase):
    def fake(self, peer, xff):
        return types.SimpleNamespace(client_address=(peer, 5), headers={"X-Forwarded-For": xff} if xff else {})

    def test_forwarded_header_is_only_believed_from_our_own_proxy(self):
        with mock.patch.object(config, "TRUST_PROXY", True):
            self.assertEqual(server.Handler.client_ip(self.fake("127.0.0.1", "9.9.9.9, 1.2.3.4")), "1.2.3.4")   # the proxy appends the real one last
            self.assertEqual(server.Handler.client_ip(self.fake("203.0.113.9", "1.2.3.4")), "203.0.113.9")      # a stranger cannot fake it
            self.assertEqual(server.Handler.client_ip(self.fake("127.0.0.1", "")), "127.0.0.1")
        with mock.patch.object(config, "TRUST_PROXY", False):
            self.assertEqual(server.Handler.client_ip(self.fake("127.0.0.1", "1.2.3.4")), "127.0.0.1")


class PasswordGenerator(unittest.TestCase):
    def test_shape_and_variety(self):
        seen = {accounts.new_password() for _ in range(50)}
        self.assertEqual(len(seen), 50)
        for p in seen:
            self.assertRegex(p, PW)
            self.assertFalse(set(p) & set("0O1lI"))


if __name__ == "__main__":
    unittest.main()
