"""Tests for v4.1: the repeat guard, cheap-model routing and the self-check."""
import json
import unittest

import _env  # noqa: F401

from app import store
from app.agent import llm, loop, smart
from app.memory import sessions

U = "smartuser"


class Scripted:
    """A fake model that answers from a list and remembers what it was asked."""
    name = "fake"
    model = "fake-model"

    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    def chat(self, system, messages, tools, on_token=None, abort=None, meta=None):
        self.calls.append({"messages": list(messages), "tools": tools})
        r = self.replies.pop(0)
        if on_token and r.get("text"):
            on_token(r["text"])
        return {"text": r.get("text", ""), "tool_calls": r.get("tool_calls", []), "usage": {"prompt": 1, "completion": 1}}


def tc(i, name="skill_view", **args):
    return {"id": f"c{i}", "name": name, "args": args or {"name": "no-such-skill"}}


class Base(unittest.TestCase):
    def setUp(self):
        self.real = llm.get_provider
        self.settings = json.loads(json.dumps(store.get("agent")))

    def tearDown(self):
        llm.get_provider = self.real
        store.update({"agent": self.settings})

    def run_with(self, provider, text="please look this up"):
        llm.get_provider = lambda: provider
        sid = loop.new_session(U, "web")
        events = []
        final = loop.run_conversation(U, sid, text, "web", emit=lambda e, d: events.append((e, d)), toolsets={"skills"})
        return sid, final, events


class RepeatGuardTests(Base):
    def test_third_identical_call_with_same_result_is_blocked(self):
        p = Scripted([{"tool_calls": [tc(i)]} for i in range(1, 4)] + [{"text": "I could not find it."}])
        sid, final, _ = self.run_with(p)
        tool_msgs = [m["content"] for m in sessions.neutral_messages(U, sid) if m["role"] == "tool"]
        self.assertEqual(len(tool_msgs), 3)
        self.assertNotIn("already called", tool_msgs[0])
        self.assertNotIn("already called", tool_msgs[1])
        self.assertIn("already called skill_view twice", tool_msgs[2])
        self.assertEqual(final, "I could not find it.")

    def test_different_arguments_or_changing_results_are_not_blocked(self):
        g = smart.RepeatGuard()
        g.record("t", {"a": 1}, "x"); g.record("t", {"a": 1}, "y")           # result changed: a poll, not a loop
        self.assertIsNone(g.blocked("t", {"a": 1}))
        g.record("t", {"b": 2}, "x"); g.record("t", {"b": 2}, "x")
        self.assertIsNotNone(g.blocked("t", {"b": 2}))
        self.assertIsNone(g.blocked("t", {"b": 3}))                           # other arguments are fine


class CheapRoutingTests(Base):
    def test_which_messages_count_as_simple(self):
        self.assertIsNone(smart.cheap_provider("hello"))                      # nothing configured
        store.update({"agent": {"cheap": {"connection": "no-conn", "model": "m"}, "cheap_max_chars": 100}})
        self.assertIsNotNone(smart.cheap_provider("good morning, how are you?"))
        self.assertIsNone(smart.cheap_provider("good morning", goal_active=True))
        self.assertIsNone(smart.cheap_provider("x" * 101))                    # too long
        self.assertIsNone(smart.cheap_provider("please debug this"))          # needs thinking
        self.assertIsNone(smart.cheap_provider("see https://example.com"))
        self.assertIsNone(smart.cheap_provider("a\nb\nc\nd"))

    def test_simple_message_is_answered_by_the_cheap_model(self):
        main, cheap = Scripted([{"text": "main"}]), Scripted([{"text": "cheap answer"}])
        real = smart.cheap_provider
        smart.cheap_provider = lambda text, goal_active=False: cheap
        try:
            sid, final, events = self.run_with(main, "hi there")
        finally:
            smart.cheap_provider = real
        self.assertEqual(final, "cheap answer")
        self.assertEqual(main.calls, [])
        self.assertIn("route", [e for e, _ in events])
        self.assertEqual("".join(d["text"] for e, d in events if e == "token").strip(), "cheap answer")

    def test_if_the_cheap_model_wants_tools_the_main_model_takes_over(self):
        main, cheap = Scripted([{"text": "main answer"}]), Scripted([{"tool_calls": [tc(1)]}])
        real = smart.cheap_provider
        smart.cheap_provider = lambda text, goal_active=False: cheap
        try:
            sid, final, events = self.run_with(main, "hi there")
        finally:
            smart.cheap_provider = real
        self.assertEqual(final, "main answer")
        self.assertNotIn("route", [e for e, _ in events])
        self.assertEqual([m["role"] for m in sessions.neutral_messages(U, sid)], ["user", "assistant"])   # the cheap draft was never saved

    def test_a_failing_cheap_model_falls_back_quietly(self):
        class Broken(Scripted):
            def chat(self, *a, **k):
                raise llm.ProviderError("down")
        main = Scripted([{"text": "main answer"}])
        real = smart.cheap_provider
        smart.cheap_provider = lambda text, goal_active=False: Broken([])
        try:
            sid, final, _ = self.run_with(main, "hello")
        finally:
            smart.cheap_provider = real
        self.assertEqual(final, "main answer")


class SelfCheckTests(Base):
    def test_off_by_default_so_no_extra_call(self):
        p = Scripted([{"tool_calls": [tc(1)]}, {"text": "draft"}])
        _, final, _ = self.run_with(p)
        self.assertEqual((final, len(p.calls)), ("draft", 2))

    def test_ok_keeps_the_draft(self):
        store.update({"agent": {"self_check": True}})
        p = Scripted([{"tool_calls": [tc(1)]}, {"text": "draft"}, {"text": "OK"}])
        _, final, events = self.run_with(p)
        self.assertEqual(final, "draft")
        self.assertNotIn("revised", [e for e, _ in events])

    def test_a_correction_is_added_and_saved(self):
        store.update({"agent": {"self_check": True}})
        p = Scripted([{"tool_calls": [tc(1)]}, {"text": "The skill exists."}, {"text": "No skill by that name exists."}])
        sid, final, events = self.run_with(p)
        self.assertEqual(final, "No skill by that name exists.")
        self.assertIn("revised", [e for e, _ in events])
        self.assertIn("Correction", sessions.neutral_messages(U, sid)[-1]["content"])

    def test_no_check_when_no_tool_was_used_and_a_failing_check_keeps_the_draft(self):
        store.update({"agent": {"self_check": True}})
        p = Scripted([{"text": "just chatting"}])
        _, final, _ = self.run_with(p)
        self.assertEqual((final, len(p.calls)), ("just chatting", 1))

        class Boom(Scripted):
            def chat(self, *a, **k):
                if len(self.calls) >= 2:
                    raise RuntimeError("check failed")
                return super().chat(*a, **k)
        p = Boom([{"tool_calls": [tc(1)]}, {"text": "draft"}])
        _, final, _ = self.run_with(p)
        self.assertEqual(final, "draft")


if __name__ == "__main__":
    unittest.main()
