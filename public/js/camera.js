/* ============================================================
   Cámara: el agente principal ve lo que ves. Vista en vivo (trasera por defecto) y capturas en JPEG
   para mandarlas junto con el mensaje; Hermes las analiza con su modelo de visión.
   ============================================================ */

/* La vista previa se dibuja en un <canvas>: un <video> encima del lienzo WebGL del agente principal puede
   "perforar" la capa de abajo en algunos navegadores (se veía un rectángulo vacío). */
export class Camera {
  constructor(video, view = null) {
    this.video = video;
    this.view = view;
    this.stream = null;
    this.facing = "environment";
    this._draw = this._draw.bind(this);
  }

  get active() { return !!this.stream; }

  async start(facing = this.facing) {
    this.stop();
    this.facing = facing;
    this.stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: { ideal: facing }, width: { ideal: 1920 }, height: { ideal: 1080 } },
      audio: false,
    });
    this.video.srcObject = this.stream;
    await this.video.play().catch(() => { /* iOS: arranca con el autoplay */ });
    this._schedule();
  }

  _schedule() {
    if (!this.stream || !this.view) return;
    if (this.video.requestVideoFrameCallback) this.video.requestVideoFrameCallback(this._draw);
    else requestAnimationFrame(this._draw);
  }

  /** Cuadro nuevo → vista previa (recorte tipo "cover", espejo en la frontal). */
  _draw() {
    if (!this.stream) return;
    const v = this.video, c = this.view;
    const vw = v.videoWidth, vh = v.videoHeight;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = Math.max(1, Math.round(c.clientWidth * dpr)), h = Math.max(1, Math.round(c.clientHeight * dpr));
    if (vw && vh && c.clientWidth) {
      if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
      const k = Math.max(w / vw, h / vh);
      const sw = w / k, sh = h / k;
      const ctx = this.ctx || (this.ctx = c.getContext("2d"));
      ctx.save();
      if (this.facing === "user") { ctx.translate(w, 0); ctx.scale(-1, 1); }
      ctx.drawImage(v, (vw - sw) / 2, (vh - sh) / 2, sw, sh, 0, 0, w, h);
      ctx.restore();
    }
    this._schedule();
  }

  stop() {
    this.stream?.getTracks().forEach((t) => t.stop());
    this.stream = null;
    this.video.srcObject = null;
    if (this.view && this.ctx) this.ctx.clearRect(0, 0, this.view.width, this.view.height);
  }

  flip() {
    return this.start(this.facing === "environment" ? "user" : "environment");
  }

  /** Cuadro actual como data URL JPEG (lado mayor ≤ max). null si todavía no hay imagen. */
  capture(max = 1280, quality = 0.85) {
    const v = this.video;
    const w = v.videoWidth, h = v.videoHeight;
    if (!this.stream || !w || !h) return null;
    const k = Math.min(1, max / Math.max(w, h));
    const c = document.createElement("canvas");
    c.width = Math.round(w * k);
    c.height = Math.round(h * k);
    const ctx = c.getContext("2d");
    if (this.facing === "user") {        // la frontal se ve en espejo; la captura, como es
      ctx.translate(c.width, 0);
      ctx.scale(-1, 1);
    }
    ctx.drawImage(v, 0, 0, c.width, c.height);
    return c.toDataURL("image/jpeg", quality);
  }
}

export const cameraSupported = () => !!navigator.mediaDevices?.getUserMedia;
