"use strict";

/* Pestaña Dashboard: pide /api/dashboard y dibuja. Solo cuenta lo que llegó al agente desplegado. */

const RANGE_LABEL = { "1h": "última hora", "6h": "últimas 6 horas", "24h": "últimas 24 horas", "7d": "últimos 7 días", "30d": "últimos 30 días" };
const BIN_MS = { "5m": 5 * 60e3, "15m": 15 * 60e3, "1h": 3600e3, "6h": 6 * 3600e3, "1d": 86400e3 };
const RANGE_MS = { "1h": 3600e3, "6h": 6 * 3600e3, "24h": 86400e3, "7d": 7 * 86400e3, "30d": 30 * 86400e3 };
const COLORS = { p50: "#22cfc2", p95: "#e5389b", ok: "#22cfc2", error: "#d92d20", blocked: "#f5b301", input: "#4fb3d9", output: "#e5389b" };  // paleta del logo de Credicorp; rojo y ámbar conservan su significado

const dashboardState = { range: "24h", loading: false, again: false, loadedOnce: false };

// ---------- formatos ----------

const fmtInt = (value) => Math.round(value || 0).toLocaleString("es-PE");
const fmtPct = (part, total) => (total ? `${((part / total) * 100).toFixed(1)} %` : "0 %");

function fmtMs(value) {
  if (value === null || value === undefined) return "—";
  if (value < 1000) return `${Math.round(value)} ms`;
  if (value < 60000) return `${(value / 1000).toFixed(1)} s`;
  return `${(value / 60000).toFixed(1)} min`;
}

/** "2026-12-10T02:43:39.372312Z" → ms desde 1970. Se recorta a milisegundos para que todos los navegadores lo lean. */
function parseTime(text) {
  return Date.parse(String(text).replace(/(\.\d{3})\d+/, "$1"));
}

function fmtTime(ms, withDate) {
  const date = new Date(ms);
  const hour = date.toLocaleTimeString("es-PE", { hour: "2-digit", minute: "2-digit", hour12: false });
  return withDate ? `${date.toLocaleDateString("es-PE", { day: "2-digit", month: "2-digit" })} ${hour}` : hour;
}

// ---------- series con huecos rellenos ----------

/** Un punto por intervalo, también los vacíos: turnos 0 y latencia null (la línea se corta). */
function fillSeries(data) {
  const bin = BIN_MS[data.bin];
  const end = Math.floor(parseTime(data.generated_at) / bin) * bin;
  const start = Math.floor((end - RANGE_MS[data.range]) / bin) * bin + bin;
  const byTime = new Map(data.series.map((row) => [parseTime(row.timestamp), row]));
  const rows = [];
  for (let time = start; time <= end; time += bin) rows.push({ time, ...(byTime.get(time) || null) });
  const withDate = bin >= 3600e3 * 6 || RANGE_MS[data.range] > 86400e3;
  return {
    rows,
    labels: rows.map((row) => fmtTime(row.time, withDate)),
    tooltipLabels: rows.map((row) => fmtTime(row.time, true)),
  };
}

// ---------- piezas de la página ----------

function card(label, value, detail) {
  const node = el("div", "kpi");
  node.append(el("div", "kpi-label", label), el("div", "kpi-value", value));
  if (detail) node.append(el("div", "kpi-detail", detail));
  return node;
}

function table(headers, rows, onRow) {
  const node = el("table", "data");
  const head = el("tr");
  headers.forEach((header) => head.append(el("th", header.numeric ? "num" : "", header.label)));
  const thead = el("thead");
  thead.append(head);
  node.append(thead);
  const body = el("tbody");
  if (!rows.length) {
    const empty = el("tr");
    const cell = el("td", "muted", "Sin datos");
    cell.colSpan = headers.length;
    empty.append(cell);
    body.append(empty);
  }
  for (const row of rows) {
    const tr = el("tr");
    row.cells.forEach((cell, index) => {
      const td = el("td", headers[index].numeric ? "num" : "");
      if (cell instanceof Node) td.append(cell); else td.textContent = cell;
      tr.append(td);
    });
    if (onRow) { tr.classList.add("clickable"); tr.addEventListener("click", () => onRow(row)); }
    body.append(tr);
  }
  node.append(body);
  return node;
}

function badge(text, kind) {
  return el("span", `badge ${kind || ""}`, text);
}

function panel(title, subtitle) {
  const box = el("section", "card");
  box.append(el("h3", null, title));
  if (subtitle) box.append(el("p", "muted small", subtitle));
  return box;
}

// ---------- render ----------

function render(data) {
  const root = $("#dash-content");
  root.replaceChildren();
  $("#dash-updated").textContent = `${RANGE_LABEL[data.range]} · actualizado ${fmtTime(Date.now(), false)}`;
  $("#dash-host").textContent = data.host;
  const k = data.kpis;
  if (!k.turns) {
    root.append(el("div", "banner info", `No hay turnos en el agente desplegado en las ${RANGE_LABEL[data.range]}. Prueba un rango más amplio o manda un mensaje desde la pestaña Chat.`));
  }

  const kpis = el("div", "kpis");
  kpis.append(
    card("Turnos", fmtInt(k.turns), k.decisions ? `${fmtInt(k.decisions)} ${k.decisions === 1 ? "decisión" : "decisiones"} de asesor` : ""),
    card("Con error", fmtInt(k.errors), fmtPct(k.errors, k.turns)),
    card("Bloqueados", fmtInt(k.blocked), `guardrail · ${fmtPct(k.blocked, k.turns)}`),
    card("Latencia p50", fmtMs(k.p50_ms), `promedio ${fmtMs(k.avg_ms)}`),
    card("Latencia p95", fmtMs(k.p95_ms)),
    card("Tokens de entrada", fmtInt(k.tokens_in), k.turns ? `${fmtInt(k.tokens_in / k.turns)} por turno` : ""),
    card("Tokens de salida", fmtInt(k.tokens_out), k.turns ? `${fmtInt(k.tokens_out / k.turns)} por turno` : ""),
    card("Llamadas al modelo", fmtInt(k.llm_calls), k.turns ? `${(k.llm_calls / k.turns).toFixed(1)} por turno` : ""),
  );
  root.append(kpis);

  const { rows, labels, tooltipLabels } = fillSeries(data);
  const grid = el("div", "grid2");

  const latency = panel("Latencia por turno", "p50 y p95 de la duración del turno completo.");
  const latencyChart = el("div");
  latency.append(latencyChart);
  lineChart(latencyChart, {
    labels, tooltipLabels, yFormat: fmtMs,
    series: [
      { name: "p50", color: COLORS.p50, values: rows.map((row) => row.p50_ms ?? null) },
      { name: "p95", color: COLORS.p95, values: rows.map((row) => row.p95_ms ?? null) },
    ],
  });

  const volume = panel("Turnos en el tiempo", "Normales, con error y bloqueados por un guardrail.");
  const volumeChart = el("div");
  volume.append(volumeChart);
  stackedBars(volumeChart, {
    labels, tooltipLabels, yFormat: fmtInt,
    series: [
      { name: "normales", color: COLORS.ok, values: rows.map((row) => Math.max(0, (row.turns || 0) - (row.errors || 0) - (row.blocked || 0))) },
      { name: "bloqueados", color: COLORS.blocked, values: rows.map((row) => row.blocked || 0) },
      { name: "con error", color: COLORS.error, values: rows.map((row) => row.errors || 0) },
    ],
  });

  const tokens = panel("Tokens en el tiempo", "Entrada y salida del modelo, sumados por intervalo.");
  const tokensChart = el("div");
  tokens.append(tokensChart);
  stackedBars(tokensChart, {
    labels, tooltipLabels, yFormat: fmtInt,
    series: [
      { name: "entrada", color: COLORS.input, values: rows.map((row) => row.tokens_in || 0) },
      { name: "salida", color: COLORS.output, values: rows.map((row) => row.tokens_out || 0) },
    ],
  });

  const byIntent = panel("Latencia por intención", "Un turno que llama tools y guardrails tarda más que un saludo.");
  const byIntentChart = el("div");
  byIntent.append(byIntentChart);
  horizontalBars(byIntentChart, {
    format: fmtMs,
    series: [{ name: "p50", color: COLORS.p50 }, { name: "p95", color: COLORS.p95 }],
    rows: data.by_intent.map((row) => ({ label: `${row.intent} (${fmtInt(row.turns)})`, values: [row.p50_ms, row.p95_ms],
      note: `${fmtInt(row.avg_tokens_in)} tokens de entrada y ${fmtInt(row.avg_tokens_out)} de salida por turno` })),
  });

  const breakdown = panel("Dónde se va el tiempo", "Suma de las llamadas de red de todos los turnos (pueden solaparse).");
  const breakdownChart = el("div");
  breakdown.append(breakdownChart);
  horizontalBars(breakdownChart, {
    format: fmtMs,
    series: [{ name: "tiempo total", color: COLORS.p50 }],
    rows: data.time_breakdown.map((row) => ({ label: row.category, values: [row.total_ms], note: `${fmtInt(row.calls)} llamadas · p95 ${fmtMs(row.p95_ms)}` })),
  });

  grid.append(latency, volume, tokens, byIntent, breakdown);
  root.append(grid);

  const tables = el("div", "grid2");
  const tools = panel("Tools", "Estado con el que terminó cada llamada.");
  tools.append(table(
    [{ label: "Tool" }, { label: "Estado" }, { label: "Llamadas", numeric: true }, { label: "p95", numeric: true }],
    data.tools.map((row) => ({ cells: [row.tool, badge(row.status, row.status), fmtInt(row.calls), fmtMs(row.p95_ms)] })),
  ));
  const guardrails = panel("Guardrails", "decision-1 revisa cada mensaje (entrada) y cada respuesta (salida).");
  guardrails.append(table(
    [{ label: "Capa" }, { label: "Revisiones", numeric: true }, { label: "Bloqueos", numeric: true }, { label: "Tasa", numeric: true }, { label: "p95", numeric: true }],
    data.guardrails.map((row) => ({ cells: [row.layer.replace("guardrail.", ""), fmtInt(row.checks), fmtInt(row.blocked), fmtPct(row.blocked, row.checks), fmtMs(row.p95_ms)] })),
  ));
  const http = panel("Pedidos HTTP", "Lo que recibió el agente desplegado.");
  http.append(table(
    [{ label: "Ruta" }, { label: "Código" }, { label: "Pedidos", numeric: true }, { label: "p95", numeric: true }],
    data.http.map((row) => ({ cells: [row.name, badge(row.code, Number(row.code) >= 400 ? "error" : "ok"), fmtInt(row.calls), fmtMs(row.p95_ms)] })),
  ));
  const errors = panel("Errores", "Turnos fallidos y excepciones.");
  errors.append(table(
    [{ label: "Tipo" }, { label: "Origen" }, { label: "Veces", numeric: true }, { label: "Última vez" }],
    data.errors.map((row) => ({ cells: [row.error_kind, row.source, fmtInt(row.total), fmtTime(parseTime(row.last_seen), true)] })),
  ));
  tables.append(tools, guardrails, http, errors);
  root.append(tables);

  const recent = panel("Turnos recientes", "Haz clic en un turno para ver su traza completa.");
  recent.append(table(
    [{ label: "Hora" }, { label: "Tipo" }, { label: "Intención" }, { label: "Duración", numeric: true }, { label: "Tokens (ent./sal.)", numeric: true }, { label: "Tools" }, { label: "Estado" }],
    data.recent.map((row) => ({
      operation: row.operation_Id,
      cells: [
        fmtTime(parseTime(row.timestamp), true),
        row.span === "chat.decision" ? "decisión" : "turno",
        row.intent ? badge(row.intent) : "—",
        fmtMs(row.duration_ms),
        `${fmtInt(row.tokens_in)} / ${fmtInt(row.tokens_out)}`,
        row.tools || "—",
        turnStatus(row),
      ],
    })),
    (row) => openTrace(row.operation),
  ));
  root.append(recent);
}

function turnStatus(row) {
  if (!row.ok) return badge(row.error || "error", "error");
  if (row.blocked) return badge(`bloqueado: ${row.blocked}`, "warn");
  return badge("ok", "ok");
}

// ---------- traza de un turno ----------

/** Árbol de spans por parent → id. Los que no tienen padre en el conjunto (el pedido HTTP) son las raíces. */
function buildTree(spans) {
  const byId = new Map(spans.map((span) => [span.id, { ...span, time: parseTime(span.timestamp), children: [] }]));
  const roots = [];
  for (const node of byId.values()) {
    const parent = byId.get(node.parent);
    (parent && parent !== node ? parent.children : roots).push(node);
  }
  const sort = (nodes) => { nodes.sort((a, b) => a.time - b.time); nodes.forEach((node) => sort(node.children)); };
  sort(roots);
  return roots;
}

function flatten(nodes, depth = 0, out = []) {
  for (const node of nodes) { out.push({ node, depth }); flatten(node.children, depth + 1, out); }
  return out;
}

function renderTrace(operationId, spans) {
  const body = $("#trace-body");
  body.replaceChildren();
  $("#trace-title").textContent = `Traza ${operationId}`;
  if (!spans.length) { body.append(el("p", "muted", "No hay spans para este turno (¿venció la retención?).")); return; }
  const rows = flatten(buildTree(spans));
  const start = Math.min(...rows.map(({ node }) => node.time));
  const end = Math.max(...rows.map(({ node }) => node.time + (node.duration_ms || 0)));
  const total = Math.max(end - start, 1);
  body.append(el("p", "muted small", `Duración total ${fmtMs(total)} · ${rows.length} spans. Haz clic en un span para ver sus atributos.`));
  const list = el("div", "waterfall");
  for (const { node, depth } of rows) {
    const row = el("div", "wf-row");
    const name = el("div", "wf-name");
    name.style.paddingLeft = `${depth * 14}px`;
    name.append(el("code", null, node.name), node.type ? el("span", "badge", node.type) : "");
    if (!node.ok) name.append(badge("error", "error"));
    const track = el("div", "wf-track");
    const bar = el("div", `wf-bar${node.ok ? "" : " bad"}`);
    bar.style.left = `${((node.time - start) / total) * 100}%`;
    bar.style.width = `${Math.max(((node.duration_ms || 0) / total) * 100, 0.4)}%`;
    bar.title = `${node.name}: ${fmtMs(node.duration_ms)}`;
    track.append(bar);
    row.append(name, track, el("div", "wf-ms", fmtMs(node.duration_ms)));
    const details = el("pre", "wf-details");
    details.hidden = true;
    const attributes = { ...(node.attributes || {}) };
    if (node.target) attributes.target = node.target;
    if (node.message) attributes.message = node.message;
    details.textContent = Object.keys(attributes).length ? JSON.stringify(attributes, null, 2) : "(sin atributos)";
    row.addEventListener("click", () => { details.hidden = !details.hidden; });
    list.append(row, details);
  }
  body.append(list);
}

async function openTrace(operationId) {
  const dialog = $("#trace");
  $("#trace-body").replaceChildren(el("p", "muted", "Cargando traza…"));
  $("#trace-title").textContent = `Traza ${operationId}`;
  if (!dialog.open) dialog.showModal();
  try {
    const response = await fetch(`/api/dashboard/trace/${operationId}`);
    const body = await response.json();
    if (!response.ok) throw new Error(describeError(response.status, body));
    renderTrace(operationId, body);
  } catch (error) {
    $("#trace-body").replaceChildren(el("div", "banner error", error.message || "No se pudo cargar la traza."));
  }
}

// ---------- carga ----------

async function loadDashboard() {
  if (dashboardState.loading) { dashboardState.again = true; return; }  // cambió el rango mientras cargaba: se repite al terminar
  dashboardState.loading = true;
  dashboardState.again = false;
  const refresh = $("#dash-refresh");
  refresh.disabled = true;
  $("#dash-updated").textContent = "consultando Application Insights…";
  try {
    const response = await fetch(`/api/dashboard?range=${dashboardState.range}`);
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(describeError(response.status, body));
    render(body);
    dashboardState.loadedOnce = true;
  } catch (error) {
    $("#dash-content").replaceChildren(el("div", "banner error", error.message || "No se pudo cargar el dashboard."));
    $("#dash-updated").textContent = "";
  } finally {
    dashboardState.loading = false;
    refresh.disabled = false;
    if (dashboardState.again) loadDashboard();
  }
}

document.querySelectorAll("#dash-ranges button").forEach((button) => {
  button.addEventListener("click", () => {
    dashboardState.range = button.dataset.range;
    document.querySelectorAll("#dash-ranges button").forEach((other) => other.classList.toggle("active", other === button));
    loadDashboard();
  });
});
$("#dash-refresh").addEventListener("click", loadDashboard);
$("#trace-close").addEventListener("click", () => $("#trace").close());
$("#trace").addEventListener("click", (event) => { if (event.target === $("#trace")) $("#trace").close(); });

// carga la primera vez que se abre la pestaña (o al abrir la página directamente en #dashboard)
document.addEventListener("tabchange", (event) => { if (event.detail === "dashboard" && !dashboardState.loadedOnce) loadDashboard(); });
if ($("#tab-dashboard").classList.contains("active")) loadDashboard();
