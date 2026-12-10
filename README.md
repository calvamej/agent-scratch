# agent-scratch

Agente conversacional bancario del **Banco Demo** (ficticio), construido paso a paso en el Workshop IA Engineers.
Cada equipo lo adapta a su dominio y lo hace crecer sesión a sesión hasta la v1.0.

## Contenido

- [agent-scratch](#agent-scratch)
  - [Contenido](#contenido)
  - [Qué hace](#qué-hace)
  - [En qué va](#en-qué-va)
  - [Dominios](#dominios)
  - [Requisitos](#requisitos)
  - [Levantarlo](#levantarlo)
    - [Variables principales](#variables-principales)
  - [Cómo responde un turno](#cómo-responde-un-turno)
  - [API](#api)
  - [Tools MCP y aprobación humana](#tools-mcp-y-aprobación-humana)
  - [Conocimiento: ingesta y búsqueda](#conocimiento-ingesta-y-búsqueda)
  - [Evaluación y guardrails](#evaluación-y-guardrails)
  - [UI de prueba](#ui-de-prueba)
  - [Despliegue](#despliegue)
  - [Arquitectura](#arquitectura)
  - [Estructura del repo](#estructura-del-repo)
  - [Tests](#tests)
  - [Documentos del repo](#documentos-del-repo)

## Qué hace

Un agente que atiende a los clientes del banco por consola, por API y desde una UI web:

- **Conversa (T1):** entiende la intención del cliente y responde con un contrato tipado, con memoria por sesión y respuesta en streaming.
- **Sabe (T2):** responde con el conocimiento del banco (RAG sobre el corpus de su dominio, con búsqueda híbrida) y cita sus fuentes.
- **Actúa (T3):** consulta datos con tools MCP y ejecuta la acción sensible de su dominio solo con aprobación humana.
- **Opera (T4):** se despliega en Azure con CI/CD, emite trazas a Application Insights, se evalúa con un umbral de calidad y se protege con guardrails.

## En qué va

| Versión | Qué hace el agente | Estado |
|---|---|---|
| `main` | arquetipo: capas, contratos y `TODO` por sesión | ✅ |
| `t1-s1` | `/chat` con respuesta tipada contra el mock de Foundry | ✅ |
| `t1-s2` = `t1-v0.1` | historial por sesión, errores tipados, consumo por turno y Entra ID | ✅ |
| `t2-s3` | ingesta del corpus del dominio e índice local | ✅ |
| `t2-s4` | retrieval híbrido y RAG con citas en `/chat` | ✅ |
| `t2-s5` = `t2-v0.2` | evaluación del RAG y Azure AI Search | ✅ |
| `t3-s6` a `t3-s8` → `t3-v0.3` | tools MCP, memoria y aprobación humana | ✅ |
| `t4-s9` a `t4-s11` → `t4-v0.4` | despliegue, trazas y evaluaciones con umbral en el CI | ✅ |
| S12 | guardrails con decision-1 | ✅ |
| `v1.0` | integración final | ✅ |
| `feat/ui` | UI web con Chat, Dashboard, Sesiones y Asesor | ✅ |

Los tags que existen en el repo son `t1-s1`, `t1-s2`, `t2-s3` a `t2-s5`, `t3-s6` a `t3-s8`, `t3-v0.3`, `t4-s9` a `t4-s11` y `mcp-kit`. Para saber en qué versión está tu copia: `git describe --tags`.

## Dominios

Cada equipo trabaja un dominio, que se elige con la variable `DOMAIN`. El dominio decide el prompt, la *skill* (qué tools puede usar el agente) y el corpus.

| `DOMAIN` | Tema | Tools de lectura | Acción sensible (con aprobación) |
|---|---|---|---|
| `fraud` | fraude, bloqueo y reclamos | `get_transactions`, `get_claim_status` | `block_card`, `file_claim` |
| `fees` | tarifario y comisiones | `get_charged_fees`, `get_transactions` | `request_fee_refund` |
| `cards` | tarjeta de crédito | `get_cards`, `get_credit_line` | `request_credit_line_increase` |
| `loans` | préstamos | `simulate_installment`, `get_credit_profile` | `submit_loan_application` |
| `support` | atención y FAQ | `find_branches`, `get_request_status` | `update_contact_details` |

## Requisitos

| Herramienta | Para qué |
|---|---|
| Python 3.12, [uv](https://docs.astral.sh/uv/) y Git | todo |
| Azure CLI (`az login`) y acceso a Microsoft Foundry (`gpt-5-mini`, `text-embedding-3-small`, `decision-1`) | correr contra Azure |
| Azure AI Search | `KNOWLEDGE_BASE=azure_search` |
| Docker | tests en contenedor y la imagen de despliegue |

## Levantarlo

Cada proceso corre en su propia terminal. `.env.example` apunta al mock de Foundry y al MCP simulado, así que no hace falta Azure para empezar.

```bash
cp .env.example .env          # en Windows: copy .env.example .env
uv sync
uv run pytest
uv run python dev/mock_foundry.py                                    # Foundry simulado, puerto 8100
uv run python dev/mcp/mock_mcp.py                                    # MCP simulado, puerto 8200
uv run uvicorn agent.infrastructure.bootstrap:create_app --factory   # el agente, puerto 8000
uv run python dev/chat.py                                            # cliente de consola
```

- `dev/chat.py` muestra la respuesta mientras se escribe y las tools que usa. Si el agente deja una acción sensible pendiente, la consola te pregunta como asesor si la apruebas. `uv run python dev/chat.py "Hola"` envía un solo mensaje.
- Con Docker y el mock de Foundry: `docker compose -f devops/compose.yaml -f devops/compose.mock.yaml up --build agent`.
- Con Foundry real: `docker compose -f devops/compose.yaml up --build agent`, con las variables `FOUNDRY_*` en `.env`.

### Variables principales

Todas están comentadas en `.env.example`.

| Variable | Qué controla |
|---|---|
| `DOMAIN` | dominio del equipo: `fraud`, `fees`, `cards`, `loans` o `support` |
| `FOUNDRY_ENDPOINT`, `FOUNDRY_AUTH_PROVIDER`, `FOUNDRY_*_DEPLOYMENT` | Foundry: dirección, `api_key` (mock) o `entra_id` (`az login`), y los deployments |
| `KNOWLEDGE_BASE` | `local` (Qdrant en `data/index`) o `azure_search` |
| `SEARCH_ENDPOINT`, `SEARCH_INDEX`, `SEARCH_TOP_K` | Azure AI Search y fragmentos que recibe el modelo |
| `MCP_URL`, `MCP_SCOPE` | servidor MCP de las tools (vacío: el agente responde solo con RAG) |
| `AGENT_RUNTIME` | `react` (ciclo propio) o `agent_framework` (Microsoft Agent Framework) |
| `JUDGE` | juez de la evaluación: `local`, `azure_evaluation` o `panel` |
| `GUARDRAILS`, `GUARD_THRESHOLD` | guardrails con decision-1 (`off` o `decision`) y su umbral |
| `APPLICATIONINSIGHTS_CONNECTION_STRING` | telemetría (vacía: sin telemetría) |
| `MAX_TURNS` | turnos del historial que se envían al modelo |

## Cómo responde un turno

1. El mensaje del cliente pasa por el guardrail de entrada (si `GUARDRAILS=decision`).
2. El agente clasifica la intención:

   | Intención | Qué hace |
   |---|---|
   | `product_question` | responde con RAG y cita las fuentes |
   | `data_query` | llama a una tool MCP de lectura |
   | `sensitive_action` | pide una acción que cambia algo en el banco: queda pendiente de un asesor |
   | `greeting` | saluda |
   | `out_of_scope` | rechaza lo que no es del dominio |

3. La respuesta pasa por el guardrail de salida y se devuelve con la intención, las citas, las tools usadas, el consumo de tokens y, si corresponde, la acción pendiente.
4. El historial de la sesión se guarda (en memoria en local y en Cosmos DB en Azure).

El runtime que conduce los turnos con tools es el ciclo propio (`react`) o Microsoft Agent Framework (`agent_framework`), según `AGENT_RUNTIME`.

## API

| Ruta | Hace |
|---|---|
| `GET /health` | estado del agente |
| `POST /chat` | un turno con la respuesta completa |
| `POST /chat/stream` | un turno por Server-Sent Events: intención, tools, texto a medida que se escribe y cierre |
| `POST /chat/actions` | el asesor aprueba o rechaza la acción pendiente de una sesión (`session_id`, `action_id`, `decision`) |

Los errores salen tipados, con el mismo formato en `/chat` y en `/chat/stream`. En local, la documentación interactiva de FastAPI está en <http://127.0.0.1:8000/docs>.

## Tools MCP y aprobación humana

El agente usa las 15 tools del banco por MCP. El mock de `dev/mcp/` replica el contrato (`dev/mcp/contract.json`) con datos sintéticos, y el header `X-Bank-Domain` limita las tools al dominio, como el MCP compartido.

- Las tools de **lectura** se ejecutan en el turno.
- Las tools **sensibles** no se ejecutan: el agente devuelve `pending_approval` con un `action_id`, le dice al cliente que un asesor la va a revisar y espera.
- Un asesor decide con `POST /chat/actions`. Al aprobar, la tool se ejecuta de verdad en el banco y no se deshace. Al rechazar, no se ejecuta nada. En los dos casos el agente le redacta la respuesta al cliente.
- El cliente no decide sobre su propia solicitud: la decisión se toma en la pestaña Asesor de la UI o en `dev/chat.py`.

## Conocimiento: ingesta y búsqueda

El corpus del dominio va en `data/corpus/<dominio>` (PDF, DOCX, HTML, Markdown, CSV).

```bash
uv run ingest build                       # convierte, chunkea, enmascara datos personales y genera embeddings
uv run python dev/show_chunks.py          # revisa los chunks antes de publicar
uv run ingest publish                     # publica en el índice (--target local | azure_search)
```

- `build` escribe los chunks en `data/chunks/<dominio>.json`, un archivo revisable. `publish` los sube al índice.
- Antes de indexar se enmascaran números de tarjeta y DNI (`redaction.py`): lo que no está en el índice no puede aparecer en una respuesta.
- La búsqueda es híbrida: combina la búsqueda vectorial con una por palabras (BM25) y fusiona los rankings con Reciprocal Rank Fusion. `KNOWLEDGE_BASE=local` usa Qdrant en `data/index`, solo para desarrollar y para los tests. `azure_search` usa el índice del equipo en Azure AI Search, con Entra ID y sin keys.
- `RESULTS_*.md` compara los dos backends con las mismas preguntas.

## Evaluación y guardrails

```bash
uv run eval                    # el conjunto de oro del dominio (evals/golden)
uv run eval --conversations    # conversaciones de varios turnos (evals/conversations)
uv run eval --report           # escribe el reporte versionado evals/reports/<dominio>.json
uv run eval --check --fail-under 0.8   # revisa el reporte sin llamar a Azure (lo que corre el CI)
uv run eval --guardrail        # calibra el umbral del guardrail con evals/guardrail
```

- El juez se elige con `JUDGE`: G-Eval con un modelo generativo (`local`), decision-1 (`azure_evaluation`) o ambos en consenso (`panel`). El reporte que revisa el CI exige `panel`.
- Opciones útiles: `--case <id>` corre un caso, `--limit N` los primeros N y `--judge` cambia el juez.
- **Guardrails (`GUARDRAILS=decision`):** decision-1 responde preguntas de sí o no sobre cada mensaje y cada respuesta. No sigue instrucciones del texto que revisa, así que un ataque de prompt no lo convence. Si decision-1 no responde, el turno falla: no se atiende sin guardia. `evals/conversations/*.attacks.jsonl` trae los ataques de prueba.

## UI de prueba

Página local para chatear con el agente desplegado en Azure, ver el dashboard, repasar sesiones y aprobar o rechazar solicitudes como asesor.

![Pestaña Asesor](ui/docs/img/asesor.png)
![Pestaña Chat](ui/docs/img/chat.png)

Desde esta carpeta:

```bash
az login
uv sync
uv run uvicorn server:create_app --factory --app-dir ui --port 8501
```

Abre <http://127.0.0.1:8501>. Necesitas acceso al agente y a Application Insights del equipo. Las variables para apuntar a otro agente, los permisos, las demás pestañas y los problemas frecuentes están en [ui/README.md](ui/README.md).

## Despliegue

Cada equipo despliega su agente en una Azure Container App desde su fork, con GitHub Actions (`.github/workflows/deploy-agent.yaml`). El workflow no usa secretos: Azure solo acepta el token OIDC de este repo y de la rama `main`.

| Evento | Qué corre |
|---|---|
| Pull request, push a `main` o `solution`, tags `t*-v*` | tests en contenedor |
| Push a `main` | tests, revisión del reporte de evaluación (`uv run eval --check`), imagen, comprobación de arranque, publicación en el ACR y actualización de la Container App |

La imagen (`devops/Dockerfile`) tiene los stages `test` y `runtime`, escucha en el puerto 8000 con un usuario sin privilegios y se construye con `--build-arg DOMAIN`. Las variables de Azure, los permisos y los problemas frecuentes están en [devops/DESPLIEGUE.md](devops/DESPLIEGUE.md).

## Arquitectura

```
src/agent/
├── domain/          contratos y puertos; no importa nada externo
├── application/     casos de uso; solo conocen los puertos
└── infrastructure/  API, Foundry, búsqueda, persistencia, configuración y bootstrap
```

Las dependencias van `infrastructure → application → domain`, nunca al revés.

| Capa | Qué contiene |
|---|---|
| `domain/` | modelos, errores, puertos, contratos de evaluación y de guardrail |
| `application/` | `chat_service`, `react_runtime`, chunker, ingesta, redacción de datos personales, evaluación y calibración del guardrail |
| `infrastructure/api` | rutas FastAPI y esquemas |
| `infrastructure/llm` | cliente de Foundry, embeddings, credenciales, decision-1 y runtime de Agent Framework |
| `infrastructure/search` | Qdrant, Azure AI Search y búsqueda híbrida |
| `infrastructure/mcp` | cliente de las tools MCP |
| `infrastructure/persistence` | historial en memoria y en Cosmos DB |
| `infrastructure/ingestion`, `evaluation`, `guardrails` | CLIs `ingest` y `eval`, jueces, reporte y guardrail |
| `infrastructure/prompts`, `skills` | un prompt y una skill por dominio |
| `infrastructure/config`, `bootstrap.py` | configuración (`pydantic-settings`) y armado de la app |

## Estructura del repo

```
src/agent/     el agente (ver Arquitectura)
ui/            UI web de prueba (clients/, features/, static/, tests/)
dev/           mock de Foundry, MCP simulado, cliente de consola y visor de chunks
devops/        Dockerfile, compose y la guía de despliegue
evals/         conjuntos de oro, conversaciones, guardrails y reportes
data/          corpus, chunks e índice local
tests/         tests del agente
.github/       workflow de CI/CD
```

## Tests

```bash
uv run pytest            # agente y UI
uv run pytest ui/tests   # solo la UI
docker build -f devops/Dockerfile --target test -t agent:test . && docker run --rm agent:test   # como en el CI
```

Los tests usan dobles de Foundry, MCP, Cosmos y Application Insights: no llaman a Azure. La imagen de tests del CI no incluye `ui/`.

## Documentos del repo

| Archivo | Qué es |
|---|---|
| [ui/README.md](ui/README.md) | la UI: pestañas, variables, permisos y problemas frecuentes |
| [devops/DESPLIEGUE.md](devops/DESPLIEGUE.md) | CI/CD y variables de Azure |
| `RESULTS_*.md` | comparación de `local` contra `azure_search` con las mismas preguntas |
| `.env.example` | todas las variables, comentadas |
