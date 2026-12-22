// Idioma de la app. Los textos se escriben en castellano en el código, marcados con T, y ese texto es la clave del
// diccionario (js/lang/<idioma>.js). Lo que falte traducir se ve en castellano, nunca vacío.
//
//   T("Guardar")                    texto fijo
//   T`hace ${n} min`                con datos: la clave es "hace {0} min" (la traducción puede cambiar el orden)
//
// El idioma lo manda el servidor en <html lang> (el de la cuenta, o el de la instalación); al cambiarlo se recarga.
export const LANGS = { es: "Español", en: "English" };
const asked = document.documentElement.lang.slice(0, 2);
export const LANG = asked in LANGS ? asked : "es";
/** Para fechas y números. */
export const LOCALE = { es: "es-AR", en: "en-US" }[LANG];
const dict = LANG === "es" ? {} : (await import(`./lang/${LANG}.js`)).default;

export function T(text, ...values) {
  if (typeof text === "string") return dict[text] ?? text;
  const key = text.reduce((a, s, i) => `${a}{${i - 1}}${s}`);
  return (dict[key] ?? key).replace(/\{(\d+)\}/g, (_, i) => values[i]);
}

/** Traduce lo que ya está escrito en el HTML (textos y etiquetas), una sola vez al cargar. */
export function translatePage(root = document.documentElement) {
  if (LANG === "es") return;
  const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) {
    const n = walk.currentNode, text = n.data.trim().replace(/\s+/g, " ");
    if (text && dict[text] !== undefined && !/^(SCRIPT|STYLE)$/.test(n.parentNode.nodeName)) n.data = n.data.replace(n.data.trim(), () => dict[text]);
  }
  for (const attr of ["aria-label", "title", "placeholder", "alt", "data-label", "data-main-name"]) {
    for (const e of root.querySelectorAll(`[${attr}]`)) { const v = dict[e.getAttribute(attr)]; if (v !== undefined) e.setAttribute(attr, v); }
  }
}

// Etiquetas fijas que manda el servidor en castellano (roles, idiomas y calidades de las voces, niveles de «Cuánto
// piensa», títulos de la ayuda…). Se traducen al llegar, solo en estos mensajes y campos: lo demás son datos.
const LABELED = new Set(["users", "role", "voices", "opencode", "usage", "help", "agent_effort", "agents", "agent", "team", "team_powers", "pulse", "system"]);
const MORE = { help: ["title", "description"], team_powers: ["lose"], pulse: ["detail"], team: ["description"] };   // además de FIELDS
const FIELDS = new Set(["role_label", "lang_name", "country", "quality", "same", "hint", "label"]);
const label = (s) => dict[s] ?? s.split(" · ").map((x) => dict[x] ?? x).join(" · ");

export function translateMessage(m) {
  if (LANG === "es" || !LABELED.has(m?.type)) return m;
  const walk = (o) => {
    for (const [k, v] of Object.entries(o)) {
      if (typeof v === "string") { if (FIELDS.has(k) || MORE[m.type]?.includes(k)) o[k] = label(v); }
      else if (v && typeof v === "object") {
        if ((k === "roles" || k === "langs") && !Array.isArray(v)) for (const id of Object.keys(v)) v[id] = label(v[id]);
        else walk(v);
      }
    }
  };
  walk(m.type === "team" ? { roles: m.roles || [] } : m);              // del equipo, solo los roles: lo demás lo escribieron personas o agentes
  return m;
}
