/* Los roles del equipo: cómo se llama y qué ícono lleva cada uno. Dibujos de línea de 24×24, como los de team.js. */

import { T } from "./i18n.js";

const DRAW = {
  star: '<path d="M12 3.5l2.6 5.4 5.9.8-4.3 4.1 1 5.9-5.2-2.8-5.2 2.8 1-5.9-4.3-4.1 5.9-.8z"/>',
  code: '<path d="M8 7l-5 5 5 5M16 7l5 5-5 5M13.5 5l-3 14"/>',
  search: '<circle cx="10.5" cy="10.5" r="6.5"/><path d="M15.5 15.5L21 21"/>',
  pen: '<path d="M4 20l1-4.5L16.5 4l3.5 3.5L8.5 19z"/><path d="M14 6.5l3.5 3.5"/>',
  shield: '<path d="M12 3l8 3v5.5c0 4.7-3.2 8-8 9.5-4.8-1.5-8-4.8-8-9.5V6z"/><path d="M8.5 12l2.5 2.5 4.5-4.5"/>',
  eye: '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
  plan: '<path d="M4 4h16v16H4z"/><path d="M4 12h7M11 9v7M15 20v-6h5"/>',
  cube: '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9z"/><path d="M4 7.5l8 4.5 8-4.5M12 12v9"/>',
  spark: '<path d="M12 3l2 7 7 2-7 2-2 7-2-7-7-2 7-2z"/>',
  bars: '<path d="M5 20v-7M12 20V5M19 20v-10"/>',
  calc: '<rect x="5" y="3" width="14" height="18" rx="2"/><path d="M8.5 7.5h7M8.5 12h.01M12 12h.01M15.5 12h.01M8.5 16.5h.01M12 16.5h.01M15.5 16.5h.01"/>',
  scale: '<path d="M12 4v16M8 20h8M5 7h14"/><path d="M5 7l-3 7a3 3 0 0 0 6 0zM19 7l-3 7a3 3 0 0 0 6 0z"/>',
  book: '<path d="M12 6c-2-1.6-5-2-9-2v14c4 0 7 .4 9 2 2-1.6 5-2 9-2V4c-4 0-7 .4-9 2zM12 6v14"/>',
  school: '<path d="M12 5L2 10l10 5 10-5z"/><path d="M6 12.5V17c3.5 2.5 8.5 2.5 12 0v-4.5M22 10v5"/>',
  heart: '<path d="M12 20s-8-4.8-8-10.5A4.5 4.5 0 0 1 12 7a4.5 4.5 0 0 1 8 2.5C20 15.2 12 20 12 20z"/>',
  leaf: '<path d="M5 19C4 10 9 4 20 4c0 11-6 16-15 15z"/><path d="M4 21C7 15 10 12 14 10"/>',
  flask: '<path d="M9 3h6M10 3v6l-5.5 9.5A1.7 1.7 0 0 0 6 21h12a1.7 1.7 0 0 0 1.5-2.5L14 9V3M7.5 15h9"/>',
  wrench: '<path d="M20 7.5a5 5 0 0 1-6.8 4.7L6.5 19a2.1 2.1 0 0 1-3-3l6.8-6.7A5 5 0 0 1 16.5 4L13.5 7l3.5 3.5z"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1M2 12h3M19 12h3M4.2 19.8l2.1-2.1M17.7 6.3l2.1-2.1"/>',
  globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c5 5.5 5 12.5 0 18M12 3c-5 5.5-5 12.5 0 18"/>',
  megaphone: '<path d="M4 10v4h4l10 5V5L8 10zM8 14l1.5 6h3L11 15.5M21 10.5v3"/>',
  chat: '<path d="M4 5h16v11H9l-5 4z"/>',
  cart: '<path d="M3 4h3l2.5 11h9.5l2.5-8H7"/><circle cx="9.5" cy="19" r="1.5"/><circle cx="17" cy="19" r="1.5"/>',
  music: '<path d="M9 18V6l11-2v12"/><circle cx="6.5" cy="18" r="2.5"/><circle cx="17.5" cy="16" r="2.5"/>',
  camera: '<path d="M3 7h4.5L9 4.5h6L16.5 7H21v12H3z"/><circle cx="12" cy="13" r="3.5"/>',
  game: '<path d="M7.5 7h9a5 5 0 0 1 5 5.5l-.5 3.5c-.4 2.5-3 2.5-4 .5l-.8-1.5H7.8L7 16.5c-1 2-3.6 2-4-.5l-.5-3.5A5 5 0 0 1 7.5 7zM8 9.5v3M6.5 11h3M16 11h.01"/>',
};

/** Cómo se nombra el rol con que se dio de alta a cada agente. */
export const AGENT_ROLE = { lead: T("Líder"), dev: T("Desarrollo"), security: T("Seguridad"), research: T("Investigación"), writer: T("Redacción"), vision: T("Visión"),
  architect: T("Arquitectura"), designer: T("Diseño 3D"), custom: T("Especial") };
const ROLE_ICON = { lead: "star", dev: "code", security: "shield", research: "search", writer: "pen", vision: "eye", architect: "plan", designer: "cube", custom: "spark" };

/** Para elegir en un rol propio: [id, qué es]. Los mismos ids que ROLE_ICONS del servidor. */
export const PICK_ICONS = [["spark", T("Destello")], ["bars", T("Datos")], ["calc", T("Cuentas")], ["scale", T("Leyes")], ["book", T("Libro")], ["school", T("Enseñanza")],
  ["heart", T("Salud")], ["leaf", T("Naturaleza")], ["flask", T("Ciencia")], ["wrench", T("Reparación")], ["gear", T("Sistemas")], ["globe", T("Mundo")], ["megaphone", T("Difusión")],
  ["chat", T("Conversación")], ["cart", T("Compras")], ["music", T("Música")], ["camera", T("Fotografía")], ["game", T("Juegos")]];

export const roleSvg = (icon) => `<svg class="tv-i" viewBox="0 0 24 24" aria-hidden="true">${DRAW[icon] || DRAW.spark}</svg>`;
export const roleIcon = (id) => roleSvg(ROLE_ICON[id] || "spark");
/** De un agente: con un rol propio, los que se le eligieron. */
export const iconOf = (p) => (p.class === "custom" && DRAW[p.look?.icon] ? roleSvg(p.look.icon) : roleIcon(p.class));
export const roleOf = (p) => (p.class === "custom" && p.look?.label) || AGENT_ROLE[p.class] || AGENT_ROLE.custom;
