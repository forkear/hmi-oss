/* ============================================================
   HMI — las conversaciones: la lista, abrir, renombrar, borrar y leer una de otro canal (solo lectura)
   Lo que necesita del resto de la app le llega por initSessions().
   ============================================================ */

import { T, LOCALE } from "./i18n.js";
import { skeleton } from "./skeleton.js";

const $ = (id) => document.getElementById(id);
let el, state, send, toast, who, isDesktop, openMenu, renderHistory, deviceId;

export function setSession(sess) {
  if (!sess) return;
  state.session = sess;
  const title = sess.count ? sess.title : T("Conversación nueva");
  el.convTitle.textContent = title;
  document.title = sess.count ? `${title} · ${who()}` : who();
}

const relDate = (ts) => {
  if (!ts) return "";
  const d = new Date(ts * 1000), now = new Date();
  const days = Math.floor((now - d) / 86400000);
  if (d.toDateString() === now.toDateString()) return d.toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit" });
  if (days < 1 || (days < 2 && now.getDate() - d.getDate() === 1)) return T("ayer");
  if (days < 7) return d.toLocaleDateString(LOCALE, { weekday: "long" });
  return d.toLocaleDateString(LOCALE, { day: "numeric", month: "short" });
};

export function openDrawer(open) {
  state.drawerOpen = open;
  el.convDrawer.hidden = el.convBackdrop.hidden = !open;
  if (open) {
    openMenu(false);
    renderSessions();
    send({ type: "sessions" });
    setTimeout(() => !isDesktop() || el.convSearch.focus({ preventScroll: true }), 50);
  }
}

export function renderSessions() {
  const q = el.convSearch.value.trim().toLowerCase();
  const items = state.sessions.filter((x) => x.own)      // las de otros canales de Hermes no se muestran
    .filter((x) => !q || `${x.title} ${x.preview}`.toLowerCase().includes(q));
  el.convList.replaceChildren();
  if (!state.sessionsLoaded) {
    el.convList.append(skeleton("items", 6));
    return;
  }
  if (!items.length) {
    const e = document.createElement("p");
    e.className = "drawer__empty";
    e.textContent = q ? T("No hay conversaciones con eso.") : T("Todavía no hay conversaciones.");
    el.convList.appendChild(e);
    return;
  }
  for (const x of items) el.convList.appendChild(sessionRow(x));
  const idle = items.filter((x) => !x.current && !x.active && x.id !== state.session?.id).length;
  if (!q && idle) el.convList.appendChild(clearIdleButton(idle));
}

/** "Borrar las N que no están en uso": todas menos la actual. Pide confirmar con un segundo toque. */
function clearIdleButton(n) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "drawer__clear";
  const label = T`Borrar ${n === 1 ? T("la que no está") : T`las ${n} que no están`} en uso`;
  b.textContent = label;
  b.title = T("Todas menos la conversación actual");
  let armed = 0;
  b.addEventListener("click", () => {
    if (state.busy) return toast(T("Esperá a que termine de responder."));
    if (Date.now() - armed > 4000) {
      armed = Date.now();
      b.classList.add("is-confirm");
      b.textContent = T`¿Seguro? Se borran ${n} para siempre. Tocá de nuevo`;
      setTimeout(() => { if (b.isConnected && Date.now() - armed >= 4000) { b.classList.remove("is-confirm"); b.textContent = label; } }, 4100);
      return;
    }
    b.disabled = true;
    b.textContent = T("Borrando…");
    send({ type: "delete_inactive", scope: "own" });
  });
  return b;
}

function sessionRow(x) {
  const row = document.createElement("div");
  row.className = "conv" + (x.id === state.session?.id ? " is-current" : "");
  row.setAttribute("role", "listitem");

  const line = document.createElement("div");
  line.className = "conv__row";
  const main = document.createElement("button");
  main.type = "button";
  main.className = "conv__main";
  const title = document.createElement("span");
  title.className = "conv__title";
  title.textContent = x.title;
  const meta = document.createElement("span");
  meta.className = "conv__meta";
  if (x.id === state.session?.id) {
    const now = document.createElement("span");
    now.className = "conv__badge conv__badge--now";
    now.textContent = T("Actual");
    meta.appendChild(now);
  }
  meta.append(T`${relDate(x.last_active)} · ${x.count} mensajes`);
  const prev = document.createElement("span");
  prev.className = "conv__preview";
  prev.textContent = x.preview;
  main.append(title, meta, prev);
  main.addEventListener("click", () => {
    if (x.id === state.session?.id && !state.preview) return openDrawer(false);
    send({ type: "open_session", id: x.id });
    openDrawer(false);
  });

  const more = document.createElement("button");
  more.type = "button";
  more.className = "conv__more";
  more.setAttribute("aria-label", T("Opciones"));
  more.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="5" cy="12" r="1.6"/><circle cx="12" cy="12" r="1.6"/><circle cx="19" cy="12" r="1.6"/></svg>';
  line.append(main, more);
  row.appendChild(line);

  const actions = document.createElement("div");
  actions.className = "conv__actions";
  actions.hidden = true;
  const btn = (label, fn, cls = "") => {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = label;
    if (cls) b.className = cls;
    b.addEventListener("click", fn);
    actions.appendChild(b);
    return b;
  };
  btn(T("Renombrar"), () => renameRow(row, x));
  const del = btn(T("Borrar"), () => {
    if (!del.classList.contains("is-confirm")) {
      del.classList.add("is-confirm");
      del.textContent = T("¿Seguro? Tocá de nuevo");
      setTimeout(() => { del.classList.remove("is-confirm"); del.textContent = T("Borrar"); }, 4000);
      return;
    }
    send({ type: "delete_session", id: x.id });
    row.remove();
  }, "is-danger");
  row.appendChild(actions);
  more.addEventListener("click", () => {
    actions.hidden = !actions.hidden;
  });
  return row;
}

function renameRow(row, x) {
  row.querySelector(".conv__actions").hidden = true;
  const form = document.createElement("form");
  form.className = "conv__rename";
  const input = document.createElement("input");
  input.value = x.title;
  input.maxLength = 80;
  input.setAttribute("aria-label", T("Nuevo nombre"));
  const ok = document.createElement("button");
  ok.type = "submit";
  ok.textContent = T("Guardar");
  form.append(input, ok);
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const title = input.value.trim();
    if (title) {
      send({ type: "rename_session", id: x.id, title });
      x.title = title;
      row.querySelector(".conv__title").textContent = title;
    }
    form.remove();
  });
  row.appendChild(form);
  input.focus();
  input.select();
}

export function enterPreview(sess, history) {
  state.preview = sess;
  el.previewTitle.textContent = sess.title;
  el.previewMeta.textContent = T`${sess.label} · ${sess.count} mensajes · solo lectura`;
  el.previewBar.hidden = false;
  el.chat.classList.add("is-preview");
  el.composer.classList.add("is-disabled");
  renderHistory(history);
}

export function exitPreview() {
  if (!state.preview) return;
  state.preview = null;
  el.previewBar.hidden = true;
  el.chat.classList.remove("is-preview");
  el.composer.classList.remove("is-disabled");
}

export function initSessions(app) {
  ({ el, state, send, toast, who, isDesktop, openMenu, renderHistory, deviceId } = app);
  state.session = null;
  state.sessions = [];
  state.sessionsLoaded = false;
  state.preview = null;
  state.drawerOpen = false;

  el.previewBack.addEventListener("click", () => send({ type: "hello", tts: state.tts, device: deviceId }));
  const previewDelete = $("previewDelete");
  previewDelete.addEventListener("click", () => {
    if (!state.preview) return;
    if (!previewDelete.classList.contains("is-confirm")) {
      previewDelete.classList.add("is-confirm");
      previewDelete.textContent = state.preview.active ? T("¿Seguro? Es la charla activa") : T("¿Seguro?");
      setTimeout(() => { previewDelete.classList.remove("is-confirm"); previewDelete.textContent = T("Borrar"); }, 4000);
      return;
    }
    previewDelete.classList.remove("is-confirm");
    previewDelete.textContent = T("Borrar");
    send({ type: "delete_session", id: state.preview.id });
  });
  el.previewResume.addEventListener("click", () => state.preview && send({ type: "resume_session", id: state.preview.id }));
  el.convBtn.addEventListener("click", () => openDrawer(true));
  el.convTitle.addEventListener("click", () => openDrawer(true));
  el.convClose.addEventListener("click", () => openDrawer(false));
  el.convBackdrop.addEventListener("click", () => openDrawer(false));
  el.convNew.addEventListener("click", () => {
    if (state.busy) return toast(T("Esperá a que termine de responder."));
    send({ type: "new_session" });
    openDrawer(false);
  });
  // Conversación nueva desde la cabecera: segundo toque para confirmar (la actual queda en la lista).
  let hudNewArmed = 0;
  $("hudNew").addEventListener("click", () => {
    if (state.busy) return toast(T("Esperá a que termine de responder."));
    if (Date.now() - hudNewArmed > 3000) {
      hudNewArmed = Date.now();
      $("hudNew").classList.add("is-armed");
      setTimeout(() => $("hudNew").classList.remove("is-armed"), 3000);
      return toast(T("Tocá de nuevo para empezar una conversación nueva."), 2600);
    }
    hudNewArmed = 0;
    $("hudNew").classList.remove("is-armed");
    send({ type: "new_session" });
  });
  el.convSearch.addEventListener("input", renderSessions);

  let confirmClear = 0;
  el.summarize.addEventListener("click", () => {
    if (state.busy) return toast(T("Esperá a que termine de responder."));
    openDrawer(false);
    send({ type: "summarize_session" });
  });

  el.clearChat.addEventListener("click", () => {
    if (state.busy) return toast(T("Esperá a que termine de responder."));
    const label = el.clearChat.querySelector("span");
    if (Date.now() - confirmClear > 3000) {
      confirmClear = Date.now();
      label.textContent = T("¿Seguro? Se borra para siempre");
      setTimeout(() => (label.textContent = T("Borrar esta conversación")), 3000);
      return;
    }
    confirmClear = 0;
    label.textContent = T("Borrar esta conversación");
    openDrawer(false);
    send({ type: "clear_session" });   // el servidor la borra en Hermes y abre una nueva
  });
}
