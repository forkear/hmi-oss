/* ============================================================
   el agente principal en modo ahorro: ojitos, onda de voz, ojitos con onda o núcleo de luz.
   Canvas 2D, sin 3D. Solo anima de verdad (≈30 cuadros/s) cuando pasa algo:
   habla, escucha, piensa, parpadea, hace un gesto o cambia de ánimo. Quieta, dibuja
   unas 6 veces por segundo (respiración suave) y la pantalla casi no trabaja.
   El robotito (avatar-robot.js) hereda de acá el estado y el ritmo.
   ============================================================ */

import { T as translate } from "./i18n.js";
import { MOODS, ACTIVITY, GESTURES, NO_GESTURE, env } from "./avatar-moods.js";

const lerp = (a, b, t) => a + (b - a) * t;
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const rand = (a, b) => a + Math.random() * (b - a);
const TAU = Math.PI * 2;

const FAST_MS = 33;     // ~30 cuadros/s mientras hay movimiento
const IDLE_MS = 160;    // ~6 cuadros/s quieta

/* Ajustes de ánimo para ojitos: cariñosa = ojos contentos con rubor (sin párpado triste). */
const LITE_FIX = { love: { happy: 0.85, browAng: 0 } };

export const LITE_STYLES = ["eyes-wave", "eyes", "wave", "core"];

export class LiteAvatar {
  constructor(container, style = "eyes-wave") {
    this.container = container;
    this.style = LITE_STYLES.includes(style) || style === "robot" ? style : "eyes-wave";   // el robotito hereda de acá (avatar-robot.js)
    this.cv = document.createElement("canvas");
    this.cv.className = "av-lite";
    this.cv.setAttribute("role", "img");
    this.cv.setAttribute("aria-label", translate("Avatar del agente"));
    container.appendChild(this.cv);
    this.idleMs = IDLE_MS;
    this.initCanvas();

    this.mood = "neutral";
    this.activity = "idle";
    const m = MOODS.neutral;
    this.p = { open: m.open, happy: m.happy, browAng: m.browAng, blush: m.blush, power: m.power, speed: m.speed };
    this.accent = [...m.accent];
    this.t = 0;
    this.mouth = 0;
    this.mouthIn = 0;
    this.input = 0;
    this.inputIn = 0;
    this.gaze = { x: 0, y: 0, tx: 0, ty: 0, next: 1.5 };
    this.blink = { next: rand(2, 5), phase: -1 };
    this.gestures = [];
    this.ringAt = -9;
    this.poke = { amt: 0, vel: 0, happyUntil: -1, annoyedUntil: -1, count: 0, last: -9 };
    this.surpriseUntil = -1;
    this.antenna = { v: 0 };      // un gesto la sacude; solo el robotito la tiene
    this.monitorOn = false;
    this.lastActive = performance.now();
    this.reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;

    this._tick = this._tick.bind(this);
    this._timer = 0;
    this._raf = 0;
    this._last = performance.now();
    this._lastDraw = 0;
    this._onDown = () => this.onPoke();
    this.cv.addEventListener("pointerdown", this._onDown);
    this.ro = new ResizeObserver(() => { this.resize(); this.kick(); });
    this.ro.observe(container);
    this.resize();
    this._raf = requestAnimationFrame(this._tick);
  }

  initCanvas() {
    this.ctx = this.cv.getContext("2d");
    // Los ojos se recortan en un lienzo aparte y el brillo se aplica al copiarlos: así el
    // recorte (ojos contentos, enojados) no le hace agujeros oscuros al resplandor.
    this.off = document.createElement("canvas");
    this.octx = this.off.getContext("2d");
  }

  /* ---------- API ---------- */

  setMood(mood) {
    if (!MOODS[mood] || mood === this.mood) return;
    this.mood = mood;
    if (mood === "surprised") this.surpriseUntil = this.t + 2.4;
    this.ring();
    this.wake();
  }

  setActivity(activity) {
    if (!ACTIVITY[activity] || activity === this.activity) return;
    this.activity = activity;
    this.wake();
  }

  play(name) {
    const g = GESTURES[name];
    if (!g) return false;
    if (this.gestures.length >= 4) this.gestures.splice(1, 1);
    this.gestures.push({ name, p: 0, started: false });
    this.wake();
    return true;
  }

  static get gestureNames() { return Object.keys(GESTURES); }

  setMonitor(on) { this.monitorOn = !!on; this.kick(); }
  setMouthLevel(v) { this.mouthIn = v || 0; if (v > 0.01) this.kick(); }
  setMouthShape() { /* sin boca */ }
  setInputLevel(v) { this.inputIn = v || 0; if (v > 0.02) this.kick(); }
  setCompact() { this.kick(); }

  onPoke() {
    const now = this.t;
    this.poke.vel += 6;
    this.poke.count = now - this.poke.last < 0.9 ? this.poke.count + 1 : 1;
    this.poke.last = now;
    if (this.activity === "sleeping") this.surpriseUntil = now + 1.6;
    else if (this.poke.count >= 6) { this.poke.annoyedUntil = now + 2.2; this.poke.count = 0; }
    else this.poke.happyUntil = now + 1.3;
    this.ring();
    this.wake();
    this.onpoke?.();
  }

  /** Anillo de luz: gestos, toques y cambios de ánimo. */
  ring() { this.ringAt = this.t; }

  wake() { this.lastActive = performance.now(); this.kick(); }

  /** Sin dibujar mientras no se ve (modo zen): queda un temporizador lento, como en segundo plano. */
  setPaused(on) {
    this.paused = !!on;
    if (!on) this.kick();
  }

  destroy() {
    this.dead = true;
    clearTimeout(this._timer);
    cancelAnimationFrame(this._raf);
    this.ro.disconnect();
    this.cv.removeEventListener("pointerdown", this._onDown);
    this.cv.remove();
  }

  /* ---------- ritmo de dibujo ---------- */

  /** Si está en pausa lenta, pasar ya a cuadros rápidos. */
  kick() {
    if (this.dead || !this._timer) return;
    clearTimeout(this._timer);
    this._timer = 0;
    this._raf = requestAnimationFrame(this._tick);
  }

  busy() {
    const a = this.activity;
    if (a === "speaking" || a === "listening" || a === "thinking" || a === "working") return true;
    if (this.mouth > 0.01 || this.mouthIn > 0.01 || this.input > 0.02 || this.inputIn > 0.02) return true;
    if (this.gestures.length || this.blink.phase >= 0 || this.t - this.ringAt < 1.2) return true;
    if (Math.abs(this.poke.amt) > 0.01 || Math.abs(this.poke.vel) > 0.05) return true;
    if (Math.abs(this.gaze.x - this.gaze.tx) > 0.01 || Math.abs(this.gaze.y - this.gaze.ty) > 0.01) return true;
    const T = this.targets();
    for (const k of ["open", "happy", "browAng", "blush", "power"]) if (Math.abs(this.p[k] - T[k]) > 0.01) return true;
    return T.accent.some((c, i) => Math.abs(c - this.accent[i]) > 1);
  }

  _tick(now) {
    this._raf = 0;
    this._timer = 0;
    if (this.dead) return;
    now = now || performance.now();
    const dt = Math.min(0.2, Math.max(0, (now - this._last) / 1000));
    this._last = now;
    const off = document.hidden || this.paused;
    if (!off) {
      this.t += dt;
      this.update(dt);
      this.draw();
    }
    if (!off && this.busy()) this._raf = requestAnimationFrame((n) => (n - this._lastDraw >= FAST_MS - 4 ? (this._lastDraw = n, this._tick(n)) : this._wait(n)));
    else this._timer = setTimeout(() => this._tick(performance.now()), off ? 1000 : this.idleMs);
  }

  /** Cuadro de rAF que llegó antes de tiempo (pantallas de 60/120 Hz): esperar al siguiente. */
  _wait() {
    if (this.dead) return;
    this._raf = requestAnimationFrame((n) => (n - this._lastDraw >= FAST_MS - 4 ? (this._lastDraw = n, this._tick(n)) : this._wait(n)));
  }

  /* ---------- estado ---------- */

  targets() {
    const T = { ...MOODS[this.mood], ...LITE_FIX[this.mood], ...ACTIVITY[this.activity] };
    const now = this.t;
    if (now < this.surpriseUntil) Object.assign(T, { open: MOODS.surprised.open, happy: 0, browAng: 0.1 });
    if (now < this.poke.happyUntil) Object.assign(T, { happy: 0.8 });
    if (now < this.poke.annoyedUntil) Object.assign(T, { browAng: -1, happy: 0, accent: MOODS.angry.accent });
    const idleFor = (performance.now() - this.lastActive) / 1000;
    if (this.activity === "idle" && idleFor > 120) Object.assign(T, { open: 0.45, power: 0.6 });
    return T;
  }

  update(dt) {
    const T = this.targets();
    const k = 1 - Math.exp(-dt * 6);
    for (const key of ["open", "happy", "browAng", "blush", "power", "speed"]) this.p[key] = lerp(this.p[key], T[key] ?? 0, k);
    for (let i = 0; i < 3; i++) this.accent[i] = lerp(this.accent[i], T.accent[i], 1 - Math.exp(-dt * 4));
    this.mouth = lerp(this.mouth, this.mouthIn, 1 - Math.exp(-dt * 18));
    this.input = lerp(this.input, this.inputIn, 1 - Math.exp(-dt * 12));

    // gesto en curso (traducido a ojos y luz)
    const cur = this.gestures[0];
    this.g = NO_GESTURE;
    if (cur) {
      const g = GESTURES[cur.name];
      if (!cur.started) { cur.started = true; g.start?.(this); }
      cur.p += dt / g.dur;
      if (cur.p >= 1) this.gestures.shift();
      else this.g = { ...NO_GESTURE, ...g.f(cur.p), w: env(cur.p, 0.14, 0.2) };
    }

    // mirada
    const gz = this.gaze, act = this.activity;
    if (act === "thinking") { gz.tx = -0.6; gz.ty = -0.6; }
    else if (act === "working" || this.monitorOn) { gz.tx = 0.7; gz.ty = 0.25; }
    else if (act === "listening" || act === "speaking") { gz.tx *= 0.9; gz.ty *= 0.9; }
    else if (this.t > gz.next) {
      gz.tx = Math.random() < 0.4 ? 0 : rand(-0.6, 0.6);
      gz.ty = rand(-0.25, 0.25);
      gz.next = this.t + rand(2, 5);
    }
    const kg = 1 - Math.exp(-dt * 10);
    gz.x = lerp(gz.x, clamp(gz.tx + (this.g.gazeX || 0), -1, 1), kg);
    gz.y = lerp(gz.y, clamp(gz.ty + (this.g.gazeY || 0), -1, 1), kg);

    // parpadeo
    const b = this.blink;
    if (b.phase >= 0) {
      b.phase += dt / 0.16;
      if (b.phase >= 1) { b.phase = -1; b.next = this.t + (Math.random() < 0.15 ? 0.25 : rand(2.5, 6)); }
    } else if (this.t > b.next && act !== "sleeping" && !this.reduced) b.phase = 0;

    // rebote al tocarla
    // de a pasos cortos: con cuadros lentos (hasta 0,2 s), de un solo salto el resorte se descontrola
    for (let n = Math.ceil(dt / 0.02), d = dt / n; n > 0; n--) {
      this.poke.vel += (-this.poke.amt * 90 - this.poke.vel * 10) * d;
      this.poke.amt += this.poke.vel * d;
    }
  }

  /* ---------- dibujo ---------- */

  resize() {
    const r = this.container.getBoundingClientRect();
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    this.W = r.width;
    this.H = r.height;
    this.dpr = dpr;
    this.cv.width = this.off.width = Math.max(1, Math.round(r.width * dpr));
    this.cv.height = this.off.height = Math.max(1, Math.round(r.height * dpr));
  }

  color(a = 1, boost = 0) {
    const [r, g, b] = this.accent.map((c) => Math.round(lerp(c, 255, boost)));
    return `rgba(${r},${g},${b},${a})`;
  }

  draw() {
    const { ctx, W, H } = this;
    if (!W || !H) return;
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    const g = this.g || NO_GESTURE;
    const u = Math.min(W / 9, H / 5.2, 64);              // unidad de tamaño
    const cx = W / 2 + (g.headDx || 0) * u * 0.12 + (g.dx || 0) * u * 0.1;
    const cy = H * 0.5 + (g.headDy || 0) * u * 0.08 + (g.dy || 0) * u * 0.1 - this.poke.amt * u * 0.15;
    const rot = ((g.headRot || 0) * Math.PI) / 180 * 0.6;
    this.frame = { cx, cy, rot };
    ctx.save();
    ctx.translate(cx, cy);
    ctx.rotate(rot);
    const s = this.style;
    if (s === "core") this.drawCore(u);
    else if (s === "wave") this.drawWave(0, 0, Math.min(W * 0.8, u * 9), u * 1.4, 1);
    else {
      const withWave = s === "eyes-wave";
      this.drawEyes(withWave ? -u * 0.45 : 0, u);
      if (withWave) this.drawWave(0, u * 1.55, u * 4.2, u * 0.7, 0.8);
    }
    this.drawRing(u);
    if (g.saber) this.drawSaber(u, g.saber);
    if (this.activity === "sleeping") this.drawZzz(u);
    ctx.restore();
  }

  /** Respiración: brillo que sube y baja despacio. */
  breath() {
    return 0.5 + 0.5 * Math.sin(this.t * 1.4 * (this.p.speed || 1));
  }

  drawEyes(y0, u) {
    const { ctx, octx } = this;
    const p = this.p, g = this.g || NO_GESTURE;
    const blink = this.blink.phase >= 0 ? Math.sin(Math.PI * this.blink.phase) : 0;
    const open = clamp((p.open + (g.open ? g.open - 1 : 0)) * (1 - blink), 0, 1.3);
    const happy = clamp(p.happy + (g.happy || 0) + (g.smile > 0.5 ? 0.2 : 0), 0, 1);
    const glow = clamp(p.power * (0.75 + 0.15 * this.breath()) + this.mouth * 0.6, 0.15, 1.6);
    const ew = u * (1.2 + 0.12 * Math.max(0, p.open - 1));   // redonditos: apenas más altos que anchos
    const ehFull = u * 1.42;
    const gx = this.gaze.x * u * 0.55, gy = this.gaze.y * u * 0.35;

    // 1) forma de los ojos, sin brillo, en el lienzo aparte (misma posición y giro)
    const { cx, cy, rot } = this.frame;
    octx.setTransform(1, 0, 0, 1, 0, 0);
    octx.clearRect(0, 0, this.off.width, this.off.height);
    octx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    octx.translate(cx, cy);
    octx.rotate(rot);
    for (const side of [-1, 1]) {
      const wink = side === 1 ? (g.wink || 0) : 0;
      const eh = Math.max(u * 0.12, ehFull * open * (1 - wink));
      const x = side * u * 1.45 + gx, y = y0 + gy;
      octx.globalCompositeOperation = "source-over";
      octx.fillStyle = this.color(1, 0.25);
      octx.beginPath();
      octx.ellipse(x, y, ew / 2, eh / 2, 0, 0, TAU);
      octx.fill();
      if (eh < u * 0.3) continue;
      octx.globalCompositeOperation = "destination-out";
      // contenta: se borra desde abajo y queda un arco "^"
      if (happy > 0.05) {
        const top = y - eh / 2 + lerp(eh * 1.02, ew * 0.34, happy);
        const ry = eh * 0.85;
        octx.beginPath();
        octx.ellipse(x, top + ry, ew * 0.58, ry, 0, 0, TAU);
        octx.fill();
      }
      // párpado inclinado: enojo (baja hacia adentro) o tristeza (baja hacia afuera)
      const ang = p.browAng;
      if (Math.abs(ang) > 0.08) {
        const depth = eh * 0.42 * Math.min(1, Math.abs(ang));
        const inner = ang < 0 ? depth : 0, outer = ang > 0 ? depth : 0;
        const xi = x - side * ew * 0.6, xo = x + side * ew * 0.6, top = y - eh / 2;
        octx.beginPath();
        octx.moveTo(xi, top - u);
        octx.lineTo(xi, top + inner);
        octx.lineTo(xo, top + outer);
        octx.lineTo(xo, top - u);
        octx.closePath();
        octx.fill();
      }
    }
    octx.globalCompositeOperation = "source-over";

    // 2) copiar con brillo
    ctx.save();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.globalAlpha = clamp(glow, 0, 1);
    ctx.shadowColor = this.color(0.9);
    ctx.shadowBlur = u * 0.5 * glow * this.dpr;
    ctx.drawImage(this.off, 0, 0);
    ctx.restore();

    // rubor (cariño, timidez)
    const blush = clamp(p.blush + (g.blush || 0), 0, 1);
    if (blush > 0.45) {
      ctx.fillStyle = `rgba(255, 110, 180, ${(blush - 0.45) * 0.7})`;
      for (const side of [-1, 1]) {
        ctx.beginPath();
        ctx.ellipse(side * u * 1.95 + gx * 0.5, y0 + u * 1.0, u * 0.42, u * 0.16, 0, 0, TAU);
        ctx.fill();
      }
    }
  }

  /** Onda: la voz del agente principal (fuerte), lo que escucha (suave) o una luz que recorre la línea al pensar. */
  drawWave(x0, y0, w, amp, strength) {
    const { ctx } = this;
    const act = this.activity, t = this.t;
    const speak = this.mouth, hear = act === "listening" || this.input > 0.02 ? this.input : 0;
    const level = clamp(Math.max(speak, hear * 0.7), 0, 1);
    const alpha = clamp((0.35 + 0.15 * this.breath()) * this.p.power + level * 0.9, 0.12, 1) * strength;
    const n = 72;
    ctx.save();
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    const path = () => {
      ctx.beginPath();
      for (let i = 0; i <= n; i++) {
        const f = i / n;
        const env2 = Math.sin(Math.PI * f) ** 1.5;
        const wv = Math.sin(f * 9 + t * 7.5) * 0.55 + Math.sin(f * 17 - t * 11) * 0.3 + Math.sin(f * 4.5 + t * 3.2) * 0.35;
        const y = y0 + wv * env2 * amp * level;
        const x = x0 - w / 2 + f * w;
        if (i) ctx.lineTo(x, y); else ctx.moveTo(x, y);
      }
    };
    path();
    ctx.strokeStyle = this.color(alpha * 0.35);
    ctx.lineWidth = Math.max(3, amp * 0.22);
    ctx.stroke();
    path();
    ctx.strokeStyle = this.color(alpha, 0.35);
    ctx.lineWidth = Math.max(1.5, amp * 0.07);
    ctx.stroke();
    if (act === "thinking" || act === "working") {   // luz que va y viene
      const f = 0.5 + 0.5 * Math.sin(t * (act === "working" ? 3.4 : 2.2));
      const x = x0 - w / 2 + f * w;
      const grd = ctx.createRadialGradient(x, y0, 0, x, y0, amp * 0.6);
      grd.addColorStop(0, this.color(0.95, 0.6));
      grd.addColorStop(1, this.color(0));
      ctx.fillStyle = grd;
      ctx.fillRect(x - amp, y0 - amp, amp * 2, amp * 2);
    }
    ctx.restore();
  }

  drawCore(u) {
    const { ctx } = this;
    const t = this.t, act = this.activity;
    const R = u * 1.5;
    const level = clamp(Math.max(this.mouth, this.input * 0.6), 0, 1);
    const r = R * (1 + 0.04 * this.breath() + 0.28 * this.mouth);
    const power = clamp(this.p.power * (0.8 + 0.2 * this.breath()) + level * 0.5, 0.15, 1.6);
    const grd = ctx.createRadialGradient(0, 0, 0, 0, 0, r * 2.2);
    grd.addColorStop(0, this.color(clamp(power, 0, 1), 0.75));
    grd.addColorStop(0.3, this.color(clamp(power * 0.9, 0, 1), 0.2));
    grd.addColorStop(0.45, this.color(clamp(power * 0.35, 0, 1)));
    grd.addColorStop(1, this.color(0));
    ctx.fillStyle = grd;
    ctx.beginPath();
    ctx.arc(0, 0, r * 2.2, 0, TAU);
    ctx.fill();
    ctx.lineWidth = Math.max(1.5, u * 0.06);
    if (act === "listening" || this.input > 0.02) {       // anillo que sigue tu voz
      ctx.strokeStyle = this.color(0.25 + this.input * 0.7);
      ctx.beginPath();
      ctx.arc(0, 0, R * (1.45 + this.input * 0.35), 0, TAU);
      ctx.stroke();
    }
    if (act === "thinking" || act === "working") {        // arco que gira
      const a0 = t * (act === "working" ? 4 : 2.4);
      ctx.strokeStyle = this.color(0.85, 0.3);
      ctx.beginPath();
      ctx.arc(0, 0, R * 1.5, a0, a0 + Math.PI * 0.6);
      ctx.stroke();
    }
  }

  /** Anillo de luz breve: cambio de ánimo, toque, gesto. */
  drawRing(u) {
    const k = (this.t - this.ringAt) / 1.1;
    if (k < 0 || k > 1 || this.reduced) return;
    const { ctx } = this;
    ctx.strokeStyle = this.color((1 - k) * 0.6, 0.3);
    ctx.lineWidth = Math.max(1, u * 0.05);
    ctx.beginPath();
    ctx.arc(0, 0, u * (1.6 + k * 2.4), 0, TAU);
    ctx.stroke();
  }

  /** Sable de luz: se enciende al costado, da dos cortes y se apaga. */
  drawSaber(u, p) {
    const { ctx } = this;
    const step = (a, b) => { const x = clamp((p - a) / (b - a), 0, 1); return x * x * (3 - 2 * x); };
    const len = u * 3.1 * step(0.08, 0.2) * (1 - step(0.86, 0.95));
    if (len < 1) return;
    const angle = 0.25 + 0.5 * step(0.24, 0.36) - 2.3 * step(0.38, 0.5) + 2.6 * step(0.6, 0.72) - 0.8 * step(0.74, 0.84);
    ctx.save();
    ctx.translate(u * 2.1 * (1 - 0.9 * step(0.38, 0.5) + 0.9 * step(0.6, 0.72)), u * 1.7);
    ctx.rotate(angle);
    ctx.lineCap = "round";
    for (const [w, c] of [[0.5, this.color(0.22)], [0.28, this.color(0.6)], [0.13, "#fff"]]) {
      ctx.strokeStyle = c;
      ctx.lineWidth = u * w;
      ctx.beginPath(); ctx.moveTo(0, 0); ctx.lineTo(0, -len); ctx.stroke();
    }
    ctx.restore();
  }

  drawZzz(u) {
    const { ctx } = this;
    ctx.fillStyle = this.color(1);
    for (let i = 0; i < 3; i++) {
      const ph = (this.t * 0.45 + i * 0.33) % 1;
      ctx.globalAlpha = Math.sin(Math.PI * ph) * 0.8;
      ctx.font = `700 ${Math.round(u * (0.3 + i * 0.1))}px monospace`;
      ctx.fillText(i === 2 ? "Z" : "z", u * (2.4 + i * 0.3 + ph * 0.2), -u * (0.8 + i * 0.45 + ph * 0.3));
    }
    ctx.globalAlpha = 1;
  }
}
