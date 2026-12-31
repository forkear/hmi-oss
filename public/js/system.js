/* ============================================================
   SISTEMA: si todo anda, las versiones, lo programado y el mantenimiento. Cada parte vive en su caja (`box`) y la
   ponen donde va las pantallas de Más (config.js): Servidores → HMI, Agentes y Actualizaciones.
   Los datos los arman hmi/system.py y hmi/versions.py. Se redibuja solo cuando algo cambió: llega un estado nuevo
   cada 15 s y no tiene que cerrar lo que está abierto ni sacar el foco.
   ============================================================ */

import { T, LOCALE } from "./i18n.js";
import { can } from "./perms.js";
import { skeleton } from "./skeleton.js";

const n1 = (v, d = 1) => Number(v).toLocaleString(LOCALE, { maximumFractionDigits: d });
const ICON = {
  chip: '<rect x="6" y="6" width="12" height="12" rx="1.5"/><path d="M9 2.5V6M15 2.5V6M9 18v3.5M15 18v3.5M2.5 9H6M2.5 15H6M18 9h3.5M18 15h3.5"/>',
  eye: '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/>',
  code: '<path d="M8 7l-5 5 5 5M16 7l5 5-5 5M13.5 4.5l-3 15"/>',
  core: '<circle cx="12" cy="12" r="3.2"/><path d="M12 2.8v3M12 18.2v3M2.8 12h3M18.2 12h3M5.5 5.5l2.1 2.1M16.4 16.4l2.1 2.1M18.5 5.5l-2.1 2.1M7.6 16.4l-2.1 2.1"/>',
  box: '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9zM4 7.5l8 4.5 8-4.5M12 12v9"/>',
  clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7v5l3.2 2"/>',
  restart: '<path d="M20 11a8 8 0 1 0-2.3 6.2M20 5v6h-6"/>',
  file: '<path d="M7 3h7l4 4v14H7zM14 3v4h4M10 12h5M10 16h5"/>',
  search: '<circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5"/>',
};

function h(sel, ...kids) {
  const [tag, ...cls] = sel.split(".");
  const e = document.createElement(tag);
  if (cls.length) e.className = cls.join(" ");
  for (const k of kids.flat(Infinity)) {
    if (k == null || k === false) continue;
    if (k.nodeType) e.append(k);
    else if (typeof k === "object") {
      for (const [a, v] of Object.entries(k)) if (a === "click") e.addEventListener("click", v); else if (a === "width") e.style.width = v; else if (v === true) e.setAttribute(a, ""); else if (v != null && v !== false) e.setAttribute(a, v);
    } else e.append(String(k));
  }
  return e;
}
const icon = (name) => {
  const s = h("span.sy-ic", { "aria-hidden": "true" });
  s.innerHTML = `<svg viewBox="0 0 24 24">${ICON[name]}</svg>`;
  return s;
};
const chip = (text, kind = "") => h(`span.sy-chip${kind ? `.is-${kind}` : ""}`, text);

export function ago(ts) {
  const s = Math.max(0, Date.now() / 1000 - (ts || 0));
  return s < 90 ? T("recién") : s < 3600 ? T`hace ${Math.round(s / 60)} min` : s < 86400 ? T`hace ${Math.round(s / 3600)} h` : T`hace ${Math.round(s / 86400)} d`;
}

const when = (iso) => {
  const d = new Date(iso || NaN);
  return isNaN(d) ? "—" : d.toLocaleString(LOCALE, { weekday: "short", hour: "2-digit", minute: "2-digit" });
};

export class SystemView {
  /** d: { changed(), send, toast, name(): nombre del agente principal, busy(): está respondiendo } */
  constructor(d) {
    this.d = d;
    this.st = null;            // último "system"
    this.ver = null;           // último "versions"
    this.open = new Set();     // renglones desplegados
    this.ask = "";             // confirmación abierta
    this.config = null;
    this.restarting = false;
    this.checking = false;
    this.clean = null;         // liberar espacio: { step: checking | check | running | done | error, … }
    this._last = {};
    this.box = Object.fromEntries(["hero", "versions", "jobs", "care", "backup"].map((k) => [k, h("div.sy")]));
    this.on = false;
  }

  /** Alguna caja está a la vista: se mantiene al día. */
  sync(on) {
    if (on === this.on) return;
    this.on = on;
    clearInterval(this._timer);
    if (!on) return;
    this.show();
    this._timer = setInterval(() => this.refresh(), 15000);
  }

  refresh() { this.d.send({ type: "system" }); }
  show() { if (this.clean?.step !== "running" || Date.now() - this.clean.at > 600000) this.clean = null; this.config = null; this.ask = ""; this.refresh(); this.d.send({ type: "versions" }); this.render(); }

  setStatus(m) { this.st = m; this.render(); }
  setVersions(m) {
    m.update ??= this.ver?.update;                    // los avisos para todos no lo traen
    const was = this.ver?.update?.status, now = m.update?.status;
    if (was === "actualizando" && (now === "listo" || now === "fallo")) this.d.toast(m.update.message, 9000);
    for (const k of ["hermes_update", "syndicoder_update"]) {
      m[k] ??= this.ver?.[k];
      const now = m[k]?.status;
      if (this.ver?.[k]?.status === "actualizando" && (now === "listo" || now === "fallo")) this.d.toast(m[k].message, 9000);
    }
    this.ver = m;
    this.checking = !!m.update?.checking;
    clearTimeout(this._poll);                         // mientras busca o instala, se sigue cómo va
    if (this.checking || [m.update, m.hermes_update, m.syndicoder_update].some((u) => u?.status === "actualizando")) this._poll = setTimeout(() => this.d.send({ type: "versions" }), 3000);
    this.render();
  }
  setClean(m) { this.clean = m; this.render(); }
  setConfig(text) { this.config = text || T("(vacía)"); this.render(); }
  setGateway(state) { this.restarting = state === "restarting"; this.render(); }

  toggle(id) { if (!this.open.delete(id)) this.open.add(id); this.render(); }
  confirm(id) { this.ask = id; this.render(); Object.values(this.box).map((b) => b.isConnected && b.querySelector(".sy-ask button")).find(Boolean)?.focus({ preventScroll: true }); }

  render() {
    const parts = { hero: this.hero(), versions: this.versions(), jobs: this.jobs(), care: this.care(), backup: this.backup() };
    for (const [k, nodes] of Object.entries(parts)) {
      const box = h("div", nodes), html = box.innerHTML;
      if (this._last[k] === html) continue;             // nada nuevo: no se toca (ni el foco ni el scroll)
      this._last[k] = html;
      this.box[k].replaceChildren(...box.childNodes);
    }
    this.d.changed?.();
  }

  // ------------------------------------------------------------ piezas

  group(title, ...rows) { return [h("h3.more__label", title), h("div.more__group", rows)]; }

  row(ic, title, sub, right, below) {
    return h("div.sy-row", h("div.sy-row__top", icon(ic), h("div.sy-row__main", h("span.sy-row__t", title), sub ? h("span.sy-row__s", sub) : null),
      right ? h("div.sy-row__r", right) : null), below);
  }

  /** Renglón entero que se toca para desplegar algo. */
  fold(id, ic, title, sub, right, below) {
    const on = this.open.has(id);
    return h("div.sy-row", h("button.sy-row__top.sy-row__tap", { type: "button", "aria-expanded": String(on), click: () => this.toggle(id) },
      icon(ic), h("span.sy-row__main", h("span.sy-row__t", title), sub ? h("span.sy-row__s", sub) : null),
      h("span.sy-row__r", right, h("span.sy-chev", { "aria-hidden": "true" }))), on ? h("div.sy-fold", below()) : null);
  }

  btn(label, fn, kind = "", disabled = false) { return h(`button.sys-btn${kind ? `.sys-btn--${kind}` : ""}`, { type: "button", disabled, click: fn }, label); }

  asking(id, text, yes, fn, kind = "") {
    if (this.ask !== id) return null;
    return h("div.sy-ask", { role: "group", "aria-label": T("Confirmar") }, h("p", text), h("div.sy-acts",
      this.btn(yes, () => { this.ask = ""; fn(); this.render(); }, kind), this.btn(T("Cancelar"), () => { this.ask = ""; this.render(); }, "ghost")));
  }

  // ------------------------------------------------------------ estado general

  /** Cómo anda: { kind: ok | wait | bad, title, text }, o null si todavía no se sabe. */
  health() {
    const m = this.st, name = this.d.name();
    if (!m) return null;
    const links = Object.entries(m.platforms || {}).map(([k, v]) => ({ name: k === "api_server" ? T("la app") : k === "telegram" ? "Telegram" : k, ok: v === "connected" }));
    const down = links.filter((l) => !l.ok).map((l) => l.name);
    const bad = Object.entries(m.checks || {}).filter(([, v]) => v !== "ok").map(([k]) => (k === "disk" ? T("disco") : k));
    const [kind, title, text] = this.restarting ? ["wait", T("Reiniciando Hermes…"), T`${name} vuelve en unos segundos.`]
      : m.error ? ["bad", T("Hermes no responde"), T`${name} no puede contestar. Probá reiniciarlo, más abajo.`]
      : !m.ok || m.gateway !== "running" || bad.length ? ["bad", T("Hay algo para revisar"), bad.length ? T`Fallan estos chequeos: ${bad.join(", ")}.` : T`Hermes informa: ${m.gateway || T("sin estado")}.`]
      : down.length ? ["wait", T("Funciona, con algo desconectado"), T`Sin conexión: ${down.join(", ")}.`]
      : ["ok", T("Todo funciona"), T`${name} está en línea${links.some((l) => l.name === "Telegram") ? T(", también por Telegram") : ""}.`];
    return { kind, title, text };
  }

  /** Disco y memoria, para la tarjeta del servidor. */
  meters() {
    const disk = this.st?.disk || {}, mem = this.st?.machine?.memory || {};
    return [disk.used == null ? null : { label: T("Disco"), text: T`${n1(disk.free_gb, disk.free_gb < 10 ? 1 : 0)} GB libres`, used: disk.used, level: disk.free_gb < 5 ? "bad" : disk.free_gb < 12 ? "wait" : "ok" },
      mem.used == null ? null : { label: T("Memoria"), text: `${n1(mem.used, 0)} %`, used: mem.used, level: mem.used >= 93 ? "bad" : mem.used >= 85 ? "wait" : "ok" }].filter(Boolean);
  }

  hero() {
    const m = this.st, now = this.health();
    if (!m) return skeleton("rows", 1, "tiles", 1);
    const { kind, title, text } = now;
    const out = [h(`div.sy-hero.is-${kind}`, { role: "status" }, h("span.sy-dot"), h("div", h("p.sy-hero__t", title), h("p.sy-hero__s", text)))];
    const disk = m.disk || {}, mem = m.machine?.memory || {}, temp = m.machine?.temp, cpu = m.machine?.cpu;
    const level = (bad, wait) => (bad ? "bad" : wait ? "wait" : "ok");
    const cells = [
      disk.used == null ? null : [T("Disco"), n1(disk.free_gb, disk.free_gb < 10 ? 1 : 0), "GB", T("libres"), disk.used, level(disk.free_gb < 5, disk.free_gb < 12)],
      mem.used == null ? null : [T("Memoria"), n1(mem.used, 0), "%", T`${n1(mem.used_gb)} de ${n1(mem.total_gb)} GB`, mem.used, level(mem.used >= 93, mem.used >= 85)],
      temp != null ? [T("Procesador"), n1(temp, 0), "°C", cpu == null ? T("temperatura") : T`${n1(cpu, 0)} % de uso`, temp, level(temp >= 90, temp >= 80)]
        : cpu != null ? [T("Procesador"), n1(cpu, 0), "%", T("de uso"), cpu, "ok"] : null].filter(Boolean);
    if (cells.length) {
      out[0].append(h("div.sy-gauges", cells.map(([label, value, unit, sub, pct, lv]) => h(`div.sy-gauge.is-${lv}`,
        h("span.sy-gauge__l", label), h("b.sy-gauge__v", value, h("small", ` ${unit}`)),
        h("div.sy-gauge__bar", { "aria-hidden": "true" }, h("i", { width: `${Math.max(0, Math.min(100, pct))}%` })), h("span.sy-gauge__s", sub)))));
      const lvOf = (label) => cells.find((c) => c[0] === label)?.[5] ?? "ok";
      const tips = [lvOf(T("Disco")) === "ok" ? null : T("Queda poco disco."),
        lvOf(T("Memoria")) === "ok" ? null : T("Queda poca memoria: con varios agentes a la vez puede andar lento."),
        temp == null || lvOf(T("Procesador")) === "ok" ? null : T("El procesador está muy caliente: revisá la ventilación.")].filter(Boolean);
      if (tips.length) out[0].append(h("p.sy-row__s.sy-tips", tips.join(" ")));
    }
    if (can("system_clean")) out[0].append(h("div.sy-clean", this.cleaning()));
    return out;
  }

  /** Liberar espacio: primero dice cuánto, y recién con la confirmación borra. Qué se borra lo decide el guardián de Docker. */
  cleaning() {
    const c = this.clean, gb = (b) => (b >= 1e9 ? `${n1(b / 1e9)} GB` : `${n1(b / 1e6, 0)} MB`);
    const go = (step, run) => { this.clean = { step, at: Date.now() }; this.d.send({ type: "system_clean", run }); this.render(); };
    const start = this.btn(T("Liberar espacio"), () => go("checking", false), "ghost");
    if (!c) return start;
    if (c.step === "checking") return h("p.sy-note.is-run", { role: "status" }, T("Mirando cuánto se puede liberar…"));
    if (c.step === "running") return h("p.sy-note.is-run", { role: "status" }, T("Liberando espacio… puede tardar un par de minutos."));
    if (c.step === "error") return [h("p.sy-note.is-bad", { role: "status" }, T`No se pudo: ${c.message}`), start];
    if (c.step === "done") return h("p.sy-note", { role: "status" }, T`Se liberaron ${gb(c.freed)}. Quedan ${gb(c.free)} libres.`);
    if (c.bytes < 50e6) return h("p.sy-note", { role: "status" }, T("No hay casi nada para limpiar: lo que ocupa el disco es otra cosa."));
    return h("div.sy-ask", { role: "group", "aria-label": T("Confirmar") },
      h("p", T`Se pueden recuperar unos ${gb(c.bytes)}: restos de versiones viejas de la HMI y la caché de construcción de Docker, que es de toda la máquina. Tus proyectos, charlas y respaldos no se tocan. La próxima actualización va a tardar más, por única vez.`),
      h("div.sy-acts", this.btn(T("Liberar"), () => go("running", true), "go"), this.btn(T("Cancelar"), () => { this.clean = null; this.render(); }, "ghost")));
  }

  // ------------------------------------------------------------ versiones

  versions() {
    const m = this.ver;
    if (!m) return this.group(T("Versiones"), skeleton("rows", 2));
    const oc = m.opencode, he = m.hermes, mine = can("opencode_update");
    const state = (v) => (!v.latest || !v.now ? chip(T("sin datos")) : v.new ? chip(T`Nueva: ${v.latest}`, "new") : chip(T("Al día"), "ok"));
    const notes = (v) => h("a.sy-link", { href: v.notes, target: "_blank", rel: "noopener noreferrer" }, T("Qué trae"));
    const acts = !m.busy && mine && this.ask !== "oc-up" && this.ask !== "oc-back" ? [
      oc.new && m.stack ? this.btn(T`Actualizar a ${oc.latest}`, () => this.confirm("oc-up"), "go") : null,
      oc.previous ? this.btn(T`Volver a ${oc.previous}`, () => this.confirm("oc-back"), "ghost") : null].filter(Boolean) : [];
    const fresh = oc.result?.text && Date.now() / 1000 - oc.result.at < 86400;
    const ocBelow = [
      m.busy ? h("p.sy-note.is-run", { role: "status" }, m.busy) : fresh ? h(`p.sy-note${oc.result.ok ? "" : ".is-bad"}`, oc.result.text) : null,
      acts.length || oc.new ? h("div.sy-acts", acts, oc.new ? notes(oc) : null) : null,
      this.asking("oc-up", T`Pasa de ${oc.now} a ${oc.latest}. Primero se prueba con una tarea chiquita, que usa tu modelo unos minutos. Si falla, seguís con la que tenés.`,
        T("Actualizar"), () => this.change("opencode_update", T("Empezando…")), "go"),
      this.asking("oc-back", T`OpenCode vuelve a la versión ${oc.previous}. Tus proyectos no se tocan.`, T`Volver a ${oc.previous}`, () => this.change("opencode_revert", T("Volviendo…")), "go")];
    return this.group(T("Versiones"),
      this.row("code", "OpenCode", T`${oc.now || "?"} · con lo que programan los agentes`, state(oc), ocBelow.some(Boolean) ? h("div.sy-below", ocBelow) : null),
      m.syndicoder ? this.syndicoderRow(m, notes(m.syndicoder)) : null,
      this.hermesRow(m, state(he), notes(he)),
      m.app ? this.appRow(m) : null,
      h("div.sy-foot", h("span", this.checking ? T("Buscando…") : m.check_error ? T`No pude consultar: ${m.check_error}` : m.checked ? T`Revisado ${ago(m.checked)}. Nada se actualiza solo.` : T("Nada se actualiza solo.")),
        this.btn(T("Buscar ahora"), () => { this.checking = true; this.d.send({ type: "versions", check: true }); this.render(); }, "ghost", this.checking || !!m.busy)));
  }

  /** Hermes y Syndicoder: los cambia el mismo servicio de la máquina que actualiza la HMI. Sin él, queda el comando. */
  hermesRow(m, now, notes) {
    const he = m.hermes, name = this.d.name(), back = m.hermes_update?.previous;
    return this.toolRow(m, { id: "hermes", icon: "core", label: "Hermes", sub: T`${he.now || "?"} · el motor de ${name}`, now, notes, fresh: he.new,
      back: back && back !== he.now, up: T`Actualizar a ${he.latest}`, down: T`Volver a ${back}`, command: T("./hmictl actualizar hermes"),
      byHand: T("Se actualiza desde la máquina, en la carpeta de la HMI. El comando la prueba con una copia de tus datos y pregunta antes de cambiar."),
      wait: T("Tarda varios minutos. La HMI se corta un momento al final; dejá esta pantalla abierta."),
      askUp: T`Pasa de ${he.now} a ${he.latest}. Primero se prueba con una copia de tus datos, mientras ${name} sigue trabajando. Si no arranca, volvés a la que tenés, con tus charlas y tu memoria.`,
      askDown: T`Hermes vuelve a ${back}, con las charlas, la memoria y las tareas que había antes de actualizarlo: las posteriores se pierden. Tus proyectos no se tocan.` });
  }

  syndicoderRow(m, notes) {
    const s = m.syndicoder, back = m.syndicoder_update?.previous, day = (at) => new Date(at * 1000).toLocaleDateString(LOCALE, { day: "numeric", month: "short", year: "numeric" });
    const now = !s.now ? chip(T("No está instalado")) : !s.latest ? chip(T("sin datos")) : s.new ? chip(s.latest_at ? T`Nueva: ${day(s.latest_at)}` : T("Hay una nueva"), "new") : chip(T("Al día"), "ok");
    return this.toolRow(m, { id: "syndicoder", icon: "code", label: "Syndicoder", sub: s.now ? T`${s.now_at ? day(s.now_at) : s.now.slice(0, 7)} · para programar con los modelos de tus servidores` : T("Para programar con los modelos de tus servidores"), now, notes,
      fresh: s.new || (!s.now && !!s.latest), back: back && back !== s.now, up: s.now ? T("Actualizar") : T("Instalar"), down: T("Volver a la anterior"), command: T("./hmictl actualizar syndicoder"),
      byHand: T("Se actualiza desde la máquina, en la carpeta de la HMI. El comando lo arma, lo prueba y recién después lo cambia."),
      wait: T("Tarda varios minutos. Mientras tanto podés seguir usando la HMI."),
      askUp: T("Se arma en esta máquina con lo último que publicó su autor y se prueba con una tarea chiquita, que usa tu modelo. Si algo falla, seguís con el que tenés. La HMI no se corta."),
      askDown: T("Syndicoder vuelve a la versión anterior. Tus proyectos no se tocan.") });
  }

  toolRow(m, o) {
    const u = m[`${o.id}_update`], row = (chip_, below) => this.row(o.icon, o.label, o.sub, chip_, below);
    if (!u) return row(o.now);
    const running = u.status === "actualizando", bad = u.status === "fallo" && (o.fresh || Date.now() / 1000 - u.when < 86400);
    if (!running && !m.update?.available) {
      return o.fresh ? this.fold(o.id, o.icon, o.label, o.sub, o.now, () => [
        h("p", o.byHand),
        h("div.sy-cmd", h("code", o.command), this.btn(T("Copiar"), async (e) => {
          const b = e.currentTarget;
          try { await navigator.clipboard.writeText(o.command); b.textContent = T("Copiado"); } catch { this.d.toast(T("Seleccionalo y copialo a mano.")); }
        }, "ghost")), o.notes]) : row(o.now);
    }
    const up = `${o.id}-up`, back = `${o.id}-back`, asking = this.ask === up || this.ask === back;
    const busy = running || m.busy || [m.update, m.hermes_update, m.syndicoder_update].some((x) => x?.status === "actualizando");
    const go = (type) => () => { this.ver = { ...this.ver, [`${o.id}_update`]: { ...u, status: "actualizando", message: T("Empezando…") } }; this.d.send({ type }); };
    const acts = busy || asking ? [] : [
      o.fresh ? this.btn(o.up, () => this.confirm(up), "go") : null,
      o.back ? this.btn(o.down, () => this.confirm(back), "ghost") : null].filter(Boolean);
    const below = [
      running ? h("p.sy-note.is-run", { role: "status" }, u.message.replace(/([^.…!?])$/, "$1."), " ", o.wait) : null,
      bad ? h("p.sy-note.is-bad", u.message) : null,
      acts.length || o.fresh ? h("div.sy-acts", acts, o.fresh ? o.notes : null) : null,
      busy ? null : this.asking(up, o.askUp, o.id === "syndicoder" ? o.up : T("Actualizar"), go(`${o.id}_update`), "go"),
      busy ? null : this.asking(back, o.askDown, o.down, go(`${o.id}_revert`), "go")];
    return row(running ? chip(T("Actualizando…"), "new") : bad ? chip(T("Falló"), "bad") : o.now, below.some(Boolean) ? h("div.sy-below", below) : null);
  }

  /** La HMI: si hay versión nueva, se instala desde acá (lo hace un servicio de la máquina). */
  appRow(m) {
    const u = m.update, sub = T`${m.app} · esta aplicación`;
    if (!u) return this.row("box", "HMI", sub);
    const running = u.status === "actualizando";
    if (!u.available && !running) {
      return this.fold("app", "box", "HMI", sub, chip(T("sin datos")), () => [
        h("p", u.message || T("Para enterarte de las versiones nuevas y actualizar desde acá, corré una vez en la máquina, en la carpeta de la HMI:")), h("div.sy-cmd", h("code", T("./instalar")))]);
    }
    const state = running ? chip(T("Actualizando…"), "new") : u.status === "hay" ? chip(T("Hay una nueva"), "new")
      : u.status === "fallo" ? chip(T("Falló"), "bad") : u.status === "sin_datos" ? chip(T("sin datos")) : chip(T("Al día"), "ok");
    const again = u.status === "hay" || u.status === "fallo";
    const below = [
      running ? h("p.sy-note.is-run", { role: "status" }, u.message, " ", T("La HMI se va a cortar un momento; dejá esta pantalla abierta.")) : null,
      !running && u.message && u.status !== "al_dia" ? h(`p.sy-note${u.status === "fallo" ? ".is-bad" : ""}`, u.message) : null,
      u.status === "hay" && u.changes.length ? h("ul.sy-list", u.changes.slice(0, 8).map((c) => h("li", c)), u.changes.length > 8 ? h("li", T`y ${u.changes.length - 8} más`) : null) : null,
      again && !running && this.ask !== "app-up" ? h("div.sy-acts", this.btn(u.status === "hay" ? T("Actualizar la HMI") : T("Probar de nuevo"), () => this.confirm("app-up"), "go")) : null,
      this.asking("app-up", T("Primero se guarda una copia rápida de los datos de la HMI; tus proyectos no se tocan. La HMI se corta un momento y vuelve sola. Si la versión nueva no arranca, volvés a esta con tus datos."),
        T("Actualizar"), () => { this.ver = { ...this.ver, update: { ...u, status: "actualizando", message: T("Empezando…") } }; this.d.send({ type: "app_update" }); }, "go")];
    return this.row("box", "HMI", sub, state, below.some(Boolean) ? h("div.sy-below", below) : null);
  }

  change(type, text) {
    this.ver = { ...this.ver, busy: text };
    this.d.send({ type });
  }

  // ------------------------------------------------------------ tareas programadas

  jobs() {
    const list = this.st?.jobs || [];
    if (!list.length) return this.group(T("Tareas programadas"), this.row("clock", T("No hay ninguna"), T`Pedísela a ${this.d.name()}: «recordame todos los lunes…»`));
    return this.group(T("Tareas programadas"), list.map((j) => {
      const every = String(j.schedule || "").replace(/^every (\d+)\s*m$/, T("cada $1 min")).replace(/^every (\d+)\s*h$/, T("cada $1 h")).replace(/^every (\d+)\s*d$/, T("cada $1 días"));
      const failed = j.last_status && j.last_status !== "ok";
      const act = (action) => () => this.d.send({ type: "job", id: j.id, action });
      return this.row("clock", j.name, [every, j.enabled ? T`próxima: ${when(j.next)}` : "", j.last ? T`última: ${when(j.last)}` : ""].filter(Boolean).join(" · "),
        failed ? chip(T`Falló (${j.last_status})`, "bad") : j.enabled ? chip(T("Activa"), "ok") : chip(T("Pausada")),
        can("job") ? h("div.sy-below", h("div.sy-acts", this.btn(T("Ejecutar ahora"), act("run")), this.btn(j.enabled ? T("Pausar") : T("Reanudar"), act(j.enabled ? "pause" : "resume"), "ghost"))) : null);
    }));
  }

  // ------------------------------------------------------------ mantenimiento

  care() {
    const rows = [], name = this.d.name();
    if (can("restart_gateway")) rows.push(this.row("restart", T("Reiniciar Hermes"), T`Si ${name} no responde. Se corta unos segundos.`,
      this.ask === "restart" ? null : this.btn(this.restarting ? T("Reiniciando…") : T("Reiniciar"), () => {
        if (this.d.busy()) return this.d.toast(T`Esperá a que ${name} termine de responder.`);
        this.confirm("restart");
      }, "warn", this.restarting),
      this.ask === "restart" ? h("div.sy-below", this.asking("restart", T`${name} se corta unos segundos. Las tareas que estén usando Hermes se interrumpen.`, T("Reiniciar"),
        () => this.d.send({ type: "restart_gateway" }), "warn")) : null));
    if (can("system_config")) rows.push(this.fold("config", "file", T("Configuración de Hermes"), T("Solo lectura, con las claves ocultas"), null, () => {
      if (this.config == null) { this.config = ""; this.d.send({ type: "system_config" }); }
      return this.config ? h("pre.sys-config", { tabindex: "0" }, this.config) : skeleton("text", 6);
    }));
    return rows.length ? this.group("Hermes", rows) : null;
  }

  backup() {
    const rows = [], full = this.ver?.full_backup;                          // null: la máquina no lo informó
    if (full != null) {
      const old = Date.now() / 1000 - full > 7 * 86400;
      rows.push(this.fold("backup", "box", T("Copia completa"), full ? T`Con tus proyectos · ${ago(full)}` : T("Con tus proyectos · todavía no hay ninguna"),
        old ? chip(T("Conviene hacerla"), "new") : chip(T("Al día"), "ok"), () => [
          h("p", T("Al actualizar se copian los datos de la HMI, no tus proyectos. Para guardar todo, corré en la máquina, en la carpeta de la HMI:")),
          h("div.sy-cmd", h("code", T("./hmictl respaldar")))]));
    }
    return rows.length ? this.group(T("Copias de seguridad"), rows) : null;
  }
}
