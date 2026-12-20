"""A fake model server for tests. Speaks the OpenAI /chat/completions format (stream and non-stream),
GET /models, and Anthropic /v1/messages. The API key chooses the behavior:

  good-key   -> works
  limited    -> 429 always
  nocredit   -> 402
  badkey     -> 401
  down       -> 500
  anything else starting with "good" works too

Behavior by prompt: if the last user text contains  CALL:<tool>:<json>  it answers with a tool call;
once a tool result is in the history it answers "Tool said: <result>". "SLOW" waits a bit. Otherwise it echoes.
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def _last_user(messages):
    for m in reversed(messages):
        if m["role"] == "user":
            c = m["content"]
            return c if isinstance(c, str) else " ".join(b.get("text", "") for b in c if isinstance(b, dict))
    return ""


def _decide(messages):
    """Returns ("tool", name, args) or ("text", str)."""
    last = messages[-1] if messages else {"role": "user", "content": ""}
    if last["role"] == "tool" or (last["role"] == "user" and isinstance(last["content"], list)
                                  and any(b.get("type") == "tool_result" for b in last["content"] if isinstance(b, dict))):
        res = last["content"] if last["role"] == "tool" else str([b.get("content") for b in last["content"]])
        return ("text", "Tool said: " + str(res)[:300])
    text = _last_user(messages)
    if "CALL:" in text:
        name, args = text.split("CALL:", 1)[1].split(":", 1)
        return ("tool", name.strip(), json.loads(args))
    return ("text", "echo: " + text[:200])


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _key(self):
        a = self.headers.get("Authorization", "")
        return a[7:] if a.startswith("Bearer ") else self.headers.get("x-api-key", "")

    def _gate(self):
        k = self._key()
        Server.hits.append(k)
        if k == "limited":
            self.send_response(429)
            self.send_header("retry-after", "0")
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"error":{"message":"rate limited"}}')
            return True
        for key, code, msg in (("nocredit", 402, "out of credit"), ("badkey", 401, "bad key sk-abcdefghijklmnopqrstuvwx"),
                               ("down", 500, "server down")):
            if k == key:
                self._json(code, {"error": {"message": msg}})
                return True
        return False

    def do_GET(self):
        if self.path.startswith("/models") or self.path.startswith("/v1/models"):
            if self._gate():
                return
            return self._json(200, {"data": [
                {"id": "free-model:free", "name": "Free Model", "context_length": 32000,
                 "pricing": {"prompt": "0", "completion": "0"}, "supported_parameters": ["tools", "temperature"]},
                {"id": "paid-model", "name": "Paid Model", "context_length": 128000,
                 "pricing": {"prompt": "0.000001", "completion": "0.000002"}, "supported_parameters": ["temperature"]},
                {"id": "plain-model"}]})
        self._json(404, {"error": "no"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        Server.requests.append({"path": self.path, "body": body, "key": self._key()})
        if self._gate():
            return
        if "SLOW" in json.dumps(body.get("messages", [])):
            time.sleep(0.4)
        if self.path.endswith("/chat/completions"):
            return self._openai(body)
        if self.path.endswith("/v1/messages"):
            return self._anthropic(body)
        self._json(404, {"error": "no"})

    def _openai(self, body):
        d = _decide(body["messages"])
        usage = {"prompt_tokens": 11, "completion_tokens": 7}
        if not body.get("stream"):
            if d[0] == "tool":
                msg = {"role": "assistant", "content": None, "tool_calls": [
                    {"id": "call_1", "type": "function", "function": {"name": d[1], "arguments": json.dumps(d[2])}}]}
                return self._json(200, {"choices": [{"message": msg, "finish_reason": "tool_calls"}], "usage": usage})
            return self._json(200, {"choices": [{"message": {"role": "assistant", "content": d[1]}, "finish_reason": "stop"}],
                                    "usage": usage})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def send(obj):
            self.wfile.write(b"data: " + json.dumps(obj).encode() + b"\n\n")
            self.wfile.flush()
        if d[0] == "tool":
            a = json.dumps(d[2])
            send({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_1", "type": "function",
                                                         "function": {"name": d[1], "arguments": a[:5]}}]}}]})
            send({"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": a[5:]}}]}}]})
            send({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]})
        else:
            words = d[1].split(" ")
            for i, w in enumerate(words):
                send({"choices": [{"delta": {"content": w + (" " if i < len(words) - 1 else "")}}]})
            send({"choices": [{"delta": {}, "finish_reason": "stop"}]})
        if (body.get("stream_options") or {}).get("include_usage"):
            send({"choices": [], "usage": usage})
        self.wfile.write(b"data: [DONE]\n\n")

    def _anthropic(self, body):
        d = _decide(body["messages"])
        if not body.get("stream"):
            content = [{"type": "tool_use", "id": "tu_1", "name": d[1], "input": d[2]}] if d[0] == "tool" \
                else [{"type": "text", "text": d[1]}]
            return self._json(200, {"content": content, "usage": {"input_tokens": 9, "output_tokens": 5},
                                    "stop_reason": "tool_use" if d[0] == "tool" else "end_turn"})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def send(obj):
            self.wfile.write(f"event: {obj['type']}\ndata: {json.dumps(obj)}\n\n".encode())
            self.wfile.flush()
        send({"type": "message_start", "message": {"usage": {"input_tokens": 9}}})
        if d[0] == "tool":
            a = json.dumps(d[2])
            send({"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", "id": "tu_1", "name": d[1]}})
            send({"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": a[:4]}})
            send({"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": a[4:]}})
        else:
            send({"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}})
            for w in d[1].split(" "):
                send({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": w + " "}})
        send({"type": "message_delta", "delta": {"stop_reason": "tool_use" if d[0] == "tool" else "end_turn"},
              "usage": {"output_tokens": 5}})
        send({"type": "message_stop"})


class Server:
    hits = []
    requests = []

    def __init__(self):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/v1"
        self.root = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    @staticmethod
    def reset():
        Server.hits.clear()
        Server.requests.clear()
