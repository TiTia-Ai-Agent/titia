"""HTTP clients for model APIs: OpenAI-compatible /chat/completions and Anthropic /v1/messages.

Both support real token streaming and tool calling and return the same shape:
  {"text": str, "tool_calls": [{"id","name","args"}], "usage": {"prompt","completion","estimated"}, "finish": str}
"""
import ipaddress
import json
import socket
import urllib.error
import urllib.parse
import urllib.request
import uuid

from .. import config, security


class ProviderError(RuntimeError):
    def __init__(self, msg, status=None, retry_after=None):
        super().__init__(msg)
        self.status = status
        self.retry_after = retry_after


class Aborted(Exception):
    pass


def estimate_tokens(x):
    if not isinstance(x, str):
        x = json.dumps(x, ensure_ascii=False, default=str)
    return max(1, len(x) // 4)


def _is_local(host):
    if host in ("localhost", "host.docker.internal") or host.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback
    except ValueError:
        return False


def opener_for(url):
    """Local and private servers (Ollama, LM Studio, vLLM) must not go through an HTTP proxy."""
    host = urllib.parse.urlparse(url).hostname or ""
    if _is_local(host):
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener()


def request(url, headers, body=None, timeout=120, method=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Content-Type": "application/json", "User-Agent": "TiTiaAgent/" + config.VERSION, **headers})
    try:
        return opener_for(url).open(req, timeout=timeout)  # noqa: S310 - URL comes from the owner's own settings
    except urllib.error.HTTPError as e:
        raw = e.read()[:600].decode("utf-8", "replace")
        try:
            j = json.loads(raw)
            msg = (j.get("error") or {}).get("message") if isinstance(j.get("error"), dict) else j.get("error") or j.get("message")
            raw = msg or raw
        except (ValueError, AttributeError):
            pass
        ra = e.headers.get("retry-after")
        raise ProviderError(f"HTTP {e.code}: {security.redact(raw)}", status=e.code,
                            retry_after=float(ra) if ra and ra.replace(".", "", 1).isdigit() else None) from None
    except urllib.error.URLError as e:
        raise ProviderError(f"cannot reach {urllib.parse.urlparse(url).netloc}: {e.reason}") from None
    except (socket.timeout, TimeoutError):
        raise ProviderError(f"timed out talking to {urllib.parse.urlparse(url).netloc}") from None


def _lines(resp):
    for raw in resp:
        yield raw.decode("utf-8", "replace").rstrip("\r\n")


# ---------------------------------------------------------------- OpenAI-compatible
def openai_messages(system, messages):
    out = [{"role": "system", "content": system}]
    for m in messages:
        if m["role"] == "assistant":
            msg = {"role": "assistant", "content": m.get("content") or None}
            if m.get("tool_calls"):
                msg["tool_calls"] = [{"id": c["id"], "type": "function",
                                      "function": {"name": c["name"], "arguments": json.dumps(c["args"])}}
                                     for c in m["tool_calls"]]
            out.append(msg)
        elif m["role"] == "tool":
            out.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": m["content"]})
        else:
            out.append({"role": "user", "content": m["content"]})
    return out


def _openai_tools(tools):
    return [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                              "parameters": t["input_schema"]}} for t in tools]


def _finish_calls(slots):
    calls = []
    for i in sorted(slots):
        s = slots[i]
        if not s["name"]:
            continue
        try:
            args = json.loads(s["args"] or "{}")
            if not isinstance(args, dict):
                args = {}
        except json.JSONDecodeError:
            args = {}
        calls.append({"id": s["id"] or "call_" + uuid.uuid4().hex[:12], "name": s["name"], "args": args})
    return calls


def openai_chat(base, key, model, system, messages, tools, max_tokens=4096, extra_body=None, on_token=None,
                abort=None, timeout=120, stream_usage=True):
    body = {"model": model, "messages": openai_messages(system, messages)}
    if max_tokens:
        body["max_tokens"] = max_tokens
    if tools:
        body["tools"] = _openai_tools(tools)
    body.update(extra_body or {})
    stream = on_token is not None
    if stream:
        body["stream"] = True
        if stream_usage:
            body["stream_options"] = {"include_usage": True}
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    url = base.rstrip("/") + "/chat/completions"
    try:
        resp = request(url, headers, body, timeout)
    except ProviderError as e:
        # Some newer models want max_completion_tokens; some servers reject stream_options.
        msg = str(e)
        if e.status == 400 and "max_completion_tokens" in msg and "max_tokens" in body:
            body["max_completion_tokens"] = body.pop("max_tokens")
            resp = request(url, headers, body, timeout)
        elif e.status == 400 and "stream_options" in body and "stream_options" in msg:
            body.pop("stream_options")
            resp = request(url, headers, body, timeout)
        else:
            raise
    with resp:
        if not stream:
            data = json.loads(resp.read())
            if data.get("error"):
                raise ProviderError(security.redact(str((data["error"] or {}).get("message", data["error"]))),
                                    status=(data["error"] or {}).get("code") if isinstance((data["error"] or {}).get("code"), int) else None)
            ch = (data.get("choices") or [{}])[0]
            msg = ch.get("message") or {}
            slots = {i: {"id": c.get("id", ""), "name": (c.get("function") or {}).get("name", ""),
                         "args": (c.get("function") or {}).get("arguments", "")}
                     for i, c in enumerate(msg.get("tool_calls") or [])}
            text, usage, finish = msg.get("content") or "", data.get("usage"), ch.get("finish_reason")
        else:
            parts, slots, usage, finish = [], {}, None, None
            for line in _lines(resp):
                if abort is not None and abort.is_set():
                    raise Aborted()
                if not line.startswith("data:"):
                    continue
                d = line[5:].strip()
                if d == "[DONE]":
                    break
                try:
                    obj = json.loads(d)
                except json.JSONDecodeError:
                    continue
                if obj.get("error"):
                    err = obj["error"]
                    raise ProviderError(security.redact(str(err.get("message", err) if isinstance(err, dict) else err)))
                if obj.get("usage"):
                    usage = obj["usage"]
                for ch in obj.get("choices") or []:
                    delta = ch.get("delta") or {}
                    if delta.get("content"):
                        parts.append(delta["content"])
                        on_token(delta["content"])
                    for tc in delta.get("tool_calls") or []:
                        s = slots.setdefault(tc.get("index", 0), {"id": "", "name": "", "args": ""})
                        if tc.get("id"):
                            s["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name") and fn["name"] != s["name"]:
                            s["name"] += fn["name"]  # normally sent once; a few servers split or repeat it
                        if fn.get("arguments"):
                            s["args"] += fn["arguments"]
                    if ch.get("finish_reason"):
                        finish = ch["finish_reason"]
            text = "".join(parts)
    calls = _finish_calls(slots)
    if usage and usage.get("prompt_tokens") is not None:
        u = {"prompt": usage.get("prompt_tokens", 0), "completion": usage.get("completion_tokens", 0), "estimated": False}
    else:
        u = {"prompt": estimate_tokens(body["messages"]), "completion": estimate_tokens(text), "estimated": True}
    return {"text": text, "tool_calls": calls, "usage": u, "finish": finish or ("tool_calls" if calls else "stop")}


# ---------------------------------------------------------------- Anthropic
def anthropic_messages(messages):
    out = []
    for m in messages:
        if m["role"] == "user":
            out.append({"role": "user", "content": m["content"]})
        elif m["role"] == "assistant":
            blocks = []
            if m.get("content"):
                blocks.append({"type": "text", "text": m["content"]})
            for c in m.get("tool_calls") or []:
                blocks.append({"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["args"]})
            out.append({"role": "assistant", "content": blocks or [{"type": "text", "text": "."}]})
        elif m["role"] == "tool":
            block = {"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": m["content"]}
            if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list):
                out[-1]["content"].append(block)
            else:
                out.append({"role": "user", "content": [block]})
    return out


def anthropic_chat(base, key, model, system, messages, tools, max_tokens=4096, extra_body=None, on_token=None,
                   abort=None, timeout=120, **_):
    body = {"model": model, "max_tokens": max_tokens or 4096,
            # The system prompt is frozen per session, so it is a good cache prefix.
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "messages": anthropic_messages(messages)}
    if tools:
        body["tools"] = tools
    body.update(extra_body or {})
    stream = on_token is not None
    if stream:
        body["stream"] = True
    resp = request(base.rstrip("/") + "/v1/messages", {"x-api-key": key, "anthropic-version": "2023-06-01"}, body, timeout)
    text_parts, slots, usage, finish = [], {}, {"in": 0, "out": 0}, None
    with resp:
        if not stream:
            data = json.loads(resp.read())
            for i, b in enumerate(data.get("content", [])):
                if b.get("type") == "text":
                    text_parts.append(b["text"])
                elif b.get("type") == "tool_use":
                    slots[i] = {"id": b["id"], "name": b["name"], "args": json.dumps(b.get("input") or {})}
            u = data.get("usage") or {}
            usage = {"in": u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0), "out": u.get("output_tokens", 0)}
            finish = data.get("stop_reason")
        else:
            for line in _lines(resp):
                if abort is not None and abort.is_set():
                    raise Aborted()
                if not line.startswith("data:"):
                    continue
                try:
                    obj = json.loads(line[5:].strip())
                except json.JSONDecodeError:
                    continue
                t = obj.get("type")
                if t == "message_start":
                    u = (obj.get("message") or {}).get("usage") or {}
                    usage["in"] = u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0)
                elif t == "content_block_start":
                    b = obj.get("content_block") or {}
                    if b.get("type") == "tool_use":
                        slots[obj["index"]] = {"id": b["id"], "name": b["name"], "args": ""}
                elif t == "content_block_delta":
                    d = obj.get("delta") or {}
                    if d.get("type") == "text_delta":
                        text_parts.append(d["text"])
                        on_token(d["text"])
                    elif d.get("type") == "input_json_delta" and obj["index"] in slots:
                        slots[obj["index"]]["args"] += d.get("partial_json", "")
                elif t == "message_delta":
                    usage["out"] = (obj.get("usage") or {}).get("output_tokens", usage["out"])
                    finish = (obj.get("delta") or {}).get("stop_reason") or finish
                elif t == "error":
                    e = obj.get("error") or {}
                    raise ProviderError(security.redact(e.get("message", "stream error")),
                                        status=529 if e.get("type") == "overloaded_error" else None)
    text = "".join(text_parts)
    calls = _finish_calls(slots)
    u = {"prompt": usage["in"], "completion": usage["out"], "estimated": False} if usage["in"] or usage["out"] else \
        {"prompt": estimate_tokens(body["messages"]), "completion": estimate_tokens(text), "estimated": True}
    return {"text": text, "tool_calls": calls, "usage": u, "finish": finish or "stop"}


def chat(mode, **kw):
    return (anthropic_chat if mode == "anthropic" else openai_chat)(**kw)
