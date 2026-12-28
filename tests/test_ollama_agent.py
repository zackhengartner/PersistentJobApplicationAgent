import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from job_agent.agents import AgentContext, AgentField, MapDecision, validate_decision
from job_agent.ollama_agent import OllamaAgent, OllamaSettings


@pytest.fixture
def local_server():
    requests = []
    models = [{"name": "qwen3:4b", "size": 2_500_000_000, "digest": "test-digest", "details": {"format": "gguf"}}]

    class Handler(BaseHTTPRequestHandler):
        def send_json(self, payload):
            body = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            requests.append((self.path, None))
            if self.path == "/api/tags":
                self.send_json({"models": models})
            elif self.path == "/api/ps":
                self.send_json({"models": [{"name": "qwen3:4b", "size_vram": 2_000_000_000}]})
            else:
                self.send_error(404)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((self.path, body))
            context = json.loads(body["messages"][-1]["content"])
            proposal = {"schema_version": 1, "observation_id": context["observation_id"], "tool_name": "map_fields",
                        "arguments": {"bindings": [{"field_id": "f_1", "profile_key": "personal.first_name"}]}}
            self.send_json({"done": True, "done_reason": "stop", "message": {"content": json.dumps(proposal)},
                            "total_duration": 1000, "prompt_eval_count": 15, "eval_count": 10})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port, requests, models
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_ollama_provider_structured_loopback_request_and_metrics(local_server):
    port, requests, _ = local_server
    provider = OllamaAgent(OllamaSettings(model="qwen3:4b", port=port))
    context = AgentContext(fields=[AgentField(field_id="f_1", label="Given name", kind="text", required=True,
                                              candidate_fact_keys=["personal.first_name"])])
    decision = validate_decision(provider.decide(context), context)
    assert isinstance(decision, MapDecision)
    assert provider.last_metrics["eval_count"] == 10
    assert provider.running_vram_bytes() == 2_000_000_000
    assert [path for path, _ in requests] == ["/api/tags", "/api/chat", "/api/ps"]
    body = requests[1][1]
    assert body["format"] and body["stream"] is False
    assert body["options"]["num_ctx"] == 4096
    assert "Alex" not in json.dumps(body)
    assert "tools" not in body


def test_ollama_refuses_cloud_or_uninstalled_model(local_server):
    port, requests, models = local_server
    with pytest.raises(ValueError, match="locally installed"):
        OllamaSettings(model="model:cloud", port=port)
    models[0]["remote_model"] = "remote"
    provider = OllamaAgent(OllamaSettings(model="qwen3:4b", port=port))
    with pytest.raises(ValueError, match="not an installed local"):
        provider.decide(AgentContext(fields=[]))
    assert requests == [("/api/tags", None)]
