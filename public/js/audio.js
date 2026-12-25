/* ============================================================
   Audio: reproducción de la voz del agente principal (con nivel para la boca)
   y grabación del micrófono (con nivel y detección de silencio).
   ============================================================ */

let ctx = null;
let micOpen = 0;

/* El navegador puede tener el audio frenado (falta un toque, o lo interrumpió una llamada). Lo que está por sonar
   espera, y se avisa con `onAudioBlocked` para que la pantalla pida el toque en vez de quedarse muda. */
const sounding = new Set();       // reproductores con algo sonando o esperando para sonar
let blocked = false;
let blockedTimer = 0;
let blockedCb = null;
export function onAudioBlocked(cb) { blockedCb = cb; }
export function audioRunning() { return ctx?.state === "running"; }

function checkBlocked() {
  clearTimeout(blockedTimer);
  const set = (on) => { if (on !== blocked) { blocked = on; blockedCb?.(on); } };
  if (!sounding.size || audioRunning()) return set(false);
  blockedTimer = setTimeout(() => set(sounding.size > 0 && !audioRunning()), 500);   // reanudar puede tardar un instante
}

function whenRunning(c) {
  if (c.state === "running") return Promise.resolve();
  c.resume().catch(() => {});
  return new Promise((resolve) => {
    const check = () => {
      if (c.state !== "running") return;
      c.removeEventListener("statechange", check);
      resolve();
    };
    c.addEventListener("statechange", check);
    check();
  });
}

/**
 * iOS (Safari 17+): "playback" hace que la voz suene por el parlante aunque el teléfono esté en
 * silencio; mientras se graba hace falta "play-and-record". Sin la API no hace nada.
 */
function audioSession(type) {
  try {
    if (navigator.audioSession && navigator.audioSession.type !== type) navigator.audioSession.type = type;
  } catch { /* no soportado */ }
}
export function micOpened() { micOpen++; audioSession("play-and-record"); }
export function micClosed() { micOpen = Math.max(0, micOpen - 1); if (!micOpen) audioSession("playback"); }

/** iOS solo deja sonar audio si el AudioContext se crea/reanuda en un gesto del usuario. */
export function unlockAudio() {
  if (!micOpen) audioSession("playback");
  if (!ctx) {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return null;
    ctx = new AC();
    ctx.addEventListener("statechange", checkBlocked);
  }
  // iOS también deja el contexto "interrupted" (llamada, Siri, otra app con audio).
  if (ctx.state !== "running") ctx.resume().catch(() => {});
  // Un buffer silencioso termina de "desbloquear" Safari.
  const src = ctx.createBufferSource();
  src.buffer = ctx.createBuffer(1, 1, 22050);
  src.connect(ctx.destination);
  src.start(0);
  return ctx;
}

/** A veces (sobre todo en iPhone, después de una llamada o de otra app) el audio dice que anda pero su reloj está
    parado: no suena nada y nunca termina. Se tira y se abre otro. */
function revive() {
  const old = ctx;
  ctx = null;
  old?.close?.().catch(() => {});
  return unlockAudio();
}
/** En cada toque: habilita el audio si está frenado, y si dice que anda pero su reloj no avanzó desde el toque
    anterior, abre otro (en iPhone tiene que ser dentro de un toque). */
let seen = { ctx: null, t: 0, at: 0 };
export function tapAudio() {
  if (!audioRunning()) unlockAudio();
  else if (!micOpen && seen.ctx === ctx && performance.now() - seen.at > 300 && ctx.currentTime === seen.t) revive();
  seen = { ctx, t: ctx?.currentTime ?? 0, at: performance.now() };
}
const pause = (ms) => new Promise((r) => setTimeout(r, ms));

/** Dos tonos cortos, para saber si este dispositivo suena. "ok" · "blocked" (el navegador no deja) · "none" (no hay audio). */
export async function testSound() {
  if (!unlockAudio()) return "none";
  for (let i = 0; i < 10 && ctx.state !== "running"; i++) await pause(100);
  if (ctx.state !== "running") return "blocked";
  const t0 = ctx.currentTime;
  await pause(250);
  if (ctx.currentTime - t0 < 0.05) { revive(); await pause(300); }
  if (ctx.state !== "running") return "blocked";
  [[523, 0], [784, 0.22]].forEach(([hz, at]) => {
    const o = ctx.createOscillator(), g = ctx.createGain(), t = ctx.currentTime + 0.05 + at;
    o.frequency.value = hz;
    g.gain.setValueAtTime(0, t);
    g.gain.linearRampToValueAtTime(0.25, t + 0.02);
    g.gain.linearRampToValueAtTime(0, t + 0.2);
    o.connect(g).connect(ctx.destination);
    o.start(t);
    o.stop(t + 0.22);
  });
  return "ok";
}

/** Reanudar el audio ya desbloqueado (al volver a la app). No crea un contexto nuevo. */
export function resumeAudio() {
  if (ctx && ctx.state !== "running") ctx.resume().catch(() => {});
}

function b64ToArrayBuffer(b64) {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return bytes.buffer;
}

function rms(analyser, buf) {
  analyser.getFloatTimeDomainData(buf);
  let sum = 0;
  for (let i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
  return Math.sqrt(sum / buf.length);
}

export class VoicePlayer {
  constructor() {
    this.queue = [];
    this.current = null;
    this.playing = false;
    this.running = false;     // hay una cadena de reproducción en marcha (aunque esté decodificando)
    this.onstart = null;
    this.onend = null;
    this.onsentence = null;
    this.oncues = null;
    this.analyser = null;
    this.buf = null;
    this.generation = 0;
  }

  _ensureGraph() {
    const c = unlockAudio();
    if (!c) return null;
    if (!this.analyser || this.analyser.context !== c) {      // la primera vez, o se abrió otro contexto
      this.analyser = c.createAnalyser();
      this.analyser.fftSize = 1024;
      this.analyser.smoothingTimeConstant = 0.45;   // espectro ágil para la forma de la boca
      this.gain = c.createGain();
      this.analyser.connect(this.gain).connect(c.destination);
      if (this.muted) this.gain.gain.value = 0;
      this.buf = new Float32Array(this.analyser.fftSize);
    }
    return c;
  }

  /** Nivel 0..1 de lo que está sonando (para la boca del avatar). */
  level() {
    if (!this.playing || !this.analyser) return 0;
    return Math.min(1, rms(this.analyser, this.buf) * 5.5);
  }

  /** Forma de la boca estimada del espectro de la voz (visemas aproximados), o null si no habla.
      Calibrado con la voz de Piper (preénfasis +6 dB/oct): A abre la mandíbula, E/I estiran,
      O/U redondean, S/CH muestran los dientes casi cerrada. */
  mouthShape() {
    if (!this.playing || !this.analyser) return null;
    const a = this.analyser, n = a.frequencyBinCount;
    if (!this.fbuf || this.fbuf.length !== n) this.fbuf = new Float32Array(n);
    a.getFloatFrequencyData(this.fbuf);
    const hz = a.context.sampleRate / a.fftSize;
    const band = (lo, hi) => {
      let s = 0;
      for (let i = Math.max(1, Math.floor(lo / hz)), e = Math.min(n - 1, Math.ceil(hi / hz)); i <= e; i++) {
        const f = (i * hz) / 1000;
        s += Math.pow(10, this.fbuf[i] / 10) * f * f;
      }
      return s;
    };
    const low = band(200, 600), f1 = band(600, 1100), mid = band(1100, 1700), hi = band(1700, 3400), sib = band(4000, 9000);
    const voiced = low + f1 + mid + hi + 1e-12;
    const level = this.level();
    if (level < 0.05) return { open: 0, wide: 0, round: 0, teeth: 0 };
    const sibR = sib / (voiced + sib), front = hi / voiced, openR = f1 / (low + f1 + 1e-12);
    const c01 = (v) => Math.min(1, Math.max(0, v));
    const teeth = c01((sibR - 0.45) / 0.25);
    return {
      open: c01(level * (0.25 + 1.3 * openR) * (1 - 0.75 * teeth)),
      wide: c01((front - 0.2) / 0.25) * (1 - c01((openR - 0.4) / 0.25)) * (1 - teeth),
      round: c01((0.25 - front) / 0.2) * (1 - teeth),
      teeth,
    };
  }

  /** Encola una frase. `cues` (gestos/ánimo) se disparan cuando esa frase empieza a sonar.
      Sin audio (b64 null), los gestos se disparan en orden, apenas le toca su turno. */
  enqueue(b64, text = "", cues = []) {
    const gen = this.generation;
    const c = this._ensureGraph();
    if (!c) {
      this.oncues?.(cues);
      return;
    }
    const item = { ready: null, text, cues };
    item.ready = b64
      ? new Promise((resolve) => c.decodeAudioData(b64ToArrayBuffer(b64), resolve, () => resolve(null)))
      : Promise.resolve(null);
    if (gen !== this.generation) return;
    this.queue.push(item);
    // Una sola cadena a la vez: `playing` recién es true cuando suena el primer audio, y mientras se
    // decodifica podían arrancar dos cadenas y sonar dos frases encimadas.
    if (!this.running) this._next();
  }

  async _next() {
    const item = this.queue.shift();
    if (!item) {
      this.running = false;
      sounding.delete(this);
      checkBlocked();
      if (this.playing) {
        this.playing = false;
        this.onend?.();
      }
      return;
    }
    this.running = true;
    const gen = this.generation;
    const buffer = await item.ready;
    if (gen !== this.generation) return;
    if (buffer) {
      sounding.add(this);
      checkBlocked();
      await whenRunning(ctx);
      if (gen !== this.generation) return;
    }
    if (item.cues?.length) this.oncues?.(item.cues);
    if (!buffer) return this._next();
    if (!this.playing) {
      this.playing = true;
      this.onstart?.();
    }
    this.onsentence?.(item.text);
    const c = this._ensureGraph();
    const src = c.createBufferSource();
    src.buffer = buffer;
    src.connect(this.analyser);
    src.onended = () => {
      if (this.current === src) this.current = null;
      if (gen === this.generation) this._next();
    };
    this.current = src;
    src.start();
    const watch = (last) => setTimeout(() => {
      if (gen !== this.generation || this.current !== src) return;               // terminó o la cortaron
      const stuck = c !== ctx || (c.state === "running" && !document.hidden && c.currentTime - last < 0.05);
      if (!stuck) return watch(c.currentTime);
      src.onended = null;                      // el reloj no avanza: la misma frase, en un audio nuevo
      this.current = null;
      if (c === ctx) revive();
      this.queue.unshift({ ready: Promise.resolve(buffer), text: item.text, cues: [] });
      this._next();
    }, 1200);
    watch(c.currentTime);
  }

  /** Baja (o restaura) el volumen del agente principal sin cortarla. */
  duck(level) {
    this._duck = level;
    if (this.gain && ctx) this.gain.gain.setTargetAtTime(this.muted ? 0 : level, ctx.currentTime, 0.04);
  }

  /** Silenciar sin cortar: sigue "sonando" en silencio, así lo que se muestra va al mismo ritmo. */
  setMuted(on) {
    this.muted = !!on;
    this.duck(this._duck ?? 1);
  }

  stop() {
    this.duck(1);
    this.generation++;
    this.queue = [];
    this.running = false;
    sounding.delete(this);
    checkBlocked();
    if (this.current) {
      try { this.current.stop(); } catch { /* ya terminó */ }
      this.current = null;
    }
    if (this.playing) {
      this.playing = false;
      this.onend?.();
    }
  }
}

/* ------------------------------------------------------------ micrófono */

export const MIME_CANDIDATES = ["audio/webm;codecs=opus", "audio/mp4", "audio/webm", "audio/ogg;codecs=opus"];

export function micSupported() {
  return !!(navigator.mediaDevices?.getUserMedia && window.MediaRecorder && window.isSecureContext);
}

export class Recorder {
  constructor() {
    this.stream = null;
    this.rec = null;
    this.chunks = [];
    this.analyser = null;
    this.buf = null;
    this.startedAt = 0;
    this.heardVoice = false;
    this.silentSince = 0;
    this.noise = 0.01;
    this.voicedMs = 0;
    this.lastCheck = 0;
  }

  async start() {
    const c = unlockAudio();
    micOpened();
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
    } catch (e) {
      micClosed();
      throw e;
    }
    const mimeType = MIME_CANDIDATES.find((m) => MediaRecorder.isTypeSupported?.(m)) || "";
    this.rec = new MediaRecorder(this.stream, mimeType ? { mimeType } : undefined);
    this.mime = this.rec.mimeType || mimeType || "audio/webm";
    this.chunks = [];
    this.rec.ondataavailable = (e) => e.data.size && this.chunks.push(e.data);
    if (c) {
      const srcNode = c.createMediaStreamSource(this.stream);
      this.srcNode = srcNode;
      this.analyser = c.createAnalyser();
      this.analyser.fftSize = 1024;
      srcNode.connect(this.analyser);
      this.buf = new Float32Array(this.analyser.fftSize);
      // Detector de voz: solo la banda del habla (300–3400 Hz), así golpes, zumbidos y chasquidos no cuentan.
      const hp = c.createBiquadFilter();
      hp.type = "highpass";
      hp.frequency.value = 300;
      const lp = c.createBiquadFilter();
      lp.type = "lowpass";
      lp.frequency.value = 3400;
      this.vad = c.createAnalyser();
      this.vad.fftSize = 1024;
      srcNode.connect(hp).connect(lp).connect(this.vad);
      this.vadBuf = new Float32Array(this.vad.fftSize);
    }
    this.startedAt = performance.now();
    this.lastCheck = this.startedAt;
    this.heardVoice = false;
    this.silentSince = 0;
    this.noise = 0.006;
    this.voicedMs = 0;
    this.rec.start(250);
  }

  get active() {
    return this.rec?.state === "recording";
  }

  elapsed() {
    return this.active ? (performance.now() - this.startedAt) / 1000 : 0;
  }

  /** Nivel 0..1 y forma de onda para la UI. */
  level() {
    if (!this.analyser) return 0;
    return Math.min(1, rms(this.analyser, this.buf) * 6);
  }

  waveform() {
    return this.buf;
  }

  /**
   * Fin de frase para el modo conversación: true cuando hubo voz de verdad (≥ 400 ms acumulados
   * en la banda del habla, por encima de un piso de ruido que se adapta) y después `ms` de silencio.
   */
  endOfSpeech(ms = 1200) {
    if (!this.vad) return false;
    const v = rms(this.vad, this.vadBuf);
    const t = performance.now();
    const dt = Math.min(100, t - this.lastCheck);
    this.lastCheck = t;
    if (t - this.startedAt < 600) {           // calibración inicial del ruido ambiente
      this.noise = Math.max(this.noise, v);
      return false;
    }
    const threshold = Math.max(0.018, this.noise * 3);
    if (v > threshold) {
      this.voicedMs += dt;
      if (this.voicedMs >= 400) this.heardVoice = true;
      this.silentSince = 0;
      return false;
    }
    // El piso de ruido sigue al ambiente despacio (ventilador, tele de fondo...)
    this.noise = this.noise * 0.995 + v * 0.005;
    if (!this.heardVoice) {
      this.voicedMs = Math.max(0, this.voicedMs - dt * 0.25);   // los ruidos sueltos no se acumulan
      return false;
    }
    if (!this.silentSince) this.silentSince = t;
    return t - this.silentSince > ms;
  }

  /** Detiene y devuelve { blob, mime, duration } (o null si se canceló). */
  stop(cancel = false) {
    return new Promise((resolve) => {
      const duration = this.elapsed();
      const finish = () => {
        if (this.stream) micClosed();
        this.stream?.getTracks().forEach((t) => t.stop());
        this.stream = null;
        try { this.srcNode?.disconnect(); } catch { /* ya desconectado */ }
        this.srcNode = null;
        this.analyser = null;
        this.vad = null;
        if (cancel || !this.chunks.length) return resolve(null);
        resolve({ blob: new Blob(this.chunks, { type: this.mime }), mime: this.mime, duration,
                  voicedMs: this.voicedMs, heardVoice: this.heardVoice });
      };
      if (!this.rec || this.rec.state === "inactive") return finish();
      this.rec.onstop = finish;
      this.rec.stop();
    });
  }
}

export function blobToBase64(blob) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result).split(",")[1] || "");
    r.onerror = reject;
    r.readAsDataURL(blob);
  });
}
