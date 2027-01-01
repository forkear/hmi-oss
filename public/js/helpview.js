/* ============================================================
   Más → Ayuda: las guías del proyecto
   Son métodos de TeamView (team.js): se suman con mix().
   ============================================================ */

import { T } from "./i18n.js";
import { headingSlug, renderMarkdownDoc } from "./markdown.js";
import { skeleton } from "./skeleton.js";
import { mix } from "./mix.js";

export function installHelp(TeamView, kit) {
  const { h } = kit;

  mix(TeamView, class {
    setHelp(m) { this.help = m; this._helpHtml = new Map(); if (["settings", "doc"].includes(this.screen.kind)) this._soft(); }

    _askHelp() {
      if (!this.help && !this._helpAsked) { this._helpAsked = true; this.d.send({ type: "help" }); }
    }

    /** Botón «?» de la cabecera: abre la guía justo en la parte que explica esa pantalla. */
    helpBtn(doc, anchor = "", find = "") {
      return h("button.tv-icon.tv-help-q", { type: "button", "aria-label": T("Ayuda sobre esta pantalla"),
        on: { click: () => { this._askHelp(); this.push({ kind: "doc", id: doc, anchor, find }); } } }, "?");
    }

    helpLink(doc, anchor, find, label) {
      return h("button.tv-link.tv-help-link", { type: "button",
        on: { click: () => { this._askHelp(); this.push({ kind: "doc", id: doc, anchor, find }); } } }, label);
    }

    /** Lo que se busca, sin mayúsculas ni tildes. */
    _fold(t) { return t.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase(); }

    _helpSearch(q) {
      const want = this._fold(q.trim());
      const out = [];
      for (const d of this.help?.docs || []) {
        let head = { text: d.title, slug: "" };
        for (const line of d.text.split("\n")) {
          const hd = line.match(/^\s*#{1,6}\s+(.*?)\s*#*\s*$/);
          if (hd) head = { text: hd[1].replace(/[`*_]/g, ""), slug: headingSlug(hd[1]) };
          if (!this._fold(line).includes(want)) continue;
          const clean = line.replace(/^[\s#>*|-]+/, "").replace(/[`*_]/g, "").replace(/\[([^\]]*)\]\([^)]*\)/g, "$1");
          const at = this._fold(clean).indexOf(want);
          const from = Math.max(0, at - 50);
          out.push({ doc: d, head, snippet: (from ? "…" : "") + clean.slice(from, at + want.length + 90) + (clean.length > at + want.length + 90 ? "…" : "") });
          if (out.length >= 40) return out;
        }
      }
      return out;
    }

    vHelp() {
      this._askHelp();
      if (!this.help) return { title: T("Ayuda"), body: [skeleton("tabs", 1, "items", 6)] };
      const q = this.helpQ || "";
      const input = h("input.tv-input.tv-help__search", { type: "search", value: q, placeholder: T("Buscar en la ayuda (ej. reasignar, firewall, modelos)"),
        "aria-label": T("Buscar en la ayuda"), on: { input: (e) => {
          this.helpQ = e.target.value;
          clearTimeout(this._helpT);
          this._helpT = setTimeout(() => { this.render(); const el = this.body.querySelector(".tv-help__search"); if (el) { el.focus(); el.setSelectionRange(el.value.length, el.value.length); } }, 250);
        } } });
      let list;
      if (q.trim().length >= 3) {
        const hits = this._helpSearch(q);
        list = hits.length ? h("div.tv-list", hits.map((r) => h("button.tv-card.tv-help__hit", { type: "button",
          on: { click: () => this.push({ kind: "doc", id: r.doc.id, anchor: r.head.slug, find: q.trim() }) } },
          h("small.tv-help__where", `${r.doc.title} · ${r.head.text}`), h("span", r.snippet))))
          : this.empty(T("No encontré nada con eso. Probá con otra palabra."));
      } else {
        list = h("div.tv-list", this.help.docs.map((d) => h("button.tv-card.tv-help__doc", { type: "button",
          on: { click: () => this.push({ kind: "doc", id: d.id }) } }, h("b", d.title), h("span.tv-hint", d.description))));
      }
      return { title: T("Ayuda"), body: [
        h("p.tv-hint", T("Las guías del proyecto, las mismas que vienen con el código: siempre al día con esta versión.")),
        input, list,
        this.help.manual && q.trim().length < 3 ? this.section(T("Manual ilustrado"),
          h("p.tv-hint", T("Todo el proyecto explicado con diagramas, en PDF.")),
          h("a.tv-btn.tv-btn--wide", { href: "/api/manual.pdf", target: "_blank", rel: "noopener" }, T("Abrir el manual (PDF)"))) : null,
      ] };
    }

    vDoc(s) {
      this._askHelp();
      const d = (this.help?.docs || []).find((x) => x.id === s.id);
      if (!this.help) return { title: T("Ayuda"), body: [skeleton("text", 14)] };
      if (!d) return { title: T("Ayuda"), body: [this.empty(T("Esa guía no está disponible para tu cuenta."))] };
      let html = this._helpHtml.get(d.id);
      if (!html) { html = renderMarkdownDoc(d.text, { links: true }); this._helpHtml.set(d.id, html); }
      const content = h("div.tv-md.tv-md--doc.tv-help__body", { html });
      // la sección pedida; si la guía está en otro idioma, la del mismo número («6-memoria…» y «6-working…»)
      const section = (root, anchor) => root.querySelector(`[id="h-${CSS.escape(anchor)}"]`)
        || (/^\d+-/.test(anchor) && root.querySelector(`h2[id^="h-${anchor.match(/^\d+-/)[0]}"]`)) || null;
      const go = (anchor) => section(this.body.querySelector(".tv-help__body") || content, anchor)?.scrollIntoView({ block: "start" });
      content.addEventListener("click", (e) => {
        const a = e.target.closest(".md-doclink");
        if (!a) return;
        e.preventDefault();
        const file = a.dataset.doc, anchor = a.dataset.anchor;
        const target = file ? (this.help.docs.find((x) => x.file === file) || null) : d;
        if (!target) return this.d.toast(file === "TECNICO.md" ? T("Esa guía es solo para el Dueño.") : T("Esa parte no está en la ayuda."));
        if (target.id === d.id) { if (anchor) go(anchor); return; }
        this.push({ kind: "doc", id: target.id, anchor });
      });
      const heads = [...d.text.matchAll(/^##\s+(.*?)\s*$/gm)].map((m) => m[1]).filter((t) => !/^(índice|contents)$/i.test(t.trim()));
      const toc = heads.length > 2 ? h("details.tv-fold.tv-help__toc", h("summary", T`Índice · ${heads.length}`),
        h("ol.tv-help__toclist", heads.map((t) => h("li", h("button.tv-link", { type: "button", on: { click: (e) => {
          e.currentTarget.closest("details").open = false; go(headingSlug(t)); } } }, t.replace(/^\d+\.\s*/, "").replace(/[`*_]/g, "")))))) : null;
      if (!s.placed && (s.anchor || s.find)) {             // al abrir: a la sección pedida (o a la primera vez que aparece lo buscado)
        s.placed = true;
        setTimeout(() => {                               // en lo que está en pantalla (un redibujo reemplaza el contenido)
          const now = this.body.querySelector(".tv-help__body") || content;
          const sec = s.anchor && section(now, s.anchor);
          const hit = s.find && [...now.querySelectorAll("h1,h2,h3,h4,p,li,td")].filter((x) => this._fold(x.textContent).includes(this._fold(s.find)));
          // lo buscado dentro de su sección (si no, la primera vez que aparece); si no, el título de la sección
          const el = (hit?.length && (sec ? hit.find((x) => sec.compareDocumentPosition(x) & Node.DOCUMENT_POSITION_FOLLOWING) : hit[0])) || sec || hit?.[0];
          if (el) { el.scrollIntoView({ block: "start" }); if (s.find) { el.classList.add("is-found"); setTimeout(() => el.classList.remove("is-found"), 2500); } }
        }, 30);
      }
      return { title: d.title, sub: d.file, body: [toc, content], keep: false };
    }
  });
}
