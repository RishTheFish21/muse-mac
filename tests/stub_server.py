# SPDX-License-Identifier: Apache-2.0
"""One tiny localhost service for testing the launcher without any weights."""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys


def arg(flag):
    return sys.argv[sys.argv.index(flag) + 1]


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, data=b"", mime="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def authorized(self):
        if self.headers.get("Authorization") != "Bearer " + self.server.key:
            self.reply(401)
            return False
        return True

    def do_GET(self):
        if not self.authorized():
            return
        if self.path != "/props":
            return self.reply(404)
        self.reply(200, json.dumps({
            "model_path": arg("--model"),
            "total_slots": int(arg("--parallel")),
            "endpoint_metrics": "--metrics" in sys.argv,
            "default_generation_settings": {"n_ctx": int(arg("--ctx-size"))},
        }).encode())

    def do_POST(self):
        if not self.authorized():
            return
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path != "/v1/chat/completions" or not data["stream"]:
            return self.reply(400)
        word = data["messages"][-1]["content"]
        if word == "full":
            return self.reply(400)
        timing = {"predicted_n": 3, "prompt_ms": 0.4, "predicted_ms": 0.9}
        if "--spec-type" in sys.argv:
            timing.update(draft_n=4, draft_n_accepted=2)
        events = [
            {"choices": [{"delta": {"reasoning_content": "Hidden."}}]},
            {"choices": [{"delta": {"content": "Answer."}}]},
            {"choices": [{"finish_reason": "length" if word == "short" else "stop"}],
             "timings": timing, "usage": {"completion_tokens": 3, "prompt_tokens": 8}},
        ]
        body = "".join("data: " + json.dumps(v) + "\n\n" for v in events)
        self.reply(200, (body+"data: [DONE]\n\n").encode(), "text/event-stream")


if __name__ == "__main__":
    if "--version" in sys.argv:
        print("version 0.9.0")
    else:
        assert arg("--host") == "127.0.0.1" and "--offline" in sys.argv
        assert os.environ["HF_HUB_OFFLINE"] == "1"
        path = Path(arg("--api-key-file"))
        assert not path.stat().st_mode & 0o077
        with ThreadingHTTPServer((arg("--host"), int(arg("--port"))), Stub) as server:
            server.key = path.read_text().strip()
            server.serve_forever()
