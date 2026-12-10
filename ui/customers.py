"""Perfil del cliente para quien evalúa una acción pendiente.

- Perfil crediticio: se consulta en vivo al MCP (`get_credit_profile`), el mismo que usa el agente. Es de solo lectura.
- Ficha del cliente (nombre, documento, contacto): ningún tool de lectura del MCP de préstamos la entrega, así que sale
  de un directorio de EJEMPLO dentro de la UI, con los mismos tres clientes del MCP mock. Va marcada como tal.
"""
import asyncio
import os
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any

from azure.identity import DefaultAzureCredential, get_bearer_token_provider

CUSTOMER_ID = re.compile(r"CUS-\d{4}")  # el código viene del historial: solo se consulta si tiene esta forma
DEFAULT_MCP_URL = "https://ca-mcp-server.icybush-2ea2dfc1.eastus2.azurecontainerapps.io/mcp"
DEFAULT_MCP_SCOPE = "api://d12e63db-f712-48c1-bfcd-3d7d6383c60e/.default"
CACHE_SECONDS = 60
FETCH_TIMEOUT_S = 20

# Datos de ejemplo (los de dev/mcp/bank_data.py): no vienen de ningún sistema del banco.
MOCK_CUSTOMERS: dict[str, dict[str, str]] = {
    "CUS-1001": {"full_name": "Lucía Quispe Ramos", "document": "****4821", "email": "lucia.quispe@correo.demo",
                 "phone": "+51 900 100 101", "segment": "personal"},
    "CUS-1002": {"full_name": "Mateo Huamán Torres", "document": "****7350", "email": "mateo.huaman@correo.demo",
                 "phone": "+51 900 100 102", "segment": "personal"},
    "CUS-1003": {"full_name": "Valentina Rojas Paredes", "document": "****1946", "email": "valentina.rojas@correo.demo",
                 "phone": "+51 900 100 103", "segment": "premium"},
}

Fetch = Callable[[str], Awaitable[dict[str, Any]]]


class CustomerDirectory:
    """Junta la ficha de ejemplo y el perfil crediticio en vivo. Cada fuente que falla se informa sin romper la lista."""

    def __init__(self, fetch_credit: Fetch, cache_seconds: float = CACHE_SECONDS, clock: Callable[[], float] = time.monotonic) -> None:
        self.fetch_credit = fetch_credit
        self.cache_seconds = cache_seconds
        self.clock = clock
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}

    async def profiles(self, customer_ids: set[str]) -> dict[str, dict[str, Any]]:
        valid = sorted(customer_id for customer_id in customer_ids if CUSTOMER_ID.fullmatch(customer_id))
        found = await asyncio.gather(*(self._one(customer_id) for customer_id in valid))
        return dict(zip(valid, found, strict=True))

    async def _one(self, customer_id: str) -> dict[str, Any]:
        cached = self._cache.get(customer_id)
        if cached and self.clock() - cached[0] < self.cache_seconds:
            return cached[1]
        profile: dict[str, Any] = {"customer_id": customer_id, "ficha": MOCK_CUSTOMERS.get(customer_id), "ficha_source": "ejemplo",
                                   "credit": None, "credit_error": None}
        try:
            profile["credit"] = await asyncio.wait_for(self.fetch_credit(customer_id), FETCH_TIMEOUT_S)
        except Exception as error:  # noqa: BLE001 (cualquier falla del MCP se muestra como aviso, nunca tumba la lista)
            profile["credit_error"] = _explain(error)
        if profile["credit"] is not None:  # un fallo no se guarda: el siguiente refresco lo reintenta
            self._cache[customer_id] = (self.clock(), profile)
        return profile


def _explain(error: Exception) -> str:
    if isinstance(error, TimeoutError):
        return f"El MCP no respondió en {FETCH_TIMEOUT_S} s."
    text = str(error).strip() or type(error).__name__
    return f"No se pudo consultar el MCP: {text[:160]}"


def mcp_credit_fetcher(url: str | None = None, scope: str | None = None) -> Fetch:
    """Un `get_credit_profile` por cliente al MCP de MCP_URL (por defecto, el compartido). MCP_SCOPE vacío: sin token (mock)."""
    url = url or os.environ.get("MCP_URL") or DEFAULT_MCP_URL
    scope = os.environ.get("MCP_SCOPE", DEFAULT_MCP_SCOPE) if scope is None else scope
    provider = get_bearer_token_provider(DefaultAzureCredential(), scope) if scope else None

    async def fetch(customer_id: str) -> dict[str, Any]:
        from fastmcp import Client  # importado aquí: abrir la UI no debería cargar el cliente MCP
        from fastmcp.client.transports import StreamableHttpTransport

        headers = {"Authorization": f"Bearer {await asyncio.to_thread(provider)}"} if provider else {}
        async with Client(StreamableHttpTransport(url, headers=headers)) as client:
            result = await client.call_tool("get_credit_profile", {"customer_id": customer_id})
        return dict(result.structured_content or {})

    return fetch
