/* ============================================================
   LEER UN QR con la cámara, sin salir de la app. scan(valid) → el texto, o null si se cerró.
   La imagen no sale del dispositivo: la lee jsQR (vendor/jsqr), que se carga recién al usarla. Si no hay cámara o no dieron
   permiso, se puede elegir o sacar una foto.
   ============================================================ */

import { T } from "./i18n.js";
import { cameraSupported } from "./camera.js";

const reader = async () => { await import("/vendor/jsqr/jsQR.js"); return self.jsQR; };

function read(jsQR, source, w, h, max) {
  const k = Math.min(1, max / Math.max(w, h)), c = (read.canvas ??= document.createElement("canvas"));
  c.width = Math.round(w * k); c.height = Math.round(h * k);
  const ctx = c.getContext("2d", { willReadFrequently: true });
  ctx.drawImage(source, 0, 0, c.width, c.height);
  return jsQR(ctx.getImageData(0, 0, c.width, c.height).data, c.width, c.height)?.data || "";
}

export function scan({ title, hint, valid, wrong }) {
  return new Promise((resolve) => {
    const mk = (tag, cls, text = "") => Object.assign(document.createElement(tag), { className: cls, textContent: text });
    const box = mk("dialog", "scan"), video = mk("video", "scan__video"), frame = mk("div", "scan__frame"), say = mk("p", "scan__say", hint);
    const row = mk("div", "scan__row"), photo = mk("label", "tv-btn", T("Usar una foto")), file = mk("input", "scan__file"), close = mk("button", "tv-btn", T("Cancelar"));
    video.muted = video.playsInline = true;
    file.type = "file"; file.accept = "image/*"; close.type = "button";
    say.setAttribute("role", "status");
    box.setAttribute("aria-label", title);
    photo.append(file); row.append(photo, close);
    const view = mk("div", "scan__view");
    view.append(video, frame);
    box.append(mk("h2", "scan__title", title), view, say, row);
    document.body.append(box);
    box.showModal();

    let stream = null, timer = 0, open = true;
    const end = (value) => {
      if (!open) return;
      open = false;
      clearTimeout(timer);
      stream?.getTracks().forEach((t) => t.stop());
      video.srcObject = null;
      box.close(); box.remove();
      resolve(value);
    };
    const got = (text) => {
      if (!text) return false;
      if (valid(text)) { navigator.vibrate?.(60); end(text); return true; }
      say.textContent = wrong;
      return false;
    };
    const failed = () => { view.hidden = true; say.textContent = T("No pude usar la cámara. Dale permiso en el navegador, o sacale una foto al QR y elegila acá."); };
    close.addEventListener("click", () => end(null));
    box.addEventListener("cancel", (e) => { e.preventDefault(); end(null); });
    box.addEventListener("keydown", (e) => e.stopPropagation());
    file.addEventListener("change", async () => {
      const f = file.files[0];
      file.value = "";
      if (!f) return;
      try {
        const jsQR = await reader(), img = await createImageBitmap(f);
        const text = [900, 1600, 500].reduce((t, max) => t || read(jsQR, img, img.width, img.height, max), "");
        if (!text) say.textContent = T("En esa foto no encontré un QR. Probá más de cerca y sin reflejos.");
        else got(text);
      } catch { say.textContent = T("No pude abrir esa foto."); }
    });
    if (!cameraSupported()) return failed();
    navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 720 } }, audio: false }).then(async (s) => {
      if (!open) return s.getTracks().forEach((t) => t.stop());
      stream = s;
      video.srcObject = s;
      await video.play().catch(() => { /* iOS: arranca solo */ });
      const jsQR = await reader();
      const look = () => {
        if (!open) return;
        if (video.videoWidth && got(read(jsQR, video, video.videoWidth, video.videoHeight, 800))) return;
        timer = setTimeout(look, 160);
      };
      look();
    }).catch(() => { if (open) failed(); });
  });
}
