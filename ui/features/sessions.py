"""Sesiones: la lista (Application Insights) y la conversación de una sesión (Cosmos DB + Application Insights).

Application Insights sabe cuándo pasó cada turno y cómo le fue (hora, duración, tokens, tools, bloqueo, operation_Id),
pero no guarda lo que se dijo. Cosmos guarda lo que se dijo, pero sin hora por mensaje. build_conversation los une por orden.
"""
import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from features.dashboard import HOST

TOOL_MEMORY_HEADER = "Datos que devolvieron las tools en ese turno"  # el mismo texto que escribe ChatService
SESSION_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
MAX_WINDOW = timedelta(days=90)  # la retención de appi-team-04
LIST_LIMIT = 200
TURN, DECISION = "turn", "decision"


class Insights(Protocol):
    async def query(self, kql: str, timespan: str) -> list[dict[str, Any]]: ...


class History(Protocol):
    async def read(self, session_id: str) -> dict[str, Any] | None: ...


# ---------- ventana de tiempo ----------

def parse_window(start: str, end: str, now: datetime | None = None) -> str:
    """Fecha y hora exactas (ISO 8601) → el `timespan` intervalo de la API. Lo que no se pueda leer se rechaza."""
    try:
        first, last = (_utc(value) for value in (start, end))
    except ValueError as error:
        raise ValueError("desde y hasta deben ser fechas ISO 8601, por ejemplo 2026-12-10T08:00:00Z") from error
    if first >= last:
        raise ValueError("desde debe ser anterior a hasta")
    if last - first > MAX_WINDOW:
        raise ValueError("el intervalo no puede pasar de 90 días")
    return f"{first:%Y-%m-%dT%H:%M:%SZ}/{last:%Y-%m-%dT%H:%M:%SZ}"


def _utc(text: str) -> datetime:
    moment = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).astimezone(UTC)


# ---------- lista de sesiones ----------

def _list_query(host: str) -> str:
    return f"""let deployed = requests | where url has "{host}" | distinct operation_Id;
dependencies
| where operation_Id in (deployed)
| where name in ("chat.turn", "chat.decision") and isnotempty(session_Id)
| extend intent = tostring(customDimensions["agent.intent"]),
         blocked = tostring(customDimensions["agent.blocked"]),
         asked = isnotempty(tostring(customDimensions["agent.pending_action"])),
         ok = tostring(success) == "True"
| summarize started = min(timestamp), last_activity = max(timestamp),
            turns = countif(name == "chat.turn"), decisions = countif(name == "chat.decision"),
            errors = countif(not(ok)), blocked = countif(blocked != ""), actions_asked = countif(asked),
            tokens_in = sum(toint(customDimensions["gen_ai.usage.input_tokens"])),
            tokens_out = sum(toint(customDimensions["gen_ai.usage.output_tokens"])),
            total_ms = sum(duration), intents = make_set(intent, 8) by session_Id
| order by started desc
| take {LIST_LIMIT}"""


async def list_sessions(insights: Insights, host: str, timespan: str, search: str = "", problems: bool = False) -> list[dict[str, Any]]:
    if not HOST.fullmatch(host):  # el host se interpola en la consulta: solo caracteres seguros
        raise ValueError(f"host inválido: {host}")
    rows = await insights.query(_list_query(host), timespan)
    for row in rows:
        row["intents"] = [intent for intent in _as_list(row.get("intents")) if intent]
        row["pending"] = row["actions_asked"] > row["decisions"]  # pidió más acciones de las que decidió el asesor
        row["has_problems"] = bool(row["errors"] or row["blocked"] or row["pending"])
    search = search.strip().lower()
    return [row for row in rows if search in row["session_Id"].lower() and (row["has_problems"] or not problems)]


def _as_list(value: Any) -> list[Any]:
    """make_set llega como texto JSON ("[\"a\",\"b\"]"), no como lista."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    return value if isinstance(value, list) else []


# ---------- una sesión ----------

def _turns_query(session_id: str) -> str:
    return f"""dependencies
| where session_Id == "{session_id}" and name in ("chat.turn", "chat.decision")
| project timestamp, span = name, duration_ms = duration, ok = tostring(success) == "True",
          intent = tostring(customDimensions["agent.intent"]),
          tokens_in = toint(customDimensions["gen_ai.usage.input_tokens"]),
          tokens_out = toint(customDimensions["gen_ai.usage.output_tokens"]),
          llm_calls = toint(customDimensions["agent.llm_calls"]),
          tools = tostring(customDimensions["agent.tools"]),
          citations = toint(customDimensions["agent.citations"]),
          blocked = tostring(customDimensions["agent.blocked"]),
          pending_action = tostring(customDimensions["agent.pending_action"]),
          decision = tostring(customDimensions["agent.decision"]),
          error = tostring(customDimensions["agent.error"]),
          operation_Id
| order by timestamp asc"""


async def load_session(insights: Insights, history: History, session_id: str) -> dict[str, Any]:
    if not SESSION_ID.fullmatch(session_id):
        raise ValueError("session_id debe ser un UUID en minúsculas")
    spans = await insights.query(_turns_query(session_id), "P90D")
    document = await history.read(session_id)
    return {"session_id": session_id, **build_conversation(spans, (document or {}).get("messages"), (document or {}).get("pending")),
            "has_text": document is not None}


def parse_tool_memory(text: str) -> list[dict[str, str]]:
    """El mensaje de memoria de tools → [{name, arguments, status, content}]. Lo que no coincide se descarta."""
    body = text.split(":", 1)[1] if ":" in text.split("\n", 1)[0] else text
    tools = []
    for entry in re.split(r"\n(?=- [A-Za-z_]\w*\()", body.strip()):
        match = re.fullmatch(r"- ([A-Za-z_]\w*)\((\{.*?\})\) → (\w+): (.*)", entry.strip(), flags=re.DOTALL)
        if not match:
            continue
        name, arguments, status, content = match.groups()
        try:
            arguments = json.loads(arguments)
        except ValueError:
            pass
        tools.append({"name": name, "arguments": arguments, "status": status, "content": content})
    return tools


def _blocks(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Los mensajes guardados → un bloque por turno (user, memoria de tools, assistant) o por decisión (memoria, assistant)."""
    blocks: list[dict[str, Any]] = []
    open_block: dict[str, Any] | None = None
    for message in messages:
        role, content = message.get("role"), str(message.get("content") or "")
        if role == "user":
            open_block = {"kind": TURN, "user": content, "tools": [], "answer": None}
            blocks.append(open_block)
        elif role == "system" and content.startswith(TOOL_MEMORY_HEADER):
            if open_block is None or open_block["answer"] is not None:  # sin turno abierto: es el resultado de una decisión
                open_block = {"kind": DECISION, "user": None, "tools": [], "answer": None}
                blocks.append(open_block)
            open_block["tools"] = parse_tool_memory(content)
        elif role == "assistant" and open_block is not None and open_block["answer"] is None:
            open_block["answer"] = content
    return blocks


def _consumes(span: dict[str, Any]) -> str | None:
    """Qué bloque de Cosmos corresponde a este span: el turno bloqueado en la entrada o fallido no guarda nada."""
    if not span["ok"]:
        return None
    if span["span"] == "chat.decision":
        return DECISION
    return None if span["blocked"] == "input" else TURN


def _event(span: dict[str, Any], block: dict[str, Any] | None) -> dict[str, Any]:
    event = {
        "type": DECISION if span["span"] == "chat.decision" else TURN,
        "timestamp": span["timestamp"], "operation_id": span["operation_Id"], "duration_ms": span["duration_ms"],
        "ok": span["ok"], "intent": span["intent"], "tokens_in": span["tokens_in"], "tokens_out": span["tokens_out"],
        "llm_calls": span["llm_calls"], "citations": span["citations"] or 0, "blocked": span["blocked"],
        "error": span["error"], "decision": span["decision"], "pending_action": span["pending_action"],
        "tool_statuses": [item for item in span["tools"].split(" ") if item],
        "user": None, "answer": None, "tools": [], "text_missing": block is None,
    }
    if block:
        event.update(user=block["user"], answer=block["answer"], tools=block["tools"])
    return event


def build_conversation(spans: list[dict[str, Any]], messages: list[dict[str, Any]] | None, pending: dict[str, Any] | None) -> dict[str, Any]:
    """Une los spans (orden y métricas) con los mensajes (texto). Si no calzan, devuelve los mensajes sueltos y lo avisa."""
    spans = sorted(spans, key=lambda span: span["timestamp"])
    result: dict[str, Any] = {"aligned": True, "events": [], "messages": [], "pending": pending, "turns": len(spans)}
    if messages is None:  # sin documento en Cosmos: solo la parte de telemetría
        result["events"] = [_event(span, None) for span in spans]
        return result
    blocks = _blocks(messages)
    queue = iter(blocks)
    events = []
    for span in spans:
        wanted = _consumes(span)
        if wanted is None:
            events.append(_event(span, None))
            continue
        block = next(queue, None)
        if block is None or block["kind"] != wanted:
            return {**result, "aligned": False, "events": [_event(span, None) for span in spans],
                    "messages": [{"role": m.get("role"), "content": str(m.get("content") or "")} for m in messages
                                 if m.get("role") != "system"]}
        events.append(_event(span, block))
    if next(queue, None) is not None:  # sobran mensajes: faltan spans (retención o telemetría perdida)
        return {**result, "aligned": False, "events": [_event(span, None) for span in spans],
                "messages": [{"role": m.get("role"), "content": str(m.get("content") or "")} for m in messages if m.get("role") != "system"]}
    result["events"] = events
    return result
