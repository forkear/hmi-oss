/* Markdown mínimo y seguro: se escapa TODO primero y después se agregan
   solo las etiquetas permitidas. Los enlaces aceptan únicamente http(s). */

import { T } from "./i18n.js";
const esc = (s) =>
  s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");

let galleryApi = null;
// Modo documento (visor de archivos .md): títulos por nivel, citas, separadores y casillas;
// sin galería automática, sin imágenes remotas ni iframes (el archivo puede venir de cualquiera).
let docMode = false;
// Ayuda (guías del proyecto): títulos con ancla y enlaces entre guías ([texto](GUIA.md#seccion) o (#seccion)).
let docLinks = false;
export function setGallery(api) { galleryApi = api; }

/** Ancla de un título, como la arma GitHub: minúsculas, sin signos, espacios → guiones. */
export function headingSlug(text) {
  return text.replace(/\[([^\]]*)\]\([^)]*\)/g, "$1").toLowerCase().trim()
    .replace(/[^\p{L}\p{N} _-]/gu, "").replace(/ /g, "-");
}

function galleryChip(type, src, title) {
  const id = `g${Date.now()}${Math.random().toString(36).slice(2, 6)}`;
  // Abrir la galería automáticamente después de un breve delay (solo una vez por respuesta)
  if (!window._galleryOpened) {
    window._galleryOpened = true;
    setTimeout(() => {
      if (galleryApi) {
        galleryApi.open({ type, src, title });
      }
      // No resetear acá: deja la bandera en true hasta que termine el turno,
      // para que una segunda imagen de la misma respuesta no abra otra ventana.
    }, 100);
  }
  return `<span class="mon-chip" data-gallery="${type}" data-src="${esc(src)}" data-title="${esc(title)}" data-id="${id}">🖼 ${esc(title)}</span>`;
}

function extractMultimedia(text) {
  const items = [];
  const imgRe = /!\[([^\]\n]*)\]\((https:\/\/[^\s)]+)\)/g;
  let m;
  while ((m = imgRe.exec(text)) !== null) {
    items.push({ type: "image", src: m[2], title: m[1] || T("Imagen") });
  }
  const ytRe = /youtube\.com\/(watch\?v=|embed\/|shorts\/)([\w-]{6,})|youtu\.be\/([\w-]{6,})/g;
  while ((m = ytRe.exec(text)) !== null) {
    const id = m[2] || m[3];
    items.push({ type: "iframe", src: `https://www.youtube.com/embed/${id}`, title: "YouTube" });
  }
  const vimeoRe = /vimeo\.com\/(\d+)/g;
  while ((m = vimeoRe.exec(text)) !== null) {
    items.push({ type: "iframe", src: `https://player.vimeo.com/video/${m[1]}`, title: "Vimeo" });
  }
  const iframeRe = /<iframe[^>]*src="(https?:\/\/[^"]+)"[^>]*>/g;
  while ((m = iframeRe.exec(text)) !== null) {
    items.push({ type: "iframe", src: m[1], title: "Video" });
  }
  return items;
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
    .replace(/!\[([^\]\n]*)\]\((https:\/\/[^\s)]+)\)/g, '<img src="$2" alt="$1" loading="lazy" referrerpolicy="no-referrer">')
    .replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, label, url) => {
      if (isImageUrl(url)) {
        return galleryChip("image", url, label);
      }
      return `<a href="${url}" target="_blank" rel="noopener noreferrer">${label}</a>`;
    })
    .replace(/(^|[\s(])(?<!src=")(https?:\/\/[^\s<")]+)/g, (_, pre, url) => {
      if (isImageUrl(url)) {
        return `${pre}${galleryChip("image", url, url)}`;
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

function embeds(text) {
  let s = esc(text);
  s = s.replace(/<iframe[^>]*src="(https?:\/\/[^"]+)"[^>]*>\s*<\/iframe>/g,
    (_, url) => `<iframe src="${url}" style="width:100%;min-height:280px;border:0;border-radius:8px" allowfullscreen sandbox="allow-scripts allow-same-origin allow-popups"></iframe>`);
  const yt = (id) =>
    `<div style="position:relative;padding-bottom:56.25%;height:0;overflow:hidden;border-radius:8px"><iframe src="https://www.youtube.com/embed/${id}" style="position:absolute;top:0;left:0;width:100%;height:100%;border:0" allowfullscreen></iframe></div>`;
  s = s.replace(/youtube\.com\/watch\?v=([\w-]{6,})/g, (_, id) => yt(id));
  s = s.replace(/youtu\.be\/([\w-]{6,})/g, (_, id) => yt(id));
  s = s.replace(/youtube\.com\/embed\/([\w-]{6,})/g, (_, id) => yt(id));
  s = s.replace(/youtube\.com\/shorts\/([\w-]{6,})/g, (_, id) => yt(id));
  s = s.replace(/vimeo\.com\/(\d+)/g, (_, id) =>
    `<div style="position:relative;padding-bottom:56.25%;height:0;overflow:hidden;border-radius:8px"><iframe src="https://player.vimeo.com/video/${id}" style="position:absolute;top:0;left:0;width:100%;height:100%;border:0" allowfullscreen></iframe></div>`);
  return s;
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
    // Extraer multimedia antes de renderizar
    const media = docMode ? [] : extractMultimedia(part);
    if (media.length) {
      for (const item of media) {
        out.push(galleryChip(item.type, item.src, item.title));
      }
      // Quitar las líneas de multimedia del texto para no duplicar
      let clean = part;
      for (const item of media) {
        clean = clean.replace(item.src, "").replace(/!\[[^\]\n]*\]\([^)]+\)/g, "");
      }
      part = clean.replace(/\n{3,}/g, "\n\n").trim();
      if (!part) return;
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
      } else if (!docMode && (/^<iframe[\s>]/i.test(line.trim()) || /^<img[\s>]/i.test(line.trim()))) {
        flushPara(); flushList();
        out.push(embeds(line));
      } else if (!docMode && /youtube\.com\/(watch\?v=|embed\/|shorts\/)|youtu\.be\/|vimeo\.com\/\d+/.test(line)) {
        flushPara(); flushList();
        out.push(embeds(line));
      } else {
        flushList();
        para.push(line);
      }
    }
    flushPara(); flushList(); flushQuote();
  });
  return out.join("");
}
