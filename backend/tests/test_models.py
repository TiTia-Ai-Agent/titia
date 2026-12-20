import json
import unittest

import _env  # noqa: F401
from fake_llm import Server

from app import store
from app.models import catalog, client, connections, discover, router, usage


class ModelsBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = Server()
        router.SLEEP = lambda s: None

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def setUp(self):
        Server.reset()
        for c in connections.list_public():
            connections.remove(c["id"])
        store.update({"model": {"connection": "", "model": ""}, "fallbacks": []})

    def conn(self, *keys, provider="custom", strategy="fill_first"):
        cid = connections.add(provider, label="fake", base_url=self.srv.url, strategy=strategy)
        for k in keys:
            connections.add_key(cid, k)
        return cid


class Clients(ModelsBase):
    def test_openai_plain_and_stream(self):
        r = client.openai_chat(self.srv.url, "good-key", "m", "sys", [{"role": "user", "content": "hello"}], [])
        self.assertEqual(r["text"], "echo: hello")
        self.assertEqual(r["usage"], {"prompt": 11, "completion": 7, "estimated": False})
        got = []
        r = client.openai_chat(self.srv.url, "good-key", "m", "sys", [{"role": "user", "content": "hello there"}], [],
                               on_token=got.append)
        self.assertEqual(r["text"], "echo: hello there")
        self.assertGreater(len(got), 2)  # real incremental tokens
        self.assertEqual(r["usage"]["prompt"], 11)

    def test_openai_tool_call_stream_and_plain(self):
        msg = [{"role": "user", "content": 'CALL:get_time:{"a": 1, "b": "x"}'}]
        for cb in (None, lambda t: None):
            r = client.openai_chat(self.srv.url, "good-key", "m", "s", msg, [{"name": "get_time", "description": "d",
                                                                             "input_schema": {"type": "object", "properties": {}}}], on_token=cb)
            self.assertEqual(r["tool_calls"][0]["name"], "get_time")
            self.assertEqual(r["tool_calls"][0]["args"], {"a": 1, "b": "x"})
            self.assertEqual(r["finish"], "tool_calls")

    def test_tool_result_round_trip(self):
        msgs = [{"role": "user", "content": "x"}, {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "name": "t", "args": {}}]},
                {"role": "tool", "content": '{"ok": true}', "tool_call_id": "c1", "name": "t"}]
        r = client.openai_chat(self.srv.url, "good-key", "m", "s", msgs, [])
        self.assertTrue(r["text"].startswith("Tool said:"))
        sent = Server.requests[-1]["body"]["messages"]
        self.assertEqual(sent[2]["tool_calls"][0]["function"]["arguments"], "{}")
        self.assertEqual(sent[3]["role"], "tool")

    def test_anthropic_stream_and_tool(self):
        got = []
        r = client.anthropic_chat(self.srv.root, "good-key", "claude-x", "sys", [{"role": "user", "content": "hi"}], [], on_token=got.append)
        self.assertEqual(r["text"].strip(), "echo: hi")
        self.assertEqual(r["usage"], {"prompt": 9, "completion": 5, "estimated": False})
        r = client.anthropic_chat(self.srv.root, "good-key", "claude-x", "sys",
                                  [{"role": "user", "content": 'CALL:memory:{"action": "read"}'}], [], on_token=lambda t: None)
        self.assertEqual(r["tool_calls"][0], {"id": "tu_1", "name": "memory", "args": {"action": "read"}})
        sent = Server.requests[-1]["body"]
        self.assertEqual(sent["system"][0]["cache_control"], {"type": "ephemeral"})

    def test_error_is_redacted(self):
        with self.assertRaises(client.ProviderError) as cm:
            client.openai_chat(self.srv.url, "badkey", "m", "s", [{"role": "user", "content": "x"}], [])
        self.assertEqual(cm.exception.status, 401)
        self.assertNotIn("sk-abcdefghijklmnop", str(cm.exception))


class Pools(ModelsBase):
    def chat(self, entries):
        return router.Router(entries).chat("sys", [{"role": "user", "content": "hello"}], [])

    def test_rotation_and_cooldown_on_429(self):
        cid = self.conn("limited", "good-key")
        r = self.chat([{"connection": cid, "model": "m"}])
        self.assertEqual(r["text"], "echo: hello")
        self.assertEqual(Server.hits, ["limited", "limited", "good-key"])  # one retry, then rotate
        keys = connections.get_public(cid)["keys"]
        self.assertGreater(keys[0]["cooldown_seconds"], 3000)  # 1 hour cooldown after two 429s
        Server.reset()
        self.chat([{"connection": cid, "model": "m"}])
        self.assertEqual(Server.hits, ["good-key"])  # cooled-down key is skipped

    def test_402_and_401(self):
        cid = self.conn("nocredit", "badkey", "good-key")
        self.chat([{"connection": cid, "model": "m"}])
        keys = {k["label"]: k for k in connections.get_public(cid)["keys"]}
        self.assertGreater(keys["key 1"]["cooldown_seconds"], 80000)
        self.assertTrue(keys["key 2"]["invalid"])

    def test_fallback_model_when_primary_down(self):
        a, b = self.conn("down"), self.conn("good-key")
        r = self.chat([{"connection": a, "model": "p"}, {"connection": b, "model": "backup"}])
        self.assertEqual(r["model"], "backup")
        self.assertEqual(Server.hits.count("down"), 2)  # one retry, then give up on it

    def test_all_fail_message(self):
        cid = self.conn("nocredit")
        with self.assertRaises(client.ProviderError) as cm:
            self.chat([{"connection": cid, "model": "m"}])
        self.assertIn("No model could answer", str(cm.exception))

    def test_strategies(self):
        cid = self.conn("good-1", "good-2", "good-3", strategy="round_robin")
        for _ in range(3):
            self.chat([{"connection": cid, "model": "m"}])
        self.assertEqual(len(set(Server.hits)), 3)
        cid2 = self.conn("good-a", "good-b", strategy="least_used")
        Server.reset()
        for _ in range(4):
            self.chat([{"connection": cid2, "model": "m"}])
        self.assertEqual(sorted(Server.hits.count(k) for k in ("good-a", "good-b")), [2, 2])

    def test_streamed_failure_is_not_retried_elsewhere(self):
        # tokens already shown to the person: never switch models mid-answer
        cid = self.conn("good-key")
        seen = []
        r = router.Router([{"connection": cid, "model": "m"}]).chat("s", [{"role": "user", "content": "a b c d"}], [], on_token=seen.append)
        self.assertEqual("".join(seen), r["text"])

    def test_no_secret_in_public(self):
        cid = self.conn("good-key-1234567890")
        text = json.dumps(connections.list_public())
        self.assertNotIn("good-key-1234567890", text)
        self.assertIn("7890", text)
        self.assertTrue(oct(connections._path().stat().st_mode).endswith("600"))


class Discover(ModelsBase):
    def test_list_models_free_and_tools(self):
        cid = self.conn("good-key")
        ms = {m["id"]: m for m in discover.list_models(cid)}
        self.assertTrue(ms["free-model:free"]["free"])
        self.assertTrue(ms["free-model:free"]["tools"])
        self.assertFalse(ms["paid-model"]["free"])
        self.assertFalse(ms["paid-model"]["tools"])
        self.assertIsNone(ms["plain-model"]["tools"])
        self.assertEqual(list(ms)[0], "free-model:free")  # free first

    def test_google_model_names_lose_the_models_prefix(self):
        self.assertEqual(discover._norm({"name": "models/gemini-2.5-flash"})["id"], "gemini-2.5-flash")
        self.assertEqual(discover._norm({"id": "models/gemini-2.5-pro"})["id"], "gemini-2.5-pro")
        self.assertEqual(discover._norm({"id": "z-ai/glm-5.2:free"})["id"], "z-ai/glm-5.2:free")

    def test_the_main_providers_are_set_up_the_way_their_docs_say(self):
        from app.models import catalog
        want = {"openrouter": ("openai", "https://openrouter.ai/api/v1"),
                "gemini": ("openai", "https://generativelanguage.googleapis.com/v1beta/openai"),
                "nvidia": ("openai", "https://integrate.api.nvidia.com/v1"),
                "anthropic": ("anthropic", "https://api.anthropic.com"),
                "openai": ("openai", "https://api.openai.com/v1")}
        for pid, (mode, base) in want.items():
            p = catalog.BY_ID[pid]
            self.assertEqual((p["mode"], p["base_url"]), (mode, base), pid)
            self.assertTrue(p["needs_key"], pid)
            cid = connections.add(pid)
            self.assertEqual(connections.get(cid)["mode"], mode, pid)
            self.assertEqual(connections.get(cid)["base_url"], base, pid)
            connections.remove(cid)

    def test_connection_test(self):
        ok = discover.test(self.conn("good-key"), "m")
        self.assertTrue(ok["ok"])
        bad = discover.test(self.conn("badkey"), "m")
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["status"], 401)
        self.assertNotIn("sk-abcdefghij", bad["error"])


class Settings(ModelsBase):
    def test_store_merge_and_entries(self):
        cid = self.conn("good-key")
        store.update({"model": {"connection": cid, "model": "m1"}, "fallbacks": [{"connection": cid, "model": "m2"}]})
        es = router.entries()
        self.assertEqual([e["model"] for e in es], ["m1", "m2"])
        self.assertEqual(store.get("approvals.mode"), "manual")
        self.assertIsNone(store.get("nope.nope"))

    def test_usage_recorded(self):
        cid = self.conn("good-key")
        router.Router([{"connection": cid, "model": "tracked"}]).chat("s", [{"role": "user", "content": "x"}], [], meta={"session_id": "s1"})
        s = usage.summary(1)
        self.assertTrue(any(m["model"] == "tracked" for m in s["per_model"]))
        self.assertGreaterEqual(s["totals"]["prompt_tokens"], 11)

    def test_catalog(self):
        self.assertIn("openrouter", catalog.BY_ID)
        self.assertEqual(catalog.BY_ID["anthropic"]["mode"], "anthropic")
        self.assertFalse(catalog.BY_ID["ollama"]["needs_key"])

    def test_env_seed_keeps_key_out_of_files(self):
        import os
        os.environ["GROQ_API_KEY"] = "gsk_envsecretenvsecretenvsecret"
        try:
            made = connections.seed_from_env()
            self.assertTrue(any(p == "groq" for p, _ in made))
            self.assertNotIn("envsecret", connections._path().read_text())
            self.assertIsNotNone(connections.pick(dict(made)["groq"]))
        finally:
            del os.environ["GROQ_API_KEY"]


if __name__ == "__main__":
    unittest.main()
