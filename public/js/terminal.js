/* ============================================================
   TERMINAL — ejecutar un programa de consola del proyecto, ver lo que imprime y escribirle (hmi/terminal.py)
   xterm.js (sin pantalla) entiende la salida: colores, borrados, programas que usan toda la pantalla. El dibujo es
   nuestro: un renglón por línea, con clases, porque la página no admite estilos agregados al vuelo.
   ============================================================ */

import { T, LOCALE } from "./i18n.js";
import { can, canType } from "./perms.js";

const KEEP_LINES = 1500;
const CHAT_COLS = 54;                    // el logo de Syndicoder ocupa 52: con esto entra en un teléfono parado
const KEYS = { Enter: "\r", Backspace: "\x7f", Tab: "\t", Escape: "\x1b", Delete: "\x1b[3~", PageUp: "\x1b[5~", PageDown: "\x1b[6~" };
const MOVES = { ArrowUp: "A", ArrowDown: "B", ArrowRight: "C", ArrowLeft: "D", Home: "H", End: "F" };
const CUBE = [0, 95, 135, 175, 215, 255];
const rgb256 = (n) => (n > 231 ? Array(3).fill(8 + (n - 232) * 10) : [CUBE[Math.floor((n - 16) / 36)], CUBE[Math.floor((n - 16) / 6) % 6], CUBE[(n - 16) % 6]]);

const touch = () => matchMedia("(pointer: coarse)").matches;
const PAD = "\n".repeat(20);                 // para que el teclado del teléfono siempre tenga algo que borrar
const SIZE = "hmi.term.size";

/** Lo que se escribe con el teclado del teléfono. No avisa tecla por tecla (completa, corrige, junta acentos): se compara cómo quedó
    el campo con cómo estaba, y se manda la diferencia. */
class Typist {
  constructor(screen, entered) {
    Object.assign(this, { screen, entered, ctrl: false });
    const el = this.el = document.createElement("textarea");
    el.className = "tm-type";
    for (const [k, v] of Object.entries({ "aria-label": T("Escribir en la terminal"), autocomplete: "off", autocorrect: "off", autocapitalize: "none", spellcheck: "false", rows: "1" })) el.setAttribute(k, v);
    el.addEventListener("keydown", (e) => this.key(e));
    el.addEventListener("beforeinput", (e) => { if (e.inputType === "insertText" && e.data === ". ") { e.preventDefault(); screen.type(" "); this.reset(); } });      // doble espacio en el iPhone
    el.addEventListener("input", (e) => this.sync(e.isComposing));
    el.addEventListener("compositionend", () => this.sync(false));
    this.reset();
  }

  reset() {
    this.el.value = PAD;
    this.was = [...PAD];
    this.el.setSelectionRange(PAD.length, PAD.length);
  }

  sync(composing) {
    const now = [...this.el.value], was = this.was;
    let same = 0;
    while (same < now.length && same < was.length && now[same] === was[same]) same++;
    let added = now.slice(same).join("").replace(/\r?\n/g, "\r").replace(/[\u201c\u201d]/g, '"').replace(/[\u2018\u2019]/g, "'");
    const armed = this.ctrl && /^[a-z]$/i.test(added);
    if (armed) added = String.fromCharCode(added.toUpperCase().charCodeAt(0) & 31);
    this.was = now;
    this.screen.type("\x7f".repeat(was.length - same) + added);
    if (armed) this.arm(false);
    if (added.includes("\r")) this.entered();
    if (armed || (!composing && (now.length < PAD.length || added.includes("\r") || now.length > 300))) this.reset();
  }

  key(e) {
    if (e.isComposing || e.keyCode === 229 || e.metaKey) return;
    const plain = !e.ctrlKey && !e.altKey;
    if (plain && (e.key === "Backspace" || e.key.length === 1)) return e.stopPropagation();        // llega por `input`
    this.screen.key(e);
    if (!e.defaultPrevented) return;
    if (e.key === "Enter") this.entered();
    this.reset();
  }

  arm(on) { this.ctrl = on; this.armed?.(on); }
}

/** Una pantalla de terminal: recibe texto y lo dibuja. `send` es lo que hay que mandarle al programa. */
class Screen {
  constructor(Terminal, send, resized) {
    this.term = new Terminal({ cols: 80, rows: 24, scrollback: KEEP_LINES, allowProposedApi: true });
    this.send = send;
    this.resized = resized;
    this.rows = document.createElement("div");
    this.rows.className = "tm-rows";
    this.probe = document.createElement("span");
    this.probe.className = "tm-probe";
    this.probe.textContent = "M".repeat(50);
    this.el = document.createElement("div");
    this.el.className = "tm-screen";
    this.el.tabIndex = 0;
    this.el.setAttribute("role", "textbox");
    this.el.setAttribute("aria-multiline", "true");
    this.el.setAttribute("aria-label", T("Pantalla del programa"));
    this.gauge = this.probe.cloneNode();                     // mide símbolos sueltos: ver fits()
    this.sizes = new Map();
    this.el.append(this.rows, this.probe, this.gauge);
    this.term.onData((d) => { if (!this.replaying) this.send(d); });              // lo que el programa pregunta de la terminal (dónde está el cursor…)
    this.el.addEventListener("keydown", (e) => this.key(e));
    this.el.addEventListener("paste", (e) => { e.preventDefault(); this.type(e.clipboardData.getData("text").replace(/\r?\n/g, "\r")); });
    this.el.addEventListener("scroll", () => { this.stick = this.el.scrollHeight - this.el.scrollTop - this.el.clientHeight < 24; }, { passive: true });
    this.stick = true;
    this.swipes();
    new ResizeObserver(() => this.fit()).observe(this.el);
  }

  /** Un programa que usa toda la pantalla (less, un juego) no tiene para dónde desplazarse: deslizar el dedo o la rueda son flechas. */
  swipes() {
    const STEP = 26;
    let from = null;
    const go = (dx, dy) => {
      if (Math.max(Math.abs(dx), Math.abs(dy)) < STEP) return false;
      this.move(Math.abs(dx) > Math.abs(dy) ? (dx > 0 ? "C" : "D") : dy > 0 ? "B" : "A");
      return true;
    };
    this.el.addEventListener("touchstart", (e) => { from = this.alternate && e.touches.length === 1 ? [e.touches[0].clientX, e.touches[0].clientY] : null; }, { passive: true });
    this.el.addEventListener("touchmove", (e) => {
      if (!from) return;
      e.preventDefault();
      const { clientX: x, clientY: y } = e.touches[0];
      if (go(x - from[0], y - from[1])) from = [x, y];
    }, { passive: false });
    let rolled = 0;
    this.el.addEventListener("wheel", (e) => {
      if (!this.alternate) return;
      e.preventDefault();
      rolled += e.deltaMode ? e.deltaY * 16 : e.deltaY;
      if (go(0, rolled)) rolled = 0;
    }, { passive: false });
  }

  /** Un programa que maneja toda la pantalla: usa la otra (less, htop) o la de siempre dibujando encima (top). */
  get whole() { return this.alternate || this.term.modes.applicationCursorKeysMode; }
  get alternate() { return this.term.buffer.active.type === "alternate"; }

  /** La letra elegida; si el programa pide un ancho (`least` columnas) y no entra, la achica lo justo. Al girar el teléfono se acomoda sola. */
  size(px = this.px) {
    this.px = px;
    const set = (n) => { const v = `${n}px`; if (this.el.style.fontSize !== v) { this.el.style.fontSize = v; this.sizes.clear(); this.all = true; this.later(); } };
    const was = parseFloat(this.el.style.fontSize) || px, box = this.probe.getBoundingClientRect(), css = getComputedStyle(this.el);
    if (!this.least || !box.width) return set(px);
    const room = this.el.clientWidth - parseFloat(css.paddingLeft) - parseFloat(css.paddingRight), each = box.width / 50 / was;
    set(Math.max(7, Math.min(px, Math.floor((room / each / this.least) * 10) / 10)));
  }

  fit() {
    if (this.px) this.size();
    const box = this.probe.getBoundingClientRect();
    if (!box.width || !this.el.clientHeight) return;
    if (this.stale) this.later();
    const css = getComputedStyle(this.el), cols = Math.max(20, Math.min(300, Math.floor((this.el.clientWidth - parseFloat(css.paddingLeft) - parseFloat(css.paddingRight)) / (box.width / 50)))),
      rows = Math.max(5, Math.min(120, Math.floor((this.el.clientHeight - parseFloat(css.paddingTop) - parseFloat(css.paddingBottom)) / box.height)));
    if (cols === this.term.cols && rows === this.term.rows) return;
    this.term.resize(cols, rows);
    this.all = true;
    this.later();
    clearTimeout(this.sizeTimer);
    this.sizeTimer = setTimeout(() => this.resized(cols, rows), 150);
  }

  reset(text) {
    this.replaying = true;
    this.term.reset();
    this.all = this.stick = true;
    this.term.write(text, () => { this.replaying = false; this.later(); });
  }

  write(text) { this.term.write(text, () => this.later()); }

  /** Un dibujo por cuadro de la pantalla, como una terminal de verdad. Si el programa avisa que está a mitad de un cuadro, se lo espera (poco). */
  later() {
    if (this.waiting) return;
    const since = performance.now();
    const go = () => {
      if (this.term.modes.synchronizedOutputMode && performance.now() - since < 120) { this.waiting = requestAnimationFrame(go); return; }
      this.waiting = 0;
      this.draw();
    };
    this.waiting = requestAnimationFrame(go);
  }

  /** Redibuja lo que cambió: los renglones que ya subieron no cambian más (una marca dice cuántos se descartaron de arriba), y de los
      que están a la vista solo se rehacen los que quedaron distintos. */
  draw() {
    this.stale = !this.el.isConnected;                        // está en otra sección: se dibuja al volver
    if (this.stale) return;
    const b = this.term.buffer.active, gone = b.type === "alternate" ? 0 : this.mark && this.mark.line >= 0 ? this.markAt - this.mark.line : -1;
    if (this.all || this.kind !== b.type || gone < 0 || b.baseY < this.base - gone) { this.rows.replaceChildren(); this.from = 0; }
    else {
      for (let i = 0; i < gone && this.rows.firstChild; i++) this.rows.firstChild.remove();
      this.from = Math.max(0, Math.min(this.base - gone, this.rows.childElementCount));
    }
    let last = b.length - 1;
    const cursor = b.baseY + b.cursorY;
    while (last > cursor && !this.whole && !b.getLine(last)?.translateToString(true)) last--;      // los renglones vacíos de abajo no ocupan lugar
    while (this.rows.childElementCount > last + 1) this.rows.lastChild.remove();
    let row = this.rows.children[this.from] || null;
    const out = document.createDocumentFragment();
    for (let y = this.from; y <= last; y++) {
      const runs = this.runs(b.getLine(y), y === cursor ? b.cursorX : -1), sign = runs.map((r) => r.key + r.text).join("\n"), next = row?.nextElementSibling || null;
      if (!row) out.append(this.line(runs, sign));
      else if (row.sign !== sign) row.replaceWith(this.line(runs, sign));
      row = next;
    }
    if (out.firstChild) this.rows.append(out);
    this.kind = b.type;
    this.el.classList.toggle("is-alt", b.type === "alternate");
    this.base = b.baseY;
    this.all = false;
    this.mark?.dispose();
    this.mark = b.type === "normal" ? this.term.registerMarker(0) : null;
    this.markAt = this.mark?.line ?? 0;
    if (this.stick) this.el.scrollTop = this.el.scrollHeight;
  }

  /** Si ese símbolo mide justo una celda. Los que la letra no trae salen de otra, con otro ancho, y correrían todo el renglón. */
  fits(ch) {
    if (ch.length === 1 && ch < "\u0250") return true;
    let ok = this.sizes.get(ch);
    if (ok === undefined) {
      this.gauge.textContent = ch.repeat(20);
      const each = this.probe.getBoundingClientRect().width / 50;
      if (!each) return false;
      this.sizes.set(ch, ok = Math.abs(this.gauge.getBoundingClientRect().width / 20 - each) < 0.02);
    }
    return ok;
  }

  /** Un renglón en tramos del mismo aspecto: [{key, text, make}]. Lo que no mide una celda justa va solo, en la suya. */
  runs(line, cursor) {
    const out = [];
    if (!line) return out;
    const cell = this.cell ??= line.getCell(0);
    let end = line.length;
    const blank = (x) => { const c = line.getCell(x, cell); return !c || (!c.getChars().trim() && c.isBgDefault() && !c.isInverse()); };
    while (end > 0 && end - 1 !== cursor && blank(end - 1)) end--;
    let run = null;
    for (let x = 0; x < end; x++) {
      const c = line.getCell(x, cell);
      if (!c.getWidth()) continue;
      const text = c.isInvisible() ? " " : c.getChars() || " ", wide = c.getWidth() > 1, at = x === cursor, alone = !wide && !this.fits(text);
      const key = `${c.getFgColorMode()}.${c.getFgColor()}.${c.getBgColorMode()}.${c.getBgColor()}.${c.isBold()}.${c.isDim()}.${c.isItalic()}.${c.isUnderline()}.${c.isInverse()}.${c.isStrikethrough()}${wide || at || alone ? `.${x}${at ? "c" : ""}` : ""}`;
      if (run?.key === key) run.text += text;
      else out.push(run = { key, text, x, wide, at, alone, line });
    }
    return out;
  }

  line(runs, sign) {
    const row = document.createElement("div");
    row.sign = sign;
    for (const r of runs) {
      const el = this.span(r.line.getCell(r.x, this.cell), r.wide, r.at);
      if (r.alone) el.classList.add("cell");
      el.textContent = r.text;
      row.append(el);
    }
    if (!row.firstChild) row.textContent = " ";
    return row;
  }

  span(c, wide, cursor) {
    const el = document.createElement("span"), cls = [];
    const paint = (dflt, palette, n, what) => {
      if (dflt) return;
      if (palette && n < 16) return void cls.push(`${what}${what === "f" && n < 8 && c.isBold() ? n + 8 : n}`);
      const [r, g, b] = palette ? rgb256(n) : [n >> 16 & 255, n >> 8 & 255, n & 255];
      el.style[what === "f" ? "color" : "backgroundColor"] = `rgb(${r},${g},${b})`;
    };
    const turned = c.isInverse();
    if (!turned && c.isFgPalette() && c.getFgColor() === 0 && !c.isBgDefault()) cls.push("fx");              // negro sobre color: negro de verdad
    else paint(c.isFgDefault(), c.isFgPalette(), c.getFgColor(), turned ? "b" : "f");
    paint(c.isBgDefault(), c.isBgPalette(), c.getBgColor(), turned ? "f" : "b");
    if (turned) { if (c.isFgDefault()) cls.push("bx"); if (c.isBgDefault()) cls.push("fx"); }
    if (c.isBold()) cls.push("bold");
    if (c.isDim()) cls.push("dim");
    if (c.isItalic()) cls.push("ital");
    if (c.isUnderline()) cls.push("under");
    if (c.isStrikethrough()) cls.push("strike");
    if (wide) cls.push("wide");
    if (cursor) cls.push("tm-cur");
    if (cls.length) el.className = cls.join(" ");
    return el;
  }

  type(text) { if (text) { this.stick = true; this.send(text); } }
  move(k) { this.type(`\x1b${this.term.modes.applicationCursorKeysMode ? "O" : "["}${k}`); }

  /** Con teclado de verdad se escribe directo sobre la pantalla. */
  key(e) {
    if (e.isComposing || e.metaKey || (e.key === "Tab" && e.shiftKey)) return;             // Mayús+Tab: salir con el teclado
    if (e.ctrlKey && !e.altKey) {
      const k = e.key.toLowerCase();
      if (k === "v" || (k === "c" && String(getSelection()))) return;                       // pegar y copiar, como siempre
      if (!/^[a-z\\[\]]$/.test(k)) return;
      e.preventDefault();
      e.stopPropagation();
      return this.type(String.fromCharCode(k.toUpperCase().charCodeAt(0) & 31));
    }
    if (MOVES[e.key]) this.move(MOVES[e.key]);
    else if (KEYS[e.key]) this.type(KEYS[e.key]);
    else if (e.key.length === 1 && !e.ctrlKey) this.type(e.altKey ? `\x1b${e.key}` : e.key);
    else return;
    e.preventDefault();
    e.stopPropagation();
  }

  tail(n) {
    const b = this.term.buffer.active, out = [];
    for (let y = Math.max(0, b.length - KEEP_LINES); y < b.length; y++) {
      const l = b.getLine(y), text = l?.translateToString(true) || "";
      if (l?.isWrapped && out.length) out[out.length - 1] += text; else out.push(text);
    }
    while (out.length && !out.at(-1).trim()) out.pop();
    return out.slice(-n);
  }
}

export function installTerminal(TeamView, { h, svg }) {
  const P = TeamView.prototype;
  const join = (build, run) => (build ? `${build} && ${run}` : run);

  /** En la ficha del proyecto: ejecutarlo, y los ejemplos que dejó el equipo. */
  P.consoleCard = function (slug, pv) {
    const may = can("term_open"), go = (x) => this.openTerminal(slug, x);
    if (pv.missing) return this.languageCard(pv);
    if (!pv.run) return h("div.tv-card.tv-card--quiet.tv-pv", h("p.tv-hint", T("Todavía no hay nada para ejecutar: aparece acá cuando el equipo haga la primera versión.")),
      may && canType() ? h("button.tv-link", { type: "button", on: { click: () => go() } }, T("Abrir la terminal")) : null);
    if (!may) return h("div.tv-card.tv-pv", h("div.tv-pv__head", h("b", pv.label || T("Programa de consola"))), h("p.tv-pv__cmd", h("code", pv.run)));
    return h("div.tv-card.tv-pv.tm-card",
      h("div.tm-card__top", this.btn(h("span", { html: svg("play") }, T("Ejecutar")), "tv-btn--primary", () => go({ command: join(pv.build, pv.run) })),
        canType() ? h("button.tv-link", { type: "button", on: { click: () => go() } }, T("Abrir la terminal")) : null),
      pv.examples.length ? h("div.tm-tries", h("span.tv-hint", T("Para probar:")), pv.examples.map((x) => h("button.tm-try", { type: "button", on: { click: () => go({ ...x, command: join(pv.build, x.command) }) } },
        h("b", x.name), h("code", x.command)))) : null);
  };

  /** El botón de arriba en la ficha del proyecto: el capó. Lo de todos los días es pedir tareas; esto queda a mano, no a la vista. */
  P.toolsButton = function (s) {
    if (!can("term_open") || !canType()) return null;
    return h(`button.tv-icon${s.tools ? ".is-on" : ""}`, { type: "button", "aria-label": T("Programar vos en la terminal"), title: T("Programar vos en la terminal"), "aria-expanded": String(!!s.tools), html: svg("terminal"),
      on: { click: () => { s.tools = !s.tools; this.chatAsk = null; this.render(); if (s.tools) this.body.scrollTo({ top: 0 }); } } });
  };

  /** Las herramientas para escribir en ese proyecto: las de programar y la terminal sola (""). */
  P._tools = function () { return [...(this.data?.coders || []).filter((c) => c.ok && c.command).map((c) => ({ id: c.command, label: c.label })), { id: "", label: T("Terminal") }]; };
  P._openTerms = function (slug) { return (this.terms || []).filter((x) => x.slug === slug); };

  /** Las que quedaron abiertas en el proyecto, para volver a ellas: siguen ahí aunque se salga de la pantalla o de la aplicación. */
  P.openTools = function (slug) {
    const names = new Map(this._tools().map((x) => [x.id, x.label])), list = this._openTerms(slug).filter((x) => names.has(x.tool));
    if (!list.length || !can("term_open") || !canType()) return null;
    return h("div.tv-card.tv-pv.tm-open", h("div.tv-pv__head", h("b", T("Quedó abierto"))), list.map((x) => h("div.tm-open__row",
      h("button.tm-try", { type: "button", on: { click: () => this.openTool(slug, x.tool) } }, h("b", names.get(x.tool)), h("span.tv-hint", T`Abierta desde ${new Date(x.at * 1000).toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit" })}`)),
      this.termEnd === `${slug}:${x.tool}` ? this.btn(T("¿Cerrar?"), "tv-btn--danger tv-btn--sm", () => { this.termEnd = null; this.terms = this.terms.filter((y) => y !== x); this.d.send({ type: "term_reset", slug, tool: x.tool }); this.render(); })
        : h("button.tv-icon", { type: "button", "aria-label": T`Cerrar ${names.get(x.tool)}`, title: T`Cerrar ${names.get(x.tool)}`, html: svg("close"), on: { click: () => { this.termEnd = `${slug}:${x.tool}`; this.render(); } } }))));
  };

  /** Abre una herramienta (su comando) o la terminal sola (""). Si estaba abierta, se retoma. */
  P.openTool = function (slug, tool = "", anyway = false) { return this.openTerminal(slug, tool ? { command: tool, chat: true, anyway } : null, tool); };

  /** Lo que despliega: hablar directo con la herramienta que programa, en la carpeta del proyecto y sin pasar por las tareas, o la terminal sola. */
  P.toolsMenu = function (s) {
    if (!s.tools || !can("term_open") || !canType()) return null;
    const slug = s.id, list = (this.data?.coders || []).filter((c) => c.ok && c.command), busy = this._working(slug), ask = busy && this.chatAsk === slug;
    const go = (tool, anyway) => { s.tools = false; this.chatAsk = null; this.openTool(slug, tool, anyway); };
    const chat = (c) => go(c.command, !!busy), has = (tool) => this._openTerms(slug).some((x) => x.tool === tool), back = T("Está abierta: seguís donde estabas");
    if (ask) return h("div.tv-card.tv-pv.tm-chat", h("div.tv-pv__head", h("b", T`¿Abrir mientras trabaja ${busy}?`)),
      h("p.tv-hint", T("Los dos pueden cambiar el mismo archivo a la vez, y se puede perder lo que hizo uno. Lo más seguro es esperar.")),
      h("div.tv-actions", this.btn(T("Esperar"), "tv-btn--primary", () => { this.chatAsk = null; this.render(); }), list.map((c) => this.btn(T`Abrir ${c.label} igual`, "tv-btn--danger", () => chat(c)))));
    const row = (name, sub, fn, off) => h("button.tm-try", { type: "button", disabled: !!off, on: { click: fn } }, h("b", name), h("span.tv-hint", sub));
    return h("div.tv-card.tv-pv.tm-chat", h("div.tv-pv__head", h("b", T("Programar vos en la terminal"))),
      busy && list.length ? h("p.tv-hint", T`${busy} está trabajando en este proyecto. Para que no se pisen los cambios, se habilita cuando termine.`) : null,
      h("div.tm-tries", list.map((c) => has(c.command) ? row(c.label, back, () => go(c.command)) : row(c.label, T("Le escribís lo que querés y cambia los archivos"), () => chat(c), busy)),
        row(T("Terminal"), has("") ? back : T("Sola, en la carpeta del proyecto"), () => go(""))),
      busy && list.length ? h("button.tv-link", { type: "button", on: { click: () => { this.chatAsk = slug; this.render(); } } }, T("Abrir igual…")) : null);
  };

  /** Quién está trabajando ahora en ese proyecto, para mostrar ("" = nadie). */
  P._working = function (slug) {
    const ids = new Set(this.projectTasks(slug).filter((t) => ["running", "claimed"].includes(t.status)).map((t) => t.assignee));
    return this._names([...ids]);
  };
  P._names = function (ids) { return ids.map((id) => { const p = this.person(id); return p?.main && p.name ? p.name : id[0].toUpperCase() + id.slice(1); }).join(", "); };

  /** Go, Rust, Java y C# se instalan la primera vez que hacen falta. */
  P.languageCard = function (pv) {
    const need = pv.missing, now = this.langs?.get(need.id) || need, going = now.pct != null && !now.error;
    const note = !going ? T`Se baja de su sitio oficial (${need.mb} MB) y ocupa ${need.disk} MB. Es una sola vez: sirve para todos los proyectos.`
      : now.pct >= 85 ? T("Ya se descargó: falta prepararlo. Los agentes arrancan apenas esté listo.")
      : T`Descargando ${need.mb} MB, una sola vez. Los agentes arrancan apenas esté listo; podés seguir usando HMI.`;
    return h("div.tv-card.tv-pv", h("div.tm-lang", h("b", going ? T`Instalando ${need.label}…` : T`Falta instalar ${need.label}`), going ? h("span", `${now.pct} %`) : null),
      going ? h("div.tm-meter", { role: "progressbar", "aria-label": T`Instalando ${need.label}…`, "aria-valuemin": "0", "aria-valuemax": "100", "aria-valuenow": String(now.pct) }, (() => { const i = h("i"); i.style.width = `${Math.max(3, now.pct)}%`; return i; })()) : null,
      h("p.tv-hint", now.error || note),
      going || !can("lang_install") ? null : h("div.tv-actions", this.btn(now.error ? T("Probar de nuevo") : T`Instalar ${need.label}`, "tv-btn--primary", () => {
        (this.langs ??= new Map()).set(need.id, { pct: 0 });
        this.d.send({ type: "lang_install", lang: need.id });
        this.render();
      })));
  };

  P.onLang = function (m) {
    const was = this.langs?.get(m.id);
    if (was && m.pct != null && was.pct === m.pct) return;
    (this.langs ??= new Map()).set(m.id, m.error ? { error: m.error } : { pct: m.pct ?? 100 });
    if (m.done) {
      this.langs.delete(m.id);
      this.d.toast(T`${m.label} ya está instalado.`);
      for (const p of this.projects.values()) if (p.preview?.missing?.id === m.id) delete p.preview.missing;
      if (this.screen.kind === "project") this.d.send({ type: "team_project_detail", slug: this.screen.id });
    }
    this._soft();
  };

  /** Abre la terminal y, si se pide, ejecuta algo apenas esté lista. */
  P.openTerminal = async function (slug, start = null, tool = "") {
    if (this._termOpening) return;
    this._termOpening = true;
    try {
      const { Terminal } = await import("/vendor/xterm/xterm-headless.js");
      this._closeTerm();
      const send = (type, more) => this.d.send({ type, slug, tool, ...more });
      const t = this.term = { slug, tool, keep: !start, tab: this.tab, start, answers: [], state: {}, args: "", send };
      t.screen = new Screen(Terminal, (data) => send("term_in", { data }), (cols, rows) => (t.asked ? send("term_size", { cols, rows }) : t.ask()));
      if (start?.chat) t.screen.least = CHAT_COLS;
      t.ask = () => { clearTimeout(t.late); t.asked = true; send("term_open", { cols: t.screen.term.cols, rows: t.screen.term.rows, keep: t.keep }); };
      t.late = setTimeout(() => { if (!t.asked) t.ask(); }, 400);
      if (this.screen.kind === "terminal") this.stack.pop();
      this.push({ kind: "terminal", id: slug, tool });
      if (!touch()) t.screen.el.focus({ preventScroll: true });                  // con teclado de verdad se escribe directo
    } catch { this.d.toast(T("No pude abrir la terminal. Probá de nuevo.")); }
    finally { this._termOpening = false; }
  };

  /** Se vuelve de otra sección: lo último a la vista. */
  P._termBack = function () { this.term.screen.stick = this.term.screen.all = true; this.term.screen.later(); };

  P._closeTerm = function () {
    if (!this.term) return;
    this.term.big = false;
    this._termBig();
    clearTimeout(this.term.late);
    this.term.send("term_leave");
    this.term = null;
  };

  /** Pantalla completa: solo la terminal y sus teclas. `on` la cambia; sin nada, deja la página como corresponde. */
  P._termBig = function (on, keyboard) {
    const t = this.term;
    if (t && on != null) t.big = on;
    const big = !!(t?.big && this.isOpen && this.screen.kind === "terminal");
    document.documentElement.toggleAttribute("data-term", big);
    if (on == null || !t?.node) return;
    t.screen.stick = true;
    if (big && (keyboard || !touch())) t.typist.el.focus({ preventScroll: true });
    if (!big) document.activeElement?.blur();
    this._termPaint();
  };

  P._termSize = function (by = 0) {
    let n = 13;
    try { n = Number(localStorage.getItem(SIZE)) || n; } catch { /* sin permiso para guardar: la de siempre */ }
    if (by && this.term.screen.least) { this.term.screen.least = 0; n = Math.round(parseFloat(this.term.screen.el.style.fontSize)); }      // la eligió la persona: manda ella
    n = Math.max(7, Math.min(24, n + by));
    if (by) try { localStorage.setItem(SIZE, String(n)); } catch { /* idem */ }
    this.term.screen.size(n);
    this.term.screen.fit();
  };

  P._termRun = function (command, answers = "", anyway = false) {
    const t = this.term;
    t.busy = null;
    t.answers = String(answers || "").replace(/\n$/, "").split("\n");
    if (!answers) t.answers = [];
    t.last = command;
    t.error = "";
    t.state = { ...t.state, code: null };
    t.screen.stick = true;
    t.send("term_run", anyway ? { command, anyway } : { command });
  };

  P.onTerm = function (m) {
    const t = this.term;
    if (m.type === "term_list") {
      const was = JSON.stringify(this.terms || []);
      this.terms = m.items;
      if (JSON.stringify(m.items) === was) return;
      if (this.screen.kind === "project") this._soft();
      return this._termPaint();
    }
    if (!t || t.slug !== m.slug || t.tool !== (m.tool || "")) return;
    if (m.type === "term_out") return t.screen.write(m.data);
    if (m.type === "term_open") { t.error = ""; t.ready = true; t.state = { ...t.state, open: true }; t.screen.reset(m.data); }
    if (m.type === "term_busy") { t.busy = m; t.input.value = ""; }
    if (m.type === "term_error") { t.error = m.message; if (!t.ready) t.state = { open: false }; }
    if (m.type === "term_state") {
      const began = m.running && !t.state.running;
      if (!!m.running !== !!t.state.running || m.open !== t.state.open) t.send("term_list");
      t.state = m;
      if (!m.open) t.ready = false;
      if (m.running) { t.error = ""; t.busy = null; }
      if (began && t.answers.length && !t.input.value) t.input.value = t.answers.shift();
      if (!m.running && m.code != null) { t.answers = []; }
      if (m.open && t.start) { const s = t.start; t.start = null; t.chat = !!s.chat; if (!(s.chat && m.running)) this._termRun(s.command, s.input, s.anyway); }
    }
    this._termPaint();
  };

  /** El renglón de estado y los botones; la pantalla se dibuja sola. */
  P._termPaint = function () {
    const t = this.term;
    if (!t?.node) return;
    const { running, code, open, secs } = t.state, bad = !running && !!code && ![130, 131, 137].includes(code), stopped = !running && [130, 131, 137].includes(code);
    const time = (secs || 0).toLocaleString(LOCALE, { maximumFractionDigits: 1 });
    const mate = t.chat && running ? this._working(t.slug) : "";
    const text = t.error || (t.busy ? T`${this._names(t.busy.who)} está trabajando en este proyecto: pueden pisarse los cambios.` : "") || (mate ? T`Ojo: ${mate} está trabajando en este proyecto. No cambien los mismos archivos.` : "") || (!t.ready ? (open === false ? T("La terminal se cerró.") : T("Preparando…")) : running ? (t.big ? T("Andando.") : T("Andando. Si te pregunta algo, contestá abajo."))
      : stopped ? T("Lo detuviste.") : code === 0 ? T`Terminó bien, en ${time} s.` : bad ? T`Terminó con un error (código ${code}).` : T("Lista."));
    t.status.className = `tm-status${t.error || t.busy || mate || bad ? " is-bad" : code === 0 && !running ? " is-ok" : running ? " is-on" : ""}`;
    t.status.replaceChildren(h("span", { role: "status" }, text),
      ...[!t.ready && open === false ? h("button.tv-link", { type: "button", on: { click: () => { t.state = {}; t.error = ""; t.ask(); this._termPaint(); } } }, T("Abrirla de nuevo")) : null,
        t.error && t.ready ? h("button.tv-link", { type: "button", on: { click: () => { t.error = ""; t.send("term_reset"); } } }, T("Reiniciar")) : null,
        t.busy ? h("button.tv-link", { type: "button", on: { click: () => { t.chat = true; this._termRun(t.busy.command, "", true); } } }, T("Abrir igual")) : null,
        t.busy ? h("button.tv-link", { type: "button", on: { click: () => { t.busy = null; this._termPaint(); } } }, T("Esperar")) : null,
        bad && !t.busy && can("team_assign") ? h("button.tv-link", { type: "button", on: { click: () => this._termFix() } }, T("Pedir que lo arreglen")) : null].filter(Boolean));
    t.tabs.replaceChildren(...this._tools().map((x) => h("button.tm-tab", { type: "button", "aria-pressed": String(x.id === t.tool), on: { click: () => { if (x.id !== t.tool) this.openTool(t.slug, x.id); } } },
      this._openTerms(t.slug).some((o) => o.tool === x.id) ? h("i.tm-dot", { title: T("Abierta"), "aria-label": T("Abierta") }) : null, x.label)));
    t.tabs.hidden = !canType();
    t.go.hidden = !!running;
    t.stop.hidden = !running;
    t.go.disabled = !t.ready;
    t.input.disabled = t.sendBtn.disabled = !t.ready || (!running && t.state.free === false);
    const hint = running && t.input.value;
    t.hint.hidden = !hint;
    t.hint.textContent = hint ? T`Contestar «${t.input.value}»` : "";
    t.input.placeholder = running ? T("Escribile al programa…") : t.state.free === false ? T("Tocá Ejecutar para empezar") : T("Escribí un comando…");
  };

  /** Una tarea nueva con lo que se ejecutó y lo que mostró: se revisa antes de pedirla. */
  P._termFix = function () {
    const t = this.term, slug = t.slug;
    const out = t.screen.tail(25).map((l) => l.slice(0, 200)).join("\n").slice(-1800);
    this.stack.pop();
    this._closeTerm();
    this.taskForm({ project: slug, lockProject: true });
    const st = this.drafts.get(this.screen.key);
    st.say = `${(st.say || "").trim()}\n\n${T("Al ejecutar esto, dio un error. Corregilo:")}\n${t.last || ""}\n\n${T("Mostró:")}\n${out}`.trim().slice(0, 3000);
    st.body = st.title = "";
    this.render(true);
  };

  P.vTerminal = function (s) {
    const p = this.projects.get(s.id) || (this.data?.projects || []).find((x) => x.slug === s.id) || { name: s.id }, t = this.term;
    const head = { title: p.name, sub: T("terminal"), full: "frame" };
    if (!t || t.slug !== s.id || t.tool !== (s.tool || "")) return { ...head, full: "", body: this.btn(T("Abrir la terminal"), "tv-btn--primary", () => this.openTool(s.id, s.tool)) };
    if (t.node) { this._termPaint(); return { ...head, body: t.node, keep: true }; }
    const pv = p.preview?.kind === "console" ? p.preview : { run: "", examples: [], args: "" };
    const enter = () => {
      const v = t.input.value;
      if (!t.ready) return;
      if (!t.state.running) t.last = v;
      t.screen.stick = true;
      t.send("term_in", { data: `${v}\r` });
      next();
      if (!t.big) t.input.focus();
    };
    const next = () => { t.input.value = t.state.running && t.answers.length ? t.answers.shift() : ""; this._termPaint(); };
    t.typist = new Typist(t.screen, next);
    t.hint = h("button.tm-hint", { type: "button", on: { pointerdown: (e) => e.preventDefault(), click: enter } });
    t.input = h("input.tv-input.tm-line", { type: "text", "aria-label": T("Escribir en la terminal"), autocomplete: "off", autocapitalize: "off", autocorrect: "off", spellcheck: "false", enterkeyhint: "send", disabled: true,
      on: { keydown: (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); enter(); } },
        input: () => { if (t.screen.whole) { t.screen.type(t.input.value); t.input.value = ""; } } } });             // un juego: cada tecla va sola, sin Enviar
    t.sendBtn = this.btn(T("Enviar"), "tv-btn--sm", enter, { disabled: true });
    t.go = this.btn(h("span", { html: svg("play") }, T("Ejecutar")), "tv-btn--sm tv-btn--primary", () => this._termRun(join(pv.build, `${pv.run} ${t.args}`.trim())), { disabled: true });
    t.stop = this.btn(h("span", { html: svg("stop") }, T("Detener")), "tv-btn--sm tv-btn--danger", () => t.send("term_stop"));
    t.stop.hidden = true;
    t.status = h("div.tm-status");
    t.tabs = h("div.tm-tabs", { role: "group", "aria-label": T("Cambiar de herramienta") });
    // Responden al apoyar el dedo y se repiten si se dejan apretadas. Cortar el `touchstart` evita que dos toques seguidos agranden la página.
    const key = (label, name, fn, { repeat = false, cls = "" } = {}) => {
      let timer = 0, at = 0;
      const fire = () => { if (t.ready) fn(); };
      const down = (e) => {
        e.preventDefault();
        if (e.button) return;
        clearTimeout(timer);
        fire();
        const again = () => { if (!b.isConnected || this.term !== t) return; fire(); timer = setTimeout(again, 70); };
        if (repeat) timer = setTimeout(again, 380);
      };
      const up = () => { clearTimeout(timer); at = performance.now(); };
      const b = h(`button.tm-key${cls}`, { type: "button", "aria-label": name, title: name, on: { touchstart: (e) => e.preventDefault(), contextmenu: (e) => e.preventDefault(), pointerdown: down, pointerup: up, pointercancel: up, pointerleave: up,
        click: () => { if (performance.now() - at > 500) fire(); } } }, label);               // con teclado o lector de pantalla solo llega el click
      return b;
    };
    const sc = t.screen, args = pv.run ? h("input.tv-input.tm-args", { type: "text", value: "", placeholder: pv.args || T("opciones"), "aria-label": T("Opciones para el programa"), autocomplete: "off", autocapitalize: "off", spellcheck: "false", enterkeyhint: "go",
      on: { input: (e) => { t.args = e.target.value.trim(); }, keydown: (e) => { if (e.key === "Enter") { e.preventDefault(); if (t.ready && !t.state.running) t.go.click(); } } } }) : null;
    const say = (x) => () => sc.type(x), arrow = (k) => () => sc.move(k), rep = { repeat: true };
    const ctrl = key("Ctrl", T("Ctrl: se combina con la letra que sigue"), () => { t.typist.arm(!t.typist.ctrl); if (t.typist.ctrl) t.typist.el.focus({ preventScroll: true }); });
    t.typist.armed = (on) => ctrl.setAttribute("aria-pressed", String(on));
    t.typist.arm(false);
    const kb = h("button.tm-key", { type: "button", "aria-label": T("Mostrar u ocultar el teclado"), title: T("Mostrar u ocultar el teclado"),
      html: '<svg class="tv-i" viewBox="0 0 24 24" aria-hidden="true"><rect x="2.5" y="6" width="19" height="12" rx="2"/><path d="M6 10h.01M10 10h.01M14 10h.01M18 10h.01M8 14h8"/></svg>',
      on: { pointerdown: (e) => e.preventDefault(), click: () => { const el = t.typist.el; if (document.activeElement === el) el.blur(); else el.focus({ preventScroll: true }); } } });
    const pad = h("div.tm-pad", key("Esc", T("Escape"), say("\x1b")), key("Tab", T("Tabulador"), say("\t")), ctrl, key("|", T("Barra vertical"), say("|")), key("/", T("Barra"), say("/")), key("-", T("Guion"), say("-"), rep),
      key("↑", T("Flecha arriba"), arrow("A"), rep), key("⏎", T("Enter"), () => { sc.type("\r"); t.typist.reset(); next(); }),
      kb, key("Ctrl+C", T("Cortar el programa (Ctrl+C)"), say("\x03")), key("Ctrl+D", T("Fin de los datos (Ctrl+D)"), say("\x04")), key("~", T("Virgulilla"), say("~")), key("⌫", T("Borrar"), say("\x7f"), rep),
      key("←", T("Flecha izquierda"), arrow("D"), rep), key("↓", T("Flecha abajo"), arrow("B"), rep), key("→", T("Flecha derecha"), arrow("C"), rep));
    const small = (label, name, fn, cls = "") => h(`button.tm-tool${cls}`, { type: "button", "aria-label": name, title: name, on: { pointerdown: (e) => e.preventDefault(), click: fn } }, label);
    const icon = (d) => h("span", { html: `<svg class="tv-i" viewBox="0 0 24 24" aria-hidden="true"><path d="${d}"/></svg>` });
    sc.el.addEventListener("click", () => {                     // tocar la terminal es para escribirle
      if (String(getSelection()) || !(t.big || touch())) return;
      if (t.big) t.typist.el.focus({ preventScroll: true }); else this._termBig(true, !sc.alternate);
    });
    t.node = h(`div.tm${pv.screen ? ".is-game" : ""}`,
      small(icon("M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5"), T("Salir de pantalla completa"), () => this._termBig(false), ".tm-exit"),
      t.tabs,
      h("div.tm-top", pv.run ? [h("code.tm-run", { title: join(pv.build, pv.run) }, pv.run), args, t.go] : h("span.tv-hint", T("Escribí un comando abajo.")), t.stop,
        small(icon("M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"), T("Pantalla completa"), () => this._termBig(true), ".tm-max")),
      pv.examples.length ? h("div.tm-chips", { role: "group", "aria-label": T("Para probar:") }, pv.examples.map((x) => h("button.tm-chip", { type: "button", title: x.command, on: { click: () => { if (t.ready) this._termRun(join(pv.build, x.command), x.input); } } }, x.name))) : null,
      sc.el, h("div.tm-foot", t.status, t.hint, small("A−", T("Letra más chica"), () => this._termSize(-1), ".tm-aa"), small("A+", T("Letra más grande"), () => this._termSize(1), ".tm-aa")),
      h("div.tm-in", t.input, t.sendBtn),
      h("div.tm-keys", key("↑", T("Flecha arriba"), arrow("A"), rep), key("↓", T("Flecha abajo"), arrow("B"), rep), key("←", T("Flecha izquierda"), arrow("D"), rep), key("→", T("Flecha derecha"), arrow("C"), rep),
        key("Tab", T("Tabulador"), say("\t")), key("Esc", T("Escape"), say("\x1b")), key("Ctrl+C", T("Cortar el programa (Ctrl+C)"), say("\x03"), { cls: ".is-wide" }), key("Ctrl+D", T("Fin de los datos (Ctrl+D)"), say("\x04"), { cls: ".is-wide" })),
      pad, t.typist.el);
    if (!pv.run) t.go = h("button");
    this._termSize();
    if (pv.screen && touch()) { t.big = true; }                // un juego o un editor: de entrada con toda la pantalla
    this._termPaint();
    return { ...head, body: t.node };
  };
}
