/* ============================================================
   Avatar del agente principal — androide holográfica (busto) en SVG.
   Rostro de porcelana con costuras de luz, ojos sintéticos con iris luminoso,
   pelo carmesí con fibras ópticas, auricular, cuello mecánico, armadura de grafito y oro,
   y un halo holográfico detrás que reacciona a la voz (ecualizador radial).
   Ánimo (mood) × actividad (idle | listening | thinking | speaking | working | sleeping) + gestos.
   El color de acento (iris, halo, costuras) sigue al ánimo vía la variable CSS --accent.
   ============================================================ */

import { T as translate } from "./i18n.js";
const NS = "http://www.w3.org/2000/svg";

/* Valores objetivo por ánimo; todo se interpola suavemente.
   smile −1..1 · mouth apertura base · round boca en "O" · open apertura de ojos · happy ojos sonrientes
   brow altura de cejas · browAng −1 enojo … +1 tristeza · power intensidad de las luces */
const MOODS = {
  neutral:   { smile: 0.12, mouth: 0,    round: 0, open: 0.9,  happy: 0,    brow: 0,     browAng: 0,     blush: 0.12, headTilt: 3,  drop: 0,  bob: 2.2, speed: 0.9, power: 1,    accent: [40, 190, 255] },
  joy:       { smile: 0.95, mouth: 0.16, round: 0, open: 0.88, happy: 0.75, brow: 0.35,  browAng: 0.05,  blush: 0.4,  headTilt: 6,  drop: -2, bob: 3.4, speed: 1.3, power: 1.15, accent: [255, 210, 60] },
  love:      { smile: 0.6,  mouth: 0.04, round: 0, open: 0.74, happy: 0.45, brow: 0.2,   browAng: 0.25,  blush: 1,    headTilt: 9,  drop: 0,  bob: 2.8, speed: 1,   power: 1.05, accent: [255, 80, 170] },
  sad:       { smile: -0.6, mouth: 0,    round: 0, open: 0.72, happy: 0,    brow: 0.2,   browAng: 0.9,   blush: 0.08, headTilt: -5, drop: 6,  bob: 1.2, speed: 0.6, power: 0.7,  accent: [80, 130, 255] },
  tired:     { smile: 0,    mouth: 0,    round: 0, open: 0.42, happy: 0,    brow: -0.15, browAng: 0.3,   blush: 0.08, headTilt: -7, drop: 8,  bob: 1.2, speed: 0.5, power: 0.55, accent: [90, 170, 170] },
  angry:     { smile: -0.45,mouth: 0.05, round: 0, open: 0.78, happy: 0,    brow: -0.4,  browAng: -1,    blush: 0.08, headTilt: 0,  drop: -2, bob: 1.6, speed: 1.2, power: 1.3,  accent: [255, 36, 72] },
  surprised: { smile: 0,    mouth: 0.55, round: 1, open: 1.15, happy: 0,    brow: 1,     browAng: 0.1,   blush: 0.2,  headTilt: 0,  drop: -5, bob: 2.4, speed: 1,   power: 1.25, accent: [200, 250, 255] },
};

/* Ajustes que la actividad aplica encima del ánimo. */
const ACTIVITY = {
  idle:      {},
  listening: { open: 1.02, brow: 0.22, headTilt: 7, power: 1.1 },
  thinking:  { open: 0.8, brow: 0.12, browAng: 0.15, headTilt: -5 },
  speaking:  {},
  working:   { open: 0.92, headTilt: 3, power: 1.1 },
  sleeping:  { open: 0, happy: 0, smile: 0.1, mouth: 0, round: 0, brow: -0.1, browAng: 0, headTilt: -10, drop: 9, bob: 0.8, speed: 0.35, power: 0.18, blush: 0.04 },
};

const PARAMS = ["smile", "mouth", "round", "open", "happy", "brow", "browAng", "blush", "headTilt", "drop", "bob", "speed", "power"];

const lerp = (a, b, t) => a + (b - a) * t;
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const rand = (a, b) => a + Math.random() * (b - a);
const f1 = (n) => n.toFixed(1);
const TAU = Math.PI * 2;
const smooth = (x) => { x = clamp(x, 0, 1); return x * x * (3 - 2 * x); };
/** Entrada y salida suaves: 0 → 1 → 0 a lo largo del gesto. */
const env = (p, a = 0.15, b = 0.2) => (p < a ? smooth(p / a) : p > 1 - b ? smooth((1 - p) / b) : 1);
const mirror = (d) => d.replace(/(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)/g, (_, x, y) => `${400 - x} ${y}`);

let instances = 0;

/* ------------------------------------------------------------ dibujo */

const HALO = { x: 200, y: 182 };
const EYE = { L: { cx: 170, side: -1 }, R: { cx: 230, side: 1 }, cy: 180 };
const MOUTH = { x: 200, y: 246 };

function buildSVG(uid) {
  const id = (n) => `av-${n}-${uid}`;
  const url = (n) => `url(#${id(n)})`;
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", "0 0 400 500");
  svg.setAttribute("class", "av-svg");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", translate("Avatar del agente"));

  // Rostro de porcelana: más fino hacia el mentón.
  const face = "M200 90 C246 90 268 122 268 166 C268 200 262 224 248 246 C234 266 216 281 200 284 C184 281 166 266 152 246 C138 224 132 200 132 166 C132 122 154 90 200 90 Z";
  // Casco craneal blanco: baja en dos arcos sobre la frente y en punta al centro.
  const shell = "M124 176 C114 104 152 50 200 50 C248 50 286 104 276 176 L268 176 C266 138 252 114 232 106 C214 102 205 126 200 154 C195 126 186 102 168 106 C148 114 134 138 132 176 Z";
  const slot = "M186 66 C186 58 214 58 214 66 L216 116 C216 128 209 138 200 146 C191 138 184 128 184 116 Z";
  const sideSlot = "M150 74 C158 66 170 62 178 62 L176 96 C166 100 156 106 148 114 C142 100 144 84 150 74 Z";
  const lockL = "M136 160 C118 206 114 262 120 310 C124 344 116 374 102 402 C128 396 146 366 150 326 C154 276 150 220 152 176 Z";
  const strands = "M130 180 C120 230 120 280 126 330 M142 176 C136 230 138 282 142 340";
  const collarL = "M178 262 C170 292 162 322 146 348 C158 354 172 350 180 340 C188 318 190 292 190 268 Z";
  const padL = "M162 352 L96 370 C70 380 54 400 48 428 L54 468 L94 456 C100 420 124 396 168 384 Z";
  const chestL = "M172 396 L152 418 L146 474 L178 482 C180 450 186 426 196 410 Z";
  const cableL = "M190 276 C182 306 174 330 160 362 C150 384 150 404 166 420 M194 290 C190 330 184 360 186 392";

  let eq = "";
  for (let i = 0; i < 4; i++) eq += `<path class="av-acc-stroke" fill="none" stroke-width="${i ? 1.4 : 2.6}" stroke-linecap="round" opacity="${i ? 0.35 : 0.9}"/>`;

  // Mecánica a la vista (ranura del casco): placas, engranajes y conductos.
  const mech = (x, y) => `
      <rect x="${x - 10}" y="${y}" width="20" height="6" rx="1" fill="#2c313d"/>
      <rect x="${x - 7}" y="${y + 9}" width="14" height="4" fill="#3a4050"/>
      <circle cx="${x - 6}" cy="${y + 20}" r="4" fill="none" stroke="${url("gold")}" stroke-width="1.6"/>
      <circle cx="${x + 6}" cy="${y + 22}" r="3" fill="#565e70"/>
      <path d="M${x - 12} ${y + 28} L${x + 12} ${y + 28}" stroke="#4a5262" stroke-width="2"/>`;

  svg.innerHTML = `
  <defs>
    <radialGradient id="${id("skin")}" cx=".44" cy=".4" r=".75">
      <stop offset="0" stop-color="#fbeee8"/><stop offset=".5" stop-color="#f0dcd4"/>
      <stop offset=".82" stop-color="#d6b8b2"/><stop offset="1" stop-color="#a7868a"/>
    </radialGradient>
    <linearGradient id="${id("rim")}" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0" class="av-acc-stop" stop-opacity=".55"/><stop offset=".25" class="av-acc-stop" stop-opacity="0"/>
      <stop offset=".75" class="av-acc-stop" stop-opacity="0"/><stop offset="1" class="av-acc-stop" stop-opacity=".45"/>
    </linearGradient>
    <linearGradient id="${id("white")}" x1="0" y1="0" x2=".6" y2="1">
      <stop offset="0" stop-color="#ffffff"/><stop offset=".45" stop-color="#e9ecf2"/>
      <stop offset=".8" stop-color="#bfc5d1"/><stop offset="1" stop-color="#8c93a3"/>
    </linearGradient>
    <radialGradient id="${id("shellG")}" cx=".38" cy=".25" r=".9">
      <stop offset="0" stop-color="#ffffff"/><stop offset=".4" stop-color="#eef0f5"/>
      <stop offset=".78" stop-color="#c3c9d5"/><stop offset="1" stop-color="#7d8494"/>
    </radialGradient>
    <linearGradient id="${id("mech")}" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#262a34"/><stop offset=".6" stop-color="#14171e"/><stop offset="1" stop-color="#090a0f"/>
    </linearGradient>
    <linearGradient id="${id("metal")}" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0" stop-color="#3b4150"/><stop offset=".5" stop-color="#9aa2b2"/><stop offset="1" stop-color="#3b4150"/>
    </linearGradient>
    <linearGradient id="${id("chin")}" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#0a0b10" stop-opacity=".8"/><stop offset="1" stop-color="#0a0b10" stop-opacity="0"/>
    </linearGradient>
    <linearGradient id="${id("hair")}" x1="0" y1="0" x2=".2" y2="1">
      <stop offset="0" stop-color="#cdb8a2"/><stop offset=".4" stop-color="#a08670"/>
      <stop offset=".8" stop-color="#6e5a4b"/><stop offset="1" stop-color="#4a3a30"/>
    </linearGradient>
    <linearGradient id="${id("hairBack")}" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#8a7260"/><stop offset=".6" stop-color="#5a483c"/><stop offset="1" stop-color="#2a2019" stop-opacity=".15"/>
    </linearGradient>
    <linearGradient id="${id("gold")}" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#ffe2a0"/><stop offset=".4" stop-color="#d49a3c"/>
      <stop offset=".8" stop-color="#8f5a18"/><stop offset="1" stop-color="#4a2c08"/>
    </linearGradient>
    <radialGradient id="${id("core")}" cx=".5" cy=".5" r=".5">
      <stop offset="0" stop-color="#fff"/><stop offset=".3" class="av-acc-stop"/><stop offset="1" class="av-acc-stop" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="${id("glow")}" cx=".5" cy=".5" r=".5">
      <stop offset="0" class="av-acc-stop" stop-opacity=".32"/><stop offset=".55" class="av-acc-stop" stop-opacity=".08"/><stop offset="1" class="av-acc-stop" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="${id("iris")}" cx=".5" cy=".5" r=".5">
      <stop offset="0" stop-color="#05070c"/><stop offset=".32" stop-color="#0b1420"/>
      <stop offset=".4" class="av-acc-stop"/><stop offset=".75" class="av-acc-stop" stop-opacity=".6"/><stop offset="1" stop-color="#0a1422"/>
    </radialGradient>
    <linearGradient id="${id("sclera")}" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#b6a9b0"/><stop offset=".45" stop-color="#f4f1f3"/><stop offset="1" stop-color="#ddd6da"/>
    </linearGradient>
    <linearGradient id="${id("lip")}" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#b8576a"/><stop offset="1" stop-color="#7a2b40"/>
    </linearGradient>
    <radialGradient id="${id("blush")}" cx=".5" cy=".5" r=".5">
      <stop offset="0" stop-color="#ff7a9a" stop-opacity=".5"/><stop offset="1" stop-color="#ff7a9a" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="${id("soft")}" cx=".5" cy=".5" r=".5">
      <stop offset="0" stop-color="#6e4a4e" stop-opacity=".3"/><stop offset="1" stop-color="#6e4a4e" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="${id("hi")}" cx=".5" cy=".5" r=".5">
      <stop offset="0" stop-color="#fff" stop-opacity=".6"/><stop offset="1" stop-color="#fff" stop-opacity="0"/>
    </radialGradient>
    <linearGradient id="${id("visor")}" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" class="av-acc-stop" stop-opacity=".42"/><stop offset=".5" class="av-acc-stop" stop-opacity=".14"/><stop offset="1" class="av-acc-stop" stop-opacity=".32"/>
    </linearGradient>
    <linearGradient id="${id("scan")}" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" class="av-acc-stop" stop-opacity="0"/><stop offset=".85" class="av-acc-stop" stop-opacity=".5"/><stop offset="1" stop-color="#fff" stop-opacity=".95"/>
    </linearGradient>
    <linearGradient id="${id("fadeG")}" gradientUnits="userSpaceOnUse" x1="0" y1="430" x2="0" y2="506">
      <stop offset="0" stop-color="#fff"/><stop offset="1" stop-color="#000"/>
    </linearGradient>
    <mask id="${id("fade")}" maskUnits="userSpaceOnUse" x="-100" y="-100" width="600" height="700">
      <rect x="-100" y="-100" width="600" height="700" fill="${url("fadeG")}"/>
    </mask>
    <clipPath id="${id("faceClip")}"><path d="${face}"/></clipPath>
    <clipPath id="${id("slotClip")}"><path d="${slot}"/></clipPath>
    <clipPath id="${id("eyeClipL")}"><path id="eyeClipL"/></clipPath>
    <clipPath id="${id("eyeClipR")}"><path id="eyeClipR"/></clipPath>
    <clipPath id="${id("visorClip")}"><path d="M134 160 C160 150 240 150 266 160 L268 196 C240 206 160 206 132 196 Z"/></clipPath>
  </defs>

  <g id="halo" transform="translate(${HALO.x} ${HALO.y})">
    <circle r="190" fill="${url("glow")}" id="haloGlow"/>
    <circle r="152" fill="none" class="av-acc-stroke" stroke-width="1" stroke-dasharray="1.5 5.5" opacity=".45" id="ring1"/>
    <circle r="140" fill="none" class="av-acc-stroke" stroke-width="2.4" stroke-dasharray="120 26 14 26 60 40" opacity=".4" id="ring2"/>
    <circle r="128" fill="none" class="av-acc-stroke" stroke-width=".8" opacity=".22"/>
    <g id="ring3"><circle r="166" fill="none" class="av-acc-stroke" stroke-width="4" stroke-dasharray="40 220 26 236" stroke-linecap="round" opacity=".55"/></g>
    <g id="eq">${eq}</g>
    <g id="orbit" opacity="0">
      <circle r="4" cx="146" class="av-acc-fill"/><circle r="2.5" cx="-146" class="av-acc-fill" opacity=".7"/><circle r="2" cy="146" class="av-acc-fill" opacity=".6"/>
    </g>
    <g id="ping" opacity="0"><circle r="150" fill="none" class="av-acc-stroke" stroke-width="2"/></g>
  </g>

  <g id="body" mask="${url("fade")}">
    <g id="hairBack">
      <path d="M200 70 C130 70 104 124 106 190 C108 262 102 330 84 402 C118 398 142 370 152 322 L248 322 C258 370 282 398 316 402 C298 330 292 262 294 190 C296 124 270 70 200 70 Z" fill="${url("hairBack")}"/>
      <path d="M120 200 C118 260 114 320 100 380 M280 200 C282 260 286 320 300 380 M132 220 C132 280 128 330 120 370" fill="none" stroke="#c4ab94" stroke-width=".8" opacity=".35"/>
    </g>

    <g id="torso">
      <!-- cuello mecánico -->
      <path d="M180 236 L176 352 L224 352 L220 236 Z" fill="${url("mech")}"/>
      <g fill="${url("metal")}">
        <rect x="186" y="270" width="28" height="6" rx="2"/><rect x="185" y="282" width="30" height="6" rx="2"/>
        <rect x="184" y="294" width="32" height="6" rx="2"/><rect x="183" y="306" width="34" height="6" rx="2"/>
      </g>
      <path d="${cableL}" fill="none" stroke="${url("gold")}" stroke-width="2.2" stroke-linecap="round"/>
      <path d="${mirror(cableL)}" fill="none" stroke="${url("gold")}" stroke-width="2.2" stroke-linecap="round"/>
      <g transform="translate(200 326)">
        <circle r="16" fill="${url("core")}" opacity=".55" class="av-throat"/>
        <circle r="8" fill="#0d1016" stroke="#9aa2b2" stroke-width="1.6"/>
        <circle r="4.5" class="av-acc-fill"/>
      </g>
      <!-- base del torso: mecánica oscura -->
      <path d="M36 506 C36 430 66 386 124 364 C150 354 166 344 176 330 L224 330 C234 344 250 354 276 364 C334 386 364 430 364 506 Z" fill="${url("mech")}"/>
      <path d="M200 350 L200 506 M186 370 L186 506 M214 370 L214 506" stroke="#2f3542" stroke-width="3"/>
      <path d="M170 400 C184 420 190 440 188 470 M230 400 C216 420 210 440 212 470 M160 430 C176 450 180 470 178 506 M240 430 C224 450 220 470 222 506"
        fill="none" stroke="${url("gold")}" stroke-width="1.8" opacity=".9"/>
      <g fill="none" stroke-width="1.1">
        <path d="M150 440 L130 460 L130 506 M250 440 L270 460 L270 506" class="av-acc-stroke av-pulse"/>
      </g>
      <!-- placas blancas -->
      <path d="${padL}" fill="${url("white")}" stroke="#7e8596" stroke-width=".8"/>
      <path d="${mirror(padL)}" fill="${url("white")}" stroke="#7e8596" stroke-width=".8"/>
      <path d="M56 430 C62 404 78 386 100 376 L156 360" fill="none" stroke="#fff" stroke-width="2.5" opacity=".8"/>
      <path d="${mirror("M56 430 C62 404 78 386 100 376 L156 360")}" fill="none" stroke="#fff" stroke-width="2.5" opacity=".6"/>
      <path d="M76 448 C84 422 104 402 138 390 M66 410 L84 424" fill="none" stroke="#8c93a3" stroke-width=".8"/>
      <path d="${mirror("M76 448 C84 422 104 402 138 390 M66 410 L84 424")}" fill="none" stroke="#8c93a3" stroke-width=".8"/>
      <path d="${chestL}" fill="${url("white")}" stroke="#7e8596" stroke-width=".8"/>
      <path d="${mirror(chestL)}" fill="${url("white")}" stroke="#7e8596" stroke-width=".8"/>
      <path d="${collarL}" fill="${url("white")}" stroke="#7e8596" stroke-width=".8"/>
      <path d="${mirror(collarL)}" fill="${url("white")}" stroke="#7e8596" stroke-width=".8"/>
      <path d="M182 276 C178 300 172 322 160 342" fill="none" stroke="#fff" stroke-width="2" opacity=".85"/>
      <g id="core" transform="translate(200 438)">
        <circle r="30" fill="${url("core")}" id="coreGlow" opacity=".5"/>
        <circle r="13" fill="#0d1016" stroke="${url("metal")}" stroke-width="3"/>
        <circle r="7.5" class="av-acc-fill" id="coreIn"/>
        <circle r="3" fill="#fff" opacity=".85"/>
      </g>
    </g>

    <g id="head">
      <path d="M176 262 C184 286 216 286 224 262 L222 290 L178 290 Z" fill="${url("chin")}"/>

      <g id="hairMid">
        <path id="lockL" d="${lockL}" fill="${url("hair")}"/>
        <path d="${mirror(lockL)}" fill="${url("hair")}"/>
        <g fill="none" stroke-linecap="round" stroke="#e4d2c0" stroke-width=".8" opacity=".45">
          <path d="${strands}"/><path d="${mirror(strands)}"/>
        </g>
      </g>

      <g id="faceG">
        <path d="${face}" fill="${url("skin")}"/>
        <path d="${face}" fill="none" stroke="${url("rim")}" stroke-width="2.4"/>
        <g clip-path="${url("faceClip")}">
          <ellipse cx="146" cy="232" rx="22" ry="40" fill="${url("soft")}" transform="rotate(-12 146 232)"/>
          <ellipse cx="254" cy="232" rx="22" ry="40" fill="${url("soft")}" transform="rotate(12 254 232)"/>
          <ellipse cx="200" cy="292" rx="60" ry="22" fill="${url("soft")}"/>
          <ellipse cx="200" cy="168" rx="62" ry="9" fill="${url("soft")}" opacity=".35"/>
          <ellipse cx="168" cy="207" rx="20" ry="9" fill="${url("hi")}"/>
          <ellipse cx="232" cy="207" rx="20" ry="9" fill="${url("hi")}" opacity=".8"/>
          <ellipse cx="200" cy="140" rx="30" ry="14" fill="${url("hi")}" opacity=".6"/>
          <ellipse cx="200" cy="268" rx="13" ry="6" fill="${url("hi")}" opacity=".6"/>
          <g class="av-acc-fill" id="marks"></g>
          <ellipse id="blushL" cx="164" cy="222" rx="20" ry="11" fill="${url("blush")}" opacity="0"/>
          <ellipse id="blushR" cx="236" cy="222" rx="20" ry="11" fill="${url("blush")}" opacity="0"/>
          <rect id="scanBar" x="120" y="-40" width="160" height="40" fill="${url("scan")}" opacity="0"/>
        </g>

        <g id="nose" fill="none" stroke-linecap="round">
          <path d="M193 196 C192 208 190 216 189 221" stroke="#9a7478" stroke-width="2" opacity=".12"/>
          <path d="M207 196 C208 208 210 216 211 221" stroke="#9a7478" stroke-width="2" opacity=".2"/>
          <path d="M199.5 198 C200 208 200 214 200 219" stroke="#fff" stroke-width="2.2" opacity=".35"/>
          <path d="M191 226 C193 231 197 232 200 231 C203 232 207 231 209 226" stroke="#8a5a62" stroke-width="1.3" opacity=".55"/>
          <ellipse cx="200" cy="226" rx="4.5" ry="3" fill="#fff" stroke="none" opacity=".35"/>
        </g>

        <g id="eyes">
          ${["L", "R"].map((s) => `
          <path id="shade${s}" fill="#9a4a58" opacity=".28"/>
          <path id="sclera${s}" fill="${url("sclera")}"/>
          <g clip-path="${url("eyeClip" + s)}">
            <g id="iris${s}">
              <circle r="8.8" fill="${url("iris")}"/>
              <circle r="8.8" fill="none" stroke="#06101c" stroke-width="1.1"/>
              <circle r="5.6" fill="none" class="av-acc-stroke av-iris-ring" stroke-width=".7" stroke-dasharray="1.6 1.2" opacity=".9"/>
              <circle r="3.1" fill="#020305" id="pupil${s}"/>
              <circle r="2" cx="-3.2" cy="-3.4" fill="#fff" opacity=".95"/>
              <circle r=".9" cx="3" cy="2.6" fill="#fff" opacity=".6"/>
            </g>
            <path id="lidShadow${s}" fill="#3a1a22" opacity=".3"/>
          </g>
          <path id="lash${s}" fill="#1a0c0c"/>
          <path id="lower${s}" fill="none" stroke="#4a2a2a" stroke-width="1" opacity=".55"/>
          <path id="crease${s}" fill="none" stroke="#8a5a60" stroke-width="1" opacity=".5"/>
          <path id="brow${s}" fill="#6a4c3c"/>`).join("")}
        </g>

        <g id="mouthG">
          <path id="mouthIn" fill="#2a0a12"/>
          <path id="teeth" fill="#f3eef2" opacity="0"/>
          <path id="lipUp" fill="${url("lip")}"/>
          <path id="lipLow" fill="${url("lip")}"/>
          <path id="lipHi" fill="#fff" opacity=".4"/>
        </g>

        <g id="visor" opacity="0">
          <g clip-path="${url("visorClip")}">
            <path d="M134 160 C160 150 240 150 266 160 L268 196 C240 206 160 206 132 196 Z" fill="${url("visor")}"/>
            <g id="visorData" class="av-acc-fill" opacity=".75"></g>
          </g>
          <path d="M134 160 C160 150 240 150 266 160" fill="none" class="av-acc-stroke" stroke-width="1.6"/>
          <path d="M132 196 C160 206 240 206 268 196" fill="none" class="av-acc-stroke" stroke-width="1" opacity=".6"/>
        </g>
      </g>

      <g id="hairFront">
        <!-- casco craneal -->
        <path d="${shell}" fill="${url("shellG")}" stroke="#6e7586" stroke-width="1"/>
        <path d="${sideSlot}" fill="#151820"/><path d="${mirror(sideSlot)}" fill="#151820"/>
        <g opacity=".9">
          <path d="M152 80 L172 70 M150 92 L174 80 M154 102 L170 94" stroke="#4a5262" stroke-width="2.4"/>
          <path d="${mirror("M152 80 L172 70 M150 92 L174 80 M154 102 L170 94")}" stroke="#4a5262" stroke-width="2.4"/>
          <circle cx="162" cy="86" r="3.2" fill="none" stroke="${url("gold")}" stroke-width="1.4"/>
          <circle cx="238" cy="86" r="3.2" fill="none" stroke="${url("gold")}" stroke-width="1.4"/>
        </g>
        <path d="${slot}" fill="#0e1118" stroke="#5a6272" stroke-width="1.2"/>
        <g clip-path="${url("slotClip")}">${mech(200, 64)}
          <path d="M190 100 L190 132 M210 100 L210 132" stroke="${url("gold")}" stroke-width="1.4"/>
          <circle cx="200" cy="118" r="18" fill="${url("core")}" id="brainGlow" opacity=".7"/>
        </g>
        <circle cx="200" cy="118" r="6.5" fill="#0d1016" stroke="#9aa2b2" stroke-width="1.4"/>
        <circle cx="200" cy="118" r="4" class="av-acc-fill" id="brainCore"/>
        <path d="M148 70 C170 56 230 56 252 70" fill="none" stroke="#fff" stroke-width="5" stroke-linecap="round" opacity=".7"/>
        <path d="M134 150 C134 122 146 100 166 88" fill="none" stroke="#fff" stroke-width="2.5" stroke-linecap="round" opacity=".55"/>
        <path d="M168 106 C186 102 196 126 200 154 C204 126 214 102 232 106" fill="none" stroke="#9aa1b0" stroke-width="1"/>
        <!-- módulos de las orejas con aletas -->
        ${["L", "R"].map((s) => {
          const g = `<path d="M-6 -18 C4 -20 10 -12 10 0 C10 12 4 20 -6 18 Z" fill="${url("white")}" stroke="#6e7586" stroke-width=".8"/>
            <circle cx="2" r="7" fill="#151820" stroke="#9aa2b2" stroke-width="1.2"/>
            <circle cx="2" r="3.8" fill="none" class="av-acc-stroke" stroke-width="1.8" ${s === "R" ? 'id="earLed"' : 'class="av-acc-stroke av-led"'}/>
            <path d="M4 -18 C10 -40 8 -70 -6 -98" fill="none" stroke="${url("white")}" stroke-width="5" stroke-linecap="round"/>
            <path d="M4 -18 C10 -40 8 -70 -6 -98" fill="none" stroke="#6e7586" stroke-width=".8" stroke-dasharray="2 10"/>
            <circle cx="-6" cy="-98" r="3.5" fill="#9aa2b2"/>`;
          return s === "R" ? `<g transform="translate(270 182)">${g}</g>` : `<g transform="translate(130 182) scale(-1 1)">${g}</g>`;
        }).join("")}
      </g>
    </g>
  </g>
  <g id="zzz" class="av-acc-fill" font-family="monospace" font-weight="700" opacity="0">
    <text x="262" y="112" font-size="14">z</text><text x="276" y="92" font-size="18">z</text><text x="292" y="68" font-size="22">Z</text>
  </g>`;
  return svg;
}

/* ------------------------------------------------------------ partículas (datos y luz) */

class Particles {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.items = [];
    this.resize();
  }

  resize() {
    const r = this.canvas.getBoundingClientRect();
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    this.w = r.width;
    this.h = r.height;
    this.canvas.width = Math.max(1, Math.round(r.width * dpr));
    this.canvas.height = Math.max(1, Math.round(r.height * dpr));
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  spawn(type, box, n = 1, color = [0, 232, 255]) {
    for (let i = 0; i < n && this.items.length < 160; i++) {
      const x = rand(box.x, box.x + box.w);
      const y = type === "sad" ? box.y + rand(0, box.h * 0.3) : rand(box.y + box.h * 0.2, box.y + box.h);
      const base = { type, x, y, life: 0, rot: rand(0, 6.28), vr: rand(-1, 1), color };
      const p = {
        mote:    { vx: rand(-6, 6),   vy: rand(-26, -12), ttl: rand(3, 6),     size: rand(1.2, 2.6) },
        sparkle: { vx: rand(-34, 34), vy: rand(-54, -10), ttl: rand(0.8, 1.6), size: rand(4, 8) },
        heart:   { vx: rand(-10, 10), vy: rand(-32, -16), ttl: rand(2, 3.4),   size: rand(6, 10) },
        petal:   { vx: rand(-40, 40), vy: rand(-30, 30),  ttl: rand(0.8, 1.6), size: rand(4, 9) },
        sad:     { vx: 0,             vy: rand(40, 70),   ttl: rand(1.6, 2.6), size: rand(6, 14) },
        dust:    { vx: rand(-5, 5),   vy: rand(-8, -2),   ttl: rand(3, 5),     size: rand(1.5, 2.5) },
      }[type];
      this.items.push({ ...base, ...p });
    }
  }

  step(dt) {
    const ctx = this.ctx;
    ctx.clearRect(0, 0, this.w, this.h);
    this.items = this.items.filter((p) => (p.life += dt) < p.ttl);
    for (const p of this.items) {
      p.x += p.vx * dt;
      p.y += p.vy * dt;
      p.rot += p.vr * dt * 2;
      const t = p.life / p.ttl;
      const a = Math.sin(Math.PI * t);
      const [r, g, b] = p.color;
      ctx.save();
      ctx.translate(p.x, p.y);
      ctx.globalAlpha = a;
      ctx.shadowColor = `rgb(${r},${g},${b})`;
      ctx.shadowBlur = 8;
      switch (p.type) {
        case "mote":            // dato flotando: cuadradito
          ctx.fillStyle = `rgba(${r},${g},${b},.9)`;
          ctx.fillRect(-p.size / 2, -p.size / 2, p.size, p.size);
          break;
        case "sparkle": {        // destello en cruz
          const s = p.size * (0.6 + 0.4 * Math.sin(p.life * 14));
          ctx.strokeStyle = "#fff";
          ctx.lineWidth = 1.4;
          ctx.beginPath(); ctx.moveTo(-s, 0); ctx.lineTo(s, 0); ctx.moveTo(0, -s); ctx.lineTo(0, s); ctx.stroke();
          ctx.strokeStyle = `rgba(${r},${g},${b},.9)`;
          ctx.strokeRect(-s * 0.35, -s * 0.35, s * 0.7, s * 0.7);
          break;
        }
        case "heart": {          // corazón de neón (contorno)
          const s = p.size;
          ctx.rotate(Math.sin(p.life * 2) * 0.3);
          ctx.strokeStyle = "#ff5fa8";
          ctx.shadowColor = "#ff2a8d";
          ctx.lineWidth = 1.8;
          ctx.beginPath();
          ctx.moveTo(0, s * 0.35);
          ctx.bezierCurveTo(-s, -s * 0.4, -s * 0.4, -s * 1.1, 0, -s * 0.45);
          ctx.bezierCurveTo(s * 0.4, -s * 1.1, s, -s * 0.4, 0, s * 0.35);
          ctx.stroke();
          break;
        }
        case "petal":            // esquirla roja (enojo / glitch)
          ctx.rotate(p.rot);
          ctx.fillStyle = "rgba(255, 40, 80, .9)";
          ctx.shadowColor = "#ff2850";
          ctx.beginPath(); ctx.moveTo(0, -p.size); ctx.lineTo(p.size * 0.4, p.size * 0.6); ctx.lineTo(-p.size * 0.4, p.size * 0.3); ctx.fill();
          break;
        case "sad":              // lluvia digital
          ctx.fillStyle = "rgba(110, 160, 255, .75)";
          ctx.shadowColor = "#5080ff";
          ctx.fillRect(-0.7, 0, 1.4, p.size);
          break;
        case "dust":
          ctx.fillStyle = "rgba(190, 200, 210, .6)";
          ctx.shadowBlur = 0;
          ctx.fillRect(-p.size / 2, -p.size / 2, p.size, p.size);
          break;
      }
      ctx.restore();
    }
  }
}

/* ------------------------------------------------------------ gestos */

/* Cada gesto devuelve, para un progreso p (0..1), lo que suma a la pose. Los nombres se mantienen
   (el agente los pide así); en la androide algunos se reinterpretan: "sword" es un escaneo,
   "spin" un giro del halo, "present" proyecta hacia el monitor. */
const GESTURES = {
  jump: { dur: 1, start: (a) => a.ping(), f: (p) => {
    const crouch = Math.sin(Math.PI * clamp(p / 0.36, 0, 1));
    const air = Math.sin(Math.PI * clamp((p - 0.16) / 0.62, 0, 1));
    return { dy: 6 * crouch * (1 - air) - 30 * air, haloBoost: air, happy: 0.6, smile: 0.9 };
  } },
  spin: { dur: 1.2, start: (a) => { a.burst("sparkle", 5); a.glitch(0.25); }, f: (p) => ({ haloSpin: 720 * smooth(p), haloBoost: env(p), headRot: 4 * Math.sin(p * TAU) }) },
  wave: { dur: 1.8, start: (a) => { a.ping(); setTimeout(() => a.ping(), 500); }, f: (p) => { const w = env(p, 0.15, 0.2); return { headRot: 6 * w * Math.sin(p * Math.PI * 3), happy: 0.5 * w, smile: 0.85 }; } },
  nod: { dur: 0.95, f: (p) => { const w = env(p, 0.1, 0.2); return { headDy: 6 * Math.max(0, Math.sin(p * TAU * 2)) * w, headRot: 1.5 * Math.sin(p * TAU * 2) * w }; } },
  shake: { dur: 1, f: (p) => { const w = env(p, 0.1, 0.2); return { headDx: 6 * Math.sin(p * TAU * 3) * w, headRot: 4 * Math.sin(p * TAU * 3) * w, gazeX: -Math.sin(p * TAU * 3) * w }; } },
  bow: { dur: 1.7, f: (p) => { const w = env(p, 0.3, 0.3); return { headDy: 18 * w, dy: 4 * w, open: 1 - 0.8 * w, haloBoost: -0.5 * w }; } },
  dance: { dur: 3, start: (a) => a.burst("mote", 10), f: (p) => {
    const w = env(p, 0.1, 0.15), ph = p * TAU * 3;
    return { dx: 12 * Math.sin(ph) * w, rot: 4 * Math.sin(ph) * w, dy: -7 * Math.abs(Math.cos(ph)) * w, headRot: -6 * Math.sin(ph) * w,
             happy: w, smile: 0.9, haloSpin: 120 * p, haloBoost: 0.6 * w * Math.abs(Math.sin(ph * 2)) };
  } },
  sword: { dur: 1.8, start: (a) => a.burst("petal", 4), f: (p) => { const w = env(p, 0.2, 0.2); return { scan: smooth((p - 0.1) / 0.75), eyeFlare: w, headRot: -2 * w, haloBoost: 0.7 * w }; } },
  shy: { dur: 2.5, start: (a) => a.burst("heart", 2), f: (p) => { const w = env(p, 0.2, 0.25); return { headRot: -8 * w, headDx: -4 * w, blush: w, happy: 0.5 * w, gazeX: -0.8, gazeY: 0.6 }; } },
  celebrate: { dur: 2.1, start: (a) => { a.burst("sparkle", 14); a.ping(); }, f: (p) => {
    const w = env(p, 0.05, 0.12), q = (p * 2) % 1;
    return { dy: -26 * Math.sin(Math.PI * q) * w, haloSpin: 360 * smooth(p), haloBoost: w, happy: 1, smile: 1 };
  } },
  shiver: { dur: 1.4, start: (a) => a.glitch(1.2), f: (p) => { const w = env(p, 0.1, 0.2); return { dx: Math.sin(p * 90) * 2.4 * w, headDx: Math.sin(p * 113) * 1.4 * w, open: 1 + 0.12 * w }; } },
  wink: { dur: 1.2, f: (p) => { const w = env(p, 0.15, 0.3); return { wink: w, smile: 0.85, headRot: 5 * w, blush: 0.4 * w }; } },
  kiss: { dur: 2, start: (a) => setTimeout(() => a.burst("heart", 7), 800), f: (p) => {
    const w = env(p, 0.2, 0.25);
    return { kiss: w, headRot: 5 * w, blush: 0.8 * w, open: 1 - 0.6 * w };
  } },
  hairflip: { dur: 1.6, start: (a) => { a.hair.v += 90; }, f: (p) => { const w = env(p, 0.2, 0.3); return { headRot: -9 * w, headDx: -3 * w, smile: 0.75, open: 1 - 0.3 * w }; } },
  present: { dur: 2.2, start: (a) => a.ping(), f: (p) => { const w = env(p, 0.2, 0.25); return { smile: 0.65, headRot: 4 * w, headDx: 3 * w, gazeX: 0.9 * w, haloBoost: 0.5 * w }; } },
  sigh: { dur: 2, start: (a) => setTimeout(() => a.burst("dust", 6), 700), f: (p) => {
    const inhale = smooth(p / 0.35), exhale = smooth((p - 0.35) / 0.4), back = 1 - smooth((p - 0.75) / 0.25);
    return { dy: (-3 * inhale + 6 * exhale) * back, headDy: (-2 * inhale + 7 * exhale) * back, open: 1 - 0.6 * exhale * back, mouthAdd: 0.12 * exhale * back, haloBoost: -0.6 * exhale * back };
  } },
};

/* Gestos espontáneos según el ánimo, para que se sienta viva cuando no hablan. */
const IDLE_GESTURES = { neutral: ["nod", "wink", "hairflip", "present"], joy: ["jump", "spin", "dance"], love: ["shy", "kiss", "wink"], sad: ["sigh"], tired: ["sigh"], angry: ["sword", "shake"], surprised: [] };

const NO_GESTURE = { dx: 0, dy: 0, rot: 0, headDx: 0, headDy: 0, headRot: 0, happy: 0, blush: 0, open: 1, smile: null, gazeX: null, gazeY: null,
                     mouthAdd: 0, wink: 0, kiss: 0, haloSpin: 0, haloBoost: 0, scan: 0, eyeFlare: 0, w: 0 };

/* ------------------------------------------------------------ rig */

export class Avatar {
  constructor(container, canvas) {
    this.container = container;
    this.uid = ++instances;
    this.svg = buildSVG(this.uid);
    container.appendChild(this.svg);
    this.particles = new Particles(canvas);
    const q = (id) => this.svg.querySelector("#" + id);
    this.els = Object.fromEntries(
      ["halo", "haloGlow", "ring1", "ring2", "ring3", "eq", "orbit", "ping", "body", "hairBack", "torso", "head", "faceG", "hairFront", "lockL",
       "eyeClipL", "eyeClipR", "scleraL", "scleraR", "irisL", "irisR", "lidShadowL", "lidShadowR", "lashL", "lashR", "lowerL", "lowerR",
       "creaseL", "creaseR", "shadeL", "shadeR", "browL", "browR", "pupilL", "pupilR",
       "mouthIn", "teeth", "lipUp", "lipLow", "lipHi", "blushL", "blushR", "visor", "visorData", "scanBar", "marks",
       "coreGlow", "coreIn", "earLed", "brainGlow", "brainCore", "zzz"].map((k) => [k, q(k)]));
    this.eqPaths = [...this.els.eq.children];
    this.buildVisorData();

    this.mood = "neutral";
    this.activity = "idle";
    this.p = { ...MOODS.neutral };
    this.accent = [...MOODS.neutral.accent];
    this.t = 0;
    this.gaze = { x: 0, y: 0, tx: 0, ty: 0, until: 0 };
    this.pointer = null;
    this.blink = { next: 2, phase: -1 };
    this.mouthLevel = 0;
    this.inputLevel = 0;
    this.mouthOpen = 0;
    this.eqLevel = new Float32Array(72);
    this.poke = { amt: 0, vel: 0, happyUntil: -1, blushUntil: -1, annoyedUntil: -1, count: 0, last: -9 };
    this.hair = { a: 0, v: 0 };
    this.prevHeadX = 0;
    this.haloAngle = 0;
    this.pingAt = -9;
    this.glitchUntil = 0;
    this.surpriseUntil = -1;
    this.gestures = [];
    this.lastActive = performance.now();
    this.drowsy = false;
    this.visorOn = 0;
    this.compact = 0;
    this.compactTarget = 0;
    this.reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
    this.svg.dataset.act = "idle";

    this.bindInput();
    this._last = performance.now();
    this._loop = this._loop.bind(this);
    requestAnimationFrame(this._loop);
    new ResizeObserver(() => this.particles.resize()).observe(canvas);
  }

  buildVisorData() {
    // Renglones de "código" que corren por el visor mientras trabaja.
    let html = "";
    for (let row = 0; row < 7; row++) {
      let x = 120 + rand(0, 20);
      while (x < 420) {
        const w = rand(4, 22);
        html += `<rect x="${f1(x)}" y="${164 + row * 5}" width="${f1(w)}" height="2" opacity="${rand(0.35, 1).toFixed(2)}"/>`;
        x += w + rand(3, 9);
      }
    }
    this.els.visorData.innerHTML = html;
  }

  /* ---------- API ---------- */

  setMood(mood) {
    if (!MOODS[mood] || mood === this.mood) return;
    this.mood = mood;
    this.wake();
    this.glitch(0.18);
    if (mood === "surprised") this.surpriseUntil = this.t + 2.4;
    if (mood === "joy") this.burst("sparkle", 8);
    if (mood === "love") this.burst("heart", 5);
    if (mood === "angry") this.burst("petal", 10);
    if (mood === "sad") this.burst("sad", 8);
  }

  setActivity(activity) {
    if (!ACTIVITY[activity] || activity === this.activity) return;
    this.activity = activity;
    this.svg.dataset.act = activity;
    if (activity !== "sleeping") this.wake();
  }

  /** Encola un gesto. Devuelve false si no existe. */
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
    if (!cur.started) {
      cur.started = true;
      g.start?.(this);
    }
    cur.p += dt / g.dur;
    if (cur.p >= 1) {
      this.gestures.shift();
      return NO_GESTURE;
    }
    return { ...NO_GESTURE, ...g.f(cur.p), w: env(cur.p, 0.14, 0.2) };
  }

  setMonitor(on) { this.monitorOn = !!on; }
  /** 0..1 — volumen de la voz del agente principal (labios, halo). */
  setMouthLevel(v) { this.mouthLevel = v; }
  /** Forma de la boca mientras habla ({open, wide, round, teeth}) o null. */
  setMouthShape(s) { this.shapeIn = s; }
  /** 0..1 — volumen del micrófono mientras escucha. */
  setInputLevel(v) { this.inputLevel = v; }
  /** 0 = busto, 1 = primer plano del rostro. */
  setCompact(on) { this.compactTarget = on ? 1 : 0; }

  wake() {
    this.lastActive = performance.now();
    this.drowsy = false;
  }

  burst(type, n) {
    this.particles.spawn(type, this.box(), n, this.accent.map(Math.round));
  }

  /** Onda que sale del halo. */
  ping() { this.pingAt = this.t; }

  /** Falla de señal holográfica por unos instantes. */
  glitch(sec = 0.3) {
    if (this.reduced) return;
    this.glitchUntil = Math.max(this.glitchUntil, this.t + sec);
  }

  /* ---------- interacción ---------- */

  bindInput() {
    const onMove = (e) => {
      const r = this.svg.getBoundingClientRect();
      const cx = r.left + r.width / 2;
      const cy = r.top + r.height * 0.36;
      this.pointer = {
        x: clamp((e.clientX - cx) / (r.width * 0.6), -1, 1),
        y: clamp((e.clientY - cy) / (r.height * 0.6), -1, 1),
        at: this.t,
      };
    };
    window.addEventListener("pointermove", onMove, { passive: true });
    window.addEventListener("pointerdown", onMove, { passive: true });

    let stroke = 0;
    this.svg.addEventListener("pointerdown", () => {
      stroke = 0;
      this.onPoke();
    });
    this.svg.addEventListener("pointermove", (e) => {
      if (e.buttons || e.pointerType === "touch") {
        stroke += Math.abs(e.movementX || 0) + Math.abs(e.movementY || 0);
        if (stroke > 220) {   // caricia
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
      this.glitch(0.4);
    } else if (this.poke.count >= 6) {
      this.poke.annoyedUntil = now + 2.2;
      this.burst("petal", 6);
      this.glitch(0.5);
      this.poke.count = 0;
    } else {
      this.poke.happyUntil = now + 1.3;
      this.burst("sparkle", 3);
      this.ping();
    }
    this.onpoke?.();
  }

  /* ---------- geometría ---------- */

  box() {
    const r = this.svg.getBoundingClientRect();
    const c = this.particles.canvas.getBoundingClientRect();
    return { x: r.left - c.left + r.width * 0.12, y: r.top - c.top + r.height * 0.05, w: r.width * 0.76, h: r.height * 0.8 };
  }

  /** Ojo almendrado: forma (clip), sombra del párpado, delineado con cola, pliegue, ceja y posición del iris. */
  eye(s, e, p, o, gx, gy, flare) {
    const { cx, side } = e;
    const cy = EYE.cy;
    const angry = Math.max(0, -p.browAng), sad = Math.max(0, p.browAng);
    const P = (x, y) => `${f1(x)} ${f1(y)}`;
    const I = { x: cx - side * 15, y: cy + 1.5 };                          // lagrimal
    const O = { x: cx + side * 17.5, y: cy - 3 - 1.2 * (1 - sad) };         // rabillo
    const hu = 11.5 * o;
    const hl = (6.2 - 3.6 * p.happy) * Math.min(1, o * 2.2 + 0.05);
    const huIn = hu * (1 - 0.4 * angry), huOut = hu * (1 - 0.3 * sad);
    // párpado superior (I → O) y su inverso; párpado inferior (O → I)
    const oc = Math.min(o, 1), shut = (1 - oc) * 3.5;   // cerrado: el párpado forma una curva hacia abajo
    const u1 = { x: I.x + side * 7, y: I.y - huIn - 2 * oc + shut }, u2 = { x: O.x - side * 9, y: O.y - huOut - oc + shut };
    const l1 = { x: O.x - side * 9, y: O.y + hl + 3 }, l2 = { x: I.x + side * 8, y: I.y + hl + 1 };
    const up = `M${P(I.x, I.y)} C${P(u1.x, u1.y)} ${P(u2.x, u2.y)} ${P(O.x, O.y)}`;
    const shape = `${up} C${P(l1.x, l1.y)} ${P(l2.x, l2.y)} ${P(I.x, I.y)} Z`;
    const els = this.els;
    els["eyeClip" + s].setAttribute("d", shape);
    els["sclera" + s].setAttribute("d", shape);
    // sombra del párpado sobre el globo
    els["lidShadow" + s].setAttribute("d", `${up} L${P(O.x, O.y + 5)} C${P(u2.x, u2.y + 7)} ${P(u1.x, u1.y + 6)} ${P(I.x, I.y + 4)} Z`);
    // delineado: grueso arriba, con cola hacia afuera
    const W = { x: O.x + side * 8.5, y: O.y - 5.5 + 2 * sad };
    els["lash" + s].setAttribute("d", `${up} L${P(W.x, W.y)} L${P(O.x - side * 2, O.y + 1.4)} C${P(u2.x, u2.y + 2.4)} ${P(u1.x, u1.y + 1.8)} ${P(I.x - side * 0.5, I.y + 1)} Z`);
    els["lower" + s].setAttribute("opacity", f1(0.55 * Math.min(1, o * 3)));
    els["lower" + s].setAttribute("d", `M${P(O.x - side * 2, O.y + 2)} C${P(l1.x, l1.y)} ${P(l2.x, l2.y)} ${P(I.x + side * 2, I.y + 1)}`);
    const cr = 5 + 3 * o;
    els["crease" + s].setAttribute("d", `M${P(I.x + side * 2, I.y - cr)} C${P(u1.x + side * 2, u1.y - cr - 1)} ${P(u2.x, u2.y - cr)} ${P(O.x - side, O.y - cr * 0.5)}`);
    // sombra de ojos: del delineado hacia el pliegue
    els["shade" + s].setAttribute("d", `${up} L${P(W.x, W.y)} C${P(u2.x + side * 2, u2.y - 13)} ${P(u1.x, u1.y - 12)} ${P(I.x, I.y)} Z`);
    // iris: sigue la mirada; con el ojo sonriente sube un poco
    const ix = cx + side * 0.5 + gx * 5.5, iy = cy - 1 + gy * 3 - p.happy * 1.5;
    els["iris" + s].setAttribute("transform", `translate(${f1(ix)} ${f1(iy)}) scale(${(1 + 0.08 * flare).toFixed(3)})`);
    els["pupil" + s].setAttribute("r", f1(3.2 - 0.9 * flare - (p.mood === "surprised" ? 0.8 : 0)));
    // ceja: fina, el ángulo cuenta el ánimo
    const by = 156 - p.brow * 7 + (1 - Math.min(o, 1)) * 2;
    const bi = { x: cx - side * 15, y: by + 2 - p.browAng * 4.5 + angry * 2 };
    const bo = { x: cx + side * 21, y: by + 1 + p.browAng * 2.2 };
    const bm = { x: (bi.x + bo.x) / 2 - side * 2, y: Math.min(bi.y, bo.y) - 4 + angry * 2.5 - sad * 1.5 };
    els["brow" + s].setAttribute("d", `M${P(bi.x, bi.y - 2.6)} Q${P(bm.x, bm.y - 2.4)} ${P(bo.x, bo.y)} Q${P(bm.x, bm.y + 1.8)} ${P(bi.x - side * 0.5, bi.y + 2.4)} Z`);
  }

  /** Labios: arco de cupido, apertura con la voz, sonrisa, "O" y beso. */
  lips(p, open, kiss) {
    const { x, y } = MOUTH;
    const P = (a, b) => `${f1(a)} ${f1(b)}`;
    const s = p.smile;
    const w = 17 * (1 - 0.35 * p.round) * (1 - 0.4 * kiss) * (1 + 0.08 * Math.max(0, s));
    const cy = y - s * 5.5;            // comisuras
    const mid = y + 0.6 + s * 1.8;     // centro de la línea de la boca
    const o = open * 15 + p.round * open * 3;
    const k2 = kiss * 2;
    const L = P(x - w, cy), R = P(x + w, cy);
    const a1 = P(x + w * 0.45, mid - o * 0.15), a2 = P(x - w * 0.45, mid - o * 0.15);   // borde interno superior (R → L)
    const b1 = P(x - w * 0.45, mid + o), b2 = P(x + w * 0.45, mid + o);                 // borde interno inferior (L → R)
    const upTop = `M${L} C${P(x - w * 0.55, y - 5 - k2)} ${P(x - 5, y - 7.5 - k2)} ${P(x, y - 5.4 - k2)} C${P(x + 5, y - 7.5 - k2)} ${P(x + w * 0.55, y - 5 - k2)} ${R}`;
    const els = this.els;
    els.lipUp.setAttribute("d", `${upTop} C${a1} ${a2} ${L} Z`);
    els.lipLow.setAttribute("d", `M${L} C${b1} ${b2} ${R} C${P(x + w * 0.55, mid + o + 11 + k2)} ${P(x - w * 0.55, mid + o + 11 + k2)} ${L} Z`);
    els.mouthIn.setAttribute("d", `M${L} C${a2} ${a1} ${R} C${b2} ${b1} ${L} Z`);
    els.teeth.setAttribute("d", `M${P(x - w * 0.6, mid - o * 0.1)} C${P(x - w * 0.3, mid + o * 0.32)} ${P(x + w * 0.3, mid + o * 0.32)} ${P(x + w * 0.6, mid - o * 0.1)} Z`);
    els.teeth.setAttribute("opacity", f1(clamp((o - 3) / 5, 0, 0.9)));
    const hy = mid + o + 5;
    els.lipHi.setAttribute("d", `M${P(x - w * 0.35, hy)} C${P(x - w * 0.1, hy + 2)} ${P(x + w * 0.1, hy + 2)} ${P(x + w * 0.35, hy)} C${P(x + w * 0.1, hy + 1)} ${P(x - w * 0.1, hy + 1)} ${P(x - w * 0.35, hy)} Z`);
  }

  /** Ecualizador radial del halo: barras que crecen con la voz (de ella o tuya). */
  equalizer(level, dt, power) {
    const n = this.eqLevel.length;
    const t = this.t;
    const k = 1 - Math.exp(-dt * 14);
    let d = "";
    for (let i = 0; i < n; i++) {
      const a = (i / n) * TAU - Math.PI / 2;
      const wob = 0.55 + 0.45 * Math.sin(t * 7 + i * 1.7) * Math.sin(t * 3.3 + i * 0.6);
      const target = level * wob * (0.6 + 0.4 * Math.abs(Math.sin(i * 2.3)));
      this.eqLevel[i] = lerp(this.eqLevel[i], target, k);
      const len = 3 + this.eqLevel[i] * 34 * power;
      const r0 = 172;
      const c = Math.cos(a), sn = Math.sin(a);
      d += `M${f1(c * r0)} ${f1(sn * r0)}L${f1(c * (r0 + len))} ${f1(sn * (r0 + len))}`;
    }
    this.eqPaths[0].setAttribute("d", d);
  }

  targets() {
    const t = { ...MOODS[this.mood], ...ACTIVITY[this.activity] };
    const now = this.t;
    const idleFor = (performance.now() - this.lastActive) / 1000;
    const act = this.activity;
    if (act === "idle" && idleFor > 120) this.drowsy = true;
    if (this.drowsy && act === "idle") Object.assign(t, { open: 0.5, brow: -0.15, drop: 5, headTilt: -4, speed: 0.6, power: 0.6 });
    if (now < this.surpriseUntil) Object.assign(t, MOODS.surprised, { accent: t.accent });
    if (now < this.poke.happyUntil) Object.assign(t, { happy: 0.8, smile: 0.95 });
    if (now < this.poke.blushUntil) t.blush = Math.max(t.blush, 0.9);
    if (now < this.poke.annoyedUntil) Object.assign(t, { browAng: -0.8, smile: -0.3, accent: MOODS.angry.accent });
    if (act === "idle" && !this.drowsy && !this.gestures.length && !this.reduced && Math.random() < 1 / (60 * 45)) {
      const list = IDLE_GESTURES[this.mood] || [];
      if (list.length) this.play(list[Math.floor(Math.random() * list.length)]);
    }
    return t;
  }

  _loop(now) {
    requestAnimationFrame(this._loop);
    const dt = Math.min(0.05, Math.max(0, (now - this._last) / 1000));   // el primer cuadro puede venir "antes"
    this._last = now;
    if (document.hidden) return;
    this.t += dt;
    this.update(dt);
    this.particles.step(dt);
  }

  update(dt) {
    const t = this.targets();
    const p = this.p;
    const k = 1 - Math.exp(-dt * 5);
    for (const key of PARAMS) p[key] = lerp(p[key], t[key], k);
    for (let i = 0; i < 3; i++) this.accent[i] = lerp(this.accent[i], t.accent[i], 1 - Math.exp(-dt * 4));
    p.mood = this.mood;
    const g = this.gesture(dt);
    const time = this.t;
    const els = this.els;
    const act = this.activity;
    const sleeping = act === "sleeping";

    // color de acento → variable CSS (iris, halo, costuras, fibras)
    const [ar, ag, ab] = this.accent;
    const power = clamp(p.power * (1 + 0.4 * g.haloBoost), 0.1, 1.6);
    this.svg.style.setProperty("--accent", `rgb(${ar | 0}, ${ag | 0}, ${ab | 0})`);

    // mirada: puntero reciente > actividad > vistazos al azar
    const gz = this.gaze;
    if (this.pointer && time - this.pointer.at < 2.5) {
      gz.tx = this.pointer.x; gz.ty = this.pointer.y * 0.7;
    } else if (act === "thinking") {
      gz.tx = -0.55 + 0.15 * Math.sin(time * 0.7); gz.ty = -0.6;
    } else if (act === "working" || this.monitorOn) {
      gz.tx = 0.6 + 0.25 * Math.sin(time * 2.1); gz.ty = 0.35;
    } else if (time > gz.until) {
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
      b.phase += dt / 0.16;
      blinkMul = b.phase < 0.5 ? 1 - b.phase * 2 : (b.phase - 0.5) * 2;
      if (b.phase >= 1) { b.phase = -1; b.next = time + rand(2.2, 5.5) * (Math.random() < 0.15 ? 0.15 : 1); }
    } else if (time > b.next && !sleeping) b.phase = 0;
    blinkMul = clamp(blinkMul, 0, 1);

    // cuerpo: respiración y vaivén
    const sp = p.speed;
    const breath = Math.sin(time * 1.6 * sp);
    const bob = Math.sin(time * 1.1 * sp) * p.bob;
    const bodyY = p.drop * 0.35 + bob * 0.4 + g.dy;
    els.body.setAttribute("transform", `translate(${f1(g.dx)} ${f1(bodyY)}) rotate(${f1(g.rot)} 200 500)`);
    els.torso.setAttribute("transform", `translate(0 ${f1(-breath * 1.2)}) scale(1 ${(1 + breath * 0.006).toFixed(4)})`);

    // cabeza: inclinación + mirada (parallax) + golpecito + gestos
    this.poke.vel += (-this.poke.amt * 60 - this.poke.vel * 9) * dt;
    this.poke.amt += this.poke.vel * dt;
    let jitter = 0;
    if (time < this.glitchUntil) jitter = (Math.random() - 0.5) * 7;
    const headRot = p.headTilt * 0.5 + Math.sin(time * 0.7 * sp) * 1.2 + gz.x * 3 + g.headRot + this.poke.amt * 2;
    const headX = gz.x * 3 + g.headDx + jitter;
    const headY = p.drop * 0.6 + bob * 0.6 + g.headDy - this.poke.amt * 1.5 + gz.y * 1.5;
    els.head.setAttribute("transform", `translate(${f1(headX)} ${f1(headY)}) rotate(${f1(headRot)} 200 290)`);
    els.faceG.setAttribute("transform", `translate(${f1(gz.x * 2.2)} ${f1(gz.y * 1.2)})`);
    els.hairFront.setAttribute("transform", `translate(${f1(gz.x * 2.6)} ${f1(gz.y * 1.3)})`);

    // pelo con inercia (resorte que sigue el movimiento de la cabeza)
    const hv = (headX - this.prevHeadX) / Math.max(dt, 0.001);
    this.prevHeadX = headX;
    this.hair.v += (-this.hair.a * 40 - this.hair.v * 6 - hv * 0.4) * dt;
    this.hair.a += this.hair.v * dt;
    this.hair.a = clamp(this.hair.a, -14, 14);
    const sway = Math.sin(time * 0.9 * sp) * 1.2;
    els.hairBack.setAttribute("transform", `translate(${f1(headX * 0.6 - gz.x * 2)} ${f1(headY * 0.8)}) rotate(${f1(this.hair.a * 0.5 + sway + headRot * 0.6)} 200 110)`);
    els.lockL.setAttribute("transform", `rotate(${f1(this.hair.a * 0.8 + sway * 1.5)} 148 160)`);

    // ojos
    let open = clamp(p.open * g.open, 0, 1.25) * blinkMul;
    const flare = g.eyeFlare;
    this.eye("L", EYE.L, p, clamp(open * (1 - g.wink * 0.95), 0, 1.25), gz.x, gz.y, flare);
    this.eye("R", EYE.R, p, open, gz.x, gz.y, flare);

    // boca
    const smileT = g.smile !== null ? lerp(p.smile, g.smile, g.w) : p.smile;
    const speakLevel = clamp(this.mouthLevel * 1.1, 0, 1);
    const target = clamp(p.mouth + speakLevel * 0.85 + g.mouthAdd, 0, 1);
    this.mouthOpen = lerp(this.mouthOpen, target, 1 - Math.exp(-dt * 22));
    this.shapeRound = lerp(this.shapeRound || 0, this.shapeIn?.round || 0, 1 - Math.exp(-dt * 18));
    this.lips({ ...p, smile: smileT, happy: p.happy, round: Math.max(p.round, this.shapeRound) }, this.mouthOpen, g.kiss);

    // rubor y marcas
    const blush = clamp(Math.max(p.blush, g.blush), 0, 1);
    els.blushL.setAttribute("opacity", f1(blush));
    els.blushR.setAttribute("opacity", f1(blush));
    els.marks.setAttribute("opacity", f1(0.35 + 0.5 * power * (0.8 + 0.2 * Math.sin(time * 2))));

    // halo: giro, anillos, ecualizador, órbitas, onda
    const spin = act === "thinking" ? 70 : act === "working" ? 45 : 8;
    this.haloAngle += spin * dt * sp;
    const ha = this.haloAngle + g.haloSpin;
    els.ring1.setAttribute("transform", `rotate(${f1(ha * 0.5)})`);
    els.ring2.setAttribute("transform", `rotate(${f1(-ha * 0.8)})`);
    els.ring3.setAttribute("transform", `rotate(${f1(ha * 1.6)})`);
    els.haloGlow.setAttribute("opacity", f1(clamp(0.55 * power + 0.5 * this.mouthLevel, 0, 1.2)));
    els.halo.setAttribute("opacity", f1(clamp(0.35 + 0.6 * power, 0.15, 1)));
    const level = act === "speaking" || this.mouthLevel > 0.02 ? this.mouthLevel : act === "listening" ? this.inputLevel : 0.06 * power;
    this.equalizer(level, dt, power);
    els.orbit.setAttribute("opacity", f1(act === "thinking" ? 1 : 0));
    els.orbit.setAttribute("transform", `rotate(${f1(-ha * 2.4)})`);
    const pg = (time - this.pingAt) / 1.1;
    if (pg >= 0 && pg < 1) {
      els.ping.setAttribute("opacity", f1(1 - pg));
      els.ping.setAttribute("transform", `scale(${(0.85 + pg * 0.5).toFixed(3)})`);
    } else els.ping.setAttribute("opacity", "0");

    // núcleo del pecho y auricular laten con la voz
    const pulse = 0.5 + 0.5 * Math.sin(time * 2.2 * sp);
    els.coreGlow.setAttribute("opacity", f1(clamp((0.35 + 0.25 * pulse + 0.7 * this.mouthLevel) * power, 0, 1)));
    els.coreIn.setAttribute("opacity", f1(clamp(0.6 + 0.4 * power, 0, 1)));
    els.brainGlow.setAttribute("opacity", f1(clamp((0.45 + 0.35 * pulse + 0.6 * this.mouthLevel) * power, 0, 1)));
    els.brainCore.setAttribute("opacity", f1(clamp(0.55 + 0.45 * power, 0, 1)));
    els.earLed.setAttribute("opacity", f1(clamp(0.4 + 0.6 * Math.max(this.mouthLevel, act === "listening" ? this.inputLevel : 0, 0.3 * pulse) * power, 0, 1)));

    // visor de datos: baja mientras trabaja
    this.visorOn = lerp(this.visorOn, act === "working" ? 1 : 0, 1 - Math.exp(-dt * 6));
    els.visor.setAttribute("opacity", f1(this.visorOn));
    els.visor.setAttribute("transform", `translate(0 ${f1((1 - this.visorOn) * -22)})`);
    if (this.visorOn > 0.01) els.visorData.setAttribute("transform", `translate(${f1(-((time * 60) % 120))} 0)`);

    // barra de escaneo (gesto "sword")
    els.scanBar.setAttribute("opacity", f1(g.scan > 0 && g.scan < 1 ? 1 : 0));
    els.scanBar.setAttribute("y", f1(70 + g.scan * 230 - 40));

    // dormida
    els.zzz.setAttribute("opacity", sleeping ? "1" : "0");
    if (sleeping) {
      [...els.zzz.children].forEach((c, i) => {
        const ph = (time * 0.45 + i * 0.33) % 1;
        c.setAttribute("opacity", f1(Math.sin(Math.PI * ph)));
        c.setAttribute("transform", `translate(${f1(ph * 10)} ${f1(-ph * 16)})`);
      });
    }

    // glitch
    this.svg.classList.toggle("is-glitch", time < this.glitchUntil);

    // motas de datos de fondo
    if (!this.reduced && Math.random() < dt * (act === "working" ? 3 : 0.8) * power) this.burst("mote", 1);

    // primer plano en modo compacto
    this.compact = lerp(this.compact, this.compactTarget, 1 - Math.exp(-dt * 6));
    const vb = [lerp(0, 110, this.compact), lerp(-6, 118, this.compact), lerp(400, 180, this.compact), lerp(506, 150, this.compact)];
    this.svg.setAttribute("viewBox", vb.map((v) => v.toFixed(1)).join(" "));
  }
}

/* Compartido con el avatar fotográfico (avatar.js). */
export { MOODS, ACTIVITY, GESTURES, IDLE_GESTURES, NO_GESTURE, Particles, env };
