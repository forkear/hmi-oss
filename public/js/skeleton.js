/* Pantallas de carga: la silueta de lo que está por venir (tarjetas, renglones, texto) en gris y con un brillo
   que la recorre. Aparece solo si la espera se nota (la demora está en app.css, .skl). */
import { T } from "./i18n.js";

const WIDTHS = [62, 44, 71, 53, 38, 66, 49];         // renglones de distinto largo, siempre los mismos: al redibujar no bailan
const bar = (w, cls = "") => `<i class="skl__b${cls}" style="width:${w}%"></i>`;
const PIECE = {
  /** Tarjeta de proyecto: nombre, descripción y datos. */
  cards: (w) => `<div class="skl__card">${bar(w, " is-title")}${bar(Math.min(94, w + 30))}${bar(w * 0.55, " is-small")}</div>`,
  /** Agente, conversación o skill: redondel y dos renglones. */
  rows: (w) => `<div class="skl__card is-row"><i class="skl__b is-dot"></i><div>${bar(w * 0.7, " is-title")}${bar(Math.min(94, w + 15), " is-small")}</div></div>`,
  /** Tarea, archivo o cambio: dos renglones. */
  items: (w) => `<div class="skl__card">${bar(Math.min(94, w + 20), " is-title")}${bar(w * 0.6, " is-small")}</div>`,
  /** Renglones de texto suelto. */
  text: (w, i) => bar(i % 4 === 3 ? w : Math.min(98, w + 34)),
  /** Pestañas o filtros. */
  tabs: () => '<i class="skl__b is-tabs"></i>',
  /** Números grandes. */
  tiles: () => `<div class="skl__tiles">${`<div class="skl__card">${bar(60, " is-title")}${bar(80, " is-small")}</div>`.repeat(4)}</div>`,
  /** Recuadro entero: vista previa, pieza 3D. */
  box: () => '<i class="skl__b is-box"></i>',
};

/** skeleton("cards", 4) o varias piezas: skeleton("tabs", 1, "cards", 4). */
export function skeleton(...spec) {
  const n = document.createElement("div");
  n.className = "skl";
  n.setAttribute("role", "status");
  let html = "";
  for (let i = 0; i < spec.length; i += 2) {
    const piece = PIECE[spec[i]];
    for (let k = 0; k < (spec[i + 1] || 1); k++) html += piece(WIDTHS[k % WIDTHS.length], k);
  }
  n.innerHTML = `<span class="sr-only"></span><div class="skl__in" aria-hidden="true">${html}</div>`;
  n.firstChild.textContent = T("Cargando…");
  return n;
}
