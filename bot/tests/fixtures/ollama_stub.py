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
        if self.path == "/api/generate":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"done": true}')
            return
        user_text = next(
            (
                message["content"]
                for message in reversed(request["messages"])
                if message["role"] == "user"
            ),
            "",
        )
        instructions = " ".join(
            message.get("content", "") or ""
            for message in request["messages"]
            if message["role"] in {"system", "developer"}
        )
        french = "SESSION RESPONSE LANGUAGE: French (fr)." in instructions
        # Check that the question made it through STT without making a routing
        # fixture depend on perfect recognition of an English title in French.
        question_words = ("comment", "tire") if french else ("aim", "fire")
        language_request = bool(re.match(r"^(?:Speak English|Parle français)\b", user_text))
        print(json.dumps({"recognized_question": user_text, "french": french}), flush=True)
        if (
            self.path != "/v1/chat/completions"
            or request["model"] != "fixture"
            or (
                not all(word in user_text.lower() for word in question_words)
                and not language_request
            )
        ):
            self.send_error(400, "Replay must include the Sea Wolf Hunt question and fixture model")
            return
        reply = (
            "Dans Sea Wolf Hunt, tu vises avec les manettes. Tire au harpon avec la gâchette droite."
            if french
            else "In Sea Wolf Hunt, aim with the controllers. Fire the harpoon with the right trigger."
        )
        if language_request:
            # Intentionally omit a tool call: verify the production action-rescue path.
            reply = "D'accord." if french else "Okay."
        chunk = {
            "id": "fixture",
            "object": "chat.completion.chunk",
            "created": 1,
            "model": "fixture",
            "choices": [
                {
                    "index": 0,
                    "delta": {"content": reply},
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
