import asyncio
from datetime import UTC, datetime

import httpx
import pytest
from azure.core.exceptions import ClientAuthenticationError
from azure.cosmos.exceptions import CosmosHttpResponseError, CosmosResourceNotFoundError
from fastapi.testclient import TestClient

from features import sessions
from clients.cosmos import CosmosSessions
from clients.insights import InsightsError
from server import create_app

SESSION = "83467651-1467-4060-9eef-1c356cb7a2f0"
HOST = "agent.test"
HEADER = "Datos que devolvieron las tools en ese turno; si todavía sirven, úsalos sin volver a pedirlos:"


def span(time, kind="chat.turn", ok=True, intent="product_question", blocked="", tools="", decision="", op="a" * 32, **extra):
    return {"timestamp": f"2026-12-10T02:{time}:00.000000Z", "span": kind, "duration_ms": 1000, "ok": ok, "intent": intent,
            "tokens_in": 100, "tokens_out": 20, "llm_calls": 1, "tools": tools, "citations": 0, "blocked": blocked,
            "pending_action": "", "decision": decision, "error": "", "operation_Id": op, **extra}


def memory(*lines):
    return {"role": "system", "content": "\n".join([HEADER, *lines])}


# ---------- ventana de tiempo ----------

def test_a_window_becomes_a_utc_interval():
    assert sessions.parse_window("2026-12-10T08:00:00Z", "2026-12-10T09:30:15Z") == "2026-12-10T08:00:00Z/2026-12-10T09:30:15Z"


def test_offsets_are_converted_and_naive_dates_are_taken_as_utc():
    assert sessions.parse_window("2026-12-10T03:00:00-05:00", "2026-12-10T09:00:00") == "2026-12-10T08:00:00Z/2026-12-10T09:00:00Z"


@pytest.mark.parametrize("start,end", [
    ("2026-12-10T09:00:00Z", "2026-12-10T08:00:00Z"),  # al revés
    ("2026-12-10T09:00:00Z", "2026-12-10T09:00:00Z"),  # vacío
    ("2026-01-01T00:00:00Z", "2026-12-10T00:00:00Z"),  # más de 90 días
    ("ayer", "hoy"), ("", "2026-12-10T09:00:00Z"), ('2026-12-10T08:00:00Z"| take 1', "2026-12-10T09:00:00Z"),
])
def test_invalid_windows_are_rejected(start, end):
    with pytest.raises(ValueError):
        sessions.parse_window(start, end)


# ---------- lista ----------

class ListInsights:
    def __init__(self, rows):
        self.rows, self.queries = rows, []

    async def query(self, kql, timespan):
        self.queries.append((kql, timespan))
        return [dict(row) for row in self.rows]


def row(session, errors=0, blocked=0, actions_asked=0, decisions=0, intents='["greeting",""]'):
    return {"session_Id": session, "started": "2026-12-10T02:00:00Z", "last_activity": "2026-12-10T02:05:00Z", "turns": 2,
            "decisions": decisions, "errors": errors, "blocked": blocked, "actions_asked": actions_asked,
            "tokens_in": 10, "tokens_out": 5, "total_ms": 3000, "intents": intents}


def test_the_list_parses_intents_and_flags_sessions_with_problems():
    insights = ListInsights([row("aaaa1111"), row("bbbb2222", errors=1), row("cccc3333", actions_asked=1), row("dddd4444", actions_asked=1, decisions=1)])
    rows = asyncio.run(sessions.list_sessions(insights, HOST, "P1D"))
    by_id = {r["session_Id"]: r for r in rows}
    assert by_id["aaaa1111"]["intents"] == ["greeting"]  # make_set llega como texto JSON y se descartan los vacíos
    assert [r["has_problems"] for r in rows] == [False, True, True, False]
    assert by_id["cccc3333"]["pending"] is True and by_id["dddd4444"]["pending"] is False


def test_the_list_filters_by_text_and_by_problems():
    insights = ListInsights([row("aaaa1111"), row("bbbb2222", errors=1)])
    assert [r["session_Id"] for r in asyncio.run(sessions.list_sessions(insights, HOST, "P1D", search="BBBB"))] == ["bbbb2222"]
    assert [r["session_Id"] for r in asyncio.run(sessions.list_sessions(insights, HOST, "P1D", problems=True))] == ["bbbb2222"]


def test_the_list_is_limited_to_the_deployed_agent():
    insights = ListInsights([])
    asyncio.run(sessions.list_sessions(insights, HOST, "P1D"))
    assert f'url has "{HOST}"' in insights.queries[0][0]
    with pytest.raises(ValueError):
        asyncio.run(sessions.list_sessions(insights, 'x" | take 1 //', "P1D"))


# ---------- memoria de tools ----------

def test_tool_memory_is_parsed_with_multiline_content():
    text = "\n".join([HEADER,
                      '- get_credit_profile({"customer_id": "CUS-1003"}) → ok: {"max": 10000,\n "band": "C"}',
                      '- submit_loan_application({"amount": 8000}) → pending_approval: {"status": "pendiente"}'])
    tools = sessions.parse_tool_memory(text)
    assert [(t["name"], t["status"]) for t in tools] == [("get_credit_profile", "ok"), ("submit_loan_application", "pending_approval")]
    assert tools[0]["arguments"] == {"customer_id": "CUS-1003"} and '"band": "C"' in tools[0]["content"]


def test_unparseable_memory_lines_are_dropped():
    assert sessions.parse_tool_memory(f"{HEADER}\n- esto no es una tool") == []


# ---------- unir telemetría y texto ----------

def test_a_normal_conversation_pairs_each_turn_with_its_text():
    spans = [span("00", op="1" * 32), span("01", intent="data_query", tools="get_credit_profile:ok", op="2" * 32)]
    messages = [{"role": "user", "content": "hola"}, {"role": "assistant", "content": "buenas"},
                {"role": "user", "content": "mi perfil"},
                memory('- get_credit_profile({"customer_id": "CUS-1002"}) → ok: {"max": 80000}'),
                {"role": "assistant", "content": "tu máximo es 80000"}]
    result = sessions.build_conversation(spans, messages, None)
    assert result["aligned"] is True
    first, second = result["events"]
    assert (first["user"], first["answer"], first["operation_id"]) == ("hola", "buenas", "1" * 32)
    assert second["tools"][0]["name"] == "get_credit_profile" and second["answer"] == "tu máximo es 80000"
    assert second["tool_statuses"] == ["get_credit_profile:ok"]


def test_a_turn_blocked_at_the_input_has_no_text_and_does_not_shift_the_rest():
    spans = [span("00"), span("01", intent="out_of_scope", blocked="input", op="b" * 32), span("02", op="c" * 32)]
    messages = [{"role": "user", "content": "uno"}, {"role": "assistant", "content": "r1"},
                {"role": "user", "content": "tres"}, {"role": "assistant", "content": "r3"}]
    result = sessions.build_conversation(spans, messages, None)
    assert result["aligned"] is True
    assert [e["user"] for e in result["events"]] == ["uno", None, "tres"]
    assert result["events"][1]["text_missing"] is True and result["events"][1]["blocked"] == "input"


def test_a_turn_blocked_at_the_output_keeps_its_text():
    spans = [span("00", blocked="output")]
    messages = [{"role": "user", "content": "pregunta"}, {"role": "assistant", "content": "No puedo ayudarte con eso."}]
    event = sessions.build_conversation(spans, messages, None)["events"][0]
    assert event["user"] == "pregunta" and event["blocked"] == "output"


def test_an_advisor_decision_takes_the_memory_and_answer_block_without_a_user_message():
    spans = [span("00", tools="submit_loan_application:pending_approval"), span("01", kind="chat.decision", decision="approve", op="d" * 32)]
    messages = [{"role": "user", "content": "registra"},
                memory('- submit_loan_application({"amount": 8000}) → pending_approval: {}'),
                {"role": "assistant", "content": "quedó pendiente"},
                memory('- submit_loan_application({"amount": 8000}) → ok: {"id": "LOA-9001"}'),
                {"role": "assistant", "content": "registrada LOA-9001"}]
    result = sessions.build_conversation(spans, messages, None)
    assert result["aligned"] is True
    decision = result["events"][1]
    assert decision["type"] == "decision" and decision["decision"] == "approve" and decision["answer"] == "registrada LOA-9001"
    assert decision["tools"][0]["status"] == "ok" and decision["user"] is None


def test_a_failed_decision_consumes_no_text():
    spans = [span("00"), span("01", kind="chat.decision", ok=False, intent="")]
    messages = [{"role": "user", "content": "hola"}, {"role": "assistant", "content": "buenas"}]
    result = sessions.build_conversation(spans, messages, None)
    assert result["aligned"] is True and result["events"][1]["text_missing"] is True


def test_more_messages_than_turns_is_not_aligned_and_returns_the_plain_messages():
    spans = [span("00")]
    messages = [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"},
                {"role": "user", "content": "c"}, memory("- x({}) → ok: 1"), {"role": "assistant", "content": "d"}]
    result = sessions.build_conversation(spans, messages, None)
    assert result["aligned"] is False
    assert [m["role"] for m in result["messages"]] == ["user", "assistant", "user", "assistant"]  # sin los system
    assert result["events"][0]["text_missing"] is True


def test_a_turn_that_needs_a_block_when_none_is_left_is_not_aligned():
    result = sessions.build_conversation([span("00"), span("01")], [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}], None)
    assert result["aligned"] is False


def test_without_a_cosmos_document_only_the_telemetry_is_returned():
    result = sessions.build_conversation([span("00")], None, None)
    assert result["aligned"] is True and result["events"][0]["text_missing"] is True


# ---------- Cosmos ----------

class FakeContainer:
    def __init__(self, error=None, document=None):
        self.error, self.document = error, document

    def read_item(self, item, partition_key):
        if self.error:
            raise self.error
        return self.document


def cosmos_error(status):
    error = CosmosHttpResponseError(status_code=status, message="x")
    error.status_code = status
    return error


def test_cosmos_returns_the_document_and_none_when_it_does_not_exist():
    assert asyncio.run(CosmosSessions(FakeContainer(document={"id": SESSION, "messages": []})).read(SESSION)) == {"id": SESSION, "messages": []}
    assert asyncio.run(CosmosSessions(FakeContainer(error=CosmosResourceNotFoundError(message="no"))).read(SESSION)) is None


def test_cosmos_forbidden_says_which_role_is_missing():
    with pytest.raises(InsightsError) as error:
        asyncio.run(CosmosSessions(FakeContainer(error=cosmos_error(403))).read(SESSION))
    assert error.value.status == 403 and error.value.source == "cosmos" and "Data Reader" in error.value.detail


def test_cosmos_without_az_login_says_so():
    with pytest.raises(InsightsError) as error:
        asyncio.run(CosmosSessions(FakeContainer(error=ClientAuthenticationError("sin sesión"))).read(SESSION))
    assert error.value.status == 401 and "az login" in error.value.detail


# ---------- rutas ----------

class FakeHistory:
    def __init__(self, document=None, error=None):
        self.document, self.error, self.reads = document, error, []

    async def read(self, session_id):
        self.reads.append(session_id)
        if self.error:
            raise self.error
        return self.document


def client(insights, history=None):
    app = create_app("http://agent.test", None, httpx.MockTransport(lambda r: httpx.Response(200, json={})), False, insights, history or FakeHistory())
    return TestClient(app)


def test_the_list_route_uses_the_range_or_the_exact_window():
    insights = ListInsights([row("aaaa1111")])
    with client(insights) as http:
        assert http.get("/api/sessions?range=7d").json()["timespan"] == "P7D"
        body = http.get("/api/sessions", params={"start": "2026-12-10T08:00:00Z", "end": "2026-12-10T09:00:00Z"}).json()
    assert body["timespan"] == "2026-12-10T08:00:00Z/2026-12-10T09:00:00Z" and body["sessions"][0]["session_Id"] == "aaaa1111"


@pytest.mark.parametrize("params", [{"range": "2h"}, {"start": "ayer", "end": "hoy"}, {"start": "2026-12-10T09:00:00Z"}])
def test_the_list_route_rejects_bad_ranges_and_windows_without_querying(params):
    insights = ListInsights([])
    with client(insights) as http:
        assert http.get("/api/sessions", params=params).status_code == 422
    assert insights.queries == []


@pytest.mark.parametrize("bad", ["abc", SESSION.upper(), SESSION + "0", 'x" | take 1 //'])
def test_a_session_id_that_is_not_a_lowercase_uuid_is_never_queried(bad):
    insights, history = ListInsights([]), FakeHistory()
    with client(insights, history) as http:
        assert http.get(f"/api/sessions/{bad}").status_code in (404, 422)
    assert insights.queries == [] and history.reads == []


def test_the_detail_route_joins_both_sources():
    insights = ListInsights([span("00")])
    history = FakeHistory({"id": SESSION, "messages": [{"role": "user", "content": "hola"}, {"role": "assistant", "content": "buenas"}], "pending": None})
    with client(insights, history) as http:
        body = http.get(f"/api/sessions/{SESSION}").json()
    assert body["has_text"] is True and body["events"][0]["user"] == "hola" and history.reads == [SESSION]
    assert SESSION in insights.queries[0][0]


def test_the_detail_route_without_a_document_still_returns_the_telemetry():
    with client(ListInsights([span("00")]), FakeHistory(None)) as http:
        body = http.get(f"/api/sessions/{SESSION}").json()
    assert body["has_text"] is False and body["events"][0]["text_missing"] is True


def test_a_cosmos_failure_is_reported_with_its_source():
    with client(ListInsights([span("00")]), FakeHistory(error=InsightsError(403, "falta el rol", "cosmos"))) as http:
        reply = http.get(f"/api/sessions/{SESSION}")
    assert reply.status_code == 403 and reply.json() == {"error": "cosmos", "detail": "falta el rol"}
