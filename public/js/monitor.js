/* ============================================================
   Monitor del agente principal: lo que hace con sus herramientas (terminal, búsquedas,
   navegador, archivos, imágenes) y lo que te quiere mostrar (bloques ```monitor).
   Guarda lo de cada turno para poder reabrirlo desde el chat.
   ============================================================ */

import { T, LOCALE } from "./i18n.js";
import { renderMarkdown } from "./markdown.js";
import { mainName } from "./names.js";

export const TOOL_NAMES = {
  terminal: "Terminal", process_manage: "Terminal", execute_code: T("Código"),
  web_search: T("Búsqueda"), web_extract: "Web", read_file: T("Archivos"), search_files: T("Archivos"),
  write_file: T("Archivos"), patch: T("Archivos"), image_generate: T("Imagen"), vision_analyze: T("Visión"),
  memory: T("Memoria"), session_search: T("Recuerdos"), skill_view: T("Habilidades"), skill_manage: T("Habilidades"),
  skills_list: T("Habilidades"), todo_list: T("Tareas"), cronjob_manage: T("Agenda"), delegate_task: T("Ayudante"),
  manage_connections: T("Conexiones"),
};

export const toolName = (tool = "") =>
  TOOL_NAMES[tool] || (tool.startsWith("browser_") ? T("Navegador") : tool.startsWith("ha_") ? T("Casa") : tool || T("Herramienta"));

const h = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined && text !== null) e.textContent = text;
  return e;
};

const host = (url) => {
  try { return new URL(url).host; } catch { return url; }
};

/** "8 s", "1:05", "12:30" */
const dur = (ms) => {
  const s = Math.max(0, Math.round(ms / 1000));
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
};

/** Qué hace el paso, en una línea (comando, búsqueda, dirección, archivo…). */
const summary = (step) => {
  const one = (x) => String(x || "").replace(/\s+/g, " ").trim();
  return one(step.command || step.query || step.url || step.path || step.prompt || step.args || step.label || step.title || "");
};

/**
 * Terminal: registro continuo de lo que hace el agente principal (herramientas) y de lo que te muestra
 * (bloques ```monitor), agrupado por turno y en orden. Siempre está disponible en su pestaña;
 * no se abre ni se cierra sola: avisa con `onActivity` y la app decide si la muestra.
 */
export class Monitor {
  constructor({ root, body, title }, { onActivity, onReveal } = {}) {
    Object.assign(this, { root, body, titleEl: title });
    this.onActivity = onActivity;
    this.onReveal = onReveal;
    this.feeds = new Map();          // turno → [paso]
    this.sections = new Map();       // turno → <section>
    this.live = null;                // turno en curso
    this.open = new Set();           // pasos desplegados (por id)
    this.ticker = 0;                 // reloj de los pasos que están corriendo
    this.empty();
  }

  /** Reloj: cada segundo actualiza el tiempo de los pasos que siguen corriendo. */
  tick() {
    clearInterval(this.ticker);
    this.ticker = setInterval(() => {
      const running = this.body.querySelectorAll(".mstep:not(.is-done) .mstep__time");
      if (!running.length) { clearInterval(this.ticker); this.ticker = 0; return; }
      running.forEach((el) => { el.textContent = dur(Date.now() - Number(el.dataset.t0 || Date.now())); });
    }, 1000);
  }

  /** Desplegar o plegar todos los pasos (botón de la barra de la terminal). */
  toggleAll() {
    const steps = [...this.body.querySelectorAll(".mstep[data-step]:not(.mstep--md)")];
    const anyClosed = steps.some((el) => !el.classList.contains("is-open"));
    for (const el of steps) {
      const id = el.dataset.step;
      if (anyClosed) this.open.add(id); else this.open.delete(id);
      const step = this._find(id);
      if (step) el.replaceWith(this.renderStep(step, false));
    }
    return anyClosed;
  }

  _find(id) {
    for (const steps of this.feeds.values()) {
      const s = steps.find((x) => String(x.id) === String(id));
      if (s) return s;
    }
    return null;
  }

  get visible() { return true; }

  empty() {
    if (this.body.children.length) return;
    const e = h("div", "term__empty");
    e.append(h("span", "term__prompt", "hmi@agente:~$ "), h("span", "cursor"));
    e.append(h("p", null, T`Sin actividad todavía. Cuando ${mainName()} use la terminal, busque algo o te muestre algo, aparece acá.`));
    this.body.appendChild(e);
  }

  /** Conversación nueva o cambio de conversación: vaciar todo. */
  reset() {
    this.open.clear();
    this.feeds.clear();
    this.sections.clear();
    this.live = null;
    this.body.replaceChildren();
    this.empty();
    this.refreshHeader();
  }

  feed(turn) {
    if (!this.feeds.has(turn)) this.feeds.set(turn, []);
    return this.feeds.get(turn);
  }

  section(turn) {
    let sec = this.sections.get(turn);
    if (!sec) {
      this.body.querySelector(".term__empty")?.remove();
      sec = h("section", "tsec");
      sec.dataset.turn = turn;
      const head = h("div", "tsec__head");
      const time = new Date().toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit" });
      head.append(h("span", "tsec__mark", "▸"), h("span", null, turn === this.live ? T`turno en curso · ${time}` : T("turno anterior")));
      sec.appendChild(head);
      this.sections.set(turn, sec);
      this.body.appendChild(sec);
    }
    return sec;
  }

  /** Volver a dibujar un turno entero (historial o reapertura), sin animación. */
  renderSection(turn) {
    const sec = this.section(turn);
    sec.querySelectorAll(".mstep").forEach((x) => x.remove());
    for (const step of this.feed(turn)) sec.appendChild(this.renderStep(step, false));
  }

  /** Mostrar lo de un turno (botón del chat): la app abre la pestaña y se va hasta ahí. */
  show(turn) {
    if (!this.feeds.has(turn)) return;
    if (!this.sections.has(turn)) this.renderSection(turn);
    this.onReveal?.(turn);
    requestAnimationFrame(() => this.sections.get(turn)?.scrollIntoView({ block: "start", behavior: "smooth" }));
  }

  hide() {}
  settle() {}

  /** Fin del turno: ningún paso queda "trabajando" aunque falte algún aviso de Hermes. */
  finish(turn) {
    for (const step of this.feeds.get(turn) || []) {
      if (step.status === "running") {
        step.status = "completed";
        if (step.t0 && !step.t1) step.t1 = Date.now();
        this.updateStep(step);
      }
    }
    if (this.live === turn) this.live = null;
    this.refreshHeader();
  }

  beginTurn(turn) {
    this.live = turn;
    this.refreshHeader();
  }

  refreshHeader() {
    const steps = this.feeds.get(this.live) || [];
    const running = steps.some((s) => s.status === "running");
    this.root.classList.toggle("is-working", running);
    const last = steps[steps.length - 1];
    this.titleEl.textContent = !last ? T("listo") : last.kind === "md" ? T`${mainName()} te muestra` :
      `${running ? T("ejecutando · ") : ""}${toolName(last.tool).toLowerCase()}`;
  }

  scrollEnd() {
    requestAnimationFrame(() => (this.body.scrollTop = this.body.scrollHeight));
  }

  /* ---------- pasos ---------- */

  step(turn, ev) {
    const steps = this.feed(turn);
    let step = steps.find((s) => s.id === ev.id);
    if (!step) {
      step = { id: ev.id, tool: ev.tool, label: ev.label, emoji: ev.emoji, status: ev.status, kind: "pending", t0: Date.now() };
      steps.push(step);
      this.section(turn).appendChild(this.renderStep(step, true));
      this.onActivity?.(turn, "tool");
      this.tick();
    } else {
      step.status = ev.status;
      if (step.status !== "running" && !step.t1) step.t1 = Date.now();
      this.updateStep(step);
    }
    this.refreshHeader();
    this.scrollEnd();
  }

  detail(turn, d) {
    const steps = this.feed(turn);
    let step = steps.find((s) => s.id === d.id);
    if (!step) {
      step = { id: d.id, tool: d.tool, status: "completed" };
      steps.push(step);
    }
    Object.assign(step, d, { status: "completed" });
    if (step.t0 && !step.t1) step.t1 = Date.now();
    const old = this.body.querySelector(`[data-step="${CSS.escape(String(d.id))}"]`);
    const fresh = this.renderStep(step, true);
    old ? old.replaceWith(fresh) : this.section(turn).appendChild(fresh);
    this.refreshHeader();
    this.scrollEnd();
  }

  /** Pasos de una respuesta vieja (del historial), sin animación. Van antes de lo que mostró. */
  /** Pasos de un turno del historial. Con render=false se guardan sin mostrarlos (terminal limpiada):
      el botón del chat los puede volver a abrir. */
  load(turn, steps, render = true) {
    const shown = this.feed(turn).filter((x) => x.kind === "md");
    this.feeds.set(turn, [...steps.map((x) => ({ ...x, status: "completed" })), ...shown]);
    if (render) this.renderSection(turn);
  }

  /** Limpiar la vista: se va todo lo mostrado; lo que siga llegando del turno en curso aparece de nuevo.
      Los pasos quedan guardados para que el chat pueda reabrir lo de cada turno. */
  clear() {
    this.open.clear();
    this.sections.clear();
    this.body.replaceChildren();
    this.empty();
  }

  /** Bloque ```monitor que el agente principal escribe (puede llegar de a poco mientras habla). */
  markdown(turn, key, content, { reveal = true } = {}) {
    const steps = this.feed(turn);
    const id = `md:${turn}:${key}`;
    let step = steps.find((s) => s.id === id);
    const isNew = !step;
    if (isNew) {
      step = { id, kind: "md", content, status: "completed" };
      steps.push(step);
    } else if (step.content === content) {
      if (reveal) this.onActivity?.(turn, "show");
      return;
    } else {
      step.content = content;
    }
    const old = this.body.querySelector(`[data-step="${CSS.escape(id)}"]`);
    const fresh = this.renderStep(step, false);
    old ? old.replaceWith(fresh) : this.section(turn).appendChild(fresh);
    if (reveal) {
      this.onActivity?.(turn, "show");
      this.scrollEnd();
    }
  }

  updateStep(step) {
    const el = this.body.querySelector(`[data-step="${CSS.escape(String(step.id))}"]`);
    if (el) el.replaceWith(this.renderStep(step, false));
  }

  /* ---------- vistas ---------- */

  /** Un paso: una línea (herramienta, qué hace, estado y tiempo) que se despliega al tocarla.
      Lo que el agente principal te muestra (```monitor) va siempre abierto. */
  renderStep(step, live) {
    const done = step.status !== "running";
    if (step.kind === "md") {
      const wrap = h("div", "mstep mstep--md is-done");
      wrap.dataset.step = step.id;
      wrap.appendChild(this.viewMarkdown(step));
      return wrap;
    }
    const open = this.open.has(String(step.id));
    const failed = !!step.exit_code || step.status === "failed" || step.status === "error";
    const wrap = h("div", `mstep${done ? " is-done" : ""}${open ? " is-open" : ""}${failed ? " is-err" : ""}`);
    wrap.dataset.step = step.id;
    const head = h("button", "mstep__head");
    head.type = "button";
    head.setAttribute("aria-expanded", String(open));
    const icon = step.emoji || { terminal: "💻", search: "🔍", web: "🌐", file: "📄", image: "🖼️" }[step.kind] || "⚙️";
    const time = h("span", "mstep__time");
    if (!done && step.t0) { time.dataset.t0 = step.t0; time.textContent = dur(Date.now() - step.t0); }
    else if (step.t0 && step.t1) time.textContent = dur(step.t1 - step.t0);
    const state = h("span", "mstep__state", done ? (failed ? "✗" : "✓") : "");
    if (!done) state.classList.add("tool__state");
    head.append(h("span", "mstep__icon", icon), h("span", "mstep__tool", toolName(step.tool)),
      h("span", "mstep__sum", summary(step)), time, state, h("span", "mstep__chev", "›"));
    head.addEventListener("click", () => {
      const id = String(step.id);
      if (this.open.has(id)) this.open.delete(id); else this.open.add(id);
      wrap.replaceWith(this.renderStep(step, false));
    });
    wrap.appendChild(head);
    if (open) {
      const view = {
        terminal: () => this.viewTerminal(step, live),
        search: () => this.viewSearch(step),
        web: () => this.viewWeb(step),
        file: () => this.viewFile(step),
        image: () => this.viewImage(step),
        generic: () => this.viewGeneric(step),
      }[step.kind] || (() => this.viewPending(step));
      const body = h("div", "mstep__body");
      body.appendChild(view());
      wrap.appendChild(body);
    }
    return wrap;
  }

  viewPending(step) {
    const pre = h("pre", "mterm");
    if (step.tool === "terminal" || step.tool === "execute_code") {
      pre.append(h("span", "p", "hmi@agente:~$ "), h("span", "c cursor", step.label || ""));
    } else {
      pre.append(h("span", "p", "› "), h("span", "c cursor", step.label || toolName(step.tool)));
    }
    return pre;
  }

  viewTerminal(step, live) {
    const pre = h("pre", "mterm");
    const prompt = h("span", "p", step.tool === "execute_code" ? `>>> ${step.language || "python"}\n` : "hmi@agente:~$ ");
    const cmd = h("span", "c");
    const out = h("span", step.exit_code ? "err" : null);
    pre.append(prompt, cmd, document.createTextNode("\n"), out);
    const output = (step.output || "").replace(/\s+$/, "") || T("(sin salida)");
    if (!live) {
      cmd.textContent = step.command;
      out.textContent = output + (step.exit_code ? T`\n[código de salida ${step.exit_code}]` : "");
      return pre;
    }
    // Animación: se escribe el comando y después aparece la salida línea por línea.
    let i = 0;
    const command = step.command || "";
    cmd.classList.add("cursor");
    const type = () => {
      i = Math.min(command.length, i + Math.max(1, Math.ceil(command.length / 40)));
      cmd.textContent = command.slice(0, i);
      if (i < command.length) return setTimeout(type, 18);
      cmd.classList.remove("cursor");
      const lines = (output + (step.exit_code ? T`\n[código de salida ${step.exit_code}]` : "")).split("\n");
      let n = 0;
      const reveal = () => {
        n = Math.min(lines.length, n + Math.max(1, Math.ceil(lines.length / 25)));
        out.textContent = lines.slice(0, n).join("\n");
        pre.scrollTop = pre.scrollHeight;
        this.scrollEnd();
        if (n < lines.length) setTimeout(reveal, 30);
      };
      reveal();
    };
    type();
    return pre;
  }

  viewSearch(step) {
    const box = h("div", "msearch");
    box.appendChild(h("div", "msearch__q", `🔎 ${step.query || ""}`));
    for (const r of step.results || []) {
      const a = h("a", "mhit");
      a.href = /^https?:\/\//.test(r.url) ? r.url : "#";
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.append(h("span", "mhit__t", r.title), h("span", "mhit__u", host(r.url)), h("span", "mhit__d", r.description));
      box.appendChild(a);
    }
    if (!(step.results || []).length && step.text) box.appendChild(h("pre", "mterm", step.text));
    return box;
  }

  viewWeb(step) {
    const box = h("div", "mweb");
    if (step.url) {
      const bar = h("div", "mweb__url");
      const a = h("a", null, step.url);
      if (/^https?:\/\//.test(step.url)) {
        a.href = step.url;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
      }
      bar.append(h("span", null, "🔒"), a);
      box.appendChild(bar);
    }
    if (step.title) box.appendChild(h("div", "mweb__title", step.title));
    if (step.screenshot) {
      const img = h("img");
      img.src = step.screenshot;
      img.alt = T("Captura de la página");
      box.appendChild(img);
    }
    if (step.text && !step.screenshot) box.appendChild(h("div", "mweb__text", step.text));
    return box;
  }

  viewFile(step) {
    const box = h("div", "mfile");
    box.appendChild(h("div", "mfile__path", `📄 ${step.path || ""}`));
    box.appendChild(h("pre", "mterm", step.text || ""));
    return box;
  }

  viewImage(step) {
    const box = h("div", "mimg");
    if (step.prompt) box.appendChild(h("div", "mstep__head", `“${step.prompt}”`));
    if (step.image) {
      const img = h("img");
      img.src = step.image;
      img.alt = step.prompt || T("Imagen");
      img.referrerPolicy = "no-referrer";
      box.appendChild(img);
    }
    if (step.text) box.appendChild(h("div", "mweb__text", step.text));
    return box;
  }

  viewMarkdown(step) {
    const box = h("div", "mmd");
    box.innerHTML = renderMarkdown(step.content || "");   // renderMarkdown escapa todo el texto
    return box;
  }

  viewGeneric(step) {
    const box = h("div");
    if (step.args) box.appendChild(h("div", "mfile__path", step.args));
    if (step.text) box.appendChild(h("pre", "mterm", step.text));
    return box;
  }
}

/** Separa los bloques ```monitor del texto del chat. Devuelve el texto con marcadores y los bloques. */
export function splitMonitorBlocks(text) {
  const blocks = [];
  const chat = text.replace(/```monitor[ \t]*\n?([\s\S]*?)(```|$)/g, (_, content, end) => {
    blocks.push({ content: content.replace(/\s+$/, ""), closed: end === "```" });
    return `\n\n\u0001MON${blocks.length - 1}\u0001\n\n`;
  });
  return { chat, blocks };
}
