"""The titia command-line tool, run against the real test server."""
import contextlib
import io
import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

import _env  # noqa: F401

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import titia  # noqa: E402

from app import approvals, store  # noqa: E402
from app.agent import llm  # noqa: E402
from app.memory import sessions  # noqa: E402
from test_api import MASTER, Base  # noqa: E402
from test_smart import Scripted  # noqa: E402


class Cli(Base):
    def setUp(self):
        super().setUp()
        self.env = mock.patch.dict(os.environ, {"TITIA_URL": self.base, "TITIA_API_KEY": MASTER, "TITIA_ENV_FILE": "/nonexistent/titia.env", "NO_COLOR": "1"})
        self.env.start()
        self.real_provider = llm.get_provider

    @classmethod
    def tearDownClass(cls):
        store.update({"approvals": {"mode": "manual", "timeout": 120, "cron_mode": "deny"}})
        super().tearDownClass()

    def tearDown(self):
        llm.get_provider = self.real_provider
        self.env.stop()

    def run_cli(self, *argv, inputs=(), secrets=(), interactive=True, stdin=""):
        out, err = io.StringIO(), io.StringIO()
        ins, sec = list(inputs), list(secrets)

        def fake_input(prompt=""):
            if not ins:
                raise EOFError
            v = ins.pop(0)
            if isinstance(v, BaseException):
                raise v
            return v
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch.object(titia, "_input", fake_input), mock.patch.object(titia, "_secret", lambda p="": sec.pop(0)), \
                mock.patch.object(titia, "_interactive", lambda: interactive), mock.patch("sys.stdin", io.StringIO(stdin)):
            rc = titia.main(list(argv))
        return rc, out.getvalue(), err.getvalue()

    # ---- web login password
    def test_password_makes_a_new_one_and_init_only_when_missing(self):
        from app import config
        from app.api import accounts
        for f in ("admin.json", "sessions.json"):
            (config.DATA_DIR / f).unlink(missing_ok=True)
        rc, out, err = self.run_cli("password", "init")
        self.assertEqual(rc, 0, err)
        self.assertIn("User name: admin", out)
        pw1 = out.split("Password : ")[1].split()[0]
        self.assertTrue(accounts.verify_current(pw1))
        rc, out, _ = self.run_cli("password", "init")                  # the installer calls this on every re-run
        self.assertEqual((rc, out.strip()), (0, "EXISTS"))
        self.assertTrue(accounts.verify_current(pw1))                  # unchanged
        rc, out, err = self.run_cli("password")
        pw2 = out.split("Password : ")[1].split()[0]
        self.assertNotEqual(pw1, pw2)
        self.assertFalse(accounts.verify_current(pw1))
        self.assertTrue(accounts.verify_current(pw2))
        self.assertIn("shown once", err)

    def test_password_set_and_user_option(self):
        from app.api import accounts
        rc, out, err = self.run_cli("password", "set", "--user", "alice", secrets=["a-long-secret-1", "a-long-secret-1"])
        self.assertEqual(rc, 0, err)
        self.assertIn("alice", out)
        self.assertNotIn("a-long-secret-1", out + err)                  # never echoed
        self.assertEqual(accounts.username(), "alice")
        self.assertTrue(accounts.verify_current("a-long-secret-1"))
        rc, _, err = self.run_cli("password", "set", secrets=["another-secret-1", "different-secret-2"])
        self.assertEqual(rc, 1)
        self.assertIn("differ", err)
        self.assertTrue(accounts.verify_current("a-long-secret-1"))     # nothing changed
        rc, _, err = self.run_cli("password", "set", secrets=["short", "short"])
        self.assertEqual(rc, 1)
        self.assertIn("10 characters", err)
        rc, _, err = self.run_cli("password", "set", interactive=False)
        self.assertEqual(rc, 1)
        self.assertIn("terminal", err)
        rc, _, err = self.run_cli("password", "--user")
        self.assertEqual(rc, 1)
        rc, _, err = self.run_cli("password", "bogus")
        self.assertEqual(rc, 1)

    def test_url_shows_address_and_user(self):
        from app.api import accounts
        accounts.set_password("a-long-secret-1", "admin")
        with mock.patch.dict(os.environ, {"TITIA_PUBLIC_URL": "http://203.0.113.7:8765"}):
            rc, out, err = self.run_cli("url")
        self.assertEqual(rc, 0)
        self.assertIn("http://203.0.113.7:8765", out)
        self.assertIn("User name: admin", out)
        self.assertIn("plain http", err)
        self.assertIn("titia password", err)
        with mock.patch.dict(os.environ, {"TITIA_PUBLIC_URL": "https://titia.example.com"}):
            rc, out, err = self.run_cli("url")
        self.assertIn("https://titia.example.com", out)
        self.assertNotIn("plain http", err)

    # ---- asking and chatting
    def test_ask_prints_the_answer_and_a_pipe_is_added_to_the_question(self):
        rc, out, err = self.run_cli("ask", "hello", "there")
        self.assertEqual(rc, 0, err)
        self.assertIn("echo: hello there", out)
        Server = __import__("fake_llm").Server
        Server.reset()
        rc, out, _ = self.run_cli("ask", "summarise", interactive=False, stdin="the piped notes")
        self.assertEqual(rc, 0)
        sent = json.dumps(Server.requests[-1]["body"])
        self.assertIn("summarise", sent)
        self.assertIn("the piped notes", sent)

    def test_ask_needs_text_and_refuses_oversized_input(self):
        rc, _, err = self.run_cli("ask", interactive=True)
        self.assertEqual(rc, 1)
        self.assertIn("Say what to ask", err)
        rc, _, err = self.run_cli("ask", "x" * 20001)
        self.assertEqual(rc, 1)
        self.assertIn("limit", err)

    def test_chat_repl_keeps_one_session_and_leaves_on_ctrl_d(self):
        before = len(sessions.list_sessions("owner"))
        rc, out, err = self.run_cli("chat", inputs=["first message", "", "second message"])
        self.assertEqual(rc, 0, err)
        self.assertIn("echo: first message", out)
        self.assertIn("echo: second message", out)
        self.assertEqual(len(sessions.list_sessions("owner")) - before, 1)
        rc, out, _ = self.run_cli("chat", "-c", inputs=["third message"])
        self.assertEqual(len(sessions.list_sessions("owner")) - before, 1)        # -c continued the same chat
        rc, out, _ = self.run_cli("chat", inputs=["/exit", "never reached"])
        self.assertNotIn("never reached", out)

    def test_slash_commands_pass_through_to_the_server(self):
        rc, out, err = self.run_cli("chat", inputs=["/help"])
        self.assertEqual(rc, 0, err)
        self.assertIn("/goal", out)

    # ---- approvals
    def _risky(self):
        p = Scripted([{"tool_calls": [{"id": "c1", "name": "terminal", "args": {"command": "kill -9 99999999"}}]}, {"text": "all done"}])
        llm.get_provider = lambda: p
        store.update({"approvals": {"mode": "manual", "timeout": 5}})
        return p

    def _tool_result(self, p):
        last = [m for m in p.calls[-1]["messages"] if m["role"] == "tool"][-1]
        return last["content"]

    def test_a_risky_command_asks_in_the_terminal_and_yes_lets_it_run(self):
        p = self._risky()
        rc, out, err = self.run_cli("chat", inputs=["please stop that process", "y"])
        self.assertEqual(rc, 0, err)
        self.assertIn("TiTia wants to: kill -9 99999999", err)
        self.assertIn("all done", out)
        self.assertNotIn("not allowed", self._tool_result(p).lower())
        self.assertEqual(approvals.list_pending(), [])

    def test_no_means_the_command_does_not_run(self):
        p = self._risky()
        rc, out, err = self.run_cli("chat", inputs=["please stop that process", "n"])
        self.assertIn("all done", out)
        self.assertRegex(self._tool_result(p).lower(), r"den|not allowed|declin|refus|no")
        self.assertNotIn("No such process", self._tool_result(p))                    # it was never executed

    def test_nobody_to_ask_in_a_script_means_denied(self):
        p = self._risky()
        rc, out, err = self.run_cli("ask", "stop that process", interactive=False)
        self.assertIn("not allowed: nobody here to approve", err)
        self.assertNotIn("No such process", self._tool_result(p))
        self.assertEqual(approvals.list_pending(), [])

    # ---- information
    def test_status_doctor_key_url_version(self):
        rc, out, err = self.run_cli("status")
        self.assertEqual(rc, 0, err)
        self.assertIn("running", out)
        self.assertIn("fake-1", out)
        rc, out, _ = self.run_cli("doctor")
        self.assertIn("ok", out)
        self.assertIn("to look at", out)
        rc, out, _ = self.run_cli("key")
        self.assertEqual(out.strip(), MASTER)
        rc, out, err = self.run_cli("key", "new", "phone", "--admin")
        self.assertTrue(out.strip().startswith("titia_"))
        self.assertEqual(self.req("/api/keys", key=out.strip())[0], 200)             # the new key really is an admin key
        rc, out, err = self.run_cli("url")
        self.assertIn(self.base, out)
        self.assertIn("ssh -L", err)
        rc, out, _ = self.run_cli("version")
        self.assertIn("TiTia AI Agent", out)

    def test_models_listing_and_switching(self):
        rc, out, _ = self.run_cli("models")
        self.assertIn("fake-1", out)
        rc, out, _ = self.run_cli("models", "use", self.cid, "fake-2")
        self.assertIn("fake-2", out)
        self.assertEqual(store.get("model.model"), "fake-2")
        self.assertEqual(self.run_cli("models", "use")[0], 1)

    def test_sessions_list(self):
        self.run_cli("ask", "remember this chat")
        rc, out, _ = self.run_cli("sessions", "5")
        self.assertIn("remember this chat", out)

    # ---- setup
    def test_setup_wizard_adds_a_connection_and_sets_the_model(self):
        provs = self.req("/api/providers")[1]["providers"]
        n = [p["id"] for p in provs].index("custom") + 1
        rc, out, err = self.run_cli("setup", inputs=["y", str(n), self.llm.url, "fake-1", "n"], secrets=["wizard-key"])
        self.assertEqual(rc, 0, err + out)
        self.assertIn("is now the main model", out)
        m = store.get("model")
        self.assertEqual(m["model"], "fake-1")
        conn = [c for c in self.req("/api/connections")[1]["connections"] if c["id"] == m["connection"]][0]
        self.assertEqual(conn["provider"], "custom")
        self.assertNotIn("wizard-key", out + err)                                   # a key is never echoed

    def test_setup_needs_a_terminal_and_a_failing_test_is_explained(self):
        rc, _, err = self.run_cli("setup", interactive=False)
        self.assertEqual(rc, 1)
        self.assertIn("terminal", err)
        provs = self.req("/api/providers")[1]["providers"]
        n = [p["id"] for p in provs].index("custom") + 1
        rc, out, err = self.run_cli("setup", inputs=["y", str(n), self.llm.url, "no-such-model"], secrets=["badkey"])
        self.assertEqual(rc, 1)
        self.assertIn("Could not list models", err)
        self.assertIn("titia models use", err)

    def test_telegram_usage(self):
        rc, _, err = self.run_cli("telegram", "only-a-token")
        self.assertEqual(rc, 1)
        self.assertIn("Usage", err)

    # ---- backups and batch
    def test_backup_create_list_and_a_bad_restore(self):
        rc, out, err = self.run_cli("backup")
        self.assertEqual(rc, 0, err)
        self.assertIn("Backup saved", out)
        rc, out, _ = self.run_cli("backup", "list")
        self.assertIn("-backup-", out)
        rc, _, err = self.run_cli("backup", "restore", "titia-backup-19990101-000000.zip", "--yes")
        self.assertEqual(rc, 1)
        name = out.split()[0]
        rc, out, _ = self.run_cli("backup", "restore", name, inputs=["n"])
        self.assertEqual(rc, 1)
        self.assertIn("Nothing changed", out)
        self.req(f"/api/backups/{name}", "DELETE")

    def test_batch_file_with_csv_output(self):
        d = pathlib.Path(tempfile.mkdtemp())
        (d / "p.txt").write_text("# a comment\nfirst prompt\n\nsecond prompt\n", encoding="utf-8")
        rc, out, err = self.run_cli("batch", str(d / "p.txt"), "--out", str(d / "r.csv"))
        self.assertEqual(rc, 0, err)
        csv_text = (d / "r.csv").read_text(encoding="utf-8")
        self.assertIn("echo: first prompt", csv_text)
        self.assertIn("echo: second prompt", csv_text)
        self.assertNotIn("a comment", csv_text)

    # ---- problems are explained
    def test_server_not_running_wrong_key_unknown_command(self):
        with mock.patch.dict(os.environ, {"TITIA_URL": "http://127.0.0.1:9"}):
            rc, _, err = self.run_cli("status")
        self.assertEqual(rc, 1)
        self.assertIn("Can't reach TiTia", err)
        self.assertIn("titia start", err)
        with mock.patch.dict(os.environ, {"TITIA_API_KEY": "wrong"}):
            rc, _, err = self.run_cli("status")
        self.assertIn("key was refused", err)
        rc, _, err = self.run_cli("frobnicate")
        self.assertEqual(rc, 1)
        self.assertIn("titia help", err)
        rc, out, _ = self.run_cli("help")
        self.assertEqual(rc, 0)
        for word in ("chat", "ask", "setup", "update", "https"):
            self.assertIn(word, out)

    def test_key_and_url_are_found_from_the_data_folder_and_the_env_file(self):
        d = pathlib.Path(tempfile.mkdtemp())
        (d / ".api_key").write_text("key-from-file\n")
        ef = d / "titia.env"
        ef.write_text("# comment\nPORT=9123\nDATA_DIR=" + str(d) + "\n")
        clean = {k: v for k, v in os.environ.items() if k not in ("TITIA_URL", "TITIA_API_KEY", "AGENT_API_KEY", "PORT", "TITIA_PORT", "DATA_DIR")}
        with mock.patch.dict(os.environ, {**clean, "TITIA_ENV_FILE": str(ef)}, clear=True):
            titia.ENV_FILE = ef
            try:
                self.assertEqual(titia.api_key(), "key-from-file")
                self.assertEqual(titia.base_url(), "http://127.0.0.1:9123")
            finally:
                titia.ENV_FILE = pathlib.Path("/nonexistent/titia.env")
        with mock.patch.dict(os.environ, {**clean, "DATA_DIR": str(d / "nothing-here")}, clear=True):
            with self.assertRaises(titia.CliError):
                titia.api_key()


if __name__ == "__main__":
    unittest.main()
