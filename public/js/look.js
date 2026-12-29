/* Más → Fondo y Vidrio. Se guardan en este dispositivo; theme.js los aplica al abrir.
   El desenfoque del vidrio es lo que más le cuesta a un teléfono: en Automático se mide cómo se desliza la pantalla
   y, si va a los saltos, se pasa al vidrio simple por lo que quede de esta visita. */

const SLOW = 28;          // ms por cuadro (la mitad de los medidos): más que esto ya se nota
const FRAMES = 40;

export function initLook(store) {
  const root = document.documentElement, bgs = document.getElementById("bgStyles"), glasses = document.getElementById("glassStyles");
  const glass = () => { const g = store.get("glass", "auto"); return ["full", "simple"].includes(g) ? g : "auto"; };
  const sync = () => {
    for (const b of bgs.children) b.setAttribute("aria-pressed", String(b.dataset.style === root.dataset.bg));
    for (const b of glasses.children) b.setAttribute("aria-pressed", String(b.dataset.style === glass()));
  };
  let measuring = false, done = root.dataset.glass === "simple";

  const measure = () => {
    if (measuring || done || glass() !== "auto" || root.dataset.bg === "nada") return;
    measuring = true;
    const took = [];
    let last = 0;
    const step = (t) => {
      if (document.hidden) { measuring = false; return; }
      if (last) took.push(t - last);
      last = t;
      if (took.length < FRAMES) return requestAnimationFrame(step);
      measuring = false;
      done = true;
      if (glass() !== "auto" || took.sort((a, b) => a - b)[FRAMES / 2] < SLOW) return;
      root.dataset.glass = "simple";
      try { sessionStorage.setItem("hmi.slow", "1"); } catch { /* sin almacenamiento */ }
    };
    requestAnimationFrame(step);
  };
  document.addEventListener("scroll", measure, { capture: true, passive: true });

  bgs.addEventListener("click", (e) => {
    const b = e.target.closest("[data-style]");
    if (!b) return;
    store.set("bg", root.dataset.bg = b.dataset.style);
    sync();
  });
  glasses.addEventListener("click", (e) => {
    const b = e.target.closest("[data-style]");
    if (!b) return;
    store.set("glass", b.dataset.style);
    try { sessionStorage.removeItem("hmi.slow"); } catch { /* sin almacenamiento */ }
    root.dataset.glass = b.dataset.style === "simple" ? "simple" : "full";
    done = false;                                   // Automático de nuevo: se vuelve a medir
    sync();
  });
  sync();
}
