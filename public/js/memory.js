// Panel "Memoria": lo que sabe el agente principal, en una lista simple (antes era una constelación 3D).
// Núcleo (MEMORY.md / USER.md) arriba; recuerdos de la memoria larga agrupados por categoría. La búsqueda resalta lo
// que el agente principal encontraría, y cuando ella recuerda algo en una charla se resalta en vivo.
// Se carga recién al abrir el panel (import dinámico desde main.js).

import { T, LOCALE } from "./i18n.js";
import { mainName } from "./names.js";
import { can } from "./perms.js";

const CORE = { memory: "#e3be6a", user: "#f6dc96" };
const PALETTE = ["#00f0ff", "#ff2a6d", "#fcee0a", "#39ff88", "#b48cff", "#ff9b3d", "#4d8dff", "#ff7aa2", "#8cfbff"];
const GROUP_NAMES = { get memory() { return T`Núcleo · ${mainName()}`; }, user: T("Núcleo · Usuario") };

export class MemoryView {
  /** @param {HTMLElement} root  el contenedor #memview (ya existe en index.html) */
  constructor(root, { send, onStart }) {
    this.root = root;
    this.send = send;
    this.onStart = onStart;
    this.root.classList.add("memview--list");
    root.querySelector("#memCanvas")?.remove();
    this.labels = root.querySelector("#memLabels");
    this.card = root.querySelector("#memCard");
    this.legend = root.querySelector("#memLegend");
    this.stats = root.querySelector("#memStats");
    this.banner = root.querySelector("#memBanner");
    this.input = root.querySelector("#memSearch");
    this.list = document.createElement("div");
    this.list.className = "memlist";
    this.list.setAttribute("role", "list");
    this.legend.before(this.list);           // después del encabezado, la búsqueda y los avisos
    this.graph = null;
    this.nodes = [];
    this.colors = { ...CORE };
    this.lit = new Map();         // índice → intensidad (búsqueda o recuerdo en vivo)
    this.selected = -1;
    this.open = false;
    this.focusGroup = null;
    this.searchTimer = 0;
    this._setup();
  }

  _setup() {
    // búsqueda por texto, acá mismo (no depende de un servicio de embeddings)
    this.input.addEventListener("input", () => { this.lit.clear(); this._render(); });
    this.root.querySelector("#memSearchForm").addEventListener("submit", (e) => { e.preventDefault(); this.input.blur(); });
    this.card.querySelector("#memCardClose").addEventListener("click", () => this.select(-1));
    this._setupForget();
    this.card.querySelector("#memCardTalk").addEventListener("click", () => {
      const node = this.nodes[this.selected];
      if (node) this.onStart?.(node);
    });
  }

  // ------------------------------------------------------------ olvidar y papelera

  _setupForget() {
    const $ = (id) => this.root.querySelector(id);
    this.forgetBox = $("#memForgetBox");
    $("#memCardForget").addEventListener("click", () => {
      const node = this.nodes[this.selected];
      if (!node) return;
      this.forgetId = node.id;
      this.traces = [];
      $("#memForgetText").textContent = node.kind === "core"
        ? T`¿Olvidar esta entrada de ${node.group === "user" ? "USER.md" : "MEMORY.md"}? ${mainName()} la tiene siempre presente; deja de saberla desde la próxima conversación.`
        : T("¿Olvidar este recuerdo de la memoria larga?");
      $("#memTracesWrap").hidden = true;
      $("#memTracesList").replaceChildren(Object.assign(document.createElement("li"), { textContent: T("Buscando dónde más aparece…") }));
      $("#memCardForget").hidden = true;
      this.forgetBox.hidden = false;
      $("#memForgetYes").disabled = true;
      this.send({ type: "memory_traces", id: node.id });
      requestAnimationFrame(() => this.forgetBox.scrollIntoView({ block: "nearest", behavior: "smooth" }));
    });
    $("#memForgetNo").addEventListener("click", () => this._closeForget());
    $("#memForgetYes").addEventListener("click", () => {
      if (!this.forgetId) return;
      $("#memForgetYes").disabled = true;
      $("#memForgetYes").textContent = T("Olvidando…");
      const traces = $("#memTracesChk").checked ? (this.traces || []).map((t) => t.id) : [];
      this.send({ type: "memory_forget", id: this.forgetId, traces });
    });
    $("#memUndoBtn").addEventListener("click", () => {
      if (this.undoId) this.send({ type: "memory_restore", id: this.undoId });
      this._hideUndo();
    });
    $("#memTrashBtn").addEventListener("click", () => { this.select(-1); $("#memTrash").hidden = false; });
    $("#memTrashClose").addEventListener("click", () => { $("#memTrash").hidden = true; });
  }

  _closeForget() {
    const $ = (id) => this.root.querySelector(id);
    this.forgetBox.hidden = true;
    $("#memCardForget").hidden = false;
    $("#memForgetYes").textContent = T("Sí, olvidar");
    $("#memForgetYes").disabled = false;
    this.forgetId = null;
  }

  /** Dónde más aparece el recuerdo (fragmentos de charlas en LanceDB), para borrarlos también. */
  setTraces(id, items) {
    if (id !== this.forgetId) return;
    const $ = (s) => this.root.querySelector(s);
    this.traces = items;
    $("#memForgetYes").disabled = false;
    const list = $("#memTracesList");
    if (!items.length) {
      list.replaceChildren(Object.assign(document.createElement("li"), { textContent: T("No aparece en otras charlas guardadas.") }));
      return;
    }
    $("#memTracesWrap").hidden = false;
    $("#memTracesLabel").textContent = T`Borrar también ${items.length} ${items.length === 1 ? T("fragmento") : T("fragmentos")} de charlas donde aparece`;
    list.replaceChildren(...items.map((t) => {
      const li = document.createElement("li");
      li.append(Object.assign(document.createElement("b"), { textContent: t.role === "user" ? T("Vos: ") : `${mainName()}: ` }), t.text);
      return li;
    }));
  }

  forgotten(m) {
    if (m.error && !m.trash) {
      this._banner(`⚠ ${m.error}`, 7000);
      const yes = this.root.querySelector("#memForgetYes");
      yes.disabled = false;
      yes.textContent = T("Sí, olvidar");
      return;
    }
    this._closeForget();
    this.select(-1);
    this.input.value = "";          // lo buscado ya no está: que la búsqueda no tape los avisos
    this.clearSearch();
    this.undoId = m.trash;
    const extra = m.turns ? T` y ${m.turns} ${m.turns === 1 ? T("fragmento") : T("fragmentos")} de charlas` : "";
    this.root.querySelector("#memUndoText").textContent = T`Olvidado: «${m.label}»${extra}`;
    this.root.querySelector("#memUndo").hidden = false;
    clearTimeout(this.undoTimer);
    this.undoTimer = setTimeout(() => this._hideUndo(), 15000);
    if (m.error) this._banner(`⚠ ${m.error}`, 8000);
    this.send({ type: "memory_trash" });
  }

  _hideUndo() {
    clearTimeout(this.undoTimer);
    this.root.querySelector("#memUndo").hidden = true;
    this.undoId = null;
  }

  restored(m) {
    this._banner(m.error ? `⚠ ${m.error}` : T`↺ Restaurado: «${m.label}»`, 5000);
  }

  setTrash(items) {
    const $ = (s) => this.root.querySelector(s);
    const btn = $("#memTrashBtn");
    btn.hidden = !items.length || !can("memory_trash");
    btn.textContent = String(items.length);
    btn.setAttribute("aria-label", T`Papelera: ${items.length} ${items.length === 1 ? T("elemento") : T("elementos")}`);
    btn.title = btn.getAttribute("aria-label");
    const list = $("#memTrashList");
    if (!items.length) {
      $("#memTrash").hidden = true;
      list.replaceChildren();
      return;
    }
    list.replaceChildren(...items.map((it) => {
      const li = document.createElement("li");
      const when = new Date(it.ts * 1000).toLocaleString(LOCALE, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
      const where = it.type === "rows" ? "LanceDB" : it.group === "user" ? "USER.md" : "MEMORY.md";
      const info = document.createElement("div");
      info.append(Object.assign(document.createElement("span"), { textContent: it.label || T("(sin texto)") }),
        Object.assign(document.createElement("small"), { textContent: `${where} · ${when}${it.turns ? T` · +${it.turns} fragmentos` : ""}` }));
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = T("Restaurar");
      b.addEventListener("click", () => { b.disabled = true; this.send({ type: "memory_restore", id: it.id }); });
      li.append(info, b);
      return li;
    }));
  }

  /** Polvo de estrellas de fondo, para dar profundidad. */

  show(open) {
    this.open = open;
    this.root.hidden = !open;
    if (open) {
      this.send({ type: "memory_graph" });
      this.send({ type: "memory_trash" });
    } else {
      this.input.blur();
    }
  }

  // ------------------------------------------------------------ datos

  setGraph(g) {
    if (g.error) {
      this.stats.textContent = T("No pude leer la memoria");
      this._banner(`⚠ ${g.error}`, 0);
      return;
    }
    const keepSel = this.selected >= 0 ? this.nodes[this.selected]?.id : null;
    this.graph = g;
    this.nodes = g.nodes;
    const groups = [...new Set(g.nodes.filter((n) => n.kind === "fact").map((n) => n.group))].sort();
    this.colors = { ...CORE };
    groups.forEach((gr, i) => { this.colors[gr] = PALETTE[i % PALETTE.length]; });
    this._legend(groups);
    this.stats.textContent = g.facts ? T`${g.core} notas · ${g.facts} recuerdos` : `${g.core} ${g.core === 1 ? T("nota") : T("notas")}`;
    if (g.notice && !/posiciones|embeddings/i.test(g.notice)) this._banner(`⚠ ${g.notice}`, 8000);
    if (g.truncated) this._banner(T`Se muestran los ${g.facts} recuerdos más nuevos (hay ${g.truncated} más).`, 6000);
    this._render();
    const idx = keepSel ? this.nodes.findIndex((n) => n.id === keepSel) : -1;
    this.select(idx);
    const pending = this.pendingRecall;
    this.pendingRecall = null;
    if (pending && performance.now() - pending.t < 90_000) this.recall(pending.ids, pending.query);
  }

  /** La lista: núcleo primero, después cada categoría; con búsqueda o recuerdo, primero lo resaltado. */
  _render() {
    const order = (i) => (this.lit.has(i) ? -this.lit.get(i) : 1);
    let idx = this.nodes.map((_, i) => i);
    if (this.focusGroup) idx = idx.filter((i) => this.nodes[i].group === this.focusGroup);
    const fold = (t) => t.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
    const q = fold(this.input.value.trim());
    if (q) idx = idx.filter((i) => q.split(/\s+/).every((w) => fold(this.nodes[i].text).includes(w)));
    if (this.lit.size) idx = idx.sort((a, b) => order(a) - order(b));
    else idx = idx.sort((a, b) => (this.nodes[a].kind === "core" ? 0 : 1) - (this.nodes[b].kind === "core" ? 0 : 1));
    this.list.replaceChildren(...idx.map((i) => {
      const n = this.nodes[i];
      const b = document.createElement("button");
      b.type = "button";
      b.className = `memlist__item${this.lit.has(i) ? " is-lit" : ""}${i === this.selected ? " is-sel" : ""}`;
      b.setAttribute("role", "listitem");
      b.style.setProperty("--node", this.colors[n.group] || "#8796b0");
      const grp = Object.assign(document.createElement("small"), { textContent: GROUP_NAMES[n.group] || n.group });
      const txt = Object.assign(document.createElement("span"), { textContent: n.text.length > 220 ? `${n.text.slice(0, 218)}…` : n.text });
      b.append(grp, txt);
      b.addEventListener("click", () => this.select(i));
      return b;
    }));
    if (!idx.length) this.list.append(Object.assign(document.createElement("p"), { className: "memlist__empty",
      textContent: q ? T("No encontré nada con eso.") : T`${mainName()} todavía no anotó nada.` }));
  }

  setHits(q, hits, error) {
    if (q !== this.input.value.trim()) return;
    if (error) { this._banner(`⚠ ${error}`, 5000); return; }
    this._light(hits.map((h) => [h.id, h.score]));
    this._banner(hits.length ? T`${hits.length} ${hits.length === 1 ? T("recuerdo parecido") : T("recuerdos parecidos")} a «${q}»`
      : T`Nada parecido a «${q}»`, 4000);
  }

  clearSearch() {
    this.focusGroup = null;
    this.legend.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", "false"));
    this.lit.clear();
    this._render();
  }

  /** El agente principal acaba de recordar algo en una charla: se resalta arriba de todo. */
  recall(ids, query) {
    if (!this.open || !this.graph) { this.pendingRecall = { ids, query, t: performance.now() }; return; }
    this.input.value = "";
    this._light(ids.map((id, i) => [id, 1 - i * 0.01]));
    this._banner(T`✦ ${mainName()} recordó${query ? ` «${query}»` : ""}`, 6000);
  }

  _light(pairs) {
    this.lit.clear();
    for (const [id, s] of pairs) {
      const i = this.nodes.findIndex((n) => n.id === id);
      if (i >= 0) this.lit.set(i, s);
    }
    this._render();
    this.list.scrollTop = 0;
  }

  // ------------------------------------------------------------ selección

  select(i) {
    if (i !== this.selected && this.forgetBox && !this.forgetBox.hidden) this._closeForget();
    this.selected = i;
    this.list.querySelectorAll(".memlist__item").forEach((b) => b.classList.remove("is-sel"));
    if (i < 0) { this.card.hidden = true; return; }
    this._render();
    const node = this.nodes[i];
    this.card.hidden = false;
    this.card.style.setProperty("--node", this.colors[node.group] || "#8796b0");
    this.card.querySelector("#memCardGroup").textContent = GROUP_NAMES[node.group] || node.group;
    this.card.querySelector("#memCardText").textContent = node.text;
    const meta = [];
    if (node.kind === "core") meta.push(node.group === "user" ? T("USER.md · siempre cargado") : T("MEMORY.md · siempre cargado"));
    else {
      meta.push(T("memoria larga"));
      if (node.created) meta.push(new Date(node.created).toLocaleDateString(LOCALE, { day: "numeric", month: "short", year: "numeric" }));
      if (node.source) meta.push(node.source === "remember" ? T("guardado a propósito") : node.source === "extraction" ? T("extraído de una charla") : node.source);
    }
    this.card.querySelector("#memCardMeta").textContent = meta.join(" · ");
    const tags = this.card.querySelector("#memCardTags");
    tags.replaceChildren(...(node.tags || []).map((t) => Object.assign(document.createElement("span"), { textContent: t })));
    const near = (this.graph.edges || []).filter(([a, b]) => a === i || b === i)
      .map(([a, b, w]) => [a === i ? b : a, w]).sort((x, y) => y[1] - x[1]).slice(0, 4);
    const list = this.card.querySelector("#memCardNear");
    list.replaceChildren(...near.map(([j, w]) => {
      const b = document.createElement("button");
      b.type = "button";
      b.style.setProperty("--node", this.colors[this.nodes[j].group] || "#8796b0");
      b.textContent = this.nodes[j].label;
      b.title = T`Parecido ${Math.round(w * 100)}%`;
      b.addEventListener("click", () => this.select(j));
      return b;
    }));
    list.parentElement.hidden = !near.length;
  }

  _legend(groups) {
    const items = [["memory", this.graph.nodes.filter((n) => n.group === "memory").length],
      ["user", this.graph.nodes.filter((n) => n.group === "user").length],
      ...groups.map((g) => [g, this.graph.nodes.filter((n) => n.kind === "fact" && n.group === g).length])];
    this.legend.replaceChildren(...items.filter(([, c]) => c).map(([g, c]) => {
      const b = document.createElement("button");
      b.type = "button";
      b.style.setProperty("--node", this.colors[g]);
      b.dataset.group = g;
      b.append(document.createElement("i"));
      b.append(`${GROUP_NAMES[g] || g} `, Object.assign(document.createElement("small"), { textContent: c }));
      b.setAttribute("aria-pressed", String(this.focusGroup === g));
      b.addEventListener("click", () => this._focusGroup(g));
      return b;
    }));
  }

  /** Tocar una categoría muestra solo esa (otro toque, todas). */
  _focusGroup(g) {
    this.focusGroup = this.focusGroup === g ? null : g;
    this.input.value = "";
    this.lit.clear();
    this._render();
    this.legend.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.group === this.focusGroup)));
  }

  _banner(text, ms) {
    clearTimeout(this.bannerTimer);
    this.banner.textContent = text;
    this.banner.hidden = false;
    this.banner.classList.remove("is-in");
    void this.banner.offsetWidth;
    this.banner.classList.add("is-in");
    if (ms) this.bannerTimer = setTimeout(() => { this.banner.hidden = true; }, ms);
  }
}
