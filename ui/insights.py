"""Cliente mínimo de la API de consulta de Application Insights (https://api.applicationinsights.io).

Autentica con el mismo az login que usa el chat: solo hace falta el rol de lector sobre appi-team-04.
"""
import asyncio
from collections.abc import Callable
from typing import Any

import httpx
from azure.core.exceptions import ClientAuthenticationError
from azure.identity import DefaultAzureCredential, get_bearer_token_provider

API_URL = "https://api.applicationinsights.io"
SCOPE = "https://api.applicationinsights.io/.default"
DEFAULT_APP_ID = "ba1fd944-8049-4ef8-a552-91d9a6f51de7"  # appi-team-04
TIMEOUT = httpx.Timeout(60.0, connect=15.0)

TokenProvider = Callable[[], str]


class InsightsError(Exception):
    """Lo que la UI le cuenta al usuario cuando no se pudo consultar App Insights."""

    def __init__(self, status: int, detail: str, source: str = "insights") -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.source = source  # de qué fuente vino el fallo: insights o cosmos


class AppInsights:
    def __init__(
        self,
        app_id: str,
        token_provider: TokenProvider,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.app_id = app_id
        self.token_provider = token_provider
        self.client = httpx.AsyncClient(base_url=API_URL, timeout=TIMEOUT, transport=transport)

    async def query(self, kql: str, timespan: str) -> list[dict[str, Any]]:
        """Una consulta KQL: devuelve las filas de la primera tabla como diccionarios {columna: valor}."""
        try:
            token = await asyncio.to_thread(self.token_provider)  # az puede tardar varios segundos
        except ClientAuthenticationError as error:
            raise InsightsError(401, "No se pudo obtener el token para Application Insights: corre az login.") from error
        try:
            response = await self.client.post(
                f"/v1/apps/{self.app_id}/query",
                json={"query": kql, "timespan": timespan},
                headers={"Authorization": f"Bearer {token}"},
            )
        except httpx.TransportError as error:
            raise InsightsError(502, "No hay respuesta de Application Insights.") from error
        if response.status_code != 200:
            raise InsightsError(response.status_code, _explain(response))
        table = response.json()["tables"][0]
        names = [column["name"] for column in table["columns"]]
        return [dict(zip(names, row, strict=True)) for row in table["rows"]]

    async def aclose(self) -> None:
        await self.client.aclose()


def azure_token_provider() -> TokenProvider:
    return get_bearer_token_provider(DefaultAzureCredential(), SCOPE)


def _explain(response: httpx.Response) -> str:
    hints = {
        401: "Application Insights rechazó el token: corre az login.",
        403: "Tu usuario no puede leer appi-team-04: pide el rol Monitoring Reader (o Reader) sobre el recurso.",
    }
    if response.status_code in hints:
        return hints[response.status_code]
    try:
        message = response.json()["error"]["message"]
    except (ValueError, KeyError, TypeError):
        message = response.reason_phrase
    return f"Application Insights respondió {response.status_code}: {message}"
