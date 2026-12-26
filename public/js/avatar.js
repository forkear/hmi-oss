/* ============================================================
   Avatar del agente principal — retrato fotográfico animado con WebGL.
   La foto (public/img/avatar-android.jpg) se deforma en tiempo real en un shader:
   parpadeo (el párpado de la propia foto baja sobre el ojo), mirada (el iris se corre),
   boca que se abre con la voz (baja el labio inferior y aparece el interior), cejas y
   comisuras según el ánimo, cabeza que se inclina, núcleos que brillan y cambian de color
   con el ánimo, visor de datos al trabajar, escaneo y falla de señal.
   Sin WebGL usa el avatar vectorial (avatar-svg.js). Misma API pública en ambos.
   Coordenadas de los puntos de la cara: píxeles de la imagen ORIGINAL (417 × 626).
   ============================================================ */

import { T as translate } from "./i18n.js";
import { Avatar as SvgAvatar, MOODS, ACTIVITY, GESTURES, IDLE_GESTURES, NO_GESTURE, Particles, env } from "./avatar-svg.js";
import { LiteAvatar, LITE_STYLES } from "./avatar-lite.js";

const IMG = { src: "/img/avatar-android.jpg", w: 417, h: 626 };

/* Puntos de referencia medidos sobre la foto. */
const FACE = {
  eyeL: [180, 261, 129, 250], eyeLh: [14, 10.5],     // lagrimal x,y · rabillo x,y · alto párpado sup., inf.
  eyeR: [232, 261, 286, 251], eyeRh: [13.5, 10.5],
  mouth: [171, 243, 350.5],                       // comisura izq. x, comisura der. x, línea de los labios y
  pivot: [207, 420],                              // giro de la cabeza (cuello)
  coreHead: [207.5, 169, 26], coreNeck: [208.7, 468, 20], coreChest: [207, 556, 22],
};

const lerp = (a, b, t) => a + (b - a) * t;
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const rand = (a, b) => a + Math.random() * (b - a);

const VERT = `
attribute vec2 aPos;
void main() { gl_Position = vec4(aPos, 0.0, 1.0); }`;

const FRAG = `
precision highp float;
uniform sampler2D uTex;
uniform vec2 uImg, uTexel, uRes;
uniform vec3 uView;                 // centro (px imagen) y escala (px pantalla por px imagen)
uniform vec3 uHead;                 // dx, dy, ángulo
uniform vec2 uBlink, uGaze, uBrow;  // cierre izq/der · mirada · cejas (alto, ángulo)
uniform float uRound, uWide, uTeeth;
uniform float uOpen, uSmile, uKiss, uBlush, uGlow, uPower, uVisor, uScan, uGlitch, uTime, uDim;
uniform vec3 uAccent;
uniform vec4 uEyeL, uEyeR;
uniform vec2 uEyeLh, uEyeRh;
uniform vec3 uMouth;
uniform vec2 uPivot;
uniform vec3 uCoreA, uCoreB, uCoreC;

float hash(float n) { return fract(sin(n) * 43758.5453); }
float gauss(vec2 d, vec2 r) { vec2 q = d / r; return exp(-dot(q, q)); }

// forma del ojo en x: (párpado sup., párpado inf., t en -1..1)
vec3 eyeShape(float x, vec4 c, vec2 h) {
  float cx = 0.5 * (c.x + c.z), hw = abs(c.x - c.z) * 0.5;
  float t = (x - cx) / hw;
  float k = clamp((x - c.z) / (c.x - c.z), 0.0, 1.0);
  float yc = mix(c.w, c.y, k);
  float f = max(0.0, 1.0 - t * t);
  return vec3(yc - h.x * f, yc + h.y * f, t);
}

// parpadeo + mirada: devuelve el punto de la foto a muestrear
vec2 eyeWarp(vec2 p, vec4 c, vec2 h, float b) {
  vec3 s = eyeShape(p.x, c, h);
  if (abs(s.z) > 1.08) return p;
  float edge = smoothstep(1.08, 0.8, abs(s.z));
  float top = s.x, bot = s.y;
  float band = 9.0, y0 = top - band;
  float lid = mix(top, bot + 3.5, b);                   // borde del párpado
  if (b > 0.002 && p.y > y0 && p.y < lid) {
    float srcY = y0 + (p.y - y0) * band / max(lid - y0, band);
    return vec2(p.x, mix(p.y, srcY, edge));
  }
  if (p.y >= lid && p.y < bot) {                        // dentro del ojo: el iris sigue la mirada
    float m = smoothstep(0.0, 3.0, p.y - top) * smoothstep(0.0, 3.0, bot - p.y) * edge;
    return p - vec2(uGaze.x * 2.6, uGaze.y * 1.2) * m;
  }
  return p;
}

void main() {
  vec2 frag = vec2(gl_FragCoord.x, uRes.y - gl_FragCoord.y);
  vec2 q = uView.xy + (frag - 0.5 * uRes) / uView.z;    // punto en la imagen (pantalla)

  // falla de señal: franjas horizontales desplazadas
  if (uGlitch > 0.0) {
    float sl = floor(q.y / 7.0);
    float h = hash(sl * 13.1 + floor(uTime * 24.0));
    if (h > 0.72) q.x += (hash(sl + floor(uTime * 31.0)) - 0.5) * 22.0 * uGlitch;
  }

  // cabeza: giro y desplazamiento, sólo arriba del cuello
  float w = smoothstep(450.0, 385.0, q.y);
  vec2 p = q - uHead.xy * w;
  float a = -uHead.z * w;
  vec2 d0 = p - uPivot;
  p = uPivot + vec2(cos(a) * d0.x - sin(a) * d0.y, sin(a) * d0.x + cos(a) * d0.y);

  // cejas: suben/bajan; el extremo interno marca enojo o tristeza
  for (int i = 0; i < 2; i++) {
    float side = i == 0 ? -1.0 : 1.0;
    vec2 bc = i == 0 ? vec2(153.0, 228.0) : vec2(259.0, 228.0);
    float innerX = i == 0 ? 186.0 : 226.0;
    float g = gauss(p - bc, vec2(42.0, 15.0));
    float inner = clamp(1.0 - abs(p.x - innerX) / 60.0, 0.0, 1.0);
    p.y += (uBrow.x * 5.0 + uBrow.y * 4.0 * inner) * g;
  }

  // comisuras: sonrisa (arriba y afuera), tristeza (abajo), beso (adentro)
  vec2 cl = vec2(uMouth.x, uMouth.z), cr = vec2(uMouth.y, uMouth.z);
  float gl = gauss(p - cl, vec2(13.0, 10.0)), gr = gauss(p - cr, vec2(13.0, 10.0));
  p.y += uSmile * 3.2 * (gl + gr);
  p.x += (uSmile * 1.6 + uWide * 3.0 - uKiss * 5.0 - uRound * 4.5) * (gl - gr);   // + afuera, − adentro

  // boca abierta: sube un poco el labio superior, baja el inferior y el mentón
  float mcx = 0.5 * (uMouth.x + uMouth.y), mhw = 0.5 * (uMouth.y - uMouth.x);
  float mt = (p.x - mcx) / (mhw * (1.0 - 0.3 * uRound + 0.06 * uWide));
  float lip = uMouth.z + 0.8 * max(0.0, 1.0 - mt * mt);
  float G = uOpen * 15.0 * (1.0 - 0.3 * uWide) * pow(max(0.0, 1.0 - mt * mt), mix(1.0, 0.8, uRound));
  G = max(G, uTeeth * 2.6 * max(0.0, 1.0 - mt * mt * 1.4));          // S/CH: apenas abierta, dientes a la vista
  float U = 0.28 * G, Dn = 0.72 * G;
  float inside = 0.0, tm = 0.0;
  if (G > 0.05) {
    if (p.y < lip - U) { float dd = lip - p.y; p.y += U * exp(-dd * dd / 160.0); }
    else if (p.y > lip + Dn) { float dd = p.y - lip; p.y -= Dn * exp(-dd * dd / 2600.0); }
    else { inside = 1.0; tm = (p.y - (lip - U)) / max(U + Dn, 0.001); }
  }

  // ojos
  p = eyeWarp(p, uEyeL, uEyeLh, uBlink.x);
  p = eyeWarp(p, uEyeR, uEyeRh, uBlink.y);

  // muestra con un poco de nitidez
  vec2 uv = p / uImg;
  vec3 c = texture2D(uTex, uv).rgb * 1.6
         - 0.15 * (texture2D(uTex, uv + vec2(uTexel.x, 0.0)).rgb + texture2D(uTex, uv - vec2(uTexel.x, 0.0)).rgb
                 + texture2D(uTex, uv + vec2(0.0, uTexel.y)).rgb + texture2D(uTex, uv - vec2(0.0, uTexel.y)).rgb);
  if (uGlitch > 0.0) {
    c.r = mix(c.r, texture2D(uTex, uv + vec2(uTexel.x * 5.0 * uGlitch, 0.0)).r, 0.8);
    c.b = mix(c.b, texture2D(uTex, uv - vec2(uTexel.x * 5.0 * uGlitch, 0.0)).b, 0.8);
  }

  // interior de la boca
  if (inside > 0.0) {
    // fondo oscuro, lengua abajo, dientes de arriba (y de abajo en S/CH) con sombra
    vec3 mouthCol = vec3(0.07, 0.015, 0.025) + vec3(0.12, 0.03, 0.04) * (1.0 - abs(mt));
    mouthCol = mix(mouthCol, vec3(0.42, 0.14, 0.17), smoothstep(0.55, 1.0, tm) * smoothstep(7.0, 13.0, G) * 0.7);
    float tUp = smoothstep(0.26, 0.12, tm) * smoothstep(5.0, 9.0, G);
    float tSib = uTeeth * max(smoothstep(0.5, 0.25, tm), smoothstep(0.62, 0.85, tm));
    float teeth = max(tUp, tSib) * smoothstep(0.78, 0.35, abs(mt));
    vec3 teethCol = vec3(0.80, 0.76, 0.74) * (0.7 + 0.3 * smoothstep(0.0, 0.2, tm)) * (1.0 - 0.35 * abs(mt));
    mouthCol = mix(mouthCol, teethCol, teeth * 0.9);
    float e = min(tm, 1.0 - tm) * (U + Dn);
    c = mix(c, mouthCol, smoothstep(0.0, 1.8, e));
  }

  // color del ánimo en los núcleos y el iris (sólo lo que es azul en la foto)
  float lum = dot(c, vec3(0.3, 0.59, 0.11));
  vec3 sL = eyeShape(p.x, uEyeL, uEyeLh), sR = eyeShape(p.x, uEyeR, uEyeRh);
  float eyeMask = max(step(abs(sL.z), 1.0) * step(sL.x, p.y) * step(p.y, sL.y),
                      step(abs(sR.z), 1.0) * step(sR.x, p.y) * step(p.y, sR.y));
  float coreMask = max(max(gauss(p - uCoreA.xy, vec2(uCoreA.z * 1.3)), gauss(p - uCoreB.xy, vec2(uCoreB.z * 1.3))),
                       gauss(p - uCoreC.xy, vec2(uCoreC.z * 1.3)));
  float blueEye = clamp((c.b - max(c.r, c.g)) * 8.0 - 0.1, 0.0, 1.0) * (1.0 - smoothstep(0.55, 0.8, lum));
  float blueCore = clamp((c.b - c.r) * 2.5, 0.0, 1.0);
  float tintM = max(eyeMask * blueEye, smoothstep(0.15, 0.5, coreMask) * blueCore);
  vec3 tinted = uAccent * (lum * 1.7 + 0.05);
  tinted = mix(tinted, vec3(1.0), smoothstep(0.78, 0.98, lum));
  c = mix(c, tinted, tintM);

  // brillo de los núcleos
  float glow = gauss(p - uCoreA.xy, vec2(uCoreA.z)) + gauss(p - uCoreB.xy, vec2(uCoreB.z)) + 0.8 * gauss(p - uCoreC.xy, vec2(uCoreC.z));
  c += uAccent * glow * uGlow * 0.55;

  // rubor
  float bl = gauss(p - vec2(163.0, 296.0), vec2(24.0, 14.0)) + gauss(p - vec2(252.0, 296.0), vec2(24.0, 14.0));
  c = mix(c, c * vec3(1.06, 0.86, 0.9) + vec3(0.06, 0.0, 0.02), clamp(uBlush * bl * 0.6, 0.0, 1.0));

  // visor de datos
  if (uVisor > 0.01) {
    float vt = 230.0 + pow((q.x - 207.0) / 100.0, 2.0) * 14.0;
    float vy = q.y - vt;
    if (q.x > 112.0 && q.x < 302.0 && vy > 0.0 && vy < 44.0) {
      float row = floor(vy / 4.0);
      float dir = mod(row, 2.0) < 1.0 ? 1.0 : -1.0;
      float cell = floor((q.x + uTime * 55.0 * dir) / 7.0);
      float bar = step(0.45, hash(row * 7.3 + cell)) * step(fract(vy / 4.0), 0.42);
      float edgeV = smoothstep(0.0, 1.5, vy) * smoothstep(44.0, 42.0, vy) * smoothstep(112.0, 124.0, q.x) * smoothstep(302.0, 290.0, q.x);
      c = mix(c, c * 0.8 + uAccent * 0.16, uVisor * edgeV);
      c += uAccent * bar * 0.4 * uVisor * edgeV;
      c += uAccent * (exp(-vy * vy / 1.5) + 0.6 * exp(-(44.0 - vy) * (44.0 - vy) / 1.5)) * uVisor;
    }
  }

  // escaneo
  if (uScan > 0.0 && uScan < 1.0) {
    float ys = 120.0 + uScan * 300.0;
    float dy = q.y - ys;
    float m = smoothstep(105.0, 125.0, q.x) * smoothstep(310.0, 290.0, q.x);
    c += uAccent * m * (exp(-dy * dy / 6.0) * 0.9 + (dy < 0.0 ? exp(dy / 26.0) * 0.14 : 0.0));
  }

  // fondo de la foto hacia negro y bordes difuminados (se funde con el escenario)
  vec2 rc = (q - vec2(207.0, 330.0)) / vec2(230.0, 360.0);
  c *= mix(1.0, 0.22, smoothstep(0.62, 1.12, length(rc)));
  c *= mix(1.0, 0.72, uDim) * (0.82 + 0.18 * uPower);
  float ax = smoothstep(0.0, 46.0, q.x) * smoothstep(uImg.x, uImg.x - 46.0, q.x);
  float ay = smoothstep(0.0, 24.0, q.y) * smoothstep(uImg.y, uImg.y - 120.0, q.y);
  float alpha = ax * ay;
  gl_FragColor = vec4(clamp(c, 0.0, 1.0) * alpha, alpha);
}`;

function webglContext(canvas) {
  const opts = { premultipliedAlpha: true, alpha: true, antialias: false, powerPreference: "low-power" };
  return canvas.getContext("webgl2", opts) || canvas.getContext("webgl", opts);
}

class PhotoAvatar {
  constructor(container, canvas) {
    this.container = container;
    this.cv = document.createElement("canvas");
    this.cv.className = "av-gl";
    this.cv.setAttribute("role", "img");
    this.cv.setAttribute("aria-label", translate("Avatar del agente"));
    container.appendChild(this.cv);
    this.gl = webglContext(this.cv);
    this.particles = new Particles(canvas);
    this.initGL();

    this.mood = "neutral";
    this.activity = "idle";
    this.p = { ...MOODS.neutral, ...MOOD_FIX.neutral };
    this.accent = [...this.p.accent];
    this.t = 0;
    this.gaze = { x: 0, y: 0, tx: 0, ty: 0, until: 0 };
    this.pointer = null;
    this.blink = { next: 2, phase: -1 };
    this.mouthLevel = 0;
    this.inputLevel = 0;
    this.mouthOpen = 0;
    this.poke = { amt: 0, vel: 0, happyUntil: -1, blushUntil: -1, annoyedUntil: -1, count: 0, last: -9 };
    this.hair = { a: 0, v: 0 };          // los gestos lo usan; acá no hay pelo animado aparte
    this.pingAt = -9;
    this.glitchUntil = 0;
    this.surpriseUntil = -1;
    this.gestures = [];
    this.lastActive = performance.now();
    this.drowsy = false;
    this.visorOn = 0;
    this.compact = 0;
    this.compactTarget = 0;
    this.headX = 0;
    this.reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;

    this.bindInput();
    this._last = performance.now();
    this._loop = this._loop.bind(this);
    this._raf = requestAnimationFrame(this._loop);
    this.ro = new ResizeObserver(() => { this.particles.resize(); this.resize(); });
    this.ro.observe(container);
    this.ro.observe(canvas);
    this.resize();
  }

  /** Apagar del todo (al pasar a un estilo de ahorro): loop, eventos y memoria de video. */
  destroy() {
    this.dead = true;
    cancelAnimationFrame(this._raf);
    this.ro.disconnect();
    window.removeEventListener("pointermove", this._onMove);
    window.removeEventListener("pointerdown", this._onMove);
    this.gl?.getExtension("WEBGL_lose_context")?.loseContext();
    this.cv.remove();
    this.particles.ctx?.clearRect(0, 0, this.particles.canvas.width, this.particles.canvas.height);
  }

  initGL() {
    const gl = this.gl;
    const sh = (type, src) => {
      const s = gl.createShader(type);
      gl.shaderSource(s, src);
      gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
      return s;
    };
    const prog = gl.createProgram();
    gl.attachShader(prog, sh(gl.VERTEX_SHADER, VERT));
    gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, FRAG));
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(prog));
    gl.useProgram(prog);
    this.prog = prog;
    const buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    const loc = gl.getAttribLocation(prog, "aPos");
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
    this.u = {};
    for (const n of ["uTex", "uImg", "uTexel", "uRes", "uView", "uHead", "uBlink", "uGaze", "uBrow", "uOpen", "uSmile", "uKiss", "uBlush",
      "uGlow", "uPower", "uRound", "uWide", "uTeeth", "uVisor", "uScan", "uGlitch", "uTime", "uDim", "uAccent", "uEyeL", "uEyeR", "uEyeLh", "uEyeRh", "uMouth", "uPivot",
      "uCoreA", "uCoreB", "uCoreC"]) this.u[n] = gl.getUniformLocation(prog, n);
    gl.uniform2f(this.u.uImg, IMG.w, IMG.h);
    gl.uniform4fv(this.u.uEyeL, FACE.eyeL);
    gl.uniform4fv(this.u.uEyeR, FACE.eyeR);
    gl.uniform2fv(this.u.uEyeLh, FACE.eyeLh);
    gl.uniform2fv(this.u.uEyeRh, FACE.eyeRh);
    gl.uniform3fv(this.u.uMouth, FACE.mouth);
    gl.uniform2fv(this.u.uPivot, FACE.pivot);
    gl.uniform3fv(this.u.uCoreA, FACE.coreHead);
    gl.uniform3fv(this.u.uCoreB, FACE.coreNeck);
    gl.uniform3fv(this.u.uCoreC, FACE.coreChest);
    gl.uniform1i(this.u.uTex, 0);

    this.ready = false;
    const img = new Image();
    img.onload = () => {
      const tex = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB, gl.RGB, gl.UNSIGNED_BYTE, img);
      const gl2 = typeof WebGL2RenderingContext !== "undefined" && gl instanceof WebGL2RenderingContext;
      if (gl2) gl.generateMipmap(gl.TEXTURE_2D);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl2 ? gl.LINEAR_MIPMAP_LINEAR : gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      gl.uniform2f(this.u.uTexel, 1 / img.naturalWidth, 1 / img.naturalHeight);
      this.ready = true;
    };
    img.src = IMG.src;
  }

  resize() {
    const r = this.container.getBoundingClientRect();
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    this.cssW = r.width;
    this.cssH = r.height;
    this.cv.width = Math.max(1, Math.round(r.width * dpr));
    this.cv.height = Math.max(1, Math.round(r.height * dpr));
    this.dpr = dpr;
  }

  /** Vista: escala y centro en la foto (retrato completo ↔ primer plano de los ojos). */
  view() {
    const W = this.cssW || 1, H = this.cssH || 1;
    const sFull = Math.min(W / (IMG.w * 0.98), H / (IMG.h * 0.9));
    const full = { x: IMG.w / 2, y: IMG.h * 0.47, s: sFull };
    const close = { x: 207, y: 262, s: Math.max(H / 120, W / IMG.w) };
    const k = this.compact;
    return { x: lerp(full.x, close.x, k), y: lerp(full.y, close.y, k), s: lerp(full.s, close.s, k) };
  }

  /** Punto de la foto → px CSS en el contenedor. */
  toScreen(x, y) {
    const v = this.view();
    return { x: (x - v.x) * v.s + this.cssW / 2, y: (y - v.y) * v.s + this.cssH / 2 };
  }

  /* ---------- API (igual que el avatar vectorial) ---------- */

  setMood(mood) {
    if (!MOODS[mood] || mood === this.mood) return;
    this.mood = mood;
    this.wake();
    this.glitch(0.14);
    if (mood === "surprised") this.surpriseUntil = this.t + 2.4;
    if (mood === "joy") this.burst("sparkle", 8);
    if (mood === "love") this.burst("heart", 5);
    if (mood === "angry") this.burst("petal", 10);
    if (mood === "sad") this.burst("sad", 8);
  }

  setActivity(activity) {
    if (!ACTIVITY[activity] || activity === this.activity) return;
    this.activity = activity;
    if (activity !== "sleeping") this.wake();
  }

  play(name) {
    const g = GESTURES[name];
    if (!g) return false;
    this.wake();
    if (this.gestures.length >= 4) this.gestures.splice(1, 1);
    this.gestures.push({ name, p: 0, started: false });
    return true;
  }

  static get gestureNames() { return Object.keys(GESTURES); }

  gesture(dt) {
    const cur = this.gestures[0];
    if (!cur) return NO_GESTURE;
    const g = GESTURES[cur.name];
    if (!cur.started) { cur.started = true; g.start?.(this); }
    cur.p += dt / g.dur;
    if (cur.p >= 1) { this.gestures.shift(); return NO_GESTURE; }
    return { ...NO_GESTURE, ...g.f(cur.p), w: env(cur.p, 0.14, 0.2) };
  }

  setMonitor(on) { this.monitorOn = !!on; }
  setMouthLevel(v) { this.mouthLevel = v; }
  /** Forma de la boca mientras habla ({open, wide, round, teeth}) o null. */
  setMouthShape(s) { this.shapeIn = s; }
  setInputLevel(v) { this.inputLevel = v; }
  setCompact(on) { this.compactTarget = on ? 1 : 0; }
  wake() { this.lastActive = performance.now(); this.drowsy = false; }
  burst(type, n) { this.particles.spawn(type, this.box(), n, this.accent.map(Math.round)); }
  ping() { this.pingAt = this.t; }
  glitch(sec = 0.3) { if (!this.reduced) this.glitchUntil = Math.max(this.glitchUntil, this.t + sec); }

  box() {
    const a = this.toScreen(110, 120), b = this.toScreen(305, 520);
    const r = this.cv.getBoundingClientRect(), c = this.particles.canvas.getBoundingClientRect();
    return { x: a.x + r.left - c.left, y: a.y + r.top - c.top, w: b.x - a.x, h: b.y - a.y };
  }

  bindInput() {
    const onMove = (e) => {
      const r = this.cv.getBoundingClientRect();
      const eye = this.toScreen(207, 256);
      this.pointer = {
        x: clamp((e.clientX - r.left - eye.x) / (r.width * 0.5), -1, 1),
        y: clamp((e.clientY - r.top - eye.y) / (r.height * 0.5), -1, 1),
        at: this.t,
      };
    };
    this._onMove = onMove;
    window.addEventListener("pointermove", onMove, { passive: true });
    window.addEventListener("pointerdown", onMove, { passive: true });
    let stroke = 0;
    this.cv.addEventListener("pointerdown", () => { stroke = 0; this.onPoke(); });
    this.cv.addEventListener("pointermove", (e) => {
      if (e.buttons || e.pointerType === "touch") {
        stroke += Math.abs(e.movementX || 0) + Math.abs(e.movementY || 0);
        if (stroke > 220) {
          stroke = 0;
          this.poke.happyUntil = this.t + 2.5;
          this.poke.blushUntil = this.t + 3;
          this.burst("heart", 2);
        }
      }
    });
  }

  onPoke() {
    const wasAsleep = this.activity === "sleeping" || this.drowsy;
    this.wake();
    this.poke.vel += 7;
    const now = this.t;
    this.poke.count = now - this.poke.last < 0.9 ? this.poke.count + 1 : 1;
    this.poke.last = now;
    if (wasAsleep) {
      this.surpriseUntil = now + 1.6;
      this.glitch(0.3);
    } else if (this.poke.count >= 6) {
      this.poke.annoyedUntil = now + 2.2;
      this.burst("petal", 6);
      this.glitch(0.4);
      this.poke.count = 0;
    } else {
      this.poke.happyUntil = now + 1.3;
      this.burst("sparkle", 3);
      this.ping();
    }
    this.onpoke?.();
  }

  /* ---------- animación ---------- */

  targets() {
    const t = { ...MOODS[this.mood], ...MOOD_FIX[this.mood], ...ACTIVITY[this.activity] };
    const now = this.t;
    const idleFor = (performance.now() - this.lastActive) / 1000;
    const act = this.activity;
    if (act === "idle" && idleFor > 120) this.drowsy = true;
    if (this.drowsy && act === "idle") Object.assign(t, { open: 0.5, brow: -0.15, drop: 5, headTilt: -4, speed: 0.6, power: 0.6 });
    if (now < this.surpriseUntil) Object.assign(t, MOODS.surprised, MOOD_FIX.surprised, { accent: t.accent });
    if (now < this.poke.happyUntil) Object.assign(t, { smile: 0.95 });
    if (now < this.poke.blushUntil) t.blush = Math.max(t.blush, 0.9);
    if (now < this.poke.annoyedUntil) Object.assign(t, { browAng: -0.8, smile: -0.3, accent: MOODS.angry.accent });
    if (act === "idle" && !this.drowsy && !this.gestures.length && !this.reduced && Math.random() < 1 / (60 * 45)) {
      const list = IDLE_GESTURES[this.mood] || [];
      if (list.length) this.play(list[Math.floor(Math.random() * list.length)]);
    }
    return t;
  }

  /** Sin cuadros mientras no se ve (modo zen): ahorra batería. */
  setPaused(on) {
    if (this.dead || this.paused === !!on) return;
    this.paused = !!on;
    if (!on) {
      this._last = performance.now();
      this._raf = requestAnimationFrame(this._loop);
    }
  }

  _loop(now) {
    if (this.dead) return;
    if (this.paused) { this._raf = 0; return; }
    this._raf = requestAnimationFrame(this._loop);
    const dt = Math.min(0.05, Math.max(0, (now - this._last) / 1000));   // el primer cuadro puede venir "antes"
    this._last = now;
    if (document.hidden) return;
    this.t += dt;
    this.update(dt);
    this.particles.step(dt);
    this.drawZzz();
  }

  update(dt) {
    const T = this.targets();
    const p = this.p;
    const k = 1 - Math.exp(-dt * 5);
    for (const key of ["smile", "mouth", "open", "happy", "brow", "browAng", "blush", "headTilt", "drop", "bob", "speed", "power"]) p[key] = lerp(p[key] ?? 0, T[key] ?? 0, k);
    for (let i = 0; i < 3; i++) this.accent[i] = lerp(this.accent[i], T.accent[i], 1 - Math.exp(-dt * 4));
    const g = this.gesture(dt);
    const time = this.t;
    const act = this.activity;

    // mirada
    const gz = this.gaze;
    if (this.pointer && time - this.pointer.at < 2.5) { gz.tx = this.pointer.x; gz.ty = this.pointer.y * 0.7; }
    else if (act === "thinking") { gz.tx = -0.6 + 0.15 * Math.sin(time * 0.7); gz.ty = -0.7; }
    else if (act === "working" || this.monitorOn) { gz.tx = 0.65 + 0.2 * Math.sin(time * 2.1); gz.ty = 0.3; }
    else if (time > gz.until) {
      const r = Math.random();
      gz.tx = r < 0.55 ? 0 : rand(-0.7, 0.7);
      gz.ty = r < 0.55 ? 0 : rand(-0.4, 0.3);
      gz.until = time + rand(1.5, 4.5);
    }
    if (g.gazeX !== null) gz.tx = g.gazeX;
    if (g.gazeY !== null) gz.ty = g.gazeY;
    const gk = 1 - Math.exp(-dt * 9);
    gz.x = lerp(gz.x, gz.tx, gk);
    gz.y = lerp(gz.y, gz.ty, gk);

    // parpadeo
    const b = this.blink;
    let blinkMul = 1;
    if (b.phase >= 0) {
      b.phase += dt / 0.17;
      blinkMul = b.phase < 0.5 ? 1 - b.phase * 2 : (b.phase - 0.5) * 2;
      if (b.phase >= 1) { b.phase = -1; b.next = time + rand(2.2, 5.5) * (Math.random() < 0.15 ? 0.15 : 1); }
    } else if (time > b.next && act !== "sleeping") b.phase = 0;
    blinkMul = clamp(blinkMul, 0, 1);
    const openEye = clamp(p.open * g.open * (1 - 0.22 * Math.max(p.happy, g.happy)), 0, 1.2);
    const base = clamp((0.94 - openEye) / 0.94, 0, 1);
    const close = 1 - (1 - base) * blinkMul;
    const closeL = clamp(close + g.wink * (1 - close), 0, 1);

    // cabeza: inclinación, vaivén, mirada, golpecito, gestos
    const sp = p.speed;
    const bob = Math.sin(time * 1.1 * sp) * p.bob;
    this.poke.vel += (-this.poke.amt * 60 - this.poke.vel * 9) * dt;
    this.poke.amt += this.poke.vel * dt;
    const rotDeg = p.headTilt * 0.35 + Math.sin(time * 0.7 * sp) * 0.8 + gz.x * 1.5 + g.headRot * 0.6 + g.rot * 0.5 + this.poke.amt * 1.2;
    const hx = gz.x * 1.6 + g.headDx * 0.8 + g.dx * 0.4;
    const hy = p.drop * 0.5 + bob * 0.5 + g.headDy * 0.8 + g.dy * 0.3 - this.poke.amt * 1.2 + gz.y * 1.2;

    // boca
    const smile = g.smile !== null ? lerp(p.smile, g.smile, g.w) : p.smile;
    const sIn = this.shapeIn;
    const speech = sIn ? sIn.open * 0.92 : clamp(this.mouthLevel * 1.1, 0, 1) * 0.9;
    const target = clamp(p.mouth + speech + g.mouthAdd, 0, 1);
    this.mouthOpen = lerp(this.mouthOpen, target, 1 - Math.exp(-dt * 22));
    const sk = 1 - Math.exp(-dt * 18), sh = this.shape || (this.shape = { wide: 0, round: 0, teeth: 0 });
    for (const key of ["wide", "round", "teeth"]) sh[key] = lerp(sh[key], sIn ? sIn[key] : 0, sk);

    // luces
    const pg = (time - this.pingAt) / 1.1;
    const ping = pg >= 0 && pg < 1 ? 1 - pg : 0;
    const power = clamp(p.power * (1 + 0.4 * g.haloBoost), 0.1, 1.6);
    const pulse = 0.5 + 0.5 * Math.sin(time * 2.2 * sp);
    const voice = act === "listening" ? this.inputLevel * 0.6 : this.mouthLevel;
    const glow = clamp((0.25 + 0.25 * pulse + 0.8 * voice + 0.8 * ping + 0.6 * g.eyeFlare) * power, 0, 1.6);
    this.visorOn = lerp(this.visorOn, act === "working" ? 1 : 0, 1 - Math.exp(-dt * 6));
    this.compact = lerp(this.compact, this.compactTarget, 1 - Math.exp(-dt * 6));

    if (!this.reduced && Math.random() < dt * (act === "working" ? 2.5 : 0.6) * power) this.burst("mote", 1);
    if (!this.ready || !this.cssW) return;

    const gl = this.gl, u = this.u;
    const v = this.view();
    gl.viewport(0, 0, this.cv.width, this.cv.height);
    gl.uniform2f(u.uRes, this.cv.width, this.cv.height);
    gl.uniform3f(u.uView, v.x, v.y, v.s * this.dpr);
    gl.uniform3f(u.uHead, hx, hy, (rotDeg * Math.PI) / 180);
    gl.uniform2f(u.uBlink, closeL, close);
    gl.uniform2f(u.uGaze, gz.x, gz.y);
    gl.uniform2f(u.uBrow, p.brow, p.browAng);
    gl.uniform1f(u.uOpen, this.mouthOpen);
    gl.uniform1f(u.uSmile, smile);
    gl.uniform1f(u.uKiss, g.kiss);
    gl.uniform1f(u.uRound, this.shape.round);
    gl.uniform1f(u.uWide, this.shape.wide);
    gl.uniform1f(u.uTeeth, this.shape.teeth);
    gl.uniform1f(u.uBlush, clamp(Math.max(p.blush, g.blush), 0, 1));
    gl.uniform1f(u.uGlow, glow);
    gl.uniform1f(u.uPower, clamp(power, 0, 1));
    gl.uniform1f(u.uVisor, this.visorOn);
    gl.uniform1f(u.uScan, g.scan || 0);
    gl.uniform1f(u.uGlitch, time < this.glitchUntil ? 1 : 0);
    gl.uniform1f(u.uTime, time);
    gl.uniform1f(u.uDim, act === "sleeping" ? 1 : 0);
    gl.uniform3f(u.uAccent, this.accent[0] / 255, this.accent[1] / 255, this.accent[2] / 255);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
  }

  drawZzz() {
    if (this.activity !== "sleeping" || !this.cssW) return;
    const ctx = this.particles.ctx;
    const r = this.cv.getBoundingClientRect(), c = this.particles.canvas.getBoundingClientRect();
    const o = this.toScreen(300, 150);
    const [ar, ag, ab] = this.accent.map(Math.round);
    ctx.save();
    ctx.fillStyle = `rgb(${ar},${ag},${ab})`;
    ctx.shadowColor = ctx.fillStyle;
    ctx.shadowBlur = 8;
    ctx.font = "700 18px monospace";
    for (let i = 0; i < 3; i++) {
      const ph = (this.t * 0.45 + i * 0.33) % 1;
      ctx.globalAlpha = Math.sin(Math.PI * ph);
      ctx.font = `700 ${14 + i * 4}px monospace`;
      ctx.fillText(i === 2 ? "Z" : "z", o.x + r.left - c.left + i * 14 + ph * 10, o.y + r.top - c.top - i * 20 - ph * 16);
    }
    ctx.restore();
  }
}

/* Ajustes del ánimo para la foto: el iris es azul de origen, así que "calma" usa ese azul. */
const MOOD_FIX = { neutral: { accent: [70, 190, 255] }, surprised: { accent: [190, 240, 255] }, joy: { accent: [255, 185, 60] }, angry: { accent: [255, 30, 50] } };

function canUseWebGL() {
  try {
    const c = document.createElement("canvas");
    return !!webglContext(c);
  } catch { return false; }
}

function fullAvatar(container, canvas) {
  if (canUseWebGL()) {
    try { return new PhotoAvatar(container, canvas); } catch (e) {
      console.warn("Avatar fotográfico no disponible, uso el vectorial:", e);
      container.replaceChildren();
    }
  }
  return new SvgAvatar(container, canvas);
}

const STYLES = ["full", "robot", ...LITE_STYLES];

/**
 * El agente principal en el escenario, con estilo intercambiable en vivo:
 * "full" (la foto animada), "robot" (el robotito en 3D) o uno de ahorro de batería (eyes-wave, eyes, wave, core).
 * Guarda el ánimo, la actividad, etc. para pasárselos al estilo nuevo.
 */
class Avatar {
  constructor(container, canvas, style = "full") {
    this.container = container;
    this.canvas = canvas;
    this.st = { mood: "neutral", activity: "idle", monitor: false, compact: false };
    this.onpoke = null;
    this._mount(style);
  }

  _mount(style) {
    this.style = STYLES.includes(style) ? style : "full";
    if (this.style === "robot") this._robot();
    else this._use(this.style === "full" ? fullAvatar(this.container, this.canvas) : new LiteAvatar(this.container, this.style));
  }

  /** El robotito usa Three.js: se baja al elegirlo. Mientras tanto no se ve nada; si este dispositivo no puede con 3D, quedan los ojitos. */
  _robot() {
    const wait = new LiteAvatar(this.container, "eyes-wave");
    wait.cv.style.visibility = "hidden";
    this._use(wait);
    import("./avatar-robot.js").then(({ RobotAvatar }) => {
      if (this.impl !== wait) return;                       // mientras bajaba se eligió otro
      const robot = new RobotAvatar(this.container);
      wait.destroy();
      this._use(robot);
    }).catch((e) => {
      console.warn("El robotito no está disponible acá, quedan los ojitos:", e);
      if (this.impl !== wait) return;
      this.container.replaceChildren(wait.cv);
      wait.cv.style.visibility = "";
    });
  }

  _use(impl) {
    this.impl = impl;
    this.impl.onpoke = () => this.onpoke?.();
    this.impl.setMonitor(this.st.monitor);
    this.impl.setCompact(this.st.compact);
    this.impl.setActivity(this.st.activity);
    this.impl.setMood(this.st.mood);
    if (this.st.paused) this.impl.setPaused?.(true);
  }

  /** Cambiar de estilo. false si el actual no se puede apagar en vivo (hay que recargar). */
  setStyle(style) {
    if (!STYLES.includes(style)) return true;
    if (style === this.style) return true;
    if (!this.impl.destroy) return false;
    this.impl.destroy();
    this.container.replaceChildren();
    this._mount(style);
    return true;
  }

  setMood(m) { if (MOODS[m]) this.st.mood = m; this.impl.setMood(m); }
  setActivity(a) { if (ACTIVITY[a]) this.st.activity = a; this.impl.setActivity(a); }
  setMonitor(on) { this.st.monitor = !!on; this.impl.setMonitor(on); }
  setCompact(on) { this.st.compact = !!on; this.impl.setCompact(on); }
  setPaused(on) { this.st.paused = !!on; this.impl.setPaused?.(on); }
  play(name) { return this.impl.play(name); }
  setMouthLevel(v) { this.impl.setMouthLevel(v); }
  setMouthShape(s) { this.impl.setMouthShape?.(s); }
  setInputLevel(v) { this.impl.setInputLevel(v); }
  onPoke() { this.impl.onPoke(); }
  static get gestureNames() { return Object.keys(GESTURES); }
}

export { Avatar, STYLES };
