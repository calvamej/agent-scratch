"""Las consultas KQL del dashboard y la forma de sus resultados.

Un turno es un span `chat.turn` (o `chat.decision`, la decisión del asesor) con los atributos que escribe
ChatService._record: intención, tokens, tools, bloqueo y error. Las demás dependencias del mismo operation_Id
(Foundry, embeddings, AI Search, Cosmos, MCP, decision-1) son el detalle de dónde se fue el tiempo.
"""
import asyncio
import json
import re
from datetime import UTC, datetime
from typing import Any, Protocol

# clave del selector -> (timespan ISO 8601 de la API, tamaño de cada punto de las series)
RANGES: dict[str, tuple[str, str]] = {
    "1h": ("PT1H", "5m"),
    "6h": ("PT6H", "15m"),
    "24h": ("P1D", "1h"),
    "7d": ("P7D", "6h"),
    "30d": ("P30D", "1d"),
}
DEFAULT_RANGE = "24h"
OPERATION_ID = re.compile(r"[0-9a-f]{32}")  # lo único que se interpola en una consulta: se valida, nunca se escapa
RECENT_TURNS = 50
HOST = re.compile(r"[A-Za-z0-9.:-]+")  # el host del agente se interpola en las consultas: solo estos caracteres


def _queries(host: str, bin_size: str) -> dict[str, str]:
    """Las consultas del dashboard, limitadas a lo que llegó al agente de `host`.

    App Insights recibe también la telemetría de quien corre el agente en su laptop con la misma cadena de conexión.
    El pedido HTTP (tabla requests) trae la URL a la que llegó, así que un turno es del agente desplegado si su
    operation_Id pertenece a un pedido a ese host. Con eso no hace falta tocar el agente para distinguirlos.
    """
    if not HOST.fullmatch(host):
        raise ValueError(f"host inválido: {host}")
    deployed = f'let deployed = requests | where url has "{host}" | distinct operation_Id;\n'
    turns = """dependencies
| where operation_Id in (deployed)
| where name in ("chat.turn", "chat.decision")
| extend intent = tostring(customDimensions["agent.intent"]),
         tokens_in = toint(customDimensions["gen_ai.usage.input_tokens"]),
         tokens_out = toint(customDimensions["gen_ai.usage.output_tokens"]),
         llm_calls = toint(customDimensions["agent.llm_calls"]),
         tools = tostring(customDimensions["agent.tools"]),
         blocked = tostring(customDimensions["agent.blocked"]),
         error = tostring(customDimensions["agent.error"]),
         ok = tostring(success) == "True\""""
    return {
        "kpis": f"""{deployed}{turns}
| summarize turns = count(), decisions = countif(name == "chat.decision"), errors = countif(not(ok)),
            blocked = countif(blocked != ""), p50_ms = percentile(duration, 50), p95_ms = percentile(duration, 95),
            avg_ms = avg(duration), tokens_in = sum(tokens_in), tokens_out = sum(tokens_out), llm_calls = sum(llm_calls)""",
        "series": f"""{deployed}{turns}
| summarize turns = count(), errors = countif(not(ok)), blocked = countif(blocked != ""),
            p50_ms = percentile(duration, 50), p95_ms = percentile(duration, 95),
            tokens_in = sum(tokens_in), tokens_out = sum(tokens_out) by bin(timestamp, {bin_size})
| order by timestamp asc""",
        "by_intent": f"""{deployed}{turns}
| extend intent = iff(isempty(intent), "(sin respuesta)", intent)
| summarize turns = count(), p50_ms = percentile(duration, 50), p95_ms = percentile(duration, 95),
            avg_tokens_in = avg(tokens_in), avg_tokens_out = avg(tokens_out) by intent
| order by turns desc""",
        # dónde se va el tiempo: solo llamadas HTTP, para no contar dos veces el span del SDK y el de la red
        "time_breakdown": f"""{deployed}dependencies
| where operation_Id in (deployed)
| where type == "HTTP"
| extend category = case(
    name has "systemone", "decision-1 (guardrails)",
    name has "embeddings", "Embeddings",
    name has "chat/completions", "Foundry · chat",
    target has "search.windows.net", "AI Search",
    target has "documents.azure.com", "Cosmos DB",
    target has "8200" or target has "ca-mcp-server", "MCP",
    target has "169.254.169.254", "Credenciales (IMDS)",
    "Otras")
| summarize calls = count(), total_ms = sum(duration), p95_ms = percentile(duration, 95) by category
| order by total_ms desc""",
        "tools": f"""{deployed}dependencies
| where operation_Id in (deployed)
| where name startswith "tool "
| extend tool = tostring(customDimensions["gen_ai.tool.name"]), status = tostring(customDimensions["agent.tool.status"])
| summarize calls = count(), p95_ms = percentile(duration, 95) by tool, status
| order by calls desc""",
        "guardrails": f"""{deployed}dependencies
| where operation_Id in (deployed)
| where name startswith "guardrail."
| summarize checks = count(), blocked = countif(tostring(customDimensions["agent.guardrail.blocked"]) == "True"),
            p95_ms = percentile(duration, 95) by layer = name
| order by layer asc""",
        "http": f"""requests
| where url has "{host}"
| where name startswith "POST /chat" or name == "GET /health"
| summarize calls = count(), p95_ms = percentile(duration, 95) by name, code = tostring(resultCode)
| order by calls desc""",
        "errors": f"""{deployed}let failed = {turns}
| where not(ok)
| summarize total = count(), last_seen = max(timestamp) by error_kind = iff(isempty(error), "sin clasificar", error), source = "turno fallido";
let raised = exceptions
| where operation_Id in (deployed)
| summarize total = count(), last_seen = max(timestamp) by error_kind = type, source = "excepción";
union failed, raised
| order by total desc
| take 15""",
        "recent": f"""{deployed}{turns}
| top {RECENT_TURNS} by timestamp desc
| project timestamp, span = name, duration_ms = duration, ok, intent, tokens_in, tokens_out, tools, blocked, error, operation_Id""",
    }


class Insights(Protocol):
    async def query(self, kql: str, timespan: str) -> list[dict[str, Any]]: ...


async def load_dashboard(insights: Insights, range_key: str, host: str) -> dict[str, Any]:
    timespan, bin_size = RANGES[range_key]
    queries = _queries(host, bin_size)
    results = await asyncio.gather(*(insights.query(kql, timespan) for kql in queries.values()))
    data = dict(zip(queries, results, strict=True))
    data["kpis"] = data["kpis"][0] if data["kpis"] else {}
    return {"range": range_key, "bin": bin_size, "host": host, "generated_at": datetime.now(UTC).isoformat(timespec="seconds"), **data}


async def load_trace(insights: Insights, operation_id: str) -> list[dict[str, Any]]:
    """Todos los spans, requests y excepciones de un turno, para armar su árbol."""
    if not OPERATION_ID.fullmatch(operation_id):
        raise ValueError("operation_id inválido")
    kql = f"""union dependencies, requests, exceptions
| where operation_Id == "{operation_id}"
| extend name = iff(itemType == "exception", strcat("excepción: ", type), name),
         duration = iff(itemType == "exception", 0.0, duration),
         ok = iff(itemType == "exception", false, tostring(success) != "False")
| project timestamp, itemType, name, type, target, duration_ms = duration, ok, id, parent = operation_ParentId,
          message = outerMessage, attributes = customDimensions
| order by timestamp asc"""
    spans = await insights.query(kql, "P30D")
    for span in spans:
        span["attributes"] = _attributes(span.get("attributes"))
    return spans


def _attributes(raw: Any) -> dict[str, Any]:
    """customDimensions llega como texto JSON; se quitan las claves internas de Azure Monitor (_MS.*)."""
    try:
        attributes = json.loads(raw) if isinstance(raw, str) else dict(raw or {})
    except ValueError:
        return {}
    return {key: value for key, value in attributes.items() if not key.startswith("_MS.")}
