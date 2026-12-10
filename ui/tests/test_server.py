import httpx
import pytest
from azure.core.exceptions import ClientAuthenticationError
from fastapi.testclient import TestClient

from server import create_app

SSE = b'event: start\ndata: {"session_id": "s1"}\n\nevent: delta\ndata: {"text": "Hola"}\n\nevent: end\ndata: {}\n\n'


def make_client(handler, token_provider=lambda: "tok-123", authenticated=True):
    app = create_app("http://agent.test", token_provider, httpx.MockTransport(handler), authenticated)
    return TestClient(app)


def test_health_reports_the_agent_and_sends_the_token():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"status": "ok"})

    with make_client(handler) as client:
        reply = client.get("/api/health")
    assert reply.json() == {"status": "ok", "agent_url": "http://agent.test"}
    assert seen["auth"] == "Bearer tok-123"


def test_without_a_token_provider_no_authorization_header_is_sent():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"status": "ok"})

    with make_client(handler, authenticated=False) as client:
        client.get("/api/health")
    assert seen["auth"] is None


def test_stream_forwards_the_events_untouched():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/chat/stream"
        assert request.content == b'{"message":"hola"}'
        return httpx.Response(200, stream=httpx.ByteStream(SSE), headers={"content-type": "text/event-stream"})  # como una respuesta de red: se lee una vez

    with make_client(handler) as client:
        reply = client.post("/api/chat/stream", content='{"message":"hola"}')
    assert reply.headers["content-type"].startswith("text/event-stream")
    assert reply.content == SSE


def test_stream_that_fails_before_starting_keeps_the_agents_status_and_body():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, json={"error": "upstream", "detail": "Foundry no responde"})

    with make_client(handler) as client:
        reply = client.post("/api/chat/stream", content='{"message":"hola"}')
    assert reply.status_code == 502
    assert reply.json() == {"error": "upstream", "detail": "Foundry no responde"}


def test_actions_forwards_the_decision_and_the_404():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/chat/actions"
        return httpx.Response(404, json={"error": "not_found", "detail": "no hay una acción pendiente x"})

    with make_client(handler) as client:
        reply = client.post("/api/advisor/actions", content='{"session_id":"s","action_id":"x","decision":"approve"}')
    assert reply.status_code == 404
    assert reply.json()["error"] == "not_found"


def test_a_401_from_azure_without_body_explains_what_to_do():
    with make_client(lambda request: httpx.Response(401)) as client:
        reply = client.post("/api/chat/stream", content='{"message":"hola"}')
    assert reply.status_code == 401
    assert "az login" in reply.json()["detail"]


def test_an_unreachable_agent_is_a_502_with_json():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("sin red")

    with make_client(handler) as client:
        reply = client.get("/api/health")
    assert reply.status_code == 502
    assert reply.json()["error"] == "upstream"


def test_a_failed_token_is_a_401_that_says_to_run_az_login():
    def no_token() -> str:
        raise ClientAuthenticationError("sin sesión")

    with make_client(lambda request: httpx.Response(200, json={}), token_provider=no_token) as client:
        reply = client.get("/api/health")
    assert reply.status_code == 401
    assert "az login" in reply.json()["detail"]


@pytest.mark.parametrize("path", ["/api/chat/stream", "/api/advisor/actions"])
def test_posts_only(path):
    with make_client(lambda request: httpx.Response(200, json={})) as client:
        assert client.get(path).status_code in (404, 405)
