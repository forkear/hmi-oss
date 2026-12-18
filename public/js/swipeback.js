/* Volver deslizando desde el borde izquierdo, como en las apps de iPhone.
   En la app instalada (pantalla de inicio) iOS no tiene ese gesto: lo hacemos nosotros.
   target() dice qué se está mirando: { els: [elementos que se deslizan], back() } o null si no hay adónde volver.
   Usa la propiedad `translate` (no `transform`) para no pisar las animaciones de cada panel. */

const EDGE = 28;          // px desde el borde donde empieza el gesto
const DECIDE = 10;        // px antes de decidir si es horizontal o vertical

export function swipeBack(target) {
  let g = null;   // gesto en curso

  const set = (x, anim) => g.els.forEach((el) => {
    el.style.transition = anim ? "translate 0.22s cubic-bezier(0.2, 0.8, 0.2, 1)" : "none";
    el.style.translate = x ? `${x}px 0` : "";
  });
  const clear = (els) => els.forEach((el) => { el.style.transition = ""; el.style.translate = ""; });

  document.addEventListener("touchstart", (e) => {
    g = null;
    if (e.touches.length !== 1) return;
    const t = e.touches[0];
    if (t.clientX > EDGE) return;
    const tg = target();
    if (!tg || !tg.els.length) return;
    g = { ...tg, x0: t.clientX, y0: t.clientY, dx: 0, on: false, t0: performance.now(), w: window.innerWidth };
  }, { capture: true, passive: true });

  document.addEventListener("touchmove", (e) => {
    if (!g) return;
    const t = e.touches[0];
    const dx = t.clientX - g.x0, dy = t.clientY - g.y0;
    if (!g.on) {
      if (Math.abs(dy) > DECIDE && Math.abs(dy) > Math.abs(dx)) { g = null; return; }   // scroll vertical: no es el gesto
      if (dx < DECIDE || dx < Math.abs(dy) * 1.2) return;
      g.on = true;
      g.x0 = t.clientX;   // sin salto al empezar
      g.t0 = performance.now();
    }
    e.preventDefault();
    e.stopPropagation();
    g.dx = Math.max(0, t.clientX - g.x0);
    set(g.dx, false);
  }, { capture: true, passive: false });

  const end = () => {
    if (!g) return;
    const cur = g;
    g = null;
    if (!cur.on) return;
    const v = cur.dx / Math.max(1, performance.now() - cur.t0);   // px/ms
    if (cur.dx > cur.w * 0.33 || (v > 0.45 && cur.dx > 40)) {
      g = cur; set(cur.w, true); g = null;
      setTimeout(() => { cur.back(); clear(cur.els); }, 200);
    } else {
      g = cur; set(0, true); g = null;
      setTimeout(() => clear(cur.els), 240);
    }
  };
  document.addEventListener("touchend", end, { capture: true });
  document.addEventListener("touchcancel", end, { capture: true });
}
