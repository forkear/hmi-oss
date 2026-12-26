/* Markdown mínimo y seguro: se escapa TODO primero y después se agregan
   solo las etiquetas permitidas. Los enlaces aceptan únicamente http(s). */

import { T } from "./i18n.js";
const esc = (s) =>
  s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");

// Modo documento (visor de archivos .md): títulos por nivel, citas, separadores y casillas;
// sin imágenes remotas (el archivo puede venir de cualquiera).
let docMode = false;
// Ayuda (guías del proyecto): títulos con ancla y enlaces entre guías ([texto](GUIA.md#seccion) o (#seccion)).
let docLinks = false;

/** Ancla de un título, como la arma GitHub: minúsculas, sin signos, espacios → guiones. */
export function headingSlug(text) {
  return text.replace(/\[([^\]]*)\]\([^)]*\)/g, "$1").toLowerCase().trim()
    .replace(/[^\p{L}\p{N} _-]/gu, "").replace(/ /g, "-");
}

/** Una imagen de internet: se ve de dónde viene y se abre con un toque. Nunca se carga sola: una página tramposa que lea el
 *  agente podría hacerle escribir una dirección con datos de la charla, y cargarla sería mandarlos. `src` y `title` ya escapados. */
function galleryChip(src, title) {
  const host = (src.match(/^https?:\/\/([^/?#]+)/) || [])[1] || "";
  return `<button type="button" class="mon-chip" data-gallery="image" data-src="${src}" data-title="${title}">🖼 ${title === src ? T("imagen") : title} · ${host}</button>`;
}

function isImageUrl(url) {
  return /\.(png|jpe?g|gif|webp|svg|bmp|avif)(\?.*)?$/i.test(url);
}

function inline(text) {
  const codes = [];
  let s = esc(text).replace(/`([^`\n]+)`/g, (_, c) => {
    codes.push(c);
    return `\u0000${codes.length - 1}\u0000`;
  });
  if (docLinks) s = s.replace(/\[([^\]\n]+)\]\(((?:[\w.-]+\.md)?)(?:#([^\s)]*))?\)/g, (all, label, file, anchor) =>
    file || anchor ? `<a href="#" class="md-doclink" data-doc="${file}" data-anchor="${anchor || ""}">${label}</a>` : all);
  if (docMode) {
    s = s
      .replace(/!\[([^\]\n]*)\]\((https?:\/\/[^\s)]+)\)/g, (_, alt, url) => `<a href="${url}" target="_blank" rel="noopener noreferrer">🖼 ${alt || T("imagen")}</a>`)
      .replace(/!\[([^\]\n]*)\]\(([^\s)]+)\)/g, (_, alt, src) => `<span class="md-img" data-src="${src}">🖼 ${alt || src}</span>`)
      .replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>')
      .replace(/(^|[\s(])(?<![="])(https?:\/\/[^\s<")]+)/g, '$1<a href="$2" target="_blank" rel="noopener noreferrer">$2</a>');
  } else s = s
    // Se abre con un toque, no sola: una página tramposa que lea el agente podría sacar datos en la dirección de una imagen.
    .replace(/!\[([^\]\n]*)\]\((https:\/\/[^\s)]+)\)/g, (_, alt, url) => galleryChip(url, alt || T("imagen")))
    .replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, label, url) => {
      if (isImageUrl(url)) {
        return galleryChip(url, label);
      }
      return `<a href="${url}" target="_blank" rel="noopener noreferrer">${label}</a>`;
    })
    .replace(/(^|[\s(])(?<!src=")(https?:\/\/[^\s<")]+)/g, (_, pre, url) => {
      if (isImageUrl(url)) {
        return `${pre}${galleryChip(url, url)}`;
      }
      return `${pre}<a href="${url}" target="_blank" rel="noopener noreferrer">${url}</a>`;
    });
  s = s
    .replace(/~~([^~\n]+)~~/g, "<del>$1</del>")
    .replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*\w])\*([^*\n]+)\*(?!\w)/g, "$1<em>$2</em>")
    .replace(/(^|[^_\w])_([^_\n]+)_(?!\w)/g, "$1<em>$2</em>");
  return s.replace(/\u0000(\d+)\u0000/g, (_, i) => `<code>${codes[+i]}</code>`);
}

/** Un archivo Markdown completo, para leer (ver docMode). */
export function renderMarkdownDoc(src, { links = false } = {}) {
  docMode = true;
  docLinks = links;
  try { return renderMarkdown(src); } finally { docMode = false; docLinks = false; }
}

export function renderMarkdown(src) {
  const out = [];
  // en un documento, un bloque de código empieza solo al principio de una línea (``` en medio del texto es texto)
  const parts = docMode ? src.split(/(?:^|\n)[ \t]*```/) : src.split(/```/);
  parts.forEach((part, i) => {
    if (i % 2 === 1) {
      const nl = part.indexOf("\n");
      const body = nl >= 0 && /^[\w+-]*$/.test(part.slice(0, nl).trim()) ? part.slice(nl + 1) : part;
      out.push(`<pre><code>${esc(body.replace(/\n$/, ""))}</code></pre>`);
      return;
    }
    let list = null;
    let para = [];
    let quote = [];
    const flushQuote = () => {
      if (quote.length) out.push(`<blockquote>${renderMarkdown(quote.join("\n"))}</blockquote>`);
      quote = [];
    };
    const flushPara = () => {
      if (para.length) out.push(`<p>${para.map(inline).join(docMode ? " " : "<br>")}</p>`);
      para = [];
    };
    const flushList = () => {
      if (list) out.push(`<${list.tag}>${list.items.map((it) => `<li>${inline(it)}</li>`).join("")}</${list.tag}>`);
      list = null;
    };
    const lines = part.split("\n");
    for (let li = 0; li < lines.length; li++) {
      const line = lines[li];
      if (docMode) {
        const q = line.match(/^\s*>\s?(.*)$/);
        if (q) { flushPara(); flushList(); quote.push(q[1]); continue; }
        flushQuote();
        if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) { flushPara(); flushList(); out.push("<hr>"); continue; }
        const hd = line.match(/^\s*(#{1,6})\s+(.*?)\s*#*\s*$/);
        if (hd) {
          flushPara(); flushList();
          const n = Math.min(hd[1].length, 4);
          out.push(`<h${n}${docLinks ? ` id="h-${esc(headingSlug(hd[2]))}"` : ""}>${inline(hd[2])}</h${n}>`);
          continue;
        }
      }
      // Tabla: | a | b | seguida de |---|---|
      if (/^\s*\|.*\|\s*$/.test(line) && /^\s*\|?\s*:?-{2,}/.test(lines[li + 1] || "")) {
        flushPara(); flushList();
        const cells = (l) => l.trim().replace(/^\||\|$/g, "").split("|").map((c) => inline(c.trim()));
        const head = cells(line);
        const rows = [];
        li += 2;
        while (li < lines.length && /^\s*\|.*\|\s*$/.test(lines[li])) rows.push(cells(lines[li++]));
        li--;
        out.push(`<table><thead><tr>${head.map((c) => `<th>${c}</th>`).join("")}</tr></thead><tbody>` +
          rows.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("") + "</tbody></table>");
        continue;
      }
      // Documento: renglón con sangría debajo de un ítem = sigue ese ítem.
      if (docMode && list && /^\s{2,}\S/.test(line) && !/^\s*([-*•]|\d+[.)])\s+/.test(line)) {
        list.items[list.items.length - 1] += " " + line.trim();
        continue;
      }
      const ul = line.match(/^\s*[-*•]\s+(.*)$/);
      const ol = line.match(/^\s*\d+[.)]\s+(.*)$/);
      const h = line.match(/^\s*#{1,4}\s+(.*)$/);
      if (ul || ol) {
        flushPara();
        const tag = ul ? "ul" : "ol";
        if (list && list.tag !== tag) flushList();
        list = list || { tag, items: [] };
        let item = (ul || ol)[1];
        const box = docMode && item.match(/^\[([ xX])\]\s+(.*)$/);
        if (box) item = `${box[1] === " " ? "☐" : "☑"} ${box[2]}`;
        list.items.push(item);
      } else if (h) {
        flushPara(); flushList();
        out.push(`<p class="md-h">${inline(h[1])}</p>`);
      } else if (!line.trim()) {
        flushPara(); flushList();
      } else {
        flushList();
        para.push(line);
      }
    }
    flushPara(); flushList(); flushQuote();
  });
  return out.join("");
}
