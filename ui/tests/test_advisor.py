import asyncio
from datetime import UTC, datetime

import httpx
import pytest
from azure.cosmos.exceptions import CosmosHttpResponseError
from fastapi.testclient import TestClient

from features import advisor
from clients.cosmos import CosmosSessions
from clients.insights import InsightsError
from server import create_app

SESSION = "83467651-1467-4060-9eef-1c356cb7a2f0"
HEADER = "Datos que devolvieron las tools en ese turno; si todavía sirven, úsalos sin volver a pedirlos:"
NOW = datetime(2026, 12, 10, 3, 0, 0, tzinfo=UTC)
TS = int(datetime(2026, 12, 10, 2, 55, 0, tzinfo=UTC).timestamp())


def row(amount=30000, customer="CUS-1002", recent=None, session=SESSION):
    profile = ('- get_credit_profile({"customer_id": "%s"}) → ok: {"customer_id": "%s", "score_band": "A", '
               '"max_loan_amount": 80000.0, "active_loans": 1, "debt_to_income": 0.27}' % (customer, customer))
    return {"id": session, "_ts": TS,
            "pending": {"id": "call-1", "name": "submit_loan_application",
                        "arguments": {"customer_id": customer, "product": "personal", "amount": amount, "term_months": 36}},
            "recent": recent if recent is not None else [
                {"role": "user", "content": "Soy CUS-1002, registra una solicitud personal de 30000 a 36 meses. Confirmo."},
                {"role": "system", "content": f"{HEADER}\n{profile}"},
                {"role": "assistant", "content": "Quedó pendiente de revisión por un asesor."}]}


def test_a_pending_action_shows_who_asks_what_and_with_which_profile():
    [action] = advisor.build_pending([row()], NOW)
    assert (action["customer_id"], action["product"], action["amount"], action["term_months"]) == ("CUS-1002", "personal", 30000.0, 36)
    assert action["action_id"] == "call-1" and action["session_id"] == SESSION
    assert action["profile"]["score_band"] == "A" and action["profile"]["max_loan_amount"] == 80000.0
    assert action["exceeds_max"] is False
    assert action["waiting_seconds"] == 300 and action["requested_at"] == "2026-12-10T02:55:00+00:00"
    assert action["last_customer_message"].startswith("Soy CUS-1002") and action["last_agent_message"].startswith("Quedó pendiente")


def test_an_amount_over_the_preapproved_maximum_is_flagged():
    [action] = advisor.build_pending([row(amount=95000)], NOW)
    assert action["exceeds_max"] is True


def test_the_profile_of_another_customer_is_not_used():
    [action] = advisor.build_pending([row(customer="CUS-1001", recent=row()["recent"])], NOW)
    assert action["profile"] is None and action["exceeds_max"] is False  # sin perfil no se puede afirmar nada


def test_without_recent_messages_the_action_still_shows_up():
    [action] = advisor.build_pending([row(recent=[])], NOW)
    assert action["profile"] is None and action["last_customer_message"] is None and action["customer_id"] == "CUS-1002"


class FakePending:
    def __init__(self, rows=None, error=None):
        self.rows, self.error = rows or [], error

    async def pending_actions(self, limit=100):
        if self.error:
            raise self.error
        return self.rows

    async def read(self, session_id):
        return None


class FakeDirectory:
    """El directorio de clientes de las pruebas: nunca sale a la red (el real consulta el MCP)."""

    def __init__(self, profiles=None):
        self.profiles_by_id, self.asked = profiles or {}, []

    async def profiles(self, customer_ids):
        self.asked.append(set(customer_ids))
        return {cid: self.profiles_by_id[cid] for cid in customer_ids if cid in self.profiles_by_id}


def client(history, handler=None, directory=None):
    transport = httpx.MockTransport(handler or (lambda request: httpx.Response(200, json={})))
    return TestClient(create_app("http://agent.test", None, transport, False, _NoInsights(), history, directory or FakeDirectory()))


class _NoInsights:
    async def query(self, kql, timespan):
        return []


def test_the_pending_route_lists_the_actions_of_every_session():
    with client(FakePending([row(), row(session="11111111-1111-1111-1111-111111111111", customer="CUS-1003")])) as http:
        body = http.get("/api/advisor/pending").json()
    assert body["count"] == 2 and [a["customer_id"] for a in body["actions"]] == ["CUS-1002", "CUS-1003"]


def test_a_cosmos_failure_in_the_list_is_reported():
    with client(FakePending(error=InsightsError(403, "falta el rol", "cosmos"))) as http:
        reply = http.get("/api/advisor/pending")
    assert reply.status_code == 403 and reply.json()["error"] == "cosmos"


def test_the_advisor_decision_is_forwarded_to_the_agent_and_its_answer_returned():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"], seen["body"] = request.url.path, request.content
        return httpx.Response(200, json={"intent": "sensitive_action", "answer": "registrada LOA-9001", "tools": []})

    body = '{"session_id":"%s","action_id":"call-1","decision":"approve"}' % SESSION
    with client(FakePending(), handler) as http:
        reply = http.post("/api/advisor/actions", content=body)
    assert reply.json()["answer"] == "registrada LOA-9001"
    assert seen == {"path": "/chat/actions", "body": body.encode()}


def test_a_decision_the_agent_does_not_recognise_comes_back_as_its_404():
    with client(FakePending(), lambda r: httpx.Response(404, json={"error": "not_found", "detail": "no hay una acción pendiente"})) as http:
        reply = http.post("/api/advisor/actions", content="{}")
    assert reply.status_code == 404 and reply.json()["error"] == "not_found"


def test_the_chat_has_no_route_to_decide_actions():
    with client(FakePending()) as http:
        assert http.post("/api/chat/actions", content="{}").status_code in (404, 405)


# ---------- Cosmos ----------

class QueryContainer:
    def __init__(self, rows=None, error=None):
        self.rows, self.error, self.calls = rows or [], error, []

    def query_items(self, query, parameters=None, enable_cross_partition_query=None):
        self.calls.append((query, parameters, enable_cross_partition_query))
        if self.error:
            raise self.error
        return iter(self.rows)


def test_cosmos_pending_query_only_asks_for_sessions_with_a_pending_action():
    container = QueryContainer([row()])
    rows = asyncio.run(CosmosSessions(container).pending_actions(25))
    query, parameters, cross = container.calls[0]
    assert rows == [row()] and cross is True
    assert "NOT IS_NULL(c.pending)" in query and parameters == [{"name": "@limit", "value": 25}]


def test_cosmos_pending_forbidden_says_which_role_is_missing():
    error = CosmosHttpResponseError(status_code=403, message="x")
    error.status_code = 403
    with pytest.raises(InsightsError) as raised:
        asyncio.run(CosmosSessions(QueryContainer(error=error)).pending_actions())
    assert raised.value.status == 403 and "Data Reader" in raised.value.detail


# ---------- perfil del cliente ----------

def found(customer="CUS-1002", maximum=80000.0, error=None, credit=True):
    return {"customer_id": customer, "ficha": {"full_name": "Mateo Huamán Torres", "document": "****7350", "email": "m@correo.demo",
                                                "phone": "+51 900 100 102", "segment": "personal"}, "ficha_source": "ejemplo",
            "credit": {"customer_id": customer, "score_band": "B", "max_loan_amount": maximum, "active_loans": 2, "debt_to_income": 0.41} if credit else None,
            "credit_error": error}


def test_the_live_profile_replaces_the_one_from_the_conversation_and_recomputes_the_alert():
    actions = advisor.build_pending([row(amount=30000)], NOW)  # la conversación decía máximo S/ 80 000
    advisor.attach_customers(actions, {"CUS-1002": found(maximum=20000.0)})  # en el MCP ahora es S/ 20 000
    [action] = actions
    assert action["profile_source"] == "mcp" and action["profile"]["max_loan_amount"] == 20000.0
    assert action["exceeds_max"] is True and action["customer"]["ficha"]["full_name"] == "Mateo Huamán Torres"
    assert action["customer"]["ficha_source"] == "ejemplo"


def test_when_the_mcp_fails_the_conversation_profile_is_kept_and_the_error_is_reported():
    actions = advisor.build_pending([row()], NOW)
    advisor.attach_customers(actions, {"CUS-1002": found(credit=False, error="No se pudo consultar el MCP: timeout")})
    [action] = actions
    assert action["profile_source"] == "conversación" and action["profile"]["max_loan_amount"] == 80000.0
    assert "timeout" in action["customer"]["credit_error"]


def test_the_pending_route_adds_the_customer_and_asks_once_per_customer():
    directory = FakeDirectory({"CUS-1002": found(), "CUS-1003": found("CUS-1003")})
    rows = [row(), row(session="11111111-1111-1111-1111-111111111111"), row(session="22222222-2222-2222-2222-222222222222", customer="CUS-1003")]
    with client(FakePending(rows), directory=directory) as http:
        body = http.get("/api/advisor/pending").json()
    assert directory.asked == [{"CUS-1002", "CUS-1003"}]
    assert all(action["customer"]["ficha"] for action in body["actions"])


def test_the_list_works_when_the_directory_knows_nobody():
    with client(FakePending([row()])) as http:
        action = http.get("/api/advisor/pending").json()["actions"][0]
    assert action["customer"] is None and action["profile_source"] == "conversación"
