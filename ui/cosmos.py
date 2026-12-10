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

from insights import InsightsError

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
        except ClientAuthenticationError as error:
            raise InsightsError(401, "No se pudo obtener el token para Cosmos DB: corre az login.", "cosmos") from error
        except CosmosHttpResponseError as error:
            if error.status_code in (401, 403):
                raise InsightsError(403, "Tu usuario no puede leer el historial en Cosmos DB: pide el rol "
                                         "Cosmos DB Built-in Data Reader sobre el contenedor.", "cosmos") from error
            raise InsightsError(502, f"Cosmos DB respondió HTTP {error.status_code}.", "cosmos") from error

    async def read(self, session_id: str) -> dict[str, Any] | None:
        """El documento de la sesión, o None si no existe. El SDK es síncrono: va en un hilo."""
        return await asyncio.to_thread(self._read, session_id)
