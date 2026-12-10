import asyncio
import json

import httpx
import pytest
from azure.core.exceptions import ClientAuthenticationError
from fastapi.testclient import TestClient

from features import dashboard
from clients.insights import API_URL, AppInsights, InsightsError
from server import create_app

TRACE_ID = "0fb42773c703be115468e0f039080020"


class FakeInsights:
    """Guarda cada consulta que recibe y contesta según la tabla que busca."""

    def __init__(self) -> None:
        self.queries: list[tuple[str, str]] = []

    async def query(self, kql: str, timespan: str) -> list[dict]:
        self.queries.append((kql, timespan))
        if kql.lstrip().startswith("union dependencies, requests"):
            return [{"name": "chat.turn", "attributes": '{"_MS.ResourceAttributeId":"x","agent.intent":"greeting"}'}]
        if "summarize turns = count(), decisions" in kql:
            return [{"turns": 3, "errors": 1}]
        return [{"fila": 1}]


def client_with(insights) -> TestClient:
    app = create_app("http://agent.test", None, httpx.MockTransport(lambda r: httpx.Response(200, json={})), False, insights)
    return TestClient(app)


def test_dashboard_runs_every_panel_with_the_range_timespan_and_bin():
    fake = FakeInsights()
    with client_with(fake) as client:
        reply = client.get("/api/dashboard?range=7d")
    body = reply.json()
    assert reply.status_code == 200
    assert body["range"] == "7d" and body["bin"] == "6h" and body["host"] == "agent.test"
    assert body["kpis"] == {"turns": 3, "errors": 1}  # una sola fila: el panel recibe un objeto, no una lista
    assert {"series", "by_intent", "time_breakdown", "tools", "guardrails", "http", "errors", "recent"} <= body.keys()
    assert len(fake.queries) == 9
    assert {timespan for _, timespan in fake.queries} == {"P7D"}
    assert any("bin(timestamp, 6h)" in kql for kql, _ in fake.queries)


def test_default_range_is_24_hours():
    fake = FakeInsights()
    with client_with(fake) as client:
        assert client.get("/api/dashboard").json()["range"] == "24h"
    assert {timespan for _, timespan in fake.queries} == {"P1D"}


@pytest.mark.parametrize("bad", ["2h", "24h; drop", "../x", ""])
def test_unknown_ranges_never_reach_app_insights(bad):
    fake = FakeInsights()
    with client_with(fake) as client:
        reply = client.get("/api/dashboard", params={"range": bad})
    assert reply.status_code == 422
    assert fake.queries == []


def test_trace_returns_the_spans_without_azure_internal_attributes():
    fake = FakeInsights()
    with client_with(fake) as client:
        reply = client.get(f"/api/dashboard/trace/{TRACE_ID}")
    assert reply.json() == [{"name": "chat.turn", "attributes": {"agent.intent": "greeting"}}]
    assert TRACE_ID in fake.queries[0][0]


@pytest.mark.parametrize("bad", ["abc", TRACE_ID.upper(), TRACE_ID + "0", 'x" | take 1 //', "0" * 31])
def test_a_trace_id_that_is_not_32_hex_chars_is_never_put_in_a_query(bad):
    fake = FakeInsights()
    with client_with(fake) as client:
        reply = client.get(f"/api/dashboard/trace/{bad}")
    assert reply.status_code in (404, 422)
    assert fake.queries == []


def test_a_forbidden_user_gets_a_message_that_says_which_role_is_missing():
    class Forbidden:
        async def query(self, kql, timespan):
            raise InsightsError(403, "Tu usuario no puede leer appi-team-04: pide el rol Monitoring Reader.")

    with client_with(Forbidden()) as client:
        reply = client.get("/api/dashboard")
    assert reply.status_code == 403
    assert reply.json()["error"] == "insights"
    assert "Monitoring Reader" in reply.json()["detail"]


def make_insights(handler, token=lambda: "tok-ai"):
    return AppInsights("app-1", token, httpx.MockTransport(handler))


def test_the_client_posts_the_query_with_the_token_and_returns_rows_as_dicts():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"], seen["auth"], seen["body"] = str(request.url), request.headers["authorization"], json.loads(request.content)
        return httpx.Response(200, json={"tables": [{"columns": [{"name": "a"}, {"name": "b"}], "rows": [[1, "x"], [2, "y"]]}]})

    rows = asyncio.run(make_insights(handler).query("print 1", "P1D"))
    assert rows == [{"a": 1, "b": "x"}, {"a": 2, "b": "y"}]
    assert seen["url"] == f"{API_URL}/v1/apps/app-1/query"
    assert seen["auth"] == "Bearer tok-ai"
    assert seen["body"] == {"query": "print 1", "timespan": "P1D"}


def test_a_403_from_the_api_explains_the_missing_role():
    with pytest.raises(InsightsError) as error:
        asyncio.run(make_insights(lambda r: httpx.Response(403)).query("print 1", "P1D"))
    assert error.value.status == 403 and "Monitoring Reader" in error.value.detail


def test_a_bad_query_keeps_the_service_message():
    reply = httpx.Response(400, json={"error": {"message": "The request had some invalid properties"}})
    with pytest.raises(InsightsError) as error:
        asyncio.run(make_insights(lambda r: reply).query("bad", "P1D"))
    assert "invalid properties" in error.value.detail


def test_without_az_login_the_error_says_so():
    def no_token() -> str:
        raise ClientAuthenticationError("sin sesión")

    with pytest.raises(InsightsError) as error:
        asyncio.run(make_insights(lambda r: httpx.Response(200), no_token).query("print 1", "P1D"))
    assert error.value.status == 401 and "az login" in error.value.detail


def test_every_panel_is_limited_to_requests_that_reached_the_deployed_agent():
    fake = FakeInsights()
    with client_with(fake) as client:
        client.get("/api/dashboard")
    for kql, _ in fake.queries:
        assert 'url has "agent.test"' in kql  # un turno local (127.0.0.1) no entra en ninguna consulta


@pytest.mark.parametrize("host", ['x" | take 1 //', "a b", "host;drop", ""])
def test_a_host_that_could_alter_the_query_is_rejected(host):
    with pytest.raises(ValueError):
        asyncio.run(dashboard.load_dashboard(FakeInsights(), "24h", host))
