import hashlib
import hmac
import json
import os
import threading
import time
import unittest
import urllib.error
import urllib.request

import _env  # noqa: F401
from fake_llm import Server

from app import approvals, scheduler, store
from app.api import auth, server
from app.gateway import manager, pairing
from app.gateway.whatsapp import WhatsApp
from app.models import connections, router

MASTER = "test-key"


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.llm = Server()
        router.SLEEP = lambda s: None
        server.App.key = MASTER
        cls.httpd = server.Server(("127.0.0.1", 0), server.Handler)
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.llm.close()
        store.update({"model": {"connection": "", "model": ""}})

    def setUp(self):
        Server.reset()
        auth._fails.clear()
        for c in connections.list_public():
            connections.remove(c["id"])
        cid = connections.add("custom", label="fake", base_url=self.llm.url)
        connections.add_key(cid, "good-key")
        self.cid = cid
        store.update({"model": {"connection": cid, "model": "fake-1", "context_length": 0}, "fallbacks": [],
                      "approvals": {"mode": "off", "timeout": 5}, "toolsets": {"api": ["web", "memory", "skills", "history", "todo", "clarify", "mcp"]}})

    def req(self, path, method="GET", body=None, key=MASTER, headers=None, raw=False):
        data = body if isinstance(body, bytes) else (json.dumps(body).encode() if body is not None else None)
        h = {"Content-Type": "application/json", **(headers or {})}
        if key:
            h["Authorization"] = f"Bearer {key}"
        r = urllib.request.Request(self.base + path, method=method, data=data, headers=h)
        try:
            resp = urllib.request.urlopen(r, timeout=15)
        except urllib.error.HTTPError as e:
            resp = e
        body_b = resp.read()
        if raw:
            return resp.status, body_b.decode()
        try:
            return resp.status, json.loads(body_b)
        except ValueError:
            return resp.status, body_b.decode()

    def sse(self, path, body, key=MASTER, headers=None):
        r = urllib.request.Request(self.base + path, method="POST", data=json.dumps(body).encode(),
                                   headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", **(headers or {})})
        events, cur = [], None
        with urllib.request.urlopen(r, timeout=20) as resp:
            for line in resp:
                line = line.decode().rstrip("\n")
                if line.startswith("event:"):
                    cur = line[6:].strip()
                elif line.startswith("data:"):
                    events.append((cur, line[5:].strip()))
                    cur = None
        return events


class Auth(Base):
    def test_scopes_and_key_lifecycle(self):
        self.assertEqual(self.req("/v1/status", key=None)[0], 401)
        self.assertEqual(self.req("/v1/status", key="wrong")[0], 401)
        st, made = self.req("/api/keys", "POST", {"name": "my script", "scope": "chat"})
        self.assertEqual(st, 200)
        key = made["key"]
        self.assertTrue(key.startswith("titia_"))
        with open(auth._file()) as f:
            self.assertNotIn(key, f.read())  # only the hash is stored
        self.assertEqual(self.req("/v1/status", key=key)[0], 200)
        self.assertEqual(self.req("/api/config", key=key)[0], 403)  # cannot change settings
        self.assertEqual(self.req("/api/keys", key=key)[0], 403)
        self.assertEqual(self.req("/v1/approvals", key=key)[0], 403)  # a script key must not approve the owner's commands
        listed = self.req("/api/keys")[1]["keys"]
        self.assertNotIn("hash", listed[0])
        self.assertTrue(self.req(f"/api/keys/{made['info']['id']}", "DELETE")[1]["ok"])
        self.assertEqual(self.req("/v1/status", key=key)[0], 401)

    def test_admin_scope_key_and_bad_scope(self):
        self.assertEqual(self.req("/api/keys", "POST", {"name": "x", "scope": "root"})[0], 400)
        key = self.req("/api/keys", "POST", {"name": "adm", "scope": "admin"})[1]["key"]
        self.assertEqual(self.req("/api/config", key=key)[0], 200)

    def test_brute_force_lock(self):
        for _ in range(10):
            self.req("/v1/status", key="nope")
        self.assertEqual(self.req("/v1/status", key="nope")[0], 429)
        self.assertEqual(self.req("/v1/status", key=MASTER)[0], 429)  # locked for that address, even with the right key
        auth._fails.clear()
        self.assertEqual(self.req("/v1/status")[0], 200)

    def test_static_traversal(self):
        for p in ("/../backend/app/config.py", "/%2e%2e/backend/app/config.py", "/..%2f..%2fetc/passwd", "/.env", "/data/.api_key"):
            st, _ = self.req(p, key=None)
            self.assertEqual(st, 404, p)
        self.assertEqual(self.req("/", key=None)[0], 200)


class OpenAI(Base):
    def test_models_and_completion(self):
        self.assertEqual(self.req("/v1/models")[1]["data"][0]["id"], "titia")
        st, r = self.req("/v1/chat/completions", "POST", {"model": "titia", "messages": [{"role": "user", "content": "hello api"}]})
        self.assertEqual(st, 200)
        self.assertEqual(r["choices"][0]["message"]["content"], "echo: hello api")
        self.assertEqual(r["object"], "chat.completion")
        self.assertIn("total_tokens", r["usage"])
        self.assertTrue(r["x_titia_session_id"])

    def test_history_and_system_are_used(self):
        msgs = [{"role": "system", "content": "Answer in French"}, {"role": "user", "content": "first"},
                {"role": "assistant", "content": "ok"}, {"role": "user", "content": "second"}]
        st, r = self.req("/v1/chat/completions", "POST", {"messages": msgs})
        self.assertIn("Answer in French", r["choices"][0]["message"]["content"])
        sent = Server.requests[-1]["body"]["messages"]
        self.assertEqual([m["role"] for m in sent[1:]], ["user", "assistant", "user"])

    def test_session_continues(self):
        sid = self.req("/v1/chat/completions", "POST", {"messages": [{"role": "user", "content": "one"}]})[1]["x_titia_session_id"]
        self.req("/v1/chat/completions", "POST", {"messages": [{"role": "user", "content": "two"}]}, headers={"X-Titia-Session-Id": sid})
        sent = Server.requests[-1]["body"]["messages"]
        self.assertEqual([m["content"] for m in sent if m["role"] == "user"], ["one", "two"])
        self.assertEqual(self.req("/v1/chat/completions", "POST", {"messages": [{"role": "user", "content": "x"}]},
                                  headers={"X-Titia-Session-Id": "nope"})[0], 400)

    def test_stream_format(self):
        ev = self.sse("/v1/chat/completions", {"stream": True, "messages": [{"role": "user", "content": "stream this please"}]})
        datas = [d for _, d in ev]
        self.assertEqual(datas[-1], "[DONE]")
        chunks = [json.loads(d) for d in datas[:-1]]
        text = "".join(c["choices"][0]["delta"].get("content", "") for c in chunks)
        self.assertEqual(text, "echo: stream this please")
        self.assertEqual(chunks[-1]["choices"][0]["finish_reason"], "stop")
        self.assertEqual(chunks[0]["choices"][0]["delta"]["role"], "assistant")

    def test_tool_progress_event(self):
        ev = self.sse("/v1/chat/completions", {"stream": True, "messages": [{"role": "user", "content": "CALL:get_time:{}"}]})
        self.assertTrue(any(name == "titia.tool.progress" for name, _ in ev))

    def test_api_platform_is_least_privilege(self):
        # a script with an API key must not get the terminal unless the owner turned it on
        st, r = self.req("/v1/chat/completions", "POST", {"messages": [{"role": "user", "content": 'CALL:terminal:{"command": "echo hi"}'}]})
        self.assertIn("turned off", r["choices"][0]["message"]["content"])

    def test_validation(self):
        self.assertEqual(self.req("/v1/chat/completions", "POST", {"messages": []})[0], 400)
        self.assertEqual(self.req("/v1/chat/completions", "POST", {"messages": [{"role": "assistant", "content": "x"}]})[0], 400)
        self.assertEqual(self.req("/v1/chat/completions", "POST", b"not json")[0], 400)

    def test_model_down_gives_a_readable_answer(self):
        store.update({"model": {"connection": self.cid, "model": "x"}})
        for k in connections.get_public(self.cid)["keys"]:
            connections.remove_key(self.cid, k["id"])
        connections.add_key(self.cid, "nocredit")
        st, r = self.req("/v1/chat/completions", "POST", {"messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(st, 200)
        self.assertIn("could not answer", r["choices"][0]["message"]["content"])


class Runs(Base):
    def test_run_events_and_replay(self):
        st, r = self.req("/v1/runs", "POST", {"message": "run in background"})
        self.assertEqual(st, 202)
        for _ in range(60):
            if self.req(f"/v1/runs/{r['run_id']}")[1]["status"] != "running":
                break
            time.sleep(0.1)
        info = self.req(f"/v1/runs/{r['run_id']}")[1]
        self.assertEqual(info["status"], "completed")
        self.assertEqual(info["final"], "echo: run in background")
        status, body = self.req(f"/v1/runs/{r['run_id']}/events", raw=True)  # late attach replays everything
        self.assertIn("event: token", body)
        self.assertIn("event: done", body)
        self.assertEqual(self.req("/v1/runs/run_nope")[0], 404)

    def test_stop_run(self):
        store.update({"toolsets": {"api": ["web", "memory", "skills", "history", "todo", "clarify", "mcp", "terminal"]},
                      "approvals": {"mode": "off"}})
        r = self.req("/v1/runs", "POST", {"message": 'CALL:terminal:{"command": "sleep 20", "timeout": 30}'})[1]
        time.sleep(0.6)
        self.assertTrue(self.req(f"/v1/runs/{r['run_id']}/stop", "POST", {})[1]["ok"])
        for _ in range(80):
            if self.req(f"/v1/runs/{r['run_id']}")[1]["status"] != "running":
                break
            time.sleep(0.1)
        self.assertEqual(self.req(f"/v1/runs/{r['run_id']}")[1]["status"], "stopped")


class Approvals(Base):
    def test_ask_over_sse_then_approve_over_api(self):
        store.update({"approvals": {"mode": "manual", "timeout": 20}})
        events = []

        def go():
            events.extend(self.sse("/v1/chat", {"message": 'CALL:terminal:{"command": "rm -rf scratch-dir"}'}))
        t = threading.Thread(target=go)
        t.start()
        pend = []
        for _ in range(80):
            pend = self.req("/v1/approvals")[1]["pending"]
            if pend:
                break
            time.sleep(0.1)
        self.assertEqual(len(pend), 1)
        self.assertEqual(self.req(f"/v1/approvals/{pend[0]['id']}", "POST", {"approve": True})[0], 200)
        t.join(10)
        names = [n for n, _ in events]
        self.assertIn("approval", names)
        self.assertIn("tool_result", names)
        self.assertEqual(names[-1], "done")


class Settings(Base):
    def test_validation(self):
        bad = [{"nonsense": 1}, {"approvals": {"mode": "yolo"}}, {"approvals": {"timeout": 1}}, {"delegation": {"max_concurrent_children": 50}},
               {"toolsets": {"web": ["hacking"]}}, {"command_allowlist": ["rm -rf /"]}, {"mcp_servers": {"bad name!": {"command": "x"}}},
               {"mcp_servers": {"ok": {}}}, {"model": {"connection": "nope", "model": "x"}}]
        for b in bad:
            self.assertEqual(self.req("/api/config", "PUT", b)[0], 400, b)
        st, r = self.req("/api/config", "PUT", {"approvals": {"mode": "manual"}, "toolsets": {"telegram": ["memory", "web"]}})
        self.assertEqual(st, 200)
        self.assertEqual(r["settings"]["toolsets"]["telegram"], ["memory", "web"])
        self.assertIn("api", r["settings"]["toolsets"])  # merged, not wiped

    def test_secrets_are_masked(self):
        self.req("/api/secrets", "PUT", {"name": "TAVILY_API_KEY", "value": "tvly-secretsecretsecret1234"})
        raw = json.dumps(self.req("/api/secrets")[1])
        self.assertNotIn("secretsecretsecret", raw)
        self.assertEqual(self.req("/api/secrets", "PUT", {"name": "NOT_ALLOWED", "value": "x"})[0], 400)
        self.req("/api/secrets", "PUT", {"name": "TAVILY_API_KEY", "value": ""})


class Connections(Base):
    def test_full_flow_never_leaks_keys(self):
        st, r = self.req("/api/connections", "POST", {"provider": "custom", "label": "Mine", "base_url": self.llm.url, "api_key": "good-key-abcdef123456"})
        cid = r["id"]
        self.assertNotIn("abcdef123456", json.dumps(self.req("/api/connections")[1]).replace("3456\"", ""))
        self.assertEqual(self.req(f"/api/connections/{cid}/keys", "POST", {"api_key": "good-second-key-9999", "label": "backup"})[1]["connection"]["keys"][1]["label"], "backup")
        ms = self.req(f"/api/connections/{cid}/models")[1]
        self.assertEqual(ms["free_count"], 1)
        self.assertEqual(ms["models"][0]["id"], "free-model:free")
        self.assertTrue(self.req(f"/api/connections/{cid}/test", "POST", {"model": "x"})[1]["ok"])
        self.assertEqual(self.req(f"/api/connections/{cid}/test", "POST", {})[0], 400)
        # choose it as the model + a fallback
        st, _ = self.req("/api/config", "PUT", {"model": {"connection": cid, "model": "free-model:free"}, "fallbacks": [{"connection": self.cid, "model": "m2"}]})
        self.assertEqual(st, 200)
        self.assertEqual(self.req("/v1/status")[1]["model"], "free-model:free")
        # cannot delete a connection that is in use
        self.assertEqual(self.req(f"/api/connections/{cid}", "DELETE")[0], 400)
        self.req("/api/config", "PUT", {"model": {"connection": self.cid, "model": "fake-1"}, "fallbacks": []})
        self.assertEqual(self.req(f"/api/connections/{cid}", "DELETE")[0], 200)

    def test_provider_catalog(self):
        r = self.req("/api/providers")[1]
        ids = {p["id"] for p in r["providers"]}
        self.assertTrue({"openrouter", "openai", "anthropic", "gemini", "groq", "nvidia", "ollama", "custom"} <= ids)
        self.assertIn("round_robin", r["strategies"])

    def test_key_exhaustion_visible(self):
        for k in connections.get_public(self.cid)["keys"]:
            connections.remove_key(self.cid, k["id"])
        connections.add_key(self.cid, "limited")
        connections.add_key(self.cid, "good-key")
        st, r = self.req("/v1/chat/completions", "POST", {"messages": [{"role": "user", "content": "hi"}]})
        self.assertIn("echo: hi", r["choices"][0]["message"]["content"])
        keys = self.req("/api/connections")[1]["connections"][0]["keys"]
        self.assertGreater(keys[0]["cooldown_seconds"], 0)
        self.req(f"/api/connections/{self.cid}/reset", "POST", {})
        self.assertEqual(self.req("/api/connections")[1]["connections"][0]["keys"][0]["cooldown_seconds"], 0)


class JobsAndMore(Base):
    def test_jobs_api(self):
        for j in scheduler.list_jobs():
            scheduler.remove(j["id"])
        st, r = self.req("/api/jobs", "POST", {"prompt": "say hi", "schedule": "every 1h", "name": "Hourly"})
        jid = r["job"]["id"]
        self.assertEqual(self.req("/api/jobs", "POST", {"prompt": "x", "schedule": "whenever"})[0], 400)
        self.assertEqual(self.req(f"/api/jobs/{jid}", "PATCH", {"enabled": False})[1]["job"]["enabled"], False)
        self.assertEqual(self.req(f"/api/jobs/{jid}/run", "POST", {})[0], 202)
        for _ in range(50):
            if scheduler.get(jid)["runs"]:
                break
            time.sleep(0.1)
        self.assertEqual(scheduler.get(jid)["runs"], 1)
        self.assertIn("echo", self.req(f"/api/jobs/{jid}/output")[1]["runs"][0]["text"])
        self.assertTrue(self.req(f"/api/jobs/{jid}", "DELETE")[1]["ok"])
        self.assertEqual(self.req("/api/jobs/zzzz/run", "POST", {})[0], 404)

    def test_sessions_rename_fork_export_search(self):
        sid = self.req("/v1/chat/completions", "POST", {"messages": [{"role": "user", "content": "banana smoothie recipe"}]})[1]["x_titia_session_id"]
        self.assertEqual(self.req(f"/v1/sessions/{sid}", "PATCH", {"title": "Smoothies"})[0], 200)
        self.assertEqual(self.req(f"/v1/sessions/{sid}")[1]["session"]["title"], "Smoothies")
        fid = self.req(f"/v1/sessions/{sid}/fork", "POST", {})[1]["id"]
        self.assertNotEqual(fid, sid)
        self.assertEqual(len(self.req(f"/v1/sessions/{fid}")[1]["messages"]), 2)
        st, md = self.req(f"/v1/sessions/{sid}/export", raw=True)
        self.assertIn("banana smoothie", md)
        self.assertTrue(self.req("/v1/sessions/search?q=banana")[1]["matches"])
        self.assertEqual(self.req("/v1/sessions/nope")[0], 404)

    def test_analytics_and_logs_and_health(self):
        self.req("/v1/chat/completions", "POST", {"messages": [{"role": "user", "content": "count me"}]})
        a = self.req("/api/analytics?days=1")[1]
        self.assertGreaterEqual(a["totals"]["requests"], 1)
        self.assertTrue(a["per_model"])
        self.assertIn("logs", self.req("/api/logs")[1])
        h = self.req("/health/detailed")[1]
        self.assertEqual(h["status"], "ok")
        self.assertEqual(self.req("/health/detailed", key=None)[0], 401)
        self.assertEqual(self.req("/health", key=None)[1]["status"], "ok")
        self.assertIn("terminal", self.req("/api/toolsets")[1]["toolsets"])
        self.assertIn("web", self.req("/v1/capabilities")[1]["toolsets"])

    def test_mcp_endpoints(self):
        st, r = self.req("/api/config", "PUT", {"mcp_servers": {"fake": {"command": "/nonexistent"}}})
        self.assertEqual(st, 200)
        time.sleep(0.5)
        s = self.req("/api/mcp")[1]["servers"]
        self.assertFalse(s[0]["connected"])
        self.req("/api/config", "PUT", {"mcp_servers": {}})
        time.sleep(0.3)


class Channels(Base):
    def setUp(self):
        super().setUp()
        for p in ("telegram", "whatsapp"):
            for u in [x["user"] for x in pairing.overview()["approved"] if x["platform"] == p]:
                pairing.revoke(p, u)
            for c in [x["code"] for x in pairing.overview()["pending"] if x["platform"] == p]:
                pairing.deny(p, c)
        pairing._load()
        d = pairing._load()
        d["last_request"], d["fails"] = {}, {}
        pairing._save(d)

    def test_pairing_flow_over_api(self):
        kind, code = pairing.request("telegram", "555", "Sam")
        self.assertEqual(kind, "code")
        self.assertEqual(len(code), 8)
        self.assertEqual(pairing.request("telegram", "555")[1], code)  # same person gets the same code
        self.assertFalse(pairing.is_allowed("telegram", "555"))
        self.assertEqual(self.req("/api/pairing/approve", "POST", {"platform": "telegram", "code": "WRONGCODE"})[0], 400)
        st, r = self.req("/api/pairing/approve", "POST", {"platform": "telegram", "code": code.lower()})
        self.assertEqual(st, 200)
        self.assertTrue(pairing.is_allowed("telegram", "555"))
        self.assertTrue(self.req("/api/pairing/revoke", "POST", {"platform": "telegram", "user": "555"})[1]["ok"])
        self.assertFalse(pairing.is_allowed("telegram", "555"))

    def test_pairing_limits(self):
        codes = [pairing.request("telegram", f"u{i}")[0] for i in range(4)]
        self.assertEqual(codes, ["code", "code", "code", "full"])  # 3 waiting at most
        self.assertEqual(pairing.request("telegram", "u0")[0], "code")
        d = pairing._load()
        d["pending"] = {}
        pairing._save(d)
        for _ in range(5):
            with self.assertRaises(ValueError):
                pairing.approve("telegram", "AAAAAAAA")
        with self.assertRaises(ValueError) as cm:
            pairing.approve("telegram", "AAAAAAAA")
        self.assertIn("locked", str(cm.exception))

    def test_telegram_stranger_then_approved_user_chats_and_approves_by_reply(self):
        from app.gateway.telegram import Telegram
        sent = []
        tg = Telegram("T", call=lambda m, p=None, t=0: sent.append((m, p)) or {"ok": True})
        upd = lambda uid, text: {"update_id": 1, "message": {"from": {"id": uid, "first_name": "Ann"}, "chat": {"id": uid}, "text": text}}  # noqa: E731
        tg.handle_update(upd(901, "hello"))
        code = [p["text"] for m, p in sent if m == "sendMessage"][0].split("owner: ")[1].split("\n")[0]
        sent.clear()
        pairing.approve("telegram", code)
        tg.handle_update(upd(901, "hi there"))
        self.assertIn("echo: hi there", sent[-1][1]["text"])
        # a risky command asks over Telegram; "yes" resolves it
        store.update({"approvals": {"mode": "manual", "timeout": 20}, "toolsets": {"telegram": ["terminal", "memory"]}})
        sent.clear()
        t = threading.Thread(target=tg.handle_update, args=(upd(901, 'CALL:terminal:{"command": "rm -rf tg-scratch"}'),))
        t.start()
        for _ in range(80):
            if any("Reply yes" in (p or {}).get("text", "") for m, p in sent):
                break
            time.sleep(0.1)
        self.assertTrue(any("Reply yes" in (p or {}).get("text", "") for m, p in sent))
        tg.handle_update(upd(901, "yes"))
        t.join(10)
        self.assertIn("Approved.", [p["text"] for m, p in sent if m == "sendMessage"])
        self.assertIn("Tool said", sent[-1][1]["text"])

    def test_whatsapp_webhook(self):
        os.environ.update({"WHATSAPP_VERIFY_TOKEN": "vt", "WHATSAPP_APP_SECRET": "appsecret", "WHATSAPP_TOKEN": "wtok"})
        store.update({"channels": {"whatsapp": {"enabled": True, "phone_number_id": "1234", "allowed": ["8801700000000"]}}})
        manager.start()
        sent = []
        manager.whatsapp.call = lambda path, body: sent.append((path, body))
        try:
            self.assertEqual(self.req("/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=vt&hub.challenge=777", key=None, raw=True), (200, "777"))
            self.assertEqual(self.req("/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=bad&hub.challenge=777", key=None)[0], 403)
            payload = {"entry": [{"changes": [{"value": {"contacts": [{"wa_id": "8801700000000", "profile": {"name": "Me"}}],
                                                         "messages": [{"id": "m1", "from": "8801700000000", "type": "text", "text": {"body": "hello wa"}}]}}]}]}
            raw = json.dumps(payload).encode()
            sig = "sha256=" + hmac.new(b"appsecret", raw, hashlib.sha256).hexdigest()
            self.assertEqual(self.req("/webhooks/whatsapp", "POST", raw, key=None, headers={"X-Hub-Signature-256": "sha256=00"})[0], 401)
            self.assertEqual(self.req("/webhooks/whatsapp", "POST", raw, key=None)[0], 401)
            self.assertEqual(self.req("/webhooks/whatsapp", "POST", raw, key=None, headers={"X-Hub-Signature-256": sig})[0], 200)
            for _ in range(60):
                if sent:
                    break
                time.sleep(0.1)
            self.assertEqual(sent[0][0], "1234/messages")
            self.assertEqual(sent[0][1]["to"], "8801700000000")
            self.assertIn("echo: hello wa", sent[0][1]["text"]["body"])
            self.req("/webhooks/whatsapp", "POST", raw, key=None, headers={"X-Hub-Signature-256": sig})  # duplicate delivery
            time.sleep(0.5)
            self.assertEqual(len(sent), 1)
            # a stranger on WhatsApp is not answered
            payload["entry"][0]["changes"][0]["value"]["messages"][0].update(id="m2", **{"from": "999"})
            raw = json.dumps(payload).encode()
            sig = "sha256=" + hmac.new(b"appsecret", raw, hashlib.sha256).hexdigest()
            self.req("/webhooks/whatsapp", "POST", raw, key=None, headers={"X-Hub-Signature-256": sig})
            time.sleep(0.5)
            self.assertNotIn("echo", json.dumps(sent[1:]))
        finally:
            for k in ("WHATSAPP_VERIFY_TOKEN", "WHATSAPP_APP_SECRET", "WHATSAPP_TOKEN"):
                os.environ.pop(k, None)
            store.update({"channels": {"whatsapp": {"enabled": False}}})
            manager.start()

    def test_whatsapp_rejects_when_no_app_secret(self):
        os.environ.pop("WHATSAPP_APP_SECRET", None)
        self.assertFalse(WhatsApp.signature_ok(b"{}", "sha256=" + hmac.new(b"", b"{}", hashlib.sha256).hexdigest()))


if __name__ == "__main__":
    unittest.main()
