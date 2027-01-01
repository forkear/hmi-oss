/* ============================================================
   el visor de código de un proyecto: sus archivos, sus cambios y cada uno por dentro
   Son métodos de TeamView (team.js): se suman con mix().
   ============================================================ */

import { T } from "./i18n.js";
import { can } from "./perms.js";
import { renderMarkdownDoc } from "./markdown.js";
import { skeleton } from "./skeleton.js";
import { mix } from "./mix.js";

export function installCodeView(TeamView, kit) {
  const { IMAGE, ago, fileUrl, h, mimeOf, size, svg } = kit;

  mix(TeamView, class {
    /** Lo que entrega un proyecto de documentos o de piezas: se toca y se ve; desde ahí se descarga. */
    outputsCard(slug, p) {
      const cad = p.kind === "cad", house = p.kind === "house", items = p.outputs || [];
      return h("div.tv-card.tv-pv",
        h("div.tv-pv__head", h(`span.tv-pv__dot${items.length ? ".is-on" : ""}`), h("b", house ? T("Planos y maqueta") : cad ? T("Piezas y planos") : T("Informes"))),
        items.length ? h("div.tv-list.tv-files", items.slice(0, 30).map((f) => h("button.tv-file", { type: "button", on: { click: () => {
          this.files.delete(`${slug}:${f.path}@`);
          this.push({ kind: "file", id: slug, path: f.path });
        } } }, h("span.tv-file__name", { html: svg("file") }, f.name), h("span.tv-file__size", size(f.size)))))
          : h("small", house ? T("Pedile los planos a alguien del equipo: qué ambientes, con qué medidas y cuántas plantas. Cuando termine, aparecen acá.") : cad ? T("Pedile una pieza a alguien del equipo, con sus medidas. Cuando termine, aparece acá.")
            : T("Pedile un informe a alguien del equipo. Cuando termine, aparece acá.")),
        cad ? this.photosBox(slug, p) : null);
    }

    /** Fotos de referencia: el agente las mira antes de hacer la pieza. */
    photosBox(slug, p) {
      const list = p.photos || [], busy = this.photoBusy === slug;
      const input = h("input", { type: "file", accept: "image/*", hidden: true, on: { change: async (e) => {
        const f = e.target.files[0];
        e.target.value = "";
        if (!f) return;
        this.photoBusy = slug;
        this.render();
        try {
          this.d.send({ type: "project_photo", slug, data: (await this.d.shrink(f, 1600)).split(",")[1] });
        } catch { this.photoBusy = null; this.render(); this.d.toast(T("No pude abrir esa imagen.")); }
      } } });
      return [list.length ? h("div.tv-photos", list.map((path) => h("button", { type: "button", "aria-label": path.split("/").pop(), on: { click: () => this.push({ kind: "file", id: slug, path }) } },
        h("img", { src: this.blobSrc(slug, path), alt: "" })))) : null,
      h("p.tv-hint", list.length ? T("El agente mira estas fotos antes de empezar. En el pedido poné al menos una medida real.")
        : T("¿Tenés una foto de lo que querés? Sumala y en el pedido poné al menos una medida real.")),
      can("project_photo") ? h("div.tv-actions", input, this.btn(busy ? T("Subiendo…") : T("Sumar foto"), "", () => input.click(), { disabled: busy })) : null];
    }

    /** Una imagen del proyecto para un <img>: se baja una vez (el servidor la manda como descarga, no como página). */
    blobSrc(slug, path) {
      const key = `${slug}:${path}`, got = (this.blobs ??= new Map()).get(key);
      if (got) return got;
      this.blobs.set(key, "");
      fetch(fileUrl(slug, path)).then((r) => { if (!r.ok) throw new Error(r.status); return r.blob(); }).then((b) => {
        this.blobs.set(key, URL.createObjectURL(new Blob([b], { type: mimeOf(path) })));
        this.render();
      }).catch(() => {});
      return "";
    }

    /** Las imágenes de un informe, en su lugar. */
    docView(slug, path, text) {
      const box = h("div.tv-md.tv-md--doc", { html: renderMarkdownDoc(text) }), dir = path.split("/").slice(0, -1);
      for (const s of box.querySelectorAll(".md-img[data-src]")) {
        const parts = [...dir];
        for (const x of s.dataset.src.split("/")) if (x === "..") parts.pop(); else if (x && x !== ".") parts.push(x);
        const src = IMAGE.test(s.dataset.src) && this.blobSrc(slug, parts.join("/"));
        if (src) s.replaceWith(h("img", { src, alt: s.textContent.slice(2).trim() }));
      }
      return box;
    }

    /** Descargar y compartir. Compartir abre lo que tenga el teléfono (WhatsApp, correo…); si no acepta ese tipo de archivo, se avisa. */
    fileActions(slug, path) {
      const name = path.split("/").pop(), isDoc = /\.(md|markdown)$/i.test(name);
      const out = isDoc ? { name: name.replace(/\.\w+$/, ".pdf"), type: "application/pdf", url: `/api/project/${encodeURIComponent(slug)}/pdf?path=${encodeURIComponent(path)}` }
        : { name, type: mimeOf(name), url: fileUrl(slug, path) };
      const get = async () => {
        const r = await fetch(out.url);
        if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || r.status);
        return new File([await r.blob()], out.name, { type: out.type });
      };
      const during = (b, label, run) => async () => {
        const el = b(), was = el.textContent;
        el.disabled = true;
        el.textContent = label;
        try { await run(el); } catch (e) { this.d.toast(T`No se pudo: ${e.message}`, 6000); }
        el.disabled = false;
        if (el.textContent === label) el.textContent = was;
      };
      const main = isDoc ? this.btn(T("Descargar PDF"), "tv-btn--primary", during(() => main, T("Armando el PDF…"), async () => {
        const url = URL.createObjectURL(await get());
        h("a", { href: url, download: out.name }).click();
        setTimeout(() => URL.revokeObjectURL(url), 60000);
      })) : h("a.tv-btn.tv-btn--primary", { href: out.url, download: name }, T`Descargar ${name.split(".").pop().toUpperCase()}`);
      const files = this.readyFiles ??= new Map();            // sobrevive a los repintados mientras se arma
      let ok = false;
      try { ok = !!navigator.canShare?.({ files: [new File(["x"], out.name, { type: out.type })] }); } catch { /* no comparte archivos */ }
      const share = ok ? this.btn(files.has(out.url) ? T("Listo: tocá para compartir") : T("Compartir"), "", during(() => share, T("Preparando…"), async (el) => {
        if (!files.has(out.url)) files.set(out.url, await get());
        try { await navigator.share({ files: [files.get(out.url)], title: out.name }); } catch (e) {
          if (e.name === "NotAllowedError") el.textContent = T("Listo: tocá para compartir");      // tardó en armarse: el teléfono pide otro toque
          else if (e.name !== "AbortError") throw e;
        }
        if (el.textContent === T("Preparando…")) el.textContent = T("Compartir");
      })) : null;
      const photo = path.startsWith("fotos/") && can("project_photo");
      return [h("div.tv-actions.tv-noprint", main, share,
        isDoc ? h("a.tv-btn", { href: fileUrl(slug, path), download: name }, T("Descargar el texto (.md)")) : null,
        photo ? this.btn(T("Quitar foto"), "", () => { this.d.send({ type: "project_photo", slug, remove: path }); this.back(); }) : null),
      !ok && navigator.share ? h("p.tv-hint.tv-noprint", T("Este navegador no comparte este tipo de archivo directamente: descargalo y adjuntalo en WhatsApp o en un correo.")) : null];
    }

    /** Un STL o un plano: se baja una vez y se dibuja. El lienzo se conserva entre repintados. */
    pieceView(slug, path) {
      const key = `${slug}:${path}`;
      if (this._piece?.key === key) return this._piece.box;
      this._piece?.stop?.();
      const box = h("div.tv-piece", skeleton("box", 1));
      const mine = this._piece = { key, box, stop: null };
      fetch(fileUrl(slug, path)).then((r) => { if (!r.ok) throw new Error(r.status); return r.blob(); }).then(async (blob) => {
        if (this._piece !== mine) return;
        if (IMAGE.test(path)) {
          const url = URL.createObjectURL(new Blob([blob], { type: mimeOf(path) }));      // como imagen: no corre código
          mine.stop = () => URL.revokeObjectURL(url);
          return box.replaceChildren(h("img", { src: url, alt: path.split("/").pop() }));
        }
        const { showStl } = await import("./stl.js");
        const data = await blob.arrayBuffer();
        if (this._piece === mine) mine.stop = showStl(box, data);
      }).catch(() => { if (this._piece === mine) { box.replaceChildren(this.empty(T("No se pudo mostrar. Probá descargarlo."))); this._piece = null; } });
      return box;
    }

    /** Un PDF, hoja por hoja como imagen: los teléfonos no lo muestran adentro de una página. Tocar una hoja la agranda. */
    pdfView(slug, path) {
      const key = `${slug}:${path}`;
      if (this._piece?.key === key) return this._piece.box;
      this._piece?.stop?.();
      const urls = [], list = h("div.tv-pdf__list"), wait = skeleton("box", 1);
      const box = h("div.tv-pdf", h("p.tv-hint", T("Tocá una hoja para agrandarla.")), list, wait);
      const mine = this._piece = { key, box, stop: () => urls.forEach((u) => URL.revokeObjectURL(u)) };
      const step = 10;
      const load = async (n) => {
        const r = await fetch(`/api/project/${encodeURIComponent(slug)}/page?path=${encodeURIComponent(path)}&n=${n}`);
        if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || r.status);
        const total = Number(r.headers.get("X-Pages")) || n, blob = await r.blob();
        if (this._piece !== mine) return;
        const url = URL.createObjectURL(blob);
        urls.push(url);
        const sheet = h("button.tv-pdf__page", { type: "button", "aria-label": T`Hoja ${n} de ${total}: agrandar o achicar`, on: { click: (e) => {
          const at = sheet.getBoundingClientRect(), x = e.detail ? (e.clientX - at.left) / at.width : 0.4, y = e.detail ? (e.clientY - at.top) / at.height : 0.4;
          if (!sheet.classList.toggle("is-big")) return;
          sheet.scrollTo(x * sheet.scrollWidth - sheet.clientWidth / 2, y * sheet.scrollHeight - sheet.clientHeight / 2);      // queda a la vista donde se tocó
        } } }, h("img", { src: url, alt: T`Hoja ${n} de ${total}` }));
        list.append(sheet);
        if (n >= total) return wait.remove();
        if (n % step) return load(n + 1);
        wait.replaceWith(h("button.tv-btn.tv-btn--wide", { type: "button", on: { click: (e) => { e.currentTarget.replaceWith(wait); load(n + 1).catch(fail); } } }, T`Ver más hojas (${total - n})`));
      };
      const fail = (e) => { if (this._piece === mine) { wait.replaceWith(this.empty(T`No se pudo mostrar: ${e.message}`)); this._piece = null; } };
      load(1).catch(fail);
      return box;
    }

    codeBrowser(slug) {
      const path = this.codePath.get(slug) || "";
      const key = `${slug}:${path}`;
      if (!this.trees.has(key)) {
        this.d.send({ type: "project_tree", slug, path });
        return skeleton("items", 6);
      }
      const parts = path ? path.split("/") : [];
      const crumbs = h("div.tv-crumbs",
        h("button.tv-link", { type: "button", on: { click: () => { this.codePath.set(slug, ""); this.render(); } } }, slug),
        parts.map((part, i) => [h("span", " / "), h("button.tv-link", { type: "button", on: { click: () => { this.codePath.set(slug, parts.slice(0, i + 1).join("/")); this.render(); } } }, part)]));
      const items = this.trees.get(key);
      return [crumbs, items.length ? h("div.tv-list.tv-files", items.map((f) => h("button.tv-file", { type: "button", on: { click: () => {
        if (f.dir) { this.codePath.set(slug, f.path); this.render(); } else this.push({ kind: "file", id: slug, path: f.path });
      } } }, h("span.tv-file__name", { html: `${svg(f.dir ? "dir" : "file")}` }, f.name), h("span.tv-file__size", f.dir ? "" : size(f.size))))) : this.empty(T("Carpeta vacía."))];
    }

    vFile(s) {
      const f = this.files.get(`${s.id}:${s.path}@${s.version || ""}`);
      let body;
      if (/\.(stl|svg|png|jpe?g|webp|gif)$/i.test(s.path) && !s.version && !f?.blocked) body = this.pieceView(s.id, s.path);
      else if (/\.pdf$/i.test(s.path) && !s.version && !f?.blocked) body = this.pdfView(s.id, s.path);
      else if (!f) body = skeleton("text", 14);
      else if (f.blocked) body = this.empty(f.blocked);
      else if (f.binary) body = this.empty(T`Archivo binario (${size(f.size)}): no se muestra.`);
      else {
        const isMd = /\.(md|markdown|mdx)$/i.test(s.path);
        const raw = !isMd || this.mdRaw;
        const lines = f.text.split("\n");
        body = [
          isMd ? h("div.tv-seg", { role: "tablist" }, [[false, T("Vista")], [true, T("Texto")]].map(([val, label]) =>
            h("button", { type: "button", role: "tab", "aria-selected": String(raw === val), on: { click: () => { this.mdRaw = val; this.renderTab(); } } }, label))) : null,
          raw ? h("pre.tv-code", h("code", lines.map((ln, i) => h("span.tv-ln", h("i", String(i + 1)), ln + "\n"))))
            : (s.version ? h("div.tv-md.tv-md--doc", { html: renderMarkdownDoc(f.text) }) : this.docView(s.id, s.path, f.text)),
          f.truncated ? h("p.tv-hint", T("Archivo largo: se muestra el principio.")) : null];
      }
      if (!s.version && f && !f.blocked) {
        body = [...this.fileActions(s.id, s.path), ...[body].flat()];
      }
      return { title: s.path.split("/").pop(), sub: `${s.id}/${s.path}${s.version ? ` @ ${s.version}` : ""}`, body, full: "code" };
    }

    vDiff(s) {
      const d = this.diffs.get(`${s.id}:${s.hash}`);
      if (!d) return { title: T("Cambios"), sub: s.hash, body: skeleton("text", 14) };
      const task = (d.subject.match(/^(t_[A-Za-z0-9]+)/) || [])[1];
      const lines = d.patch.split("\n").map((ln) => {
        const cls = ln.startsWith("+++") || ln.startsWith("---") ? "meta" : ln.startsWith("+") ? "add" : ln.startsWith("-") ? "del"
          : ln.startsWith("@@") ? "hunk" : ln.startsWith("diff ") ? "file" : "";
        return h(`span.tv-dl${cls ? `.tv-dl--${cls}` : ""}`, ln + "\n");
      });
      const isStatic = this.projects.get(s.id)?.preview?.kind === "static";
      return {
        title: T("Qué cambió"), sub: d.hash === "ahora" ? T("todavía sin guardar") : `${d.hash} · ${ago(d.ts)}`,
        body: [
          h("h1.tv-h1", d.subject),
          d.body ? h("p.tv-hint", d.body) : null,
          h("div.tv-list.tv-files", d.files.map((f) => h("div.tv-file", h("span.tv-file__name", f.path),
            h("span.tv-file__size", f.add == null ? T("binario") : h("span", h("b.tv-plus", `+${f.add}`), " ", h("b.tv-minus", `−${f.del}`)))))),
          h("div.tv-actions",
            task ? this.btn(T("Ver la tarea"), "", () => this.push({ kind: "task", id: task })) : null,
            isStatic && d.hash !== "ahora" ? this.btn(h("span", { html: T`${svg("eye")} Ver esta versión` }), "tv-btn--primary", () => this.push({ kind: "preview", id: s.id, version: d.hash })) : null),
          h("pre.tv-code.tv-diff", h("code", lines)),
          d.truncated ? h("p.tv-hint", T("El cambio es muy grande: se muestra el principio.")) : null,
        ],
        full: "code",
      };
    }
  });
}
