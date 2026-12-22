// Respuesta visual mientras se dicta: barras que siguen la voz y un reloj mientras escucha, y "procesando" con
// lo que se entendió mientras el servidor transcribe y ordena. Se usa en el rumbo, las reuniones y las tareas.

import { T } from "./i18n.js";
const BARS = 9;

/**
 * busy: "listening" | "thinking" | otro (no muestra nada).
 * level(): 0..1, el volumen del micrófono (opcional).
 * heard: lo que ya se transcribió (opcional; se muestra mientras procesa).
 */
export function voiceStatus(busy, { level = null, heard = "", since = Date.now(), thinking = T("Procesando lo que dijiste…") } = {}) {
  if (busy !== "listening" && busy !== "thinking") return null;
  const box = document.createElement("div");
  box.className = `vfx vfx--${busy}`;
  box.setAttribute("role", "status");
  box.setAttribute("aria-live", "polite");
  if (busy === "listening") {
    const bars = document.createElement("span");
    bars.className = "vfx__bars";
    bars.setAttribute("aria-hidden", "true");
    for (let i = 0; i < BARS; i++) bars.append(document.createElement("i"));
    const txt = document.createElement("span");
    txt.className = "vfx__txt";
    txt.textContent = T("Te escucho… cuando termines, tocá «Terminar de hablar».");
    const clock = document.createElement("b");
    clock.className = "vfx__clock";
    box.append(bars, txt, clock);
    const t0 = performance.now();
    const shape = Array.from({ length: BARS }, (_, i) => 0.55 + 0.45 * Math.sin((i / (BARS - 1)) * Math.PI));
    let smooth = 0;
    const tick = (now) => {
      if (!box.isConnected && now - t0 > 500) return;          // se fue de la pantalla: corta el bucle
      const v = level ? Math.min(1, level() * 1.6) : 0.35 + 0.25 * Math.sin(now / 180);
      smooth += (v - smooth) * 0.35;
      bars.childNodes.forEach((b, i) => {
        const wob = 0.75 + 0.25 * Math.sin(now / 110 + i * 1.3);
        b.style.transform = `scaleY(${Math.max(0.12, smooth * shape[i] * wob).toFixed(3)})`;
      });
      const s = Math.max(0, Math.floor((Date.now() - since) / 1000));
      clock.textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
      requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  } else {
    const spin = document.createElement("span");
    spin.className = "vfx__spin";
    spin.setAttribute("aria-hidden", "true");
    const txt = document.createElement("span");
    txt.className = "vfx__txt";
    txt.textContent = heard ? T("Entendí esto; ahora lo ordeno…") : thinking;
    box.append(spin, txt);
    if (heard) {
      const q = document.createElement("q");
      q.className = "vfx__heard";
      q.textContent = heard;
      box.append(q);
    }
  }
  return box;
}
