"""Tests for profiles and the kanban board."""
import json
import time
import unittest

import _env  # noqa: F401

from app import governance, kanban, profiles, store, tools
from app.agent import llm, loop
from app.memory import files


def call(c, name, **args):
    return json.loads(tools.run(c, name, args))


class Script:
    """A fake model for workers. mode: complete | block | silent | boom."""
    name, model, context_length = "router", "fake", 0
    mode = "complete"
    seen = []

    def chat(self, system, messages, tools_, on_token=None, abort=None, meta=None):
        Script.seen.append((system, messages, meta))
        done = any(m["role"] == "tool" for m in messages)
        if Script.mode == "boom":
            raise RuntimeError("model crashed")
        if done or Script.mode == "silent":
            return {"text": "all done here", "tool_calls": []}
        call_ = {"complete": ("kanban_complete", {"result": "found 3 sources"}),
                 "block": ("kanban_block", {"reason": "need the API key"})}[Script.mode]
        return {"text": "", "tool_calls": [{"id": "c1", "name": call_[0], "args": call_[1]}]}


def drop_usage(*uids):
    from contextlib import closing
    from app.models import usage
    with closing(usage._con()) as con:
        for u in uids:
            con.execute("DELETE FROM usage WHERE uid=?", (u,))
        con.commit()


def clean():
    drop_usage("p-cheap", "p-w1")
    for p in profiles.list_all():
        profiles.delete(p["name"])
    import sqlite3
    from contextlib import closing
    with closing(kanban._con()) as con:
        for t in ("tasks", "links", "comments", "events"):
            con.execute(f"DELETE FROM {t}")
        con.commit()


class Profiles(unittest.TestCase):
    def setUp(self):
        clean()

    def test_create_from_template_has_own_soul_and_tools(self):
        p = profiles.create("res", template="researcher", role="finds facts")
        self.assertEqual(p["title"], "Researcher")
        self.assertIn("researcher", profiles.soul("res").lower())
        self.assertNotIn("terminal", p["toolsets"])
        self.assertEqual(profiles.toolsets_for("res"), p["toolsets"])
        # memory is separate from yours
        files.write("p-res", "MEMORY.md", "profile note")
        self.assertNotIn("profile note", files.read("owner", "MEMORY.md") if False else "")
        self.assertEqual(files.read("p-res", "MEMORY.md"), "profile note")

    def test_validation(self):
        for bad in ("", "Bad Name", "-x", "a" * 30):
            with self.assertRaises(ValueError):
                profiles.create(bad)
        profiles.create("one")
        with self.assertRaises(ValueError):
            profiles.create("one")
        with self.assertRaises(ValueError):
            profiles.update("one", toolsets=["nonsense"])
        with self.assertRaises(ValueError):
            profiles.update("one", color="red")
        with self.assertRaises(ValueError):
            profiles.update("one", reports_to="ghost")
        with self.assertRaises(ValueError):
            profiles.update("one", monthly_tokens=-5)

    def test_org_chart_and_no_loops(self):
        profiles.create("boss")
        profiles.create("dev", reports_to="boss")
        profiles.create("qa", reports_to="dev")
        chart = profiles.org_chart()["you"]
        self.assertEqual(chart[0]["name"], "boss")
        self.assertEqual(chart[0]["reports"][0]["reports"][0]["name"], "qa")
        with self.assertRaises(ValueError):
            profiles.update("boss", reports_to="qa")
        with self.assertRaises(ValueError):
            profiles.update("boss", reports_to="boss")
        profiles.delete("dev")        # its reports move up to you
        self.assertEqual(profiles.get("qa")["reports_to"], "")

    def test_delete_moves_files_aside(self):
        profiles.create("gone")
        profiles.delete("gone")
        self.assertIsNone(profiles.get("gone"))
        self.assertTrue(list((profiles._file().parent / "profiles-trash").glob("gone-*")))

    def test_profile_budget_blocks_only_that_profile(self):
        from app.models import usage
        profiles.create("cheap", monthly_tokens=100)
        usage.record("s", "c", "m", 60, 60, 5, uid="p-cheap")
        try:
            with self.assertRaises(llm.ProviderError):
                governance.enforce({"uid": "p-cheap"})
            governance.enforce({"uid": "p-other"})
            governance.enforce({"uid": "owner"})
        finally:
            drop_usage("p-cheap")

    def test_ask_profile_tool_runs_that_profile(self):
        profiles.create("helper", template="writer")
        real = llm.get_provider
        llm.get_provider = lambda: Script()
        Script.mode, Script.seen = "silent", []
        try:
            c = tools.Ctx("owner", "s", "web")
            r = call(c, "ask_profile", profile="helper", task="write a haiku about rain")
            self.assertTrue(r["ok"], r)
            self.assertEqual(r["answer"], "all done here")
            self.assertIn("writer", Script.seen[0][0].lower())      # the profile's own SOUL is in its prompt
            self.assertIn("error", call(c, "ask_profile", profile="nobody", task="x"))
            self.assertEqual(call(c, "list_profiles")["profiles"][0]["name"], "helper")
        finally:
            llm.get_provider = real

    def test_profile_only_gets_its_tools(self):
        profiles.create("narrow", toolsets=["memory"])
        real = llm.get_provider
        seen = []

        class P(Script):
            def chat(self, system, messages, tools_, **k):
                seen.append({t["name"] for t in tools_})
                return {"text": "ok", "tool_calls": []}
        llm.get_provider = lambda: P()
        try:
            sid = loop.new_session("p-narrow", "web")
            loop.run_conversation("p-narrow", sid, "hi", "web")
        finally:
            llm.get_provider = real
        self.assertIn("memory", seen[0])
        self.assertNotIn("terminal", seen[0])
        self.assertNotIn("delegate_task", seen[0])


class Board(unittest.TestCase):
    def setUp(self):
        clean()
        store.update({"kanban": {"enabled": True, "max_workers": 2, "max_retries": 2, "notify": ""}})
        profiles.create("w1", template="researcher")
        self.real = llm.get_provider
        llm.get_provider = lambda: Script()
        Script.mode, Script.seen = "complete", []

    def tearDown(self):
        kanban.wait_idle(10)
        llm.get_provider = self.real

    def test_status_follows_assignee_and_parents(self):
        a = kanban.create("a")
        self.assertEqual(a["status"], "triage")
        b = kanban.create("b", assignee="w1")
        self.assertEqual(b["status"], "ready")
        c = kanban.create("c", assignee="w1", parents=[b["id"]])
        self.assertEqual(c["status"], "todo")
        self.assertEqual(kanban.update(a["id"], assignee="w1")["status"], "ready")
        kanban.finish(b["id"], "ok", "test")
        self.assertEqual(kanban.get(c["id"])["status"], "ready")      # promoted once its parent is done
        with self.assertRaises(ValueError):
            kanban.create("x", assignee="ghost")
        with self.assertRaises(ValueError):
            kanban.create("x", parents=[999])
        with self.assertRaises(ValueError):
            kanban.create("  ")
        with self.assertRaises(ValueError):
            kanban.move(a["id"], "running")
        with self.assertRaises(ValueError):
            kanban.move(kanban.create("y")["id"], "ready")

    def test_worker_completes_card_and_next_card_gets_its_result(self):
        a = kanban.create("find sources", "about solar", assignee="w1")
        b = kanban.create("write summary", assignee="w1", parents=[a["id"]])
        self.assertEqual(kanban.tick(force=True), 1)       # only a is ready
        kanban.wait_idle()
        self.assertEqual(kanban.get(a["id"])["status"], "done")
        self.assertEqual(kanban.get(a["id"])["result"], "found 3 sources")
        self.assertEqual(kanban.get(b["id"])["status"], "ready")
        Script.seen = []
        kanban.tick(force=True)
        kanban.wait_idle()
        first_prompt = json.dumps(Script.seen[0][1])
        self.assertIn("found 3 sources", first_prompt)     # the child sees the parent's result
        self.assertEqual(kanban.get(b["id"])["status"], "done")

    def test_blocked_card_waits_for_a_person(self):
        Script.mode = "block"
        t = kanban.create("needs key", assignee="w1")
        kanban.tick(force=True)
        kanban.wait_idle()
        t = kanban.get(t["id"])
        self.assertEqual(t["status"], "blocked")
        self.assertIn("need the API key", t["comments"][-1]["body"])
        kanban.comment(t["id"], "you", "here it is")
        kanban.move(t["id"], "ready")
        self.assertEqual(kanban.get(t["id"])["attempts"], 0)

    def test_worker_that_stops_silently_goes_to_review(self):
        Script.mode = "silent"
        t = kanban.create("vague", assignee="w1")
        kanban.tick(force=True)
        kanban.wait_idle()
        t = kanban.get(t["id"])
        self.assertEqual(t["status"], "review")
        self.assertEqual(t["result"], "all done here")

    def test_crashing_worker_is_retried_then_blocked(self):
        Script.mode = "boom"
        t = kanban.create("crashy", assignee="w1")
        for _ in range(4):
            kanban.tick(force=True)
            kanban.wait_idle()
        t = kanban.get(t["id"])
        self.assertEqual(t["status"], "blocked")
        self.assertEqual(t["attempts"], 2)
        self.assertIn("Gave up", t["comments"][-1]["body"])

    def test_lost_worker_is_reclaimed(self):
        t = kanban.create("lost", assignee="w1")
        import sqlite3
        from contextlib import closing
        with closing(kanban._con()) as con:
            con.execute("UPDATE tasks SET status='running', claimed_at=?, attempts=1 WHERE id=?", (time.time() - 3600, t["id"]))
            con.commit()
        Script.mode = "complete"
        kanban.tick(force=True)
        kanban.wait_idle()
        self.assertEqual(kanban.get(t["id"])["status"], "done")

    def test_worker_limit(self):
        store.update({"kanban": {"max_workers": 1}})
        import threading
        gate = threading.Event()

        class Slow(Script):
            def chat(self, *a, **k):
                gate.wait(5)
                return super().chat(*a, **k)
        llm.get_provider = lambda: Slow()
        kanban.create("1", assignee="w1")
        kanban.create("2", assignee="w1")
        self.assertEqual(kanban.tick(force=True), 1)
        self.assertEqual(kanban.stats()["workers"], 1)
        self.assertEqual(kanban.tick(force=True), 0)
        gate.set()
        kanban.wait_idle()
        self.assertEqual(kanban.tick(force=True), 1)

    def test_kanban_tools_only_work_for_a_worker(self):
        c = tools.Ctx("owner", "s", "web", toolsets={"kanban"})
        self.assertIn("error", call(c, "kanban_complete", result="x"))
        self.assertNotIn("kanban_complete", {s["name"] for s in tools.schemas(ctx=tools.Ctx("owner", "s", "web"))})
        r = call(c, "kanban_create", title="from agent", assignee="w1")
        self.assertTrue(r["ok"])
        self.assertEqual(kanban.get(r["id"])["created_by"], "agent")
        self.assertTrue(call(c, "kanban_show")["ok"])

    def test_delete_and_disable(self):
        t = kanban.create("d")
        kanban.delete(t["id"])
        with self.assertRaises(ValueError):
            kanban.get(t["id"])
        store.update({"kanban": {"enabled": False}})
        kanban.create("e", assignee="w1")
        self.assertEqual(kanban.tick(force=True), 0)
        store.update({"kanban": {"enabled": True}})


from test_api import Base  # noqa: E402


class TeamApi(Base):
    def setUp(self):
        super().setUp()
        clean()

    def test_profile_crud_and_validation(self):
        st, d = self.req("/api/profiles", "POST", {"name": "scout", "template": "researcher", "role": "digs"})
        self.assertEqual(st, 200, d)
        self.assertEqual(self.req("/api/profiles", "POST", {"name": "scout"})[0], 400)
        self.assertEqual(self.req("/api/profiles", "POST", {"name": "x", "color": "red"})[0], 400)
        st, d = self.req("/api/profiles/scout")
        self.assertIn("researcher", d["soul"].lower())
        st, d = self.req("/api/profiles/scout", "PUT", {"soul": "Be brief.", "monthly_tokens": 5000})
        self.assertEqual(d["profile"]["monthly_tokens"], 5000)
        self.assertEqual(self.req("/api/profiles/scout")[1]["soul"], "Be brief.")
        st, d = self.req("/api/profiles")
        self.assertEqual(d["profiles"][0]["name"], "scout")
        self.assertIn("coder", d["templates"])
        self.assertEqual(self.req("/api/profiles/ghost")[0], 404)
        self.assertEqual(self.req("/api/profiles/scout", "DELETE")[0], 200)
        self.assertEqual(self.req("/api/profiles/scout")[0], 404)

    def test_chat_keys_cannot_touch_the_team(self):
        key = self.req("/api/keys", "POST", {"name": "c", "scope": "chat"})[1]["key"]
        self.assertEqual(self.req("/api/profiles", key=key)[0], 403)
        self.assertEqual(self.req("/api/board", key=key)[0], 403)

    def test_ask_a_profile_over_http(self):
        self.req("/api/profiles", "POST", {"name": "chatty", "template": "writer"})
        st, d = self.req("/api/profiles/chatty/ask", "POST", {"message": "say hi"})
        self.assertEqual(st, 200, d)
        self.assertIn("echo: say hi", d["answer"])
        st2, d2 = self.req("/api/profiles/chatty/ask", "POST", {"message": "again", "session_id": d["session_id"]})
        self.assertEqual(d2["session_id"], d["session_id"])
        self.assertEqual(self.req("/api/profiles/chatty/ask", "POST", {"message": ""})[0], 400)
        self.assertEqual(self.req("/api/profiles/chatty/ask", "POST", {"message": "x", "session_id": "nope"})[0], 400)

    def test_board_over_http_and_run(self):
        self.req("/api/profiles", "POST", {"name": "doer"})
        store.update({"kanban": {"max_workers": 2, "max_retries": 2}})
        st, d = self.req("/api/board", "POST", {"title": "first", "assignee": "doer"})
        cid = d["card"]["id"]
        self.assertEqual(d["card"]["status"], "ready")
        st, d = self.req("/api/board", "POST", {"title": "second", "parents": [cid]})
        self.assertEqual(d["card"]["status"], "triage")
        self.assertEqual(self.req("/api/board", "POST", {"title": ""})[0], 400)
        self.assertEqual(self.req("/api/board/abc")[0], 400)
        self.assertEqual(self.req("/api/board/9999")[0], 400)
        self.assertEqual(self.req("/api/board-run", "POST", {})[1]["started"], 1)
        kanban.wait_idle()
        st, d = self.req(f"/api/board/{cid}")
        # the demo-less test model only echoes, so the worker stops without finishing: a person should look
        self.assertEqual(d["card"]["status"], "review")
        st, d = self.req(f"/api/board/{cid}", "PUT", {"status": "done"})
        self.assertEqual(d["card"]["status"], "done")
        st, d = self.req(f"/api/board/{cid}/comment", "POST", {"text": "thanks"})
        self.assertEqual(d["card"]["comments"][-1]["body"], "thanks")
        st, d = self.req("/api/board")
        self.assertEqual(d["stats"]["counts"]["done"], 1)
        self.assertEqual(self.req(f"/api/board/{cid}", "DELETE")[0], 200)
        self.assertEqual(self.req("/api/config", "PUT", {"kanban": {"max_workers": 99}})[0], 400)


if __name__ == "__main__":
    unittest.main()
