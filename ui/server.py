"""Servidor de la UI de prueba del agente. Sirve la página (ui/static) y reenvía las llamadas al agente desplegado en Azure.

uv run uvicorn server:create_app --factory --app-dir ui --port 8501

El navegador solo habla con este servidor: él agrega el token de Entra (az login) al llamar al agente, así que no hace
falta CORS ni exponer el token en la página. Por defecto apunta al agente del equipo 04 en Azure; las variables
AGENT_URL y AGENT_SCOPE lo cambian sin tocar el código.
"""
import asyncio
import os
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from azure.core.exceptions import ClientAuthenticationError
from azure.identity import DefaultAzureCredential, get_bearer_token_provider
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from features import advisor, dashboard, sessions
from clients.cosmos import CosmosSessions
from clients.customers import CustomerDirectory, mcp_credit_fetcher
from clients.insights import DEFAULT_APP_ID, AppInsights, InsightsError
from clients.insights import azure_token_provider as insights_token_provider

DEFAULT_AGENT_URL = "https://ca-agent-chat-04.icybush-2ea2dfc1.eastus2.azurecontainerapps.io"
DEFAULT_AGENT_SCOPE = "api://75a6aac0-0069-4557-8390-88b0d3b011a3/.default"
STATIC_DIR = Path(__file__).parent / "static"
TIMEOUT = httpx.Timeout(120.0, connect=15.0)  # un turno con tools y guardrails puede pasar de 60 s

TokenProvider = Callable[[], str]


def azure_token_provider(scope: str) -> TokenProvider:
    """El mismo patrón de dev/chat.py: un token de Entra para el scope del agente, renovado solo cuando vence."""
    return get_bearer_token_provider(DefaultAzureCredential(), scope)


def create_app(
    agent_url: str | None = None,
    token_provider: TokenProvider | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    authenticated: bool = True,
    insights: dashboard.Insights | None = None,
    history: sessions.History | advisor.PendingSource | None = None,
    directory: advisor.Directory | None = None,
) -> FastAPI:
    """Los parámetros existen para los tests; en uso normal todo sale de AGENT_URL y AGENT_SCOPE.
    AGENT_SCOPE vacío (o authenticated=False) llama al agente sin token, por ejemplo uno local."""
    base_url = (agent_url or os.environ.get("AGENT_URL") or DEFAULT_AGENT_URL).rstrip("/")
    if authenticated and token_provider is None:
        scope = os.environ.get("AGENT_SCOPE", DEFAULT_AGENT_SCOPE)
        token_provider = azure_token_provider(scope) if scope else None
    elif not authenticated:
        token_provider = None
    agent_host = urlsplit(base_url).netloc  # el dashboard solo cuenta lo que llegó a este agente
    client = httpx.AsyncClient(base_url=base_url, timeout=TIMEOUT, transport=transport)
    if insights is None:  # el dashboard consulta Application Insights con el mismo az login; se crea sin pedir token todavía
        insights = AppInsights(os.environ.get("APPINSIGHTS_APP_ID", DEFAULT_APP_ID), insights_token_provider())

    history = history or CosmosSessions()  # abre la conexión recién al leer una sesión
    directory = directory or CustomerDirectory(mcp_credit_fetcher())  # el MCP se consulta recién al listar acciones

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        await client.aclose()
        if isinstance(insights, AppInsights):
            await insights.aclose()

    app = FastAPI(title="agent-ui", lifespan=lifespan)

    async def auth_headers() -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if token_provider is not None:
            headers["Authorization"] = f"Bearer {await asyncio.to_thread(token_provider)}"  # az puede tardar varios segundos
        return headers

    def failure(status: int, kind: str, detail: str) -> JSONResponse:
        return JSONResponse(status_code=status, content={"error": kind, "detail": detail})

    @app.exception_handler(ClientAuthenticationError)
    async def no_token(request: Request, error: ClientAuthenticationError) -> JSONResponse:
        return failure(401, "auth", "No se pudo obtener el token de Entra ID: corre az login y revisa AGENT_SCOPE.")

    @app.exception_handler(httpx.TransportError)
    async def unreachable(request: Request, error: httpx.TransportError) -> JSONResponse:
        return failure(502, "upstream", f"No hay respuesta del agente en {base_url}.")

    @app.exception_handler(InsightsError)
    async def insights_failed(request: Request, error: InsightsError) -> JSONResponse:
        return failure(error.status if error.status in (401, 403, 429) else 502, error.source, error.detail)

    @app.get("/api/dashboard")
    async def dashboard_data(range: str = dashboard.DEFAULT_RANGE) -> Response:  # noqa: A002 (así se llama el parámetro de la URL)
        if range not in dashboard.RANGES:
            return failure(422, "invalid_range", f"range debe ser uno de: {', '.join(dashboard.RANGES)}")
        return JSONResponse(await dashboard.load_dashboard(insights, range, agent_host))

    @app.get("/api/sessions")
    async def session_list(range: str = dashboard.DEFAULT_RANGE, start: str = "", end: str = "", q: str = "",  # noqa: A002
                           problems: bool = False) -> Response:
        if start or end:  # fecha y hora exactas: tienen prioridad sobre el rango
            try:
                timespan = sessions.parse_window(start, end)
            except ValueError as error:
                return failure(422, "invalid_window", str(error))
        elif range in dashboard.RANGES:
            timespan = dashboard.RANGES[range][0]
        else:
            return failure(422, "invalid_range", f"range debe ser uno de: {', '.join(dashboard.RANGES)}")
        rows = await sessions.list_sessions(insights, agent_host, timespan, q, problems)
        return JSONResponse({"timespan": timespan, "limit": sessions.LIST_LIMIT, "host": agent_host, "sessions": rows})

    @app.get("/api/sessions/{session_id}")
    async def session_detail(session_id: str) -> Response:
        if not sessions.SESSION_ID.fullmatch(session_id):
            return failure(422, "invalid_session_id", "session_id debe ser un UUID en minúsculas")
        return JSONResponse(await sessions.load_session(insights, history, session_id))

    @app.get("/api/dashboard/trace/{operation_id}")
    async def trace(operation_id: str) -> Response:
        if not dashboard.OPERATION_ID.fullmatch(operation_id):
            return failure(422, "invalid_operation_id", "operation_id debe ser de 32 caracteres hexadecimales")
        return JSONResponse(await dashboard.load_trace(insights, operation_id))

    @app.get("/api/health")
    async def health() -> Response:
        upstream = await client.get("/health", headers=await auth_headers())
        return JSONResponse(status_code=upstream.status_code, content=_json_or_detail(upstream) | {"agent_url": base_url})

    @app.get("/api/advisor/pending")
    async def advisor_pending() -> Response:
        return JSONResponse(await advisor.load_pending(history, directory))

    @app.post("/api/advisor/actions")
    async def advisor_decision(request: Request) -> Response:
        """La decisión del asesor sobre una acción sensible. Es la única ruta que decide: la pestaña Chat no la usa."""
        upstream = await client.post("/chat/actions", content=await request.body(), headers=await auth_headers())
        return JSONResponse(status_code=upstream.status_code, content=_json_or_detail(upstream))

    @app.post("/api/chat/stream")
    async def stream(request: Request) -> Response:
        upstream_request = client.build_request("POST", "/chat/stream", content=await request.body(), headers=await auth_headers())
        upstream = await client.send(upstream_request, stream=True)
        if upstream.status_code != 200:  # falló antes de empezar a responder: llega como HTTP normal, igual que en /chat/stream
            body = await upstream.aread()
            await upstream.aclose()
            return JSONResponse(status_code=upstream.status_code, content=_json_or_detail(upstream, body))

        async def events() -> AsyncIterator[bytes]:
            try:
                async for chunk in upstream.aiter_raw():  # los eventos salen a medida que llegan
                    yield chunk
            finally:
                await upstream.aclose()

        return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    if STATIC_DIR.is_dir():
        app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")  # al final: no tapa /api
    return app


def _json_or_detail(response: httpx.Response, body: bytes | None = None) -> dict:
    """El agente responde sus errores en JSON; el 401 y el 403 de Azure llegan antes de él, sin cuerpo."""
    try:
        data = httpx.Response(response.status_code, content=body if body is not None else response.content).json()
        return data if isinstance(data, dict) else {"detail": data}
    except ValueError:
        hints = {401: "el agente pide un token de Entra: revisa az login y AGENT_SCOPE",
                 403: "tu usuario no está en el grupo del equipo: avisa a plataforma"}
        return {"error": "upstream", "detail": hints.get(response.status_code, response.reason_phrase)}
