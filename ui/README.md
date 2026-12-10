# UI de prueba del agente

Página web para conversar con el agente de préstamos sin la consola, ver sus trazas en un dashboard y repasar cualquier conversación con la traza de cada turno. Son cuatro pestañas:

| Pestaña | Para qué |
|---|---|
| **Chat** | Conversar con el agente desplegado en Azure. Muestra la intención, las tools que usó, las fuentes, el consumo y los botones de aprobación del asesor. |
| **Dashboard** | Medir latencia, tokens, errores, tools y guardrails con los datos de Application Insights, y abrir la traza de cada turno. |
| **Sesiones** | Elegir una sesión por fecha y hora y ver la conversación tal como fue, con la traza de cada respuesta. |
| **Asesor** | Ver las acciones sensibles que esperan decisión, de todas las sesiones, y aprobarlas o rechazarlas. Es el único lugar donde se decide. |

![Pestaña Chat](docs/img/chat.png)
*Chat: el cliente confirma la solicitud. La tool `submit_loan_application` no se ejecuta y el chat muestra "Pendiente de revisión por un asesor".*

![Pestaña Asesor](docs/img/asesor.png)
*Asesor: cada tarjeta trae el perfil del cliente, lo que se dijo y los botones Rechazar y Aprobar.*

![Pestaña Dashboard](docs/img/dashboard.png)
*Dashboard: latencia, tokens, bloqueos y errores del agente desde Application Insights.*

![Pestaña Sesiones](docs/img/sesiones.png)
*Sesiones: la lista de conversaciones y el detalle de cada una con sus tools y trazas.*

Es una herramienta local de desarrollo, como `dev/chat.py`. No forma parte de la imagen que se despliega en Azure ni toca `src/agent/`.

## Requisitos

- `az login` con tu usuario.
- Acceso al agente desplegado (estar en el grupo del equipo, igual que para `dev/chat.py`).
- Para el Dashboard y Sesiones: rol de lector (`Monitoring Reader` o `Reader`) sobre `appi-team-04`.
- Para el texto de las sesiones: poder leer el contenedor de Cosmos DB `team-04` (rol `Cosmos DB Built-in Data Reader`). Tu usuario ya puede.
- `uv sync` hecho. La UI no agrega dependencias.

## Cómo correrla
La UI no se despliega en Azure: corre en tu máquina y llama al agente que sí está desplegado. Desde `agent-scratch/`:
1. Inicia sesión en Azure. El servidor usa esa sesión para pedir los tokens de Entra ID del agente, Application Insights y Cosmos DB:
   ```bash
   az login
   ```
2. Instala las dependencias (solo la primera vez):
   ```bash
   uv sync
   ```
3. Levanta el servidor:
   ```bash
   uv run uvicorn server:create_app --factory --app-dir ui --port 8501
   ```
4. Abre <http://127.0.0.1:8501>. El indicador de arriba a la derecha debe decir "agente ok". Si sale en rojo, corre `az login` otra vez.

Para detener el servidor, `Ctrl+C`. Si expira la sesión de Azure, vuelve a correr `az login`; no hace falta reiniciar el servidor.

Para entrar directo al dashboard: <http://127.0.0.1:8501/#dashboard>.

Por defecto apunta al agente del equipo 04 en Azure. No hay selector en la página. Si necesitas otro destino, se cambia con variables de entorno al arrancar:

| Variable | Qué es | Por defecto |
|---|---|---|
| `AGENT_URL` | Dirección del agente | `https://ca-agent-chat-04.icybush-2ea2dfc1.eastus2.azurecontainerapps.io` |
| `AGENT_SCOPE` | Scope de Entra de la app que protege al agente. Vacío: se llama sin token | `api://75a6aac0-0069-4557-8390-88b0d3b011a3/.default` |
| `APPINSIGHTS_APP_ID` | Id de la aplicación de Application Insights | `ba1fd944-8049-4ef8-a552-91d9a6f51de7` (`appi-team-04`) |
| `COSMOS_ENDPOINT`, `COSMOS_DATABASE`, `COSMOS_CONTAINER` | Dónde está el historial de las sesiones | `https://cosmos-workshop-jsu3.documents.azure.com:443`, `workshop`, `team-04` |

Ejemplo con un agente local (el MCP y Foundry deben estar levantados aparte):

```bash
AGENT_URL=http://127.0.0.1:8000 AGENT_SCOPE= \
uv run uvicorn server:create_app --factory --app-dir ui --port 8501
```

## Cómo funciona

```
Navegador ──► ui/server.py ──► agente (Azure)        chat, aprobaciones, /health
 (HTML + JS)  sirve la página  + token de Entra
              ├────────────► Application Insights    dashboard y lista de sesiones (KQL)
              │                            + token de Entra
              └────────────► Cosmos DB               texto de cada sesión (historial)
```

El navegador solo habla con `ui/server.py`. El servidor pide los tokens con tu `az login` y los agrega a cada llamada, así que el token nunca llega a la página y no hace falta CORS.

## Pestaña Chat

- La respuesta aparece mientras se escribe (SSE de `/chat/stream`).
- Etiqueta con la intención de cada turno.
- Cada tool sale como `→ nombre(argumentos)` con su estado: resultado, error, "NO SE EJECUTA, pendiente de aprobación" o rechazada. Se despliega para ver su contenido.
- Fuentes citadas (documento y sección).
- Tiempo hasta el primer texto, tiempo total, tokens y modelo.
- Aviso amarillo cuando un guardrail bloquea el mensaje o la respuesta.
- Cuando el agente deja una acción sensible pendiente, el chat solo muestra "Pendiente de revisión por un asesor". **No hay botones de decisión en el chat:** el cliente no aprueba lo suyo. La decisión se toma en la pestaña Asesor. Cuando el asesor decide una acción de la sesión que tienes abierta, la tarjeta pasa a "Aprobada" o "Rechazada" y debajo aparece lo que el agente le responde al cliente. Si recargas la página o abres otra sesión, esa respuesta ya no llega al chat: se ve en la pestaña Sesiones.
- Errores (HTTP o a mitad del streaming) en rojo, con su tipo y detalle.
- Indicador de estado del agente (`/health`) arriba a la derecha, cada 30 s.
- **Nueva sesión** vacía la conversación y empieza otro `session_id`.

Enter envía el mensaje y Shift+Enter hace un salto de línea. El límite es de 2 000 caracteres, como el de la API.


## Pestaña Dashboard

Selector de rango (1 h, 6 h, 24 h, 7 d, 30 d) y botón **Refrescar**. Se carga la primera vez que se abre la pestaña.

**Qué datos cuenta.** Solo lo que llegó al agente de `AGENT_URL`. Application Insights recibe también la telemetría de quien corre el agente en su laptop con la misma cadena de conexión (el `.env` la trae). Para no mezclarla, cada consulta se limita a los pedidos HTTP cuya URL es la del agente. Cuenta todo lo que le llegue, venga de la UI, de `dev/chat.py` o de otro compañero. Los `GET /health` (sondeos de la Container App y de quien consulte el estado) también cuentan en "Pedidos HTTP".

| Panel | Qué muestra |
|---|---|
| Tarjetas | Turnos, decisiones de asesor, con error, bloqueados, latencia p50 y p95, tokens de entrada y de salida, llamadas al modelo |
| Latencia por turno | p50 y p95 en el tiempo |
| Turnos en el tiempo | Normales, bloqueados y con error |
| Tokens en el tiempo | Entrada y salida |
| Latencia por intención | p50 y p95 de cada intención |
| Dónde se va el tiempo | Suma por categoría: Foundry chat, decision-1 (guardrails), embeddings, AI Search, Cosmos DB, MCP, credenciales |
| Tools | Llamadas y p95 por tool y estado |
| Guardrails | Revisiones y bloqueos de entrada y de salida |
| Pedidos HTTP | Códigos de `/chat`, `/chat/stream`, `/chat/actions` y `/health` del agente (no de la UI) |
| Errores | Turnos fallidos y excepciones |
| Turnos recientes | Los últimos 50. Clic en uno: traza en cascada con todos sus spans y sus atributos |

Cómo leerlo:
- **Turno** es el span `chat.turn`. Una **decisión** es `chat.decision` (el asesor aprobó o rechazó).
- Un turno bloqueado por un guardrail cuenta como bloqueado y no como error: terminó bien con la negativa.
- En "Turnos recientes", `ok` significa que el turno terminó. Un error de una tool no lo cambia; se ve en la columna Tools.
- "Dónde se va el tiempo" suma las llamadas de red de todos los turnos. Pueden solaparse, así que no es el tiempo de pared.
- Application Insights tarda unos minutos en mostrar un turno nuevo.

## Marca

La paleta (negro, magenta y turquesa) está en las variables del inicio de `static/css/styles.css`; los colores de los gráficos, en `COLORS` de `static/js/dashboard.js`. Los tonos se estimaron a ojo desde el logo, no salen de una guía de marca. El logo de `static/img/credicorp-logo.svg` es una recreación en SVG hecha a mano: para usar el oficial, reemplaza ese archivo (o cambia el `src` en `index.html`). El rojo y el ámbar de los errores y bloqueos no cambian, porque tienen significado.

## Pestaña Sesiones

Para repasar una conversación tal como fue y ver la traza de cada respuesta.

**Filtros.** Rango (1 h, 6 h, 24 h, 7 d, 30 d) **o** fecha y hora exactas con **Desde**, **Hasta** y **Aplicar fechas** (hora local de tu navegador; el servidor las convierte a UTC; máximo 90 días). Además, búsqueda por id de sesión y "Solo con problemas" (errores, bloqueos o acción pendiente). Muestra hasta 200 sesiones, las más recientes primero.

**Lista.** Por sesión: inicio, turnos (incluye decisiones del asesor), duración, id corto, intenciones y marcas de error, bloqueo y acción pendiente. Pasa el mouse sobre una fila para ver el id completo y la última actividad.

**Conversación.** Al elegir una sesión se ven las burbujas en orden. En cada respuesta del agente:
- Intención, aviso de guardrail y la acción que pidió.
- Las tools con sus argumentos y su resultado (el resultado viene recortado a 600 caracteres).
- Duración, tokens, llamadas al modelo y cuántas fuentes citó (solo el número: el agente no guarda cuáles).
- **Ver traza**: el mismo árbol de spans del dashboard.

Las decisiones del asesor salen como una franja ("Asesor aprobó la acción") seguida de la respuesta del agente. Si la sesión terminó con una acción sin decidir, aparece una tarjeta al final.

**De dónde sale cada dato.** El texto está en Cosmos DB y las horas, métricas y trazas en Application Insights, que no guarda el texto a propósito. El servidor los une por orden (Cosmos no guarda hora por mensaje). Por eso:
- Un mensaje bloqueado por el guardrail de entrada, o un turno que falló antes de guardarse, no tiene texto en ninguna parte: se muestra como "mensaje bloqueado" o "no disponible", con su traza.
- Si el texto no coincide con los turnos de la telemetría, la sesión se marca "no se pudo alinear" y se muestran los mensajes en orden y, aparte, los turnos con su traza.
- Si la sesión no está en Cosmos, se muestra solo la telemetría.

## Pestaña Asesor

Las acciones sensibles que esperan decisión, de **todas** las sesiones, separadas del chat del cliente. El número junto al nombre de la pestaña es la cantidad pendiente y se actualiza solo cada 20 s.

Cada tarjeta muestra:
- Quién la pide (`CUS-xxxx`), qué pide (producto, monto y plazo) y desde cuándo espera (marca "antigua" si pasa de 24 h).
- El perfil con que el agente la armó (banda, máximo preaprobado, endeudamiento, préstamos activos), tomado de la conversación.
- Un aviso rojo si el monto **supera el máximo preaprobado**: aprobarla haría que el banco la rechace.
- Lo último que dijo el cliente y lo último que respondió el agente, y **Ver conversación**, que abre la sesión completa en la pestaña Sesiones.

![Pestaña Asesor](docs/img/asesor.png)

**Rechazar** y **Aprobar** piden confirmación. Al confirmar, el diálogo se cierra y la tarjeta pasa a "Aprobando… N s" mientras el agente registra la acción y le avisa al cliente. La pantalla no se bloquea: puedes decidir otras tarjetas o cambiar de pestaña. Si falla, el error aparece en la misma tarjeta. Después se ve el resultado (por ejemplo `Registrada con el id LOA-9001`) y lo que el agente le dijo al cliente, en "Decididas desde que abriste la página" (esa lista vive solo en la página abierta). Si otra persona ya decidió la acción, la UI lo avisa y actualiza la lista.

**Ojo con dos cosas:**
- **Aprobar ejecuta la acción de verdad** en el MCP al que apunte el agente de la UI. Contra el agente de Azure es el MCP compartido: la solicitud queda registrada.
- **La decisión la ejecuta el agente al que apunta la UI** (`AGENT_URL`), no el que creó la acción. Las acciones pendientes viven en el Cosmos compartido y la lista incluye las de cualquier agente que lo use, por ejemplo un agente local con el MCP mock. Decidir una acción con un agente distinto del que la creó la ejecuta contra otro MCP y deja el historial de esa sesión diciendo que se registró algo que quizá no existe en el MCP real. Antes de aprobar, mira desde qué agente se creó (en **Ver conversación**, la traza muestra el host).

No hay identidad de asesor: la decisión sale con tu sesión de Azure y el agente no guarda quién decidió.

## Estructura

```
ui/
├── server.py            punto de entrada: crea la app, sirve la página y reenvía /api/* (token de Entra incluido)
├── clients/             acceso a las fuentes de datos
│   ├── insights.py      API de consulta de Application Insights y token de Entra
│   ├── cosmos.py        historial de sesiones y acciones pendientes en Cosmos DB
│   └── customers.py     ficha de ejemplo del cliente y perfil crediticio desde el MCP
├── features/            lógica de cada pestaña
│   ├── dashboard.py     consultas KQL del dashboard y forma de sus resultados
│   ├── sessions.py      lista de sesiones y unión de telemetría y texto
│   └── advisor.py       acciones pendientes de todas las sesiones
├── static/
│   ├── index.html       la página con las cuatro pestañas
│   ├── js/
│   │   ├── app.js       chat, SSE, pestañas y respuesta tras la decisión del asesor
│   │   ├── charts.js    gráficos SVG sin librerías
│   │   ├── dashboard.js dashboard y traza en cascada
│   │   ├── sessions.js  lista de sesiones y conversación con traza
│   │   └── advisor.js   acciones pendientes y decisión
│   ├── css/styles.css   estilos y paleta (variables al inicio)
│   └── img/             logo de la cabecera y rombo usado como favicon
├── docs/img/            pantallazos de este README
└── tests/               tests del servidor y de cada módulo
```

`server.py` queda en la raíz de `ui/` para que el comando `uvicorn server:create_app --app-dir ui` no cambie. Los módulos de `clients/` y `features/` se importan como `from clients.insights import ...` y `from features import dashboard`. Los scripts de `static/js/` son globales, sin bundler: el orden de los `<script>` en `index.html` importa.

API del servidor:

| Ruta | Hace |
|---|---|
| `GET /api/health` | `/health` del agente |
| `POST /api/chat/stream` | `/chat/stream` del agente, con los eventos SSE tal como llegan |
| `GET /api/advisor/pending` | Acciones sensibles pendientes de todas las sesiones, con su perfil y contexto |
| `POST /api/advisor/actions` | `/chat/actions` del agente: aprobar o rechazar. Es la única ruta que decide |
| `GET /api/dashboard?range=24h` | Todos los paneles del dashboard |
| `GET /api/dashboard/trace/{operation_id}` | Spans de un turno (`operation_id` de 32 caracteres hexadecimales) |
| `GET /api/sessions` | Lista de sesiones. Parámetros: `range` o `start` y `end` (ISO 8601), `q`, `problems` |
| `GET /api/sessions/{session_id}` | La conversación de una sesión (`session_id` UUID en minúsculas) |

## Tests

```bash
uv run pytest            # incluye ui/tests
uv run pytest ui/tests   # solo la UI
```

Los tests usan transportes simulados: no llaman a Azure. `pytest` ignora `ui/tests` si la carpeta no existe, que es el caso de la imagen de tests del CI (`devops/Dockerfile` no copia `ui/`).

## Problemas frecuentes

| Síntoma | Causa y solución |
|---|---|
| Indicador rojo: "No se pudo obtener el token… corre az login" | No hay sesión de Azure CLI. Corre `az login` |
| `401` o `403` del agente | El scope es incorrecto o tu usuario no está en el grupo del equipo |
| Dashboard: "Tu usuario no puede leer appi-team-04" | Falta el rol `Monitoring Reader` (o `Reader`) sobre el recurso. Pídelo a plataforma |
| El primer mensaje tarda mucho o falla por tiempo | Arranque en frío de la Container App, o `az` tardando en dar el token (7 a 9 s en algunas máquinas). Repite el mensaje |
| Una tool sale con error "El servicio del banco no responde" | Error transitorio del MCP compartido, no de la UI. El agente no inventa datos y lo explica |
| Sesiones: "Tu usuario no puede leer el historial en Cosmos DB" | Falta el rol `Cosmos DB Built-in Data Reader` sobre el contenedor `team-04` |
| Sesiones: la conversación sale "sin alinear" | Hay mensajes guardados que no corresponden a los turnos de la telemetría (por ejemplo, un turno cuya telemetría venció). Los mensajes se muestran igual, sin botones de traza por burbuja |
| Dashboard sin datos en 24 h | No hubo turnos en el agente desplegado. Prueba 7 d o 30 d, o manda un mensaje desde Chat |
| `address already in use` | Ya hay algo en el puerto 8501. Usa `--port 8502` |

## Límites conocidos

- El dashboard filtra por la URL del agente. Si apuntas la UI a un agente local, filtra por `127.0.0.1:8000` y solo verá turnos que lleguen a esa dirección con telemetría activa. No lo he probado.
- La pestaña Chat no reabre sesiones: al recargar la página se pierde la conversación en pantalla. Para repasar una anterior usa la pestaña Sesiones.
- La pestaña Sesiones muestra las conversaciones completas de todos los que usan el agente desplegado, no solo las tuyas.
- Sin autenticación propia: cualquiera que abra el puerto 8501 en tu máquina usa tu sesión de Azure. Corre el servidor solo en `127.0.0.1` (valor por defecto de `uvicorn`).
- Probada en Chrome. No se revisó la vista en móvil.
