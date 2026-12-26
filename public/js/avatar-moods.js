/* ============================================================
   Ánimos, actividades y gestos del agente principal: lo que comparten todos los estilos del avatar.
   open apertura de ojos · happy ojos sonrientes · browAng −1 enojo … +1 tristeza · blush rubor ·
   speed ritmo · power intensidad de las luces · accent color
   ============================================================ */

const TAU = Math.PI * 2;
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const smooth = (x) => { x = clamp(x, 0, 1); return x * x * (3 - 2 * x); };

/** Entrada y salida suaves: 0 → 1 → 0 a lo largo del gesto. */
export const env = (p, a = 0.15, b = 0.2) => (p < a ? smooth(p / a) : p > 1 - b ? smooth((1 - p) / b) : 1);

export const MOODS = {
  neutral:   { open: 0.9, happy: 0, browAng: 0, blush: 0.12, speed: 0.9, power: 1, accent: [40, 190, 255] },
  joy:       { open: 0.88, happy: 0.75, browAng: 0.05, blush: 0.4, speed: 1.3, power: 1.15, accent: [255, 210, 60] },
  love:      { open: 0.74, happy: 0.45, browAng: 0.25, blush: 1, speed: 1, power: 1.05, accent: [255, 80, 170] },
  sad:       { open: 0.72, happy: 0, browAng: 0.9, blush: 0.08, speed: 0.6, power: 0.7, accent: [80, 130, 255] },
  tired:     { open: 0.42, happy: 0, browAng: 0.3, blush: 0.08, speed: 0.5, power: 0.55, accent: [90, 170, 170] },
  angry:     { open: 0.78, happy: 0, browAng: -1, blush: 0.08, speed: 1.2, power: 1.3, accent: [255, 36, 72] },
  surprised: { open: 1.15, happy: 0, browAng: 0.1, blush: 0.2, speed: 1, power: 1.25, accent: [200, 250, 255] },
};

/* Lo que la actividad cambia por encima del ánimo. */
export const ACTIVITY = {
  idle:      {},
  listening: { open: 1.02, power: 1.1 },
  thinking:  { open: 0.8, browAng: 0.15 },
  speaking:  {},
  working:   { open: 0.92, power: 1.1 },
  sleeping:  { open: 0, happy: 0, browAng: 0, speed: 0.35, power: 0.18, blush: 0.04 },
};

/* Cada gesto devuelve, para un progreso p (0..1), lo que suma a la pose. El agente los pide por su nombre (hmi/mood.py). */
export const GESTURES = {
  jump: { dur: 1, start: (a) => a.ring(), f: (p) => {
    const crouch = Math.sin(Math.PI * clamp(p / 0.36, 0, 1));
    const air = Math.sin(Math.PI * clamp((p - 0.16) / 0.62, 0, 1));
    return { dy: 6 * crouch * (1 - air) - 30 * air, happy: 0.6, smile: 0.9 };
  } },
  spin: { dur: 1.2, start: (a) => a.ring(), f: (p) => ({ haloSpin: 720 * smooth(p), headRot: 4 * Math.sin(p * TAU) }) },
  wave: { dur: 1.8, start: (a) => { a.ring(); setTimeout(() => a.ring(), 500); }, f: (p) => { const w = env(p, 0.15, 0.2); return { headRot: 6 * w * Math.sin(p * Math.PI * 3), happy: 0.5 * w, smile: 0.85 }; } },
  nod: { dur: 0.95, f: (p) => { const w = env(p, 0.1, 0.2); return { headDy: 6 * Math.max(0, Math.sin(p * TAU * 2)) * w, headRot: 1.5 * Math.sin(p * TAU * 2) * w }; } },
  shake: { dur: 1, f: (p) => { const w = env(p, 0.1, 0.2); return { headDx: 6 * Math.sin(p * TAU * 3) * w, headRot: 4 * Math.sin(p * TAU * 3) * w, gazeX: -Math.sin(p * TAU * 3) * w }; } },
  bow: { dur: 1.7, f: (p) => { const w = env(p, 0.3, 0.3); return { headDy: 18 * w, dy: 4 * w, open: 1 - 0.8 * w }; } },
  dance: { dur: 3, start: (a) => a.ring(), f: (p) => {
    const w = env(p, 0.1, 0.15), ph = p * TAU * 3;
    return { dx: 12 * Math.sin(ph) * w, rot: 4 * Math.sin(ph) * w, dy: -7 * Math.abs(Math.cos(ph)) * w, headRot: -6 * Math.sin(ph) * w,
             happy: w, smile: 0.9, haloSpin: 120 * p };
  } },
  /* sable de luz: lo enciende, dos cortes, guardia y lo apaga (los movimientos están en cada estilo) */
  saber: { dur: 3.2, start: (a) => a.ring(), f: (p) => ({ saber: p }) },
  shy: { dur: 2.5, start: (a) => a.ring(), f: (p) => { const w = env(p, 0.2, 0.25); return { headRot: -8 * w, headDx: -4 * w, blush: w, happy: 0.5 * w, gazeX: -0.8, gazeY: 0.6 }; } },
  celebrate: { dur: 2.1, start: (a) => a.ring(), f: (p) => {
    const w = env(p, 0.05, 0.12), q = (p * 2) % 1;
    return { dy: -26 * Math.sin(Math.PI * q) * w, haloSpin: 360 * smooth(p), happy: 1, smile: 1 };
  } },
  shiver: { dur: 1.4, f: (p) => { const w = env(p, 0.1, 0.2); return { dx: Math.sin(p * 90) * 2.4 * w, headDx: Math.sin(p * 113) * 1.4 * w, open: 1 + 0.12 * w }; } },
  wink: { dur: 1.2, f: (p) => { const w = env(p, 0.15, 0.3); return { wink: w, smile: 0.85, headRot: 5 * w, blush: 0.4 * w }; } },
  kiss: { dur: 2, start: (a) => setTimeout(() => a.ring(), 800), f: (p) => {
    const w = env(p, 0.2, 0.25);
    return { kiss: w, headRot: 5 * w, blush: 0.8 * w, open: 1 - 0.6 * w };
  } },
  antenna: { dur: 1.6, start: (a) => { a.antenna.v += 90; }, f: (p) => { const w = env(p, 0.2, 0.3); return { headRot: -9 * w, headDx: -3 * w, smile: 0.75, open: 1 - 0.3 * w }; } },
  present: { dur: 2.2, start: (a) => a.ring(), f: (p) => { const w = env(p, 0.2, 0.25); return { smile: 0.65, headRot: 4 * w, headDx: 3 * w, gazeX: 0.9 * w }; } },
  sigh: { dur: 2, start: (a) => setTimeout(() => a.ring(), 700), f: (p) => {
    const inhale = smooth(p / 0.35), exhale = smooth((p - 0.35) / 0.4), back = 1 - smooth((p - 0.75) / 0.25);
    return { dy: (-3 * inhale + 6 * exhale) * back, headDy: (-2 * inhale + 7 * exhale) * back, open: 1 - 0.6 * exhale * back, mouthAdd: 0.12 * exhale * back };
  } },
};

export const NO_GESTURE = { dx: 0, dy: 0, rot: 0, headDx: 0, headDy: 0, headRot: 0, happy: 0, blush: 0, open: 1, smile: null, gazeX: null, gazeY: null,
  mouthAdd: 0, wink: 0, kiss: 0, haloSpin: 0, saber: 0, w: 0 };
