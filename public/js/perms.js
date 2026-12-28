// Qué puede hacer el rol de quien usa la app. Sirve para no mostrar botones que el servidor igual va a rechazar
// (el que decide es el servidor: esto es solo para que la pantalla no ofrezca lo que no se puede).

let role = "dueno";
let table = null;
const listeners = new Set();

export function setPerms(newRole, newTable) {
  role = newRole || "dueno";
  if (newTable) table = newTable;
  document.body.dataset.role = role;
  applyNeeds();
  for (const fn of listeners) fn(role);
}

export function onPerms(fn) { listeners.add(fn); }

export function currentRole() { return role; }

function required(kind, action = "") {
  if (!table) return "observador";                       // sin tabla todavía: no ocultar nada
  const a = table.actions?.[kind];
  if (a) return !action || a.light.includes(action) ? a.low : a.high;
  if (table.view.includes(kind)) return "observador";
  if (table.dev.includes(kind)) return "dev";
  if (table.lead.includes(kind)) return "lider";
  return "dueno";
}

/** ¿Este rol puede mandar ese mensaje? `can("meeting_start")`, `can("team_task", "approve")`. */
export function can(kind, action = "") {
  if (!table) return true;
  return (table.rank[role] ?? -1) >= table.rank[required(kind, action)];
}

/** Quién escribe comandos en la terminal, según eligió el Dueño ("off": nadie). Los demás solo ejecutan el programa. */
export function terminalWho() { return table?.terminal || "dev"; }
export function canType() {
  const who = terminalWho();
  return who !== "off" && (!table || (table.rank[role] ?? -1) >= table.rank[who]);
}

/** Oculta lo marcado con data-needs="tipo" o "tipo:acción" que el rol no puede usar (y lo vuelve a mostrar si sí). */
export function applyNeeds(root = document) {
  for (const el of root.querySelectorAll("[data-needs]")) {
    const [kind, action = ""] = el.dataset.needs.split(":");
    const ok = can(kind, action);
    if (ok && el.dataset.needsHid) { el.hidden = false; delete el.dataset.needsHid; }
    else if (!ok && !el.hidden) { el.hidden = true; el.dataset.needsHid = "1"; }
  }
}
