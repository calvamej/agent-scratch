"use strict";

/* Pestaña Asesor: las acciones sensibles que esperan decisión, de todas las sesiones, y dónde se aprueban o rechazan.
   La pestaña Chat ya no decide nada: el cliente solo ve que su solicitud espera a un asesor. */

const ADVISOR_POLL_MS = 20000;
const OLD_ACTION_SECONDS = 24 * 3600;
const PRODUCT_LABEL = { personal: "Préstamo personal", vehicular: "Préstamo vehicular", hipotecario: "Préstamo hipotecario" };

const advisorState = {
  loading: false, again: false, items: [], done: [], loadedOnce: false,
  busy: new Map(),    // acciones que se están decidiendo: clave → {decision, since}. La pantalla sigue libre mientras tanto
  errors: new Map(),  // clave → mensaje de la última decisión que falló
};
const actionKey = (item) => `${item.session_id}:${item.action_id}`;

const money = (value) => (value === null || value === undefined ? "—" : `S/ ${fmtInt(value)}`);

function waited(seconds) {
  if (seconds < 90) return "hace un momento";
  if (seconds < 3600) return `hace ${Math.round(seconds / 60)} min`;
  if (seconds < 86400) return `hace ${(seconds / 3600).toFixed(1)} h`;
  return `hace ${Math.round(seconds / 86400)} d`;
}

function waitingNow(item) {
  return Math.max(0, Math.round((Date.now() - parseTime(item.requested_at)) / 1000));
}

function setCount(count) {
  const badgeNode = $("#advisor-count");
  badgeNode.textContent = String(count);
  badgeNode.hidden = count === 0;
}

// ---------- tarjetas ----------

function fact(label, value) {
  const node = el("div", "adv-fact");
  node.append(el("span", "muted small", label), el("span", null, value || "—"));
  return node;
}

/** Quién es el cliente y con qué perfil crediticio se evalúa. La ficha es de ejemplo; el perfil sale en vivo del MCP. */
function profileBlock(item) {
  const box = el("div", "adv-profile");

  const ficha = item.customer && item.customer.ficha;
  const who = el("div", "adv-profile-col");
  who.append(el("div", "adv-profile-title", "Cliente"));
  if (ficha) {
    who.append(el("strong", null, ficha.full_name));
    who.append(fact("Documento", ficha.document), fact("Correo", ficha.email), fact("Teléfono", ficha.phone), fact("Segmento", ficha.segment));
    who.append(badge("ficha de ejemplo (mock)", "warn"));
  } else {
    who.append(el("span", "muted small", item.customer_id ? `Sin ficha de ejemplo para ${item.customer_id}.` : "La acción no trae código de cliente."));
  }

  const credit = el("div", "adv-profile-col");
  credit.append(el("div", "adv-profile-title", "Perfil crediticio"));
  const profile = item.profile;
  if (profile) {
    const chips = el("div", "ses-flags");
    chips.append(badge(`banda ${profile.score_band}`), badge(`máximo preaprobado ${money(profile.max_loan_amount)}`));
    if (profile.debt_to_income !== undefined) chips.append(badge(`endeudamiento ${Math.round(profile.debt_to_income * 100)} %`));
    if (profile.active_loans !== undefined) chips.append(badge(`${profile.active_loans} ${profile.active_loans === 1 ? "préstamo activo" : "préstamos activos"}`));
    credit.append(chips);
    if (profile.max_loan_amount && item.amount) credit.append(fact("Pide", `${Math.round((item.amount / profile.max_loan_amount) * 100)} % de su máximo`));
    credit.append(el("span", "muted small", item.profile_source === "mcp"
      ? "Consultado ahora en el MCP."
      : "De la conversación: puede estar desactualizado."));
  } else {
    credit.append(el("span", "muted small", "No se encontró el perfil del cliente: verifícalo antes de decidir."));
  }
  if (item.customer && item.customer.credit_error) credit.append(el("span", "adv-warning small", item.customer.credit_error));

  box.append(who, credit);
  return box;
}

function said(label, text) {
  const box = el("div", "adv-said");
  box.append(el("span", "muted small", label), el("div", "bubble", text || "—"));
  return box;
}

function buildCard(item) {
  const card = el("section", "card adv-card");
  const head = el("div", "adv-head");
  head.append(el("strong", "adv-customer", item.customer_id || "Cliente sin código"));
  head.append(el("span", "adv-what", `${PRODUCT_LABEL[item.product] || item.product || "Solicitud"} · ${money(item.amount)} · ${item.term_months ?? "—"} meses`));
  head.append(el("span", "muted small", `pide ${waited(waitingNow(item))} · ${fmtClock(item.requested_at)}`));
  card.append(head);

  const flags = el("div", "ses-flags");
  const sessionBadge = badge(`sesión ${shortId(item.session_id)}`);
  sessionBadge.title = item.session_id;
  flags.append(sessionBadge);
  if (waitingNow(item) > OLD_ACTION_SECONDS) flags.append(badge("antigua: más de 24 h", "warn"));
  card.append(flags, profileBlock(item));

  if (item.exceeds_max) {
    card.append(el("div", "banner error", `El monto pedido supera el máximo preaprobado (${money(item.profile.max_loan_amount)}). Si la apruebas, el banco la va a rechazar al registrarla.`));
  }
  card.append(said("Lo que dijo el cliente", item.last_customer_message), said("Lo que respondió el agente", item.last_agent_message));

  const key = actionKey(item);
  const busy = advisorState.busy.get(key);
  const actions = el("div", "adv-actions");
  actions.append(el("code", null, `${item.name}(${formatArguments(item.arguments)})`));
  const view = el("button", "btn secondary small", "Ver conversación");
  const reject = el("button", "btn reject", "Rechazar");
  const approve = el("button", "btn approve", "Aprobar");
  view.type = reject.type = approve.type = "button";
  view.addEventListener("click", () => { location.hash = "#sessions"; selectSession(item.session_id); });
  reject.addEventListener("click", () => askDecision(item, "reject"));
  approve.addEventListener("click", () => askDecision(item, "approve"));
  if (busy) {
    // la decisión viaja en segundo plano: la tarjeta lo dice y la pantalla sigue libre
    card.classList.add("busy");
    const status = el("div", "adv-busy");
    status.append(el("span", "spin"), el("span", "adv-busy-text", ""));
    status.dataset.key = key;
    actions.append(view, status);
    updateBusyText(status, busy);
  } else {
    actions.append(view, reject, approve);
  }
  if (advisorState.errors.has(key)) card.append(el("div", "banner error", advisorState.errors.get(key)));
  card.append(actions);
  return card;
}

function renderPending() {
  const list = $("#adv-list");
  list.replaceChildren();
  if (!advisorState.items.length) {
    list.append(el("div", "banner info", "No hay acciones esperando decisión."));
    return;
  }
  advisorState.items.forEach((item) => list.append(buildCard(item)));
}

// ---------- decisión ----------

/** Un diálogo de confirmación: aprobar ejecuta de verdad la acción en el banco, y no se deshace. */
function askDecision(item, decision) {
  const approving = decision === "approve";
  const dialog = $("#confirm");
  $("#confirm-title").textContent = approving ? "¿Aprobar la solicitud?" : "¿Rechazar la solicitud?";
  $("#confirm-text").textContent = `${item.customer_id} · ${PRODUCT_LABEL[item.product] || item.product} · ${money(item.amount)} a ${item.term_months} meses. ` +
    (approving
      ? "Aprobar registra la solicitud en el banco de verdad y no se puede deshacer."
      : "Rechazar no ejecuta nada: el agente le avisa al cliente que no se registró.");
  $("#confirm-error").replaceChildren();
  const ok = $("#confirm-ok");
  ok.textContent = approving ? "Sí, aprobar" : "Sí, rechazar";
  ok.className = `btn ${approving ? "approve" : "reject"}`;
  ok.disabled = false;
  $("#confirm-cancel").disabled = false;
  // se reemplazan los manejadores en cada apertura: así nunca queda uno viejo apuntando a otra acción
  $("#confirm-cancel").onclick = () => dialog.close();
  ok.onclick = () => { dialog.close(); startDecision(item, decision); };  // el diálogo no espera la respuesta del agente
  dialog.showModal();
}

/** Lanza la decisión sin bloquear nada: la tarjeta pasa a "procesando" y se puede seguir trabajando con las demás. */
async function startDecision(item, decision) {
  const key = actionKey(item);
  if (advisorState.busy.has(key)) return;
  advisorState.errors.delete(key);
  advisorState.busy.set(key, { decision, since: Date.now() });
  renderPending();
  startTicker();
  const failure = await sendDecision(item, decision);
  advisorState.busy.delete(key);
  if (failure) {
    advisorState.errors.set(key, failure.message);
    if (failure.gone) loadAdvisor(true);  // ya no está pendiente: la lista se actualiza sola
  }
  renderPending();
}

/** null si se decidió; si no, {message, gone}. */
async function sendDecision(item, decision) {
  let response;
  try {
    response = await fetch("/api/advisor/actions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: item.session_id, action_id: item.action_id, decision }),
    });
  } catch {
    return { message: "No se pudo comunicar con el servidor de la UI. Revisa que siga corriendo y reintenta.", gone: false };
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const gone = response.status === 404;
    return { message: gone ? "Esa acción ya no está pendiente (la decidió otra persona o la sesión cambió). Se actualizó la lista." : describeError(response.status, body), gone };
  }
  advisorState.items = advisorState.items.filter((other) => actionKey(other) !== actionKey(item));
  advisorState.done.unshift({ item, decision, body, at: new Date() });
  setCount(advisorState.items.length);
  renderDone();
  document.dispatchEvent(new CustomEvent("advisor-decided", { detail: { item, decision, body } }));  // el chat de esa sesión muestra la respuesta
  loadAdvisor(true);
  return null;
}

// ---------- tiempo de espera de lo que está en proceso ----------

let tickerId = null;

function updateBusyText(node, busy) {
  const seconds = Math.round((Date.now() - busy.since) / 1000);
  node.querySelector(".adv-busy-text").textContent = `${busy.decision === "approve" ? "Aprobando" : "Rechazando"}… ${seconds} s (el agente le está avisando al cliente)`;
}

function startTicker() {
  if (tickerId) return;
  tickerId = setInterval(() => {
    if (!advisorState.busy.size) { clearInterval(tickerId); tickerId = null; return; }
    document.querySelectorAll(".adv-busy").forEach((node) => { const busy = advisorState.busy.get(node.dataset.key); if (busy) updateBusyText(node, busy); });
  }, 1000);
}

function renderDone() {
  $("#adv-done-box").hidden = advisorState.done.length === 0;
  const box = $("#adv-done");
  box.replaceChildren();
  for (const { item, decision, body, at } of advisorState.done) {
    const row = el("div", "adv-done-row");
    const head = el("div", "ses-flags");
    head.append(el("span", "muted small", at.toLocaleTimeString("es-PE", { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false })));
    head.append(el("strong", null, item.customer_id || "—"), el("span", null, `${money(item.amount)} · ${item.term_months} meses`));
    head.append(badge(decision === "approve" ? "aprobada" : "rechazada", decision === "approve" ? "ok" : "rejected"));
    row.append(head);
    for (const tool of body.tools || []) {
      const outcome = el("div", "small");
      outcome.append(badge(tool.status, tool.status), " ");
      let detail = tool.content;
      try { const data = JSON.parse(tool.content); detail = data.id ? `Registrada con el id ${data.id} (${data.status})` : (data.error || data.detail || tool.content); } catch { /* texto plano */ }
      outcome.append(document.createTextNode(String(detail)));
      row.append(outcome);
    }
    row.append(said("Lo que le dijo el agente al cliente", body.answer));
    box.append(row);
  }
}

// ---------- carga ----------

async function loadAdvisor(silent = false) {
  if (advisorState.loading) { advisorState.again = true; return; }  // se pidió otra mientras cargaba: se repite al terminar
  advisorState.loading = true;
  advisorState.again = false;
  const active = $("#tab-advisor").classList.contains("active");
  if (!silent) { $("#adv-refresh").disabled = true; $("#adv-updated").textContent = "consultando…"; }
  try {
    const response = await fetch("/api/advisor/pending");
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(describeError(response.status, body));
    advisorState.items = body.actions;
    advisorState.loadedOnce = true;
    setCount(body.count);
    $("#adv-banner").replaceChildren(body.count === body.limit
      ? el("div", "banner info", `Hay un tope de ${body.limit} acciones: se muestran las más recientes.`) : "");
    if (!$("#confirm").open) renderPending();  // no se redibujan las tarjetas con un diálogo abierto
    $("#adv-updated").textContent = `actualizado ${fmtTime(Date.now(), false)}`;
  } catch (error) {
    if (!silent || active) {
      $("#adv-banner").replaceChildren(el("div", "banner error", error.message || "No se pudo cargar la lista."));
      $("#adv-updated").textContent = "";
    }
  } finally {
    advisorState.loading = false;
    $("#adv-refresh").disabled = false;
    if (advisorState.again) loadAdvisor(true);
  }
}

$("#adv-refresh").addEventListener("click", () => loadAdvisor(false));
document.addEventListener("tabchange", (event) => { if (event.detail === "advisor") loadAdvisor(false); });
setInterval(() => { if (!document.hidden) loadAdvisor(true); }, ADVISOR_POLL_MS);
if ($("#tab-advisor").classList.contains("active")) loadAdvisor(false); else loadAdvisor(true);  // el contador de la pestaña se llena al abrir la página
