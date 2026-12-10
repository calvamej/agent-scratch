"""Vista de asesor: las acciones sensibles que esperan una decisión, de todas las sesiones.

Cada sesión guarda en Cosmos, junto a su historial, la acción pendiente (`pending`: {id, name, arguments}). El asesor
necesita ver de quién es, qué pide, el perfil con el que el agente la armó y qué dijo el cliente, para decidir.
"""
import json
from datetime import UTC, datetime
from typing import Any, Protocol

from features.sessions import TOOL_MEMORY_HEADER, parse_tool_memory

PENDING_LIMIT = 100


class PendingSource(Protocol):
    async def pending_actions(self, limit: int = ...) -> list[dict[str, Any]]: ...


def _number(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _profile(recent: list[dict[str, Any]], customer_id: str | None) -> dict[str, Any] | None:
    """El último get_credit_profile exitoso de la conversación (la memoria de tools guarda el resultado)."""
    for message in reversed(recent):
        if message.get("role") != "system" or not str(message.get("content", "")).startswith(TOOL_MEMORY_HEADER):
            continue
        for tool in reversed(parse_tool_memory(str(message["content"]))):
            if tool["name"] != "get_credit_profile" or tool["status"] != "ok":
                continue
            try:
                profile = json.loads(tool["content"])
            except ValueError:
                continue
            if isinstance(profile, dict) and (customer_id is None or profile.get("customer_id") in (None, customer_id)):
                return profile
    return None


def build_pending(rows: list[dict[str, Any]], now: datetime | None = None) -> list[dict[str, Any]]:
    now = now or datetime.now(UTC)
    actions = []
    for row in rows:
        call = row.get("pending") or {}
        arguments = call.get("arguments") or {}
        recent = row.get("recent") or []
        requested = datetime.fromtimestamp(row["_ts"], UTC)
        profile = _profile(recent, arguments.get("customer_id"))
        amount, maximum = _number(arguments.get("amount")), _number((profile or {}).get("max_loan_amount"))
        actions.append({
            "session_id": row["id"],
            "action_id": call.get("id"),
            "name": call.get("name"),
            "arguments": arguments,
            "customer_id": arguments.get("customer_id"),
            "product": arguments.get("product"),
            "amount": amount,
            "term_months": arguments.get("term_months"),
            "requested_at": requested.isoformat(timespec="seconds"),
            "waiting_seconds": max(0, int((now - requested).total_seconds())),
            "profile": profile,
            "profile_source": "conversación" if profile else None,
            "customer": None,
            "exceeds_max": bool(amount is not None and maximum is not None and amount > maximum),
            "last_customer_message": next((str(m.get("content")) for m in reversed(recent) if m.get("role") == "user"), None),
            "last_agent_message": next((str(m.get("content")) for m in reversed(recent) if m.get("role") == "assistant"), None),
        })
    return actions


class Directory(Protocol):
    async def profiles(self, customer_ids: set[str]) -> dict[str, dict[str, Any]]: ...


def attach_customers(actions: list[dict[str, Any]], profiles: dict[str, dict[str, Any]]) -> None:
    """Suma la ficha y el perfil crediticio en vivo. Si el MCP respondió, manda sobre el de la conversación (puede ser viejo)."""
    for action in actions:
        found = profiles.get(action["customer_id"] or "")
        if not found:
            continue
        action["customer"] = {"ficha": found["ficha"], "ficha_source": found["ficha_source"], "credit_error": found["credit_error"]}
        if found["credit"]:
            action["profile"], action["profile_source"] = found["credit"], "mcp"
            maximum = _number(found["credit"].get("max_loan_amount"))
            action["exceeds_max"] = bool(action["amount"] is not None and maximum is not None and action["amount"] > maximum)


async def load_pending(source: PendingSource, directory: Directory | None = None, now: datetime | None = None) -> dict[str, Any]:
    actions = build_pending(await source.pending_actions(PENDING_LIMIT), now)
    if directory is not None and actions:
        attach_customers(actions, await directory.profiles({a["customer_id"] for a in actions if a["customer_id"]}))
    return {"count": len(actions), "limit": PENDING_LIMIT, "actions": actions,
            "generated_at": (now or datetime.now(UTC)).isoformat(timespec="seconds")}
