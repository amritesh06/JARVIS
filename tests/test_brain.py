import json
import sys
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.brain import SYSTEM_PROMPT, Brain, is_no, is_yes
from core.tool_registry import Tool, ToolRegistry

STR = {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}


def call(name, args, cid="c1"):
    return NS(id=cid, function=NS(name=name, arguments=args if isinstance(args, str) else json.dumps(args)))


def msg(content=None, calls=None):
    return NS(content=content, tool_calls=calls)


class FakeGroq:
    """Scripted Groq client: each item is a message or an exception to raise."""
    def __init__(self, *script):
        self.script, self.requests = list(script), []
        self.chat = NS(completions=self)

    def create(self, **kw):
        self.requests.append(kw)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return NS(choices=[NS(message=item)])


class APIConnectionError(Exception): pass
class RateLimitError(Exception): status_code = 429
class AuthenticationError(Exception): status_code = 401
class BadRequestError(Exception): status_code = 400


def _brain(*script, **kw):
    reg, ran = ToolRegistry(), []
    reg.register(Tool("open_website", "Open a site.", {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]},
                      lambda url: ran.append(url) or f"Certainly. Opening {url}.", status="Opening website"))
    reg.register(Tool("delete_file", "Delete a file.", dict(STR), lambda name: ran.append(("del", name)) or f"{name} has been deleted.",
                      destructive=True, confirm=lambda a: f"Are you sure you want to delete {a['name']}?"))
    client = FakeGroq(*script)
    return Brain("key", "openai/gpt-oss-20b", reg, client=client, sleep=lambda s: None, **kw), client, ran


def test_tool_call_executes_with_one_api_call_and_speaks_tool_message():
    seen = []
    b, client, ran = _brain(msg(calls=[call("open_website", {"url": "youtube.com"})]), on_execute=seen.append)
    r = b("open youtube")
    assert r.text == "Certainly. Opening youtube.com." and not r.expects_reply
    assert ran == ["youtube.com"] and len(client.requests) == 1 and seen == ["Opening website"]
    assert client.requests[0]["tool_choice"] == "auto" and client.requests[0]["tools"][0]["function"]["name"] == "open_website"
    assert client.requests[0]["messages"][0]["role"] == "system"


def test_plain_answer_and_question_expects_reply():
    b, _, _ = _brain(msg("Which folder do you mean?"), msg("The sky is blue."))
    r1 = b("delete this folder")
    assert r1.expects_reply and r1.text == "Which folder do you mean?"
    assert not b("why is the sky blue").expects_reply


def test_delete_requires_spoken_confirmation_then_runs():
    b, client, ran = _brain(msg(calls=[call("delete_file", {"name": "old.txt"})]))
    r = b("delete old.txt")
    assert r.expects_reply and "sure" in r.text and ran == []
    r = b("yes please")
    assert r.text == "old.txt has been deleted." and ran == [("del", "old.txt")]
    assert len(client.requests) == 1  # confirmation never goes through the model


def test_decline_cancels_and_never_runs():
    b, _, ran = _brain(msg(calls=[call("delete_file", {"name": "a"})]))
    b("delete a")
    assert "cancelled" in b("no, don't").text and ran == []


def test_unrelated_reply_drops_pending_and_is_processed_as_new_command():
    b, client, ran = _brain(msg(calls=[call("delete_file", {"name": "a"})]),
                            msg(calls=[call("open_website", {"url": "github.com"})]))
    b("delete a")
    r = b("open github")
    assert ran == ["github.com"] and "github.com" in r.text
    assert b._pending is None
    # a later "yes" must not resurrect the dropped deletion
    assert b._pending is None


def test_model_cannot_bypass_confirmation_with_arguments():
    b, _, ran = _brain(msg(calls=[call("delete_file", {"name": "a", "confirmed": True})]))
    r = b("delete a")
    assert ran == [] and not r.expects_reply


def test_invalid_json_arguments_not_executed():
    b, _, ran = _brain(msg(calls=[call("open_website", "{not json")]))
    r = b("open youtube")
    assert ran == [] and "sorry" in r.text.lower()


def test_unknown_tool_from_model_is_refused():
    b, _, ran = _brain(msg(calls=[call("run_shell", {"cmd": "format c:"})]))
    assert "sorry" in b("do it").text.lower() and ran == []


def test_tool_failure_is_reported_not_faked():
    reg = ToolRegistry()
    reg.register(Tool("open_folder", "Open", STR, lambda name: (_ for _ in ()).throw(FileNotFoundError())))
    b = Brain("k", "m", reg, client=FakeGroq(msg(calls=[call("open_folder", {"name": "x"})])))
    assert "couldn't find" in b("open x").text


def test_max_tool_calls_per_turn():
    calls = [call("open_website", {"url": f"s{i}.com"}, cid=f"c{i}") for i in range(5)]
    b, _, ran = _brain(msg(calls=calls))
    b("open lots")
    assert len(ran) == 3
    roles = [m["role"] for m in b._history]
    assert roles.count("tool") == 5  # every tool_call gets a result so history stays valid


def test_error_mapping_and_history_cleanup():
    cases = [(AuthenticationError(), "key was rejected"), (RateLimitError(), "usage limit"),
             (BadRequestError(), "rephrase"), (RuntimeError("x"), "problem")]
    for exc, text in cases:
        b, _, _ = _brain(exc)
        assert text in b("hi").text and b._history == []


def test_transient_connection_error_retried_once():
    b, client, _ = _brain(APIConnectionError(), msg("Hello."))
    assert b("hi").text == "Hello." and len(client.requests) == 2
    b, client, _ = _brain(APIConnectionError(), APIConnectionError())
    assert "internet" in b("hi").text and len(client.requests) == 2


def test_missing_key_never_calls_api():
    b = Brain("", "m", ToolRegistry())
    assert "key" in b("hi").text


def test_reset_discards_context():
    b, _, _ = _brain(msg("Hi."))
    b("hello")
    assert b._history
    b.reset()
    assert b._history == [] and b._pending is None


def test_history_trimmed_and_starts_with_user():
    b, _, _ = _brain(*[msg("ok") for _ in range(20)])
    for _ in range(20):
        b("x")
    assert len(b._history) <= Brain.MAX_HISTORY + 1 and b._history[0]["role"] == "user"


def test_yes_no_parsing():
    for t in ("yes", "Yeah, go ahead", "sure", "do it", "yes please"):
        assert is_yes(t), t
    for t in ("no", "No, don't", "cancel that", "wait", "stop", "yes but no"):
        assert not is_yes(t) and (t == "yes but no" or is_no(t)), t
    assert not is_yes("open youtube") and not is_no("open youtube")


def test_system_prompt_contains_safety_rules():
    for needle in ("never write terminal commands", "clarifying question", "never claim", "concise"):
        assert needle in SYSTEM_PROMPT.lower().replace("\n", " ") or needle in SYSTEM_PROMPT


def test_reset_during_inflight_request_isolates_contexts_and_skips_tools():
    import threading
    entered, gate, lock = threading.Event(), threading.Event(), threading.Lock()
    ran, counter = [], [0]

    class Slow:
        def __init__(self): self.chat = NS(completions=self)
        def create(self, **kw):
            with lock:
                i = counter[0]; counter[0] += 1
            if i == 0:
                entered.set(); gate.wait(3)
                return NS(choices=[NS(message=msg(calls=[call("open_website", {"url": "late.example"})]))])
            return NS(choices=[NS(message=msg("Fresh answer."))])

    reg = ToolRegistry()
    reg.register(Tool("open_website", "Open", {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]},
                      lambda url: ran.append(url) or "Opened."))
    b = Brain("k", "m", reg, client=Slow(), sleep=lambda s: None)
    out = {}
    t = threading.Thread(target=lambda: out.update(r=b("old question")))
    t.start()
    assert entered.wait(2)
    b.reset()                                   # user pressed ESC; interaction ended
    assert b("new question").text == "Fresh answer."
    gate.set(); t.join(3)
    assert out["r"].text == "" and ran == []    # the stale request executed nothing
    assert [m["role"] for m in b._history] == ["user", "assistant"]   # and left the new context untouched
    assert b._history[0]["content"] == "new question"
