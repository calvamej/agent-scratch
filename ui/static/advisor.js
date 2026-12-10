"use strict";

/* Pestaña Asesor: las acciones sensibles que esperan decisión, de todas las sesiones, y dónde se aprueban o rechazan.
   La pestaña Chat ya no decide nada: el cliente solo ve que su solicitud espera a un asesor. */

const ADVISOR_POLL_MS = 20000;
const OLD_ACTION_SECONDS = 24 * 3600;
const PRODUCT_LABEL = { personal: "Préstamo personal", vehicular: "Préstamo vehicular", hipotecario: "Préstamo hipotecario" };

const advisorState = { loading: false, again: false, items: [], done: [], loadedOnce: false };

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

function profileLine(item) {
  const box = el("div", "ses-flags");
  const profile = item.profile;
  if (!profile) {
    box.append(el("span", "muted small", "No se encontró el perfil del cliente en la conversación: verifícalo antes de decidir."));
    return box;
  }
  box.append(badge(`banda ${profile.score_band}`), badge(`máximo preaprobado ${money(profile.max_loan_amount)}`));
  if (profile.debt_to_income !== undefined) box.append(badge(`endeudamiento ${Math.round(profile.debt_to_income * 100)} %`));
  if (profile.active_loans !== undefined) box.append(badge(`${profile.active_loans} ${profile.active_loans === 1 ? "préstamo activo" : "préstamos activos"}`));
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
  card.append(flags, profileLine(item));

  if (item.exceeds_max) {
    card.append(el("div", "banner error", `El monto pedido supera el máximo preaprobado (${money(item.profile.max_loan_amount)}). Si la apruebas, el banco la va a rechazar al registrarla.`));
  }
  card.append(said("Lo que dijo el cliente", item.last_customer_message), said("Lo que respondió el agente", item.last_agent_message));

  const actions = el("div", "adv-actions");
  actions.append(el("code", null, `${item.name}(${formatArguments(item.arguments)})`));
  const view = el("button", "btn secondary small", "Ver conversación");
  const reject = el("button", "btn reject", "Rechazar");
  const approve = el("button", "btn approve", "Aprobar");
  view.type = reject.type = approve.type = "button";
  view.addEventListener("click", () => { location.hash = "#sessions"; selectSession(item.session_id); });
  reject.addEventListener("click", () => askDecision(item, "reject"));
  approve.addEventListener("click", () => askDecision(item, "approve"));
  actions.append(view, reject, approve);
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
  const cancel = $("#confirm-cancel");
  ok.textContent = approving ? "Sí, aprobar" : "Sí, rechazar";
  ok.className = `btn ${approving ? "approve" : "reject"}`;
  ok.disabled = cancel.disabled = false;

  // se reemplazan los manejadores en cada apertura: así nunca queda uno viejo apuntando a otra acción
  cancel.onclick = () => dialog.close();
  ok.onclick = async () => {
    ok.disabled = cancel.disabled = true;
    ok.textContent = "Enviando…";
    const failure = await sendDecision(item, decision);
    if (failure === null) { dialog.close(); return; }
    $("#confirm-error").replaceChildren(el("div", "banner error", failure.message));
    ok.disabled = cancel.disabled = false;
    ok.textContent = approving ? "Reintentar aprobar" : "Reintentar rechazar";
    if (failure.gone) { ok.disabled = true; loadAdvisor(true); }  // ya no está pendiente: no tiene sentido reintentar
  };
  dialog.showModal();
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
  advisorState.items = advisorState.items.filter((other) => other !== item);
  advisorState.done.unshift({ item, decision, body, at: new Date() });
  setCount(advisorState.items.length);
  renderPending();
  renderDone();
  loadAdvisor(true);
  return null;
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
