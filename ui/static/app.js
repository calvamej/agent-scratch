"use strict";

/* UI de prueba del agente. Habla solo con el servidor de ui/ (/api/*), que reenvía al agente en Azure.
   Todo el texto que viene del modelo se pinta con textContent: nunca como HTML. */

const $ = (selector) => document.querySelector(selector);

// ---------- SSE ----------

/** Separa un texto SSE en eventos {name, data}. Devuelve los eventos completos y lo que sobró sin cerrar. */
function parseSse(buffer) {
  const events = [];
  const blocks = buffer.split("\n\n");
  const rest = blocks.pop();
  for (const block of blocks) {
    let name = "message";
    const data = [];
    for (const line of block.split("\n")) {
      if (line.startsWith("event: ")) name = line.slice(7);
      else if (line.startsWith("data: ")) data.push(line.slice(6));
    }
    if (data.length) events.push({ name, data: JSON.parse(data.join("\n")) });
  }
  return { events, rest };
}

async function* readEvents(response) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const { events, rest } = parseSse(buffer);
    buffer = rest;
    yield* events;
  }
}

// ---------- DOM ----------

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function formatArguments(args) {
  return Object.entries(args || {}).map(([key, value]) => `${key}=${value}`).join(", ");
}

function prettyContent(content) {
  try { return JSON.stringify(JSON.parse(content), null, 2); } catch { return content; }
}

const STATUS_LABEL = {
  ok: "resultado",
  error: "error",
  pending_approval: "NO SE EJECUTA, pendiente de aprobación",
  rejected: "rechazada por el asesor",
  running: "ejecutando…",
};

function describeError(status, body) {
  let detail = body && body.detail;
  if (Array.isArray(detail)) detail = detail.map((problem) => problem.msg || JSON.stringify(problem)).join("; ");
  const kind = body && body.error ? ` (${body.error})` : "";
  return `Error ${status}${kind}: ${detail || "sin detalle"}`;
}

// ---------- estado ----------

const state = { sessionId: null, busy: false };

const messages = $("#messages");
const input = $("#input");
const sendButton = $("#send");

function setBusy(busy) {
  state.busy = busy;
  sendButton.disabled = busy;
  input.disabled = busy;
  if (!busy) input.focus();
}

function scrollDown() {
  messages.scrollTop = messages.scrollHeight;
}

function setSession(id) {
  state.sessionId = id;
  $("#session-id").textContent = id || "nueva";
}

function addUserMessage(text) {
  $("#empty")?.remove();
  const wrapper = el("div", "msg user");
  wrapper.append(el("div", "bubble", text));
  messages.append(wrapper);
  scrollDown();
}

/** Un mensaje del agente que se va llenando con los eventos del turno. */
function newAgentMessage() {
  const wrapper = el("div", "msg agent");
  const meta = el("div", "meta");
  const tools = el("div", "tools");
  const bubble = el("div", "bubble");
  wrapper.append(meta, tools, bubble);
  messages.append(wrapper);
  return { wrapper, meta, tools, bubble, toolNodes: new Map() };
}

function addToolCall(view, data) {
  const node = el("details", "tool");
  const summary = el("summary");
  summary.append(el("code", null, `→ ${data.name}(${formatArguments(data.arguments)})`));
  const status = el("span", "badge warn", STATUS_LABEL.running);
  summary.append(status);
  node.append(summary);
  view.tools.append(node);
  view.toolNodes.set(data.id, { node, status });
}

function addToolResult(view, data) {
  let entry = view.toolNodes.get(data.id);
  if (!entry) {  // algunos runtimes avisan solo el resultado
    addToolCall(view, { id: data.id, name: data.name, arguments: {} });
    entry = view.toolNodes.get(data.id);
  }
  entry.status.className = `badge ${data.status}`;
  entry.status.textContent = STATUS_LABEL[data.status] || data.status;
  entry.node.append(el("pre", null, prettyContent(data.content)));
  if (data.status !== "ok") entry.node.open = true;
}

function setIntent(view, intent) {
  view.meta.replaceChildren(el("span", "badge", intent));
}

function addSources(view, citations) {
  if (!citations.length) return;
  const box = el("div", "sources", "Fuentes:");
  const list = el("ol");
  for (const citation of citations) list.append(el("li", null, `${citation.source} · ${citation.section}`));
  box.append(list);
  view.wrapper.append(box);
}

function addUsage(view, usage, firstTextMs, totalMs) {
  const parts = [];
  if (firstTextMs !== null) parts.push(`primer texto en ${firstTextMs} ms`);
  parts.push(`respuesta completa en ${totalMs} ms`);
  parts.push(`${usage.prompt_tokens} tokens de entrada, ${usage.completion_tokens} de salida`);
  if (usage.models && usage.models.length) parts.push(usage.models.join(", "));
  view.wrapper.append(el("div", "usage", parts.join(" · ")));
}

function addApproval(view, action) {
  const card = el("div", "approval");
  card.append(el("h4", null, "Acción sensible pendiente de aprobación"));
  card.append(el("code", null, `${action.name}(${formatArguments(action.arguments)})`));
  const buttons = el("div", "actions");
  const approve = el("button", "btn approve", "Aprobar");
  const reject = el("button", "btn reject", "Rechazar");
  approve.type = reject.type = "button";
  buttons.append(approve, reject);
  card.append(buttons);
  view.wrapper.append(card);
  const decide = (decision) => resolveAction(card, buttons, action, decision);
  approve.addEventListener("click", () => decide("approve"));
  reject.addEventListener("click", () => decide("reject"));
}

async function resolveAction(card, buttons, action, decision) {
  buttons.querySelectorAll("button").forEach((button) => { button.disabled = true; });
  const sentAt = performance.now();
  let response;
  try {
    response = await fetch("/api/chat/actions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: state.sessionId, action_id: action.id, decision }),
    });
  } catch {
    showNetworkError();
    buttons.querySelectorAll("button").forEach((button) => { button.disabled = false; });
    return;
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const view = newAgentMessage();
    view.bubble.classList.add("error");
    view.bubble.textContent = describeError(response.status, body);
    buttons.querySelectorAll("button").forEach((button) => { button.disabled = false; });
    scrollDown();
    return;
  }
  card.classList.add("done");
  card.querySelector("h4").textContent = decision === "approve" ? "Acción aprobada por el asesor" : "Acción rechazada por el asesor";
  buttons.remove();
  const view = newAgentMessage();
  for (const tool of body.tools || []) {
    addToolResult(view, { id: tool.call.id, name: tool.call.name, status: tool.status, content: tool.content });
    view.toolNodes.get(tool.call.id).node.querySelector("summary code").textContent =
      `→ ${tool.call.name}(${formatArguments(tool.call.arguments)})`;
  }
  setIntent(view, body.intent);
  view.bubble.textContent = body.answer;
  addUsage(view, body.usage, null, Math.round(performance.now() - sentAt));
  scrollDown();
}

function showNetworkError() {
  const view = newAgentMessage();
  view.bubble.classList.add("error");
  view.bubble.textContent = "No se pudo comunicar con el servidor de la UI. ¿Sigue corriendo uvicorn en el puerto 8501?";
  scrollDown();
}

// ---------- turno ----------

async function sendMessage(text) {
  addUserMessage(text);
  setBusy(true);
  const view = newAgentMessage();
  const sentAt = performance.now();
  let firstTextMs = null;
  try {
    const response = await fetch("/api/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: text, session_id: state.sessionId }),
    });
    if (!response.ok) {  // falló antes de empezar a responder: llega como JSON normal
      const body = await response.json().catch(() => ({}));
      view.bubble.classList.add("error");
      view.bubble.textContent = describeError(response.status, body);
      return;
    }
    for await (const { name, data } of readEvents(response)) {
      switch (name) {
        case "start": setSession(data.session_id); break;
        case "tool_call": addToolCall(view, data); break;
        case "tool_result": addToolResult(view, data); break;
        case "intent": setIntent(view, data.intent); break;
        case "delta":
          if (firstTextMs === null) firstTextMs = Math.round(performance.now() - sentAt);
          view.bubble.textContent += data.text;
          break;
        case "end":
          view.bubble.textContent = data.answer;
          setIntent(view, data.intent);
          if (data.blocked) {
            view.bubble.classList.add("blocked");
            view.meta.append(el("span", "badge warn", `bloqueado por el guardrail de ${data.blocked === "input" ? "entrada" : "salida"}`));
          }
          addSources(view, data.citations || []);
          addUsage(view, data.usage, firstTextMs, Math.round(performance.now() - sentAt));
          if (data.pending_action) addApproval(view, data.pending_action);
          break;
        case "error":  // el 200 ya se envió: la falla viaja como un evento más
          view.bubble.classList.add("error");
          view.bubble.textContent = describeError("a mitad de la respuesta", data);
          break;
      }
      scrollDown();
    }
  } catch {
    view.bubble.classList.add("error");
    view.bubble.textContent = "Se perdió la conexión con el servidor de la UI.";
  } finally {
    setBusy(false);
    scrollDown();
  }
}

// ---------- eventos de la página ----------

$("#composer").addEventListener("submit", (event) => {
  event.preventDefault();
  const text = input.value.trim();
  if (!text || state.busy) return;
  input.value = "";
  autosize();
  sendMessage(text);
});

input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    $("#composer").requestSubmit();
  }
});

function autosize() {
  input.style.height = "auto";
  input.style.height = `${Math.min(input.scrollHeight, 160)}px`;
}
input.addEventListener("input", autosize);

$("#new-session").addEventListener("click", () => {
  if (state.busy) return;
  setSession(null);
  messages.replaceChildren(el("div", "empty", "Sesión nueva. Escribe un mensaje para empezar."));
  input.focus();
});

// ---------- pestañas ----------

function showTab(name) {
  document.querySelectorAll(".tab").forEach((tab) => {
    const active = tab.dataset.tab === name;
    tab.classList.toggle("active", active);
    tab.setAttribute("aria-selected", String(active));
  });
  document.querySelectorAll(".panel").forEach((panel) => {
    panel.classList.toggle("active", panel.id === `tab-${name}`);
  });
  history.replaceState(null, "", `#${name}`);
  document.dispatchEvent(new CustomEvent("tabchange", { detail: name }));
}

document.querySelectorAll(".tab").forEach((tab) => tab.addEventListener("click", () => showTab(tab.dataset.tab)));
const TABS = ["chat", "dashboard", "sessions"];
showTab(TABS.includes(location.hash.slice(1)) ? location.hash.slice(1) : "chat");
window.addEventListener("hashchange", () => { if (TABS.includes(location.hash.slice(1))) showTab(location.hash.slice(1)); });

// ---------- estado del agente ----------

async function checkHealth() {
  const box = $("#health");
  const text = $("#health-text");
  try {
    const response = await fetch("/api/health", { signal: AbortSignal.timeout(45000) });
    const body = await response.json().catch(() => ({}));
    if (response.ok) {
      box.className = "health ok";
      const url = new URL(body.agent_url);
      const label = url.hostname.endsWith("azurecontainerapps.io") ? url.hostname.split(".")[0] : url.host;
      text.textContent = `agente ${body.status} · ${label}`;
    } else {
      box.className = "health bad";
      text.textContent = describeError(response.status, body);
    }
  } catch {
    box.className = "health bad";
    text.textContent = "sin respuesta del servidor de la UI";
  }
}
checkHealth();
setInterval(checkHealth, 30000);
