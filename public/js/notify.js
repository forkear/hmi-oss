// Notificaciones de la app: tarjetas apiladas con tipo (listo, info, aviso, error, equipo), título, texto, una acción
// opcional ("Ver tarea"), barra de tiempo, cerrar con la X, tocándola o deslizando (al costado o hacia arriba). Reemplazan al cartelito de antes.
//
//   notify({ kind, title, body, meta, action: { label, run }, ms })
//   toast("texto", ms)  → igual que antes; el tipo se deduce del texto

import { T } from "./i18n.js";
const ICONS = {
  ok: '<path d="M5 12.5l4.2 4.2L19 7"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5v.5"/>',
  warn: '<path d="M12 3.5L22 20H2z"/><path d="M12 10v4.5M12 17.5v.5"/>',
  error: '<circle cx="12" cy="12" r="9"/><path d="M8.5 8.5l7 7M15.5 8.5l-7 7"/>',
  team: '<circle cx="9" cy="8" r="3.2"/><path d="M3 20a6 6 0 0 1 12 0"/><circle cx="17" cy="9" r="2.6"/><path d="M15.5 14.2A5 5 0 0 1 21 19"/>',
};
const MAX = 4;

/** Tipo de un aviso de texto suelto (los de siempre). */
export function kindOf(text) {
  const t = String(text || "").trim();
  if (/^(no se pudo|no pude|error|se cortó|falló|fall[oó]|permiso|tu rol|no hay|no existe|✗|it didn.t work|couldn.t|could not|i couldn.t|failed|permission|your role|there.s no|there (is|are) no|.*doesn.t exist)/i.test(t)) return "error";
  if (/^(listo|✓|guardad|contraseña cambiada|rol cambiado|proyecto (archivado|reabierto|de vuelta)|tarea creada|voz activada|rumbo guardado|la app está prendida)/i.test(t)) return "ok";
  if (/^(esperá|muy corto|todavía|ojo|cuidado|silenciad|escribí|elegí|contá|revisá)/i.test(t) || /trabad/i.test(t)) return "warn";
  return "info";
}

export class Notifier {
  constructor() {
    this.box = document.createElement("section");
    this.box.className = "ntf-stack";
    this.box.setAttribute("aria-live", "polite");
    this.box.setAttribute("aria-label", T("Notificaciones"));
    document.body.append(this.box);
  }

  toast(msg, ms = 3800) {
    return this.notify({ body: String(msg ?? ""), ms });
  }

  notify({ kind = "", title = "", body = "", meta = "", action = null, ms = 5000 } = {}) {
    kind = kind || kindOf(body || title);
    // el mismo aviso otra vez: se suma a la tarjeta que ya está (×2) en vez de apilar copias
    const key = `${kind}|${title}|${body}`;
    const same = [...this.box.children].find((c) => c.dataset.key === key && !c.classList.contains("is-out"));
    if (same) {
      const n = Number(same.dataset.n || 1) + 1;
      same.dataset.n = n;
      same.querySelector(".ntf__count").textContent = `×${n}`;
      this._timer(same, ms);
      return same;
    }
    const card = document.createElement("div");
    card.className = `ntf ntf--${kind}`;
    card.dataset.key = key;
    card.setAttribute("role", kind === "error" ? "alert" : "status");
    card.innerHTML = `<span class="ntf__icon" aria-hidden="true"><svg viewBox="0 0 24 24">${ICONS[kind] || ICONS.info}</svg></span>
      <div class="ntf__main"></div>
      <button type="button" class="ntf__x" aria-label="Cerrar">×</button>
      <b class="ntf__count" aria-hidden="true"></b>
      <i class="ntf__bar" aria-hidden="true"></i>`;
    const main = card.querySelector(".ntf__main");
    if (title) main.append(Object.assign(document.createElement("b"), { className: "ntf__title", textContent: title }));
    if (body) main.append(Object.assign(document.createElement("p"), { className: "ntf__body", textContent: body }));
    if (meta) main.append(Object.assign(document.createElement("small"), { className: "ntf__meta", textContent: meta }));
    if (action) {
      const b = Object.assign(document.createElement("button"), { type: "button", className: "ntf__act", textContent: action.label });
      b.addEventListener("click", () => { this.close(card); action.run(); });
      main.append(b);
    }
    card.querySelector(".ntf__x").addEventListener("click", () => this.close(card));
    this._swipe(card);
    // en pausa mientras se lo mira o se lo toca
    card.addEventListener("pointerenter", () => this._pause(card, true));
    card.addEventListener("pointerleave", () => this._pause(card, false));
    this.box.prepend(card);
    const live = [...this.box.children].filter((c) => !c.classList.contains("is-out"));
    live.slice(matchMedia("(max-width: 640px)").matches ? 2 : MAX).forEach((c) => this.close(c));
    this._timer(card, ms);
    return card;
  }

  _timer(card, ms) {
    clearTimeout(card._t);
    card._left = ms;
    card._at = performance.now();
    const bar = card.querySelector(".ntf__bar");
    bar.style.animation = "none";
    void bar.offsetWidth;                                   // reinicia la barra
    bar.style.animation = `ntf-bar ${ms}ms linear forwards`;
    card._t = setTimeout(() => this.close(card), ms);
  }

  _pause(card, on) {
    if (card.classList.contains("is-out")) return;
    const bar = card.querySelector(".ntf__bar");
    if (on) {
      clearTimeout(card._t);
      card._left = Math.max(800, card._left - (performance.now() - card._at));
      bar.style.animationPlayState = "paused";
    } else {
      card._at = performance.now();
      bar.style.animationPlayState = "running";
      card._t = setTimeout(() => this.close(card), card._left);
    }
  }

  _swipe(card) {
    let x0 = null, y0 = 0, dx = 0, dy = 0;
    card.addEventListener("pointerdown", (e) => {
      if (e.target.closest("button")) return;
      x0 = e.clientX; y0 = e.clientY; dx = dy = 0; card.setPointerCapture(e.pointerId); card.classList.add("is-drag");
    });
    card.addEventListener("pointermove", (e) => {
      if (x0 == null) return;
      dx = e.clientX - x0;
      dy = Math.min(0, e.clientY - y0);
      const up = -dy > Math.abs(dx);
      card.style.transform = up ? `translateY(${dy}px)` : `translateX(${dx}px)`;
      card.style.opacity = String(Math.max(0.2, 1 - (up ? -dy / 90 : Math.abs(dx) / 260)));
    });
    const end = (e) => {
      if (x0 == null) return;
      const tap = e.type === "pointerup" && Math.abs(dx) < 6 && dy > -6;
      x0 = null; card.classList.remove("is-drag");
      if (Math.abs(dx) > 90) { card.style.setProperty("--out", `${dx > 0 ? 120 : -120}%`); this.close(card); }
      else if (tap || dy < -28) { card.style.setProperty("--out", "0%"); this.close(card); }
      else { card.style.transform = ""; card.style.opacity = ""; }
    };
    card.addEventListener("pointerup", end);
    card.addEventListener("pointercancel", end);
  }

  close(card) {
    if (!card || card.classList.contains("is-out")) return;
    clearTimeout(card._t);
    card.classList.add("is-out");
    card.addEventListener("animationend", (e) => { if (e.target === card) card.remove(); });
    setTimeout(() => card.remove(), 400);                   // por si no hay animaciones
  }
}
