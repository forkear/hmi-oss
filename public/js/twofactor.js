/* ============================================================
   DOBLE FACTOR — asociar el teléfono y guardar los códigos de respaldo (hmi/twofactor.py). Lo usan el ingreso y la cuenta.
   En la computadora se lee el QR. En el propio teléfono no hay con qué leerlo: ahí un enlace abre la app de códigos.
   ============================================================ */

import { T } from "./i18n.js";

const el = (tag, cls = "", text = "") => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text) e.textContent = text;
  return e;
};
const onPhone = () => matchMedia("(pointer: coarse)").matches;

function drawing({ size, path }) {
  const NS = "http://www.w3.org/2000/svg", svg = document.createElementNS(NS, "svg"), p = document.createElementNS(NS, "path");
  svg.setAttribute("viewBox", `-4 -4 ${size + 8} ${size + 8}`);          // el margen blanco que piden los lectores
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", T("Código QR para tu app de códigos"));
  svg.setAttribute("shape-rendering", "crispEdges");
  svg.setAttribute("class", "tfa-qr");
  p.setAttribute("d", path);
  svg.append(p);
  return svg;
}

function copyButton(text, label) {
  const b = el("button", "tfa-btn", label);
  b.type = "button";
  b.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(text); b.textContent = T("Copiado"); }
    catch { b.textContent = T("No pude copiar: mantené apretado el texto"); }
    setTimeout(() => (b.textContent = label), 2500);
  });
  return b;
}

/** Cómo asociar el teléfono: { uri, key, qr } */
export function setupView({ uri, key, qr }) {
  const box = el("div", "tfa"), phone = onPhone();
  const open = el("a", "tfa-btn tfa-btn--main", T("Agregar a mi app de códigos"));
  open.href = uri;
  const manual = el("details", "tfa-more"), keyLine = el("p", "tfa-key", key);
  manual.append(el("summary", "", phone ? T("Si no se abre nada") : T("Si no podés leer el QR")),
    el("p", "tfa-note", T("Copiá esta clave. En la app de códigos elegí agregar una cuenta, ingresar la clave a mano, y pegala.")), keyLine,
    copyButton(key.replace(/ /g, ""), T("Copiar la clave")));
  if (phone) {
    box.append(el("p", "tfa-note", T("Necesitás una app de códigos en este teléfono, como Google Authenticator. Tocá el botón y aceptá agregar la cuenta.")), open, manual);
    if (qr?.path) {
      const other = el("details", "tfa-more");
      other.append(el("summary", "", T("Usar otro teléfono")), el("p", "tfa-note", T("Leé este QR con la app de códigos del otro teléfono.")), drawing(qr));
      box.append(other);
    }
  } else {
    box.append(el("p", "tfa-note", T("Abrí en tu teléfono una app de códigos, como Google Authenticator, y leé este QR.")));
    if (qr?.path) box.append(drawing(qr)); else manual.open = true;
    box.append(manual);
  }
  return box;
}

/** Los códigos de respaldo, que se ven una sola vez. */
export function backupsView(list) {
  const box = el("div", "tfa"), codes = el("ul", "tfa-codes");
  for (const c of list) codes.append(el("li", "", c));
  box.append(el("p", "tfa-note", T("Guardalos fuera de este teléfono. Si lo perdés, entrás con uno de estos en lugar del código. Cada uno sirve una vez, y no se vuelven a mostrar.")),
    codes, copyButton(list.join("\n"), T("Copiar los códigos")));
  return box;
}

/** El campo del código: teclado de números, y el teléfono puede completarlo solo. */
export function codeAttrs() {
  return { type: "text", inputmode: "numeric", autocomplete: "one-time-code", autocapitalize: "none", spellcheck: "false", maxlength: "24", placeholder: "000000" };
}
