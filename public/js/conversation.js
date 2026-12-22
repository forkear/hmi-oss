/* ============================================================
   Modo conversación: un micrófono abierto durante toda la charla y un detector de voz continuo.

   - El micrófono se pide UNA vez al entrar (en iOS, abrir y cerrar el micrófono en cada turno
     cambia la sesión de audio: cortes, saltos de volumen y permisos repetidos).
   - Se graba en tramos: mientras hay silencio el tramo se renueva cada pocos segundos, así que
     cuando empezás a hablar el comienzo de la frase ya está grabado.
   - Cada frase completa se entrega con `onutterance`; quien la recibe decide qué hacer
     (mensaje nuevo o interrupción, según si el agente principal estaba hablando).
   - `setMuted(true)` silencia el micrófono sin salir del modo.
   ============================================================ */

import { T } from "./i18n.js";
import { unlockAudio, micOpened, micClosed, MIME_CANDIDATES } from "./audio.js";

function rms(analyser, buf) {
  analyser.getFloatTimeDomainData(buf);
  let sum = 0;
  for (let i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
  return Math.sqrt(sum / buf.length);
}

export class VoiceLoop {
  constructor() {
    this.active = false;
    this.muted = false;
    this.playback = false;     // El agente principal está hablando: umbrales más estrictos (su voz puede colarse)
    this.onspeechstart = null; // () → empezaste a hablar
    this.onspeechcancel = null;// () → era un ruido corto, no una frase
    this.onutterance = null;   // (blob, mime, meta) → frase completa
  }

  async start() {
    if (this.active) return;
    const c = unlockAudio();
    if (!c) throw new Error(T("Sin Web Audio"));
    micOpened();
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
    } catch (e) {
      micClosed();
      throw e;
    }
    this.ctx = c;
    this.src = c.createMediaStreamSource(this.stream);
    // Nivel general (para la onda/avatar) y detector de voz solo en la banda del habla.
    this.meter = c.createAnalyser();
    this.meter.fftSize = 1024;
    this.meterBuf = new Float32Array(this.meter.fftSize);
    this.src.connect(this.meter);
    const hp = c.createBiquadFilter();
    hp.type = "highpass";
    hp.frequency.value = 300;
    const lp = c.createBiquadFilter();
    lp.type = "lowpass";
    lp.frequency.value = 3400;
    this.vad = c.createAnalyser();
    this.vad.fftSize = 1024;
    this.vadBuf = new Float32Array(this.vad.fftSize);
    this.src.connect(hp).connect(lp).connect(this.vad);
    this.filters = [hp, lp];
    this.mime = MIME_CANDIDATES.find((m) => MediaRecorder.isTypeSupported?.(m)) || "";
    this.noise = 0.006;
    this.calibrateUntil = performance.now() + 700;
    this.lastVoiceAt = performance.now();
    this.active = true;
    this.reset();
  }

  stop() {
    if (!this.active) return;
    this.active = false;
    try { this.rec?.state === "recording" && this.rec.stop(); } catch { /* ya parado */ }
    this.rec = null;
    this.stream?.getTracks().forEach((t) => t.stop());
    this.stream = null;
    try { this.src?.disconnect(); this.filters?.forEach((f) => f.disconnect()); } catch { /* ya desconectado */ }
    this.src = this.vad = this.meter = null;
    micClosed();
  }

  setMuted(muted) {
    this.muted = muted;
    this.stream?.getAudioTracks().forEach((t) => (t.enabled = !muted));
    if (this.active) this.reset();
  }

  setPlayback(on) {
    this.playback = on;
  }

  /** Nivel 0..1 de lo que entra por el micrófono. */
  level() {
    if (!this.active || this.muted || !this.meter) return 0;
    return Math.min(1, rms(this.meter, this.meterBuf) * 6);
  }

  /** Marcar actividad (El agente principal terminó de hablar, se tocó un botón): reinicia la cuenta de inactividad. */
  touch() {
    this.lastVoiceAt = performance.now();
  }

  /** Segundos desde la última vez que se escuchó voz. */
  quietFor() {
    return (performance.now() - this.lastVoiceAt) / 1000;
  }

  /** Empezar de cero (tramo nuevo, sin voz acumulada). */
  reset() {
    if (this.state === "voice") this.onspeechcancel?.();
    this.state = "idle";
    this.voiced = 0;
    this.silence = 0;
    this.last = performance.now();
    this.segment();
  }

  segment() {
    try { this.rec?.state === "recording" && this.rec.stop(); } catch { /* ya parado */ }
    if (!this.stream) return;
    // Cada grabador con su propia lista: el último fragmento del anterior llega tarde y no debe mezclarse.
    const chunks = [];
    this.chunks = chunks;
    this.rec = new MediaRecorder(this.stream, this.mime ? { mimeType: this.mime } : undefined);
    this.rec.ondataavailable = (e) => e.data.size && chunks.push(e.data);
    this.rec.start(250);
    this.segStart = performance.now();
  }

  /** Llamar en cada cuadro de animación. */
  tick() {
    if (!this.active || this.muted || !this.vad) return;
    const v = rms(this.vad, this.vadBuf);
    const now = performance.now();
    const dt = Math.min(100, now - this.last);
    this.last = now;
    if (now < this.calibrateUntil) {                 // piso de ruido del ambiente
      this.noise = Math.max(this.noise, v);
      return;
    }
    // Con el agente principal hablando, su voz puede colarse pese a la cancelación de eco: exigir más.
    const thr = this.playback ? Math.max(0.03, this.noise * 4) : Math.max(0.018, this.noise * 3);
    const onsetMs = this.playback ? 300 : 180;

    if (this.state === "idle") {
      if (v > thr) {
        this.voiced += dt;
        if (this.voiced >= onsetMs) {
          this.state = "voice";
          this.voiceStart = now;
          this.voicedTotal = this.voiced;
          this.silence = 0;
          this.lastVoiceAt = now;
          this.onspeechstart?.();
        }
      } else {
        this.voiced = Math.max(0, this.voiced - dt * 0.5);
        if (!this.playback) this.noise = this.noise * 0.995 + v * 0.005;   // sigue al ambiente, despacio
        if (now - this.segStart > 4000 && this.voiced === 0) this.segment();  // tramo nuevo, sin voz
      }
      return;
    }

    // Hablando: esperar el silencio que cierra la frase.
    if (v > thr) {
      this.silence = 0;
      this.voicedTotal += dt;
      this.lastVoiceAt = now;
    } else {
      this.silence += dt;
    }
    const endSilence = this.playback ? 650 : 1100;
    const long = now - this.voiceStart > 30000;
    if (this.silence < endSilence && !long) return;

    // Frase terminada: menos de 350 ms de voz real era un ruido (tos, golpe, "mm").
    if (this.voicedTotal < 350) {
      this.reset();
      return;
    }
    const rec = this.rec, chunks = this.chunks;
    const meta = { duration: (now - this.voiceStart) / 1000, voicedMs: this.voicedTotal, playback: this.playback };
    this.state = "idle";
    this.voiced = 0;
    this.silence = 0;
    rec.onstop = () => {
      const blob = new Blob(chunks, { type: rec.mimeType || this.mime || "audio/webm" });
      this.onutterance?.(blob, blob.type, meta);
    };
    try { rec.stop(); } catch { /* ya parado */ }
    this.rec = null;
    this.segment();
  }
}
