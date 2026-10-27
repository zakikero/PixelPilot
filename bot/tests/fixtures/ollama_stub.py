"""Deterministic HTTP fixture for testing speech plumbing when Ollama cannot infer.

Run separately: uv run tests/fixtures/ollama_stub.py
Then: OLLAMA_BASE_URL=http://127.0.0.1:17861/v1 uv run verify_runtime.py --ollama-model fixture --profile compact
This server does not run a language model. Never use it as a production backend.
"""

import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path == "/v1/models" else 404)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"data": [{"id": "fixture"}]}).encode())

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        user_text = " ".join(
            message["content"] for message in request["messages"] if message["role"] == "user"
        )
        if (
            self.path != "/v1/chat/completions"
            or request["model"] != "fixture"
            or request["max_tokens"] != 160
            or "pacman" not in re.sub(r"\W", "", user_text.lower())
        ):
            self.send_error(
                400, "Replay must include the complete Pac-Man question and token limit"
            )
            return
        print(json.dumps({"recognized_question": user_text}), flush=True)
        chunk = {
            "id": "fixture",
            "object": "chat.completion.chunk",
            "created": 1,
            "model": "fixture",
            "choices": [
                {
                    "index": 0,
                    "delta": {"content": "Ready, player one. Watch the ghosts!"},
                    "finish_reason": None,
                }
            ],
        }
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode())


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 17861), Handler).serve_forever()
