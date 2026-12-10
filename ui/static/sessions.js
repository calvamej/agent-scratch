"use strict";

/* Pestaña Sesiones: elegir una sesión por fecha y hora, y ver la conversación tal como fue, con la traza de cada turno.
   El texto sale de Cosmos DB y las métricas de Application Insights; el servidor los une (ver ui/sessions.py). */

const sessionsState = { range: "24h", loading: false, again: false, loadedOnce: false, selected: null, rows: [] };

const fmtClock = (text) => new Date(parseTime(text)).toLocaleString("es-PE", {
  day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
});

const shortId = (id) => `${id.slice(0, 8)}…`;

// ---------- filtros ----------

/** Lo que el servidor necesita: el rango, o fecha y hora exactas (el navegador las da en hora local → se pasan a UTC). */
function sessionQuery() {
  const params = new URLSearchParams();
  const start = $("#ses-start").value;
  const end = $("#ses-end").value;
  if (start || end) {
    if (start) params.set("start", new Date(start).toISOString());
    if (end) params.set("end", new Date(end).toISOString());
  } else {
    params.set("range", sessionsState.range);
  }
  const text = $("#ses-search").value.trim().toLowerCase();
  if (text) params.set("q", text);
  if ($("#ses-problems").checked) params.set("problems", "true");
  return params;
}

function showBanner(message, kind) {
  const box = $("#ses-banner");
  box.replaceChildren();
  if (message) box.append(el("div", `banner ${kind}`, message));
}

// ---------- lista ----------

function flags(row) {
  const box = el("div", "ses-flags");
  if (row.errors) box.append(badge(`${row.errors} con error`, "error"));
  if (row.blocked) box.append(badge(`${row.blocked} bloqueado${row.blocked > 1 ? "s" : ""}`, "warn"));
  if (row.pending) box.append(badge("acción pendiente", "pending_approval"));
  for (const intent of row.intents) box.append(badge(intent));
  return box;
}

function renderList(body) {
  sessionsState.rows = body.sessions;
  const list = $("#ses-list");
  const count = body.sessions.length;
  $("#ses-count").textContent = count === body.limit
    ? `Las ${count} más recientes del intervalo (hay un tope de ${body.limit}: acota las fechas para ver otras).`
    : `${count} ${count === 1 ? "sesión" : "sesiones"} en el intervalo.`;
  const node = table(
    [{ label: "Inicio" }, { label: "Turnos", numeric: true }, { label: "Duración", numeric: true }, { label: "Sesión y estado" }],
    body.sessions.map((row) => {
      const cell = el("div");
      cell.append(el("span", "id", shortId(row.session_Id)), flags(row));
      return {
        id: row.session_Id,
        cells: [el("span", "when", fmtClock(row.started)), fmtInt(row.turns + row.decisions), fmtMs(row.total_ms), cell],
      };
    }),
    (row) => selectSession(row.id),
  );
  node.querySelectorAll("tbody tr").forEach((tr, index) => {
    const row = body.sessions[index];
    if (!row) return;
    tr.dataset.session = row.session_Id;
    tr.title = `${row.session_Id}\nInicio: ${fmtClock(row.started)}\nÚltima actividad: ${fmtClock(row.last_activity)}`;
    if (row.session_Id === sessionsState.selected) tr.classList.add("selected");
  });
  list.replaceChildren(node);
}

async function loadSessions() {
  if (sessionsState.loading) { sessionsState.again = true; return; }  // cambió un filtro mientras cargaba: se repite al terminar
  sessionsState.loading = true;
  sessionsState.again = false;
  $("#ses-refresh").disabled = $("#ses-apply").disabled = true;
  $("#ses-updated").textContent = "consultando…";
  showBanner("");
  try {
    const response = await fetch(`/api/sessions?${sessionQuery()}`);
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(describeError(response.status, body));
    renderList(body);
    $("#ses-updated").textContent = `actualizado ${fmtTime(Date.now(), false)}`;
    sessionsState.loadedOnce = true;
  } catch (error) {
    $("#ses-list").replaceChildren();
    $("#ses-count").textContent = "—";
    showBanner(error.message || "No se pudo cargar la lista de sesiones.", "error");
    $("#ses-updated").textContent = "";
  } finally {
    sessionsState.loading = false;
    $("#ses-refresh").disabled = $("#ses-apply").disabled = false;
    if (sessionsState.again) loadSessions();
  }
}

// ---------- conversación ----------

function toolBox(tool) {
  const node = el("details", "tool");
  const summary = el("summary");
  summary.append(el("code", null, `→ ${tool.name}(${formatArguments(tool.arguments)})`), el("span", `badge ${tool.status}`, STATUS_LABEL[tool.status] || tool.status));
  node.append(summary, el("pre", null, prettyContent(tool.content)));
  if (tool.status !== "ok") node.open = true;
  return node;
}

/** Sin el detalle de Cosmos, al menos los estados que registró la telemetría (name:status). */
function statusChips(statuses) {
  const box = el("div", "tools");
  for (const item of statuses) {
    const [name, status] = item.split(":");
    const chip = el("div", "tool");
    const summary = el("div");
    summary.style.padding = "6px 10px";
    summary.append(el("code", null, `→ ${name}`), " ", el("span", `badge ${status}`, STATUS_LABEL[status] || status));
    chip.append(summary);
    box.append(chip);
  }
  return box;
}

function userBubble(event) {
  const wrapper = el("div", "msg user");
  if (event.user !== null) {
    wrapper.append(el("div", "bubble", event.user));
  } else if (event.blocked === "input") {
    wrapper.append(el("div", "bubble missing", "Mensaje bloqueado por el guardrail de entrada. El texto del cliente no se guarda."));
  } else if (!event.ok) {
    wrapper.append(el("div", "bubble missing", "El turno falló antes de guardarse. El texto del cliente no está disponible."));
  } else {
    wrapper.append(el("div", "bubble missing", "Texto del cliente no disponible."));
  }
  wrapper.append(el("div", "stamp", fmtClock(event.timestamp)));
  return wrapper;
}

function agentBubble(event) {
  const wrapper = el("div", "msg agent");
  const meta = el("div", "meta");
  if (event.intent) meta.append(el("span", "badge", event.intent));
  if (event.blocked) meta.append(el("span", "badge warn", `bloqueado por el guardrail de ${event.blocked === "input" ? "entrada" : "salida"}`));
  if (!event.ok) meta.append(el("span", "badge error", event.error || "error"));
  if (event.pending_action) meta.append(el("span", "badge pending_approval", `pidió ${event.pending_action}`));
  wrapper.append(meta);
  if (event.tools.length) {
    const tools = el("div", "tools");
    event.tools.forEach((tool) => tools.append(toolBox(tool)));
    wrapper.append(tools);
  } else if (event.tool_statuses.length) {
    wrapper.append(statusChips(event.tool_statuses));
  }
  if (event.answer !== null) {
    wrapper.append(el("div", `bubble${event.blocked ? " blocked" : ""}`, event.answer));
  } else if (!event.ok) {
    wrapper.append(el("div", "bubble error", `El turno terminó con error${event.error ? `: ${event.error}` : ""}.`));
  } else if (event.blocked === "input") {
    wrapper.append(el("div", "bubble missing blocked", "Respuesta estándar de rechazo del guardrail (no se guarda)."));
  } else {
    wrapper.append(el("div", "bubble missing", "Respuesta no disponible."));
  }
  const stamp = el("div", "stamp");
  const parts = [fmtMs(event.duration_ms)];
  if (event.tokens_in || event.tokens_out) parts.push(`${fmtInt(event.tokens_in)} tokens de entrada, ${fmtInt(event.tokens_out)} de salida`);
  if (event.llm_calls) parts.push(`${event.llm_calls} ${event.llm_calls === 1 ? "llamada" : "llamadas"} al modelo`);
  if (event.citations) parts.push(`${event.citations} ${event.citations === 1 ? "fuente citada" : "fuentes citadas"}`);
  stamp.append(el("span", null, parts.join(" · ")));
  const trace = el("button", "btn secondary small", "Ver traza");
  trace.type = "button";
  trace.addEventListener("click", () => openTrace(event.operation_id));
  stamp.append(trace);
  wrapper.append(stamp);
  return wrapper;
}

function renderEvent(event) {
  const nodes = [];
  if (event.type === "decision") {
    const approved = event.decision === "approve";
    const label = event.decision ? `Asesor ${approved ? "aprobó" : "rechazó"} la acción` : "Decisión del asesor";
    const banner = el("div", `advisor ${event.decision || ""}`, `${label} · ${fmtClock(event.timestamp)}`);
    nodes.push(banner);
  } else {
    nodes.push(userBubble(event));
  }
  nodes.push(agentBubble(event));
  return nodes;
}

function renderPlainMessages(body) {
  const box = el("div", "conv");
  for (const message of body.messages) {
    const wrapper = el("div", `msg ${message.role === "user" ? "user" : "agent"}`);
    wrapper.append(el("div", "bubble", message.content));
    box.append(wrapper);
  }
  const turns = el("div");
  turns.append(el("h4", null, "Turnos de la telemetría"));
  turns.append(table(
    [{ label: "Hora" }, { label: "Tipo" }, { label: "Intención" }, { label: "Duración", numeric: true }, { label: "Traza" }],
    body.events.map((event) => {
      const button = el("button", "btn secondary small", "Ver traza");
      button.type = "button";
      button.addEventListener("click", () => openTrace(event.operation_id));
      return { cells: [fmtClock(event.timestamp), event.type === "decision" ? "decisión" : "turno", event.intent || "—", fmtMs(event.duration_ms), button] };
    }),
  ));
  return [box, turns];
}

function renderPending(pending) {
  const card = el("div", "approval");
  card.append(el("h4", null, "Acción pendiente de aprobación al cierre de la sesión"));
  card.append(el("code", null, `${pending.name}(${formatArguments(pending.arguments)})`));
  return card;
}

function renderSession(body) {
  const row = sessionsState.rows.find((item) => item.session_Id === body.session_id);
  const detail = $("#ses-detail");
  detail.replaceChildren();

  const head = el("div", "conv-head");
  head.append(el("code", null, body.session_id));
  const stats = el("div", "conv-stats");
  if (row) {
    stats.append(badge(`inicio ${fmtClock(row.started)}`), badge(`última actividad ${fmtClock(row.last_activity)}`));
    stats.append(badge(`${row.turns} ${row.turns === 1 ? "turno" : "turnos"}`));
    if (row.decisions) stats.append(badge(`${row.decisions} ${row.decisions === 1 ? "decisión" : "decisiones"}`));
    stats.append(badge(`${fmtInt(row.tokens_in)} / ${fmtInt(row.tokens_out)} tokens`));
    if (row.errors) stats.append(badge(`${row.errors} con error`, "error"));
    if (row.blocked) stats.append(badge(`${row.blocked} bloqueado${row.blocked > 1 ? "s" : ""}`, "warn"));
  } else if (body.events.length) {
    stats.append(badge(`inicio ${fmtClock(body.events[0].timestamp)}`), badge(`${body.turns} turnos`));
  }
  head.append(stats);
  detail.append(head);

  if (!body.events.length) {
    detail.append(el("div", "banner info", "No hay turnos de esta sesión en Application Insights (¿venció la retención de 90 días?)."));
    return;
  }
  if (!body.has_text) {
    detail.append(el("div", "banner info", "No hay historial de esta sesión en Cosmos DB: se muestran solo los datos de la telemetría."));
  }
  if (!body.aligned) {
    detail.append(el("div", "banner info", "No se pudo alinear el texto con los turnos (hay mensajes que no coinciden con la telemetría). Se muestran los mensajes en orden y, aparte, los turnos con su traza."));
    detail.append(...renderPlainMessages(body));
  } else {
    const conversation = el("div", "conv");
    body.events.forEach((event) => conversation.append(...renderEvent(event)));
    detail.append(conversation);
  }
  if (body.pending) detail.append(renderPending(body.pending));
}

async function selectSession(sessionId) {
  sessionsState.selected = sessionId;
  document.querySelectorAll("#ses-list tr[data-session]").forEach((tr) => tr.classList.toggle("selected", tr.dataset.session === sessionId));
  const detail = $("#ses-detail");
  detail.replaceChildren(el("div", "chart-empty", "Cargando conversación…"));
  try {
    const response = await fetch(`/api/sessions/${sessionId}`);
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(describeError(response.status, body));
    if (sessionsState.selected !== sessionId) return;  // eligió otra mientras cargaba
    renderSession(body);
  } catch (error) {
    detail.replaceChildren(el("div", "banner error", error.message || "No se pudo cargar la sesión."));
  }
}

// ---------- eventos ----------

function useRange(range) {
  sessionsState.range = range;
  $("#ses-start").value = "";
  $("#ses-end").value = "";
  document.querySelectorAll("#ses-ranges button").forEach((button) => button.classList.toggle("active", button.dataset.range === range));
}

document.querySelectorAll("#ses-ranges button").forEach((button) => {
  button.addEventListener("click", () => { useRange(button.dataset.range); loadSessions(); });
});

$("#ses-apply").addEventListener("click", () => {
  const start = $("#ses-start").value;
  const end = $("#ses-end").value;
  if (!start || !end) { showBanner("Completa Desde y Hasta (fecha y hora) para filtrar por un intervalo exacto.", "error"); return; }
  if (new Date(start) >= new Date(end)) { showBanner("Desde debe ser anterior a Hasta.", "error"); return; }
  document.querySelectorAll("#ses-ranges button").forEach((button) => button.classList.remove("active"));
  loadSessions();
});

$("#ses-refresh").addEventListener("click", loadSessions);
$("#ses-problems").addEventListener("change", loadSessions);
let searchTimer = null;
$("#ses-search").addEventListener("input", () => { clearTimeout(searchTimer); searchTimer = setTimeout(loadSessions, 400); });

document.addEventListener("tabchange", (event) => { if (event.detail === "sessions" && !sessionsState.loadedOnce) loadSessions(); });
if ($("#tab-sessions").classList.contains("active")) loadSessions();
