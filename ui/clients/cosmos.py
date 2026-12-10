"""Lectura del historial de las sesiones en Cosmos DB (el mismo contenedor que usa el agente desplegado).

Application Insights no guarda el texto de la conversación a propósito; está aquí, un documento por sesión:
{id, userId, messages, pending}. Se lee con el az login, igual que el resto.
"""
import asyncio
import os
from typing import Any

from azure.core.exceptions import ClientAuthenticationError
from azure.cosmos import ContainerProxy, CosmosClient
from azure.cosmos.exceptions import CosmosHttpResponseError, CosmosResourceNotFoundError
from azure.identity import DefaultAzureCredential

from clients.insights import InsightsError

DEFAULT_ENDPOINT = "https://cosmos-workshop-jsu3.documents.azure.com:443"
DEFAULT_DATABASE = "workshop"
DEFAULT_CONTAINER = "team-04"


class CosmosSessions:
    def __init__(self, container: ContainerProxy | None = None) -> None:
        self._container = container

    def _connect(self) -> ContainerProxy:
        if self._container is None:  # perezoso: abrir la UI no debería pedir credenciales de Cosmos
            client = CosmosClient(os.environ.get("COSMOS_ENDPOINT", DEFAULT_ENDPOINT), credential=DefaultAzureCredential())
            database = client.get_database_client(os.environ.get("COSMOS_DATABASE", DEFAULT_DATABASE))
            self._container = database.get_container_client(os.environ.get("COSMOS_CONTAINER", DEFAULT_CONTAINER))
        return self._container

    def _read(self, session_id: str) -> dict[str, Any] | None:
        try:
            return self._connect().read_item(item=session_id, partition_key=session_id)
        except CosmosResourceNotFoundError:
            return None
        except (ClientAuthenticationError, CosmosHttpResponseError) as error:
            raise _failure(error) from error

    def _pending(self, limit: int) -> list[dict[str, Any]]:
        """Las sesiones con una acción sensible esperando al asesor, las más recientes primero, con sus últimos mensajes."""
        query = ("SELECT TOP @limit c.id, c.pending, c._ts, ARRAY_SLICE(c.messages, -8) AS recent FROM c "
                 "WHERE IS_DEFINED(c.pending) AND NOT IS_NULL(c.pending) ORDER BY c._ts DESC")
        try:
            return list(self._connect().query_items(query, parameters=[{"name": "@limit", "value": limit}],
                                                    enable_cross_partition_query=True))
        except (ClientAuthenticationError, CosmosHttpResponseError) as error:
            raise _failure(error) from error

    async def read(self, session_id: str) -> dict[str, Any] | None:
        """El documento de la sesión, o None si no existe. El SDK es síncrono: va en un hilo."""
        return await asyncio.to_thread(self._read, session_id)

    async def pending_actions(self, limit: int = 100) -> list[dict[str, Any]]:
        return await asyncio.to_thread(self._pending, limit)


def _failure(error: Exception) -> InsightsError:
    if isinstance(error, ClientAuthenticationError):
        return InsightsError(401, "No se pudo obtener el token para Cosmos DB: corre az login.", "cosmos")
    status = getattr(error, "status_code", None)
    if status in (401, 403):
        return InsightsError(403, "Tu usuario no puede leer el historial en Cosmos DB: pide el rol "
                                  "Cosmos DB Built-in Data Reader sobre el contenedor.", "cosmos")
    return InsightsError(502, f"Cosmos DB respondió HTTP {status}.", "cosmos")
