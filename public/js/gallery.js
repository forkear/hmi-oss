/* ============================================================
   HMI — galería multimedia
   ============================================================ */

const gallery = {
  root: null,
  tray: null,
  windows: new Map(),
  nextId: 1,
  nextPos: 0,

  init() {
    this.root = document.getElementById("gallery");
  },

  open({ title, type, src, alt = "" }) {
    const id = this.nextId++;
    const win = document.createElement("div");
    win.className = "gallery__window";
    win.dataset.id = id;

    const bar = document.createElement("div");
    bar.className = "gallery__bar";
    const t = document.createElement("span");
    t.className = "gallery__title";
    t.textContent = title || "Multimedia";
    const close = document.createElement("button");
    close.className = "gallery__close";
    close.type = "button";
    close.setAttribute("aria-label", "Cerrar");
    close.innerHTML = '<svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg>';
    close.addEventListener("click", () => this.close(id));
    bar.append(t, close);

    const body = document.createElement("div");
    body.className = "gallery__body";
    if (type === "image") {
      const img = document.createElement("img");
      img.src = src;
      img.alt = alt || title || "";
      body.appendChild(img);
    } else if (type === "video") {
      const v = document.createElement("video");
      v.src = src;
      v.controls = true;
      v.autoplay = false;
      body.appendChild(v);
    } else if (type === "iframe") {
      const f = document.createElement("iframe");
      f.src = src;
      f.setAttribute("allowfullscreen", "");
      f.setAttribute("allow", "accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture");
      body.appendChild(f);
    }

    win.append(bar, body);

    // Posición escalonada
    const offsets = [
      { x: 20, y: 80 },
      { x: 60, y: 120 },
      { x: 100, y: 160 },
      { x: 140, y: 200 },
    ];
    const pos = offsets[this.nextPos % offsets.length];
    this.nextPos++;
    win.style.left = pos.x + "px";
    win.style.top = pos.y + "px";

    // Arrastrar desde la barra de título
    let drag = null;
    bar.addEventListener("pointerdown", (e) => {
      if (e.target.closest(".gallery__close")) return;
      drag = { x: e.clientX - win.offsetLeft, y: e.clientY - win.offsetTop };
      bar.setPointerCapture(e.pointerId);
      e.preventDefault();
    });
    bar.addEventListener("pointermove", (e) => {
      if (!drag) return;
      const x = Math.max(0, Math.min(window.innerWidth - win.offsetWidth, e.clientX - drag.x));
      const y = Math.max(0, Math.min(window.innerHeight - 40, e.clientY - drag.y));
      win.style.left = x + "px";
      win.style.top = y + "px";
    });
    const endDrag = (e) => {
      if (!drag) return;
      drag = null;
      bar.releasePointerCapture(e.pointerId);
    };
    bar.addEventListener("pointerup", endDrag);
    bar.addEventListener("pointercancel", endDrag);

    this.root.appendChild(win);
    this.root.hidden = false;
    this.windows.set(id, { win, title: title || "Multimedia", type });
    return id;
  },

  close(id) {
    const w = this.windows.get(id);
    if (!w) return;
    w.win.remove();
    this.windows.delete(id);
    if (!this.windows.size) this.root.hidden = true;
  },

  closeAll() {
    for (const id of [...this.windows.keys()]) this.close(id);
  },
};

export { gallery };
