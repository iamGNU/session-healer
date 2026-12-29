"""A tiny stand-in for the Anthropic API, so that the real Claude Code can be tested without an account.

It answers every message with "answer to: <message>". A message with the word STALL gets no answer,
which looks like Claude being in the middle of work. One with BREAK gets a server error after two seconds.
"""
import json, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

KEY = "sk-ant-api03-not-a-real-key-for-tests-only-000000000000"


class Api(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def reply(self, body, kind="application/json", code=200):
        self.send_response(code)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(body)))
        self.send_header("x-should-retry", "false")
        self.end_headers()
        self.wfile.write(body)

    def do_HEAD(self):
        self.reply(b"")

    def do_GET(self):
        self.reply(b"{}")

    def do_POST(self):
        d = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
        if "count_tokens" in self.path:
            return self.reply(b'{"input_tokens": 10}')
        if not self.path.startswith("/v1/messages"):
            return self.reply(b"{}")
        users = []
        for m in d.get("messages", []):
            if m["role"] == "user":
                c = m["content"]
                users += [c] if isinstance(c, str) else [x["text"] for x in c if x.get("type") == "text"]
        users = [u.strip() for u in users if not u.lstrip().startswith("<")]
        last = users[-1] if users else ""
        if d.get("tools"):                                   # the conversation itself, not a title or a check
            self.server.seen.append(users)
            if "STALL" in last:
                time.sleep(300)
            if "BREAK" in last:
                time.sleep(2)
                return self.reply(b'{"type":"error","error":{"type":"api_error","message":"Internal server error"}}', code=500)
        text = f"answer to: {last[:40]}"
        usage = dict(input_tokens=10, output_tokens=5)
        msg = dict(id="msg_1", type="message", role="assistant", model=d.get("model", "x"), content=[], stop_reason=None, stop_sequence=None, usage=usage)
        if not d.get("stream"):
            return self.reply(json.dumps(dict(msg, content=[dict(type="text", text=text)], stop_reason="end_turn")).encode())
        events = [dict(type="message_start", message=msg),
                  dict(type="content_block_start", index=0, content_block=dict(type="text", text="")),
                  dict(type="content_block_delta", index=0, delta=dict(type="text_delta", text=text)),
                  dict(type="content_block_stop", index=0),
                  dict(type="message_delta", delta=dict(stop_reason="end_turn", stop_sequence=None), usage=usage),
                  dict(type="message_stop")]
        self.reply("".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode(), "text/event-stream")


def start(home, folders):
    """Start the API and set up a home folder in which Claude Code uses it and asks no first-run questions."""
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Api)
    srv.daemon_threads, srv.seen = True, []
    srv.handle_error = lambda *a: None                       # a Claude that was killed does not hang up politely
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    trust = {}
    for f in folders:
        for name in {str(f), str(f).replace("\\", "/"), str(Path(f).resolve()), str(Path(f).resolve()).replace("\\", "/")}:
            trust[name] = dict(hasTrustDialogAccepted=True, hasCompletedProjectOnboarding=True)
    (home / ".claude").mkdir(exist_ok=True)
    (home / ".claude.json").write_text(json.dumps(dict(hasCompletedOnboarding=True, theme="dark", projects=trust,
                                                       customApiKeyResponses=dict(approved=[KEY[-20:]], rejected=[]))))
    (home / ".claude/settings.json").write_text(json.dumps(dict(env=dict(
        ANTHROPIC_BASE_URL=f"http://127.0.0.1:{srv.server_port}", ANTHROPIC_API_KEY=KEY, DISABLE_AUTOUPDATER="1",
        CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")), indent=2))
    return srv
