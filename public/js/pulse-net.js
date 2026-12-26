// Estilo "Simple" del panel "Estado" (pulse.js): el mismo mapa contado con agentes, tarjetas, servidores y mensajes.
//   Agentes    un busto cada uno, de frente a quien mira; la cara dice el rol (código, lente, visera) y arriba, la burbuja
//              de "está escribiendo" mientras trabaja.
//   Principal  una red de neuronas por la que corren pulsos.
//   Tareas     tarjetas · Servicios: contenedores · Modelos: armario de servidor en casa, nube en internet.
// Cada pieza devuelve lo mismo que su par de pulse-fx.js, así el panel las anima sin saber cuál es.

import {
  BackSide, BoxGeometry, BufferGeometry, CanvasTexture, CylinderGeometry, DoubleSide, EdgesGeometry, ExtrudeGeometry, Float32BufferAttribute,
  Group, LineBasicMaterial, LineSegments, Mesh, PlaneGeometry, RingGeometry, ShaderMaterial, Shape, SphereGeometry, Vector3,
} from "/vendor/three/three.module.js";
import { ADD, arcs, clock, holoMaterial } from "./pulse-fx.js";

const TAU = Math.PI * 2;
const UV = "varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }";

/** Fondo: una sala oscura con un resplandor en el horizonte. */
export function room() {
  const m = new Mesh(new SphereGeometry(190, 32, 20), new ShaderMaterial({ side: BackSide, depthWrite: false,
    vertexShader: "varying vec3 vD; void main(){ vD = normalize(position); gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }",
    fragmentShader: `varying vec3 vD; void main(){ float h = normalize(vD).y; vec3 c = mix(vec3(.003, .005, .012), vec3(.006, .022, .045), exp(-h * h * 9.));
      gl_FragColor = vec4(c, 1.); }` }));
  m.renderOrder = -2;
  return m;
}

// ---------------------------------------------------------------- agentes
function roundRect(w, h, r) {
  const s = new Shape(), x = w / 2, y = h / 2;
  s.moveTo(-x + r, -y);
  s.lineTo(x - r, -y); s.absarc(x - r, -y + r, r, -Math.PI / 2, 0);
  s.lineTo(x, y - r); s.absarc(x - r, y - r, r, 0, Math.PI / 2);
  s.lineTo(-x + r, y); s.absarc(-x + r, y - r, r, Math.PI / 2, Math.PI);
  s.lineTo(-x, -y + r); s.absarc(-x + r, -y + r, r, Math.PI, Math.PI * 1.5);
  return s;
}
const FACE = { dev: 1, vision: 2, security: 3 };
let parts = null;
function shapes() {
  if (parts) return parts;
  const head = new ExtrudeGeometry(roundRect(0.86, 0.6, 0.22), { depth: 0.34, bevelEnabled: true, bevelSize: 0.07, bevelThickness: 0.07, bevelSegments: 4, curveSegments: 8 })
    .translate(0, 0.42, -0.17);
  const neck = new CylinderGeometry(0.13, 0.17, 0.2, 16).translate(0, -0.02, 0);
  const body = new SphereGeometry(0.66, 32, 12, 0, TAU, 0, Math.PI / 2).scale(1, 0.72, 0.62).translate(0, -0.58, 0);
  const ear = new CylinderGeometry(0.13, 0.13, 0.1, 20).rotateZ(Math.PI / 2);
  const rim = [];                                      // contorno de la base y de la cara
  for (let i = 0; i < 48; i++) for (const k of [i, i + 1]) { const a = (k / 48) * TAU; rim.push(Math.cos(a) * 0.66, -0.58, Math.sin(a) * 0.41); }
  const face = roundRect(0.72, 0.44, 0.15).getPoints(8);
  face.forEach((p, i) => { const q = face[(i + 1) % face.length]; rim.push(p.x, p.y + 0.42, 0.25, q.x, q.y + 0.42, 0.25); });
  const lines = new BufferGeometry();
  lines.setAttribute("position", new Float32BufferAttribute(rim, 3));
  parts = { solid: [head, neck, body, ear.clone().translate(0.55, 0.42, 0), ear.translate(-0.55, 0.42, 0)], lines,
    face: new PlaneGeometry(0.72, 0.44).translate(0, 0.42, 0.255), bubble: new PlaneGeometry(0.86, 0.46).translate(0, 1.2, 0) };
  return parts;
}

export function bot(role, color) {
  const p = shapes(), g = new Group(), skin = holoMaterial(color);
  const solids = p.solid.map((x) => new Mesh(x, skin));
  const lines = new LineSegments(p.lines, new LineBasicMaterial({ ...ADD, color, opacity: 0.6 }));
  const u = { uT: clock, uColor: { value: color.clone() }, uK: { value: 0 }, uRole: { value: FACE[role] || 0 } };
  const face = new Mesh(p.face, new ShaderMaterial({ ...ADD, uniforms: u, vertexShader: UV,
    fragmentShader: `varying vec2 vUv; uniform vec3 uColor; uniform float uT, uK, uRole;
      float seg(vec2 p, vec2 a, vec2 b){ vec2 d = b - a; return length(p - a - d * clamp(dot(p - a, d) / dot(d, d), 0., 1.)); }
      float ink(float d, float w){ return smoothstep(w, w - .018, d); }
      void main(){ vec2 p = (vUv - .5) * vec2(.72, .44); vec2 q = vec2(abs(p.x), p.y);
        float open = mix(.3, 1., smoothstep(.05, .4, uK)) * (1. - .9 * step(.965, fract(uT * .21 + uColor.r)));      // entrecerrados en reposo; cada tanto, parpadean
        float v;
        if (uRole < .5) v = ink(length((q - vec2(.15, 0.)) / vec2(1., open)), .075);
        else if (uRole < 1.5) { q.y = abs(q.y) / open; v = ink(seg(q, vec2(.25, 0.), vec2(.15, .09)), .03); v = max(v, ink(seg(p, vec2(-.03, -.1 * open), vec2(.03, .1 * open)), .026)); }
        else if (uRole < 2.5) { float r = length(p / vec2(1., mix(.75, 1., open))); vec2 e = p - vec2(sin(uT * .9), 0.) * .05 * uK; v = ink(abs(r - .15), .024) + ink(length(e), .062) + .3 * ink(abs(r - .195), .012); }
        else { float x = sin(uT * 2.4) * .2 * uK; v = ink(seg(p, vec2(-.25, 0.), vec2(.25, 0.)), .034 + .02 * open) * .45 + ink(seg(p, vec2(x - .05, 0.), vec2(x + .05, 0.)), .05); }
        gl_FragColor = vec4(mix(uColor, vec3(1.), .35) * v * (.55 + .75 * uK), 1.); }` }));
  const bubble = new Mesh(p.bubble, new ShaderMaterial({ ...ADD, side: DoubleSide, uniforms: u, vertexShader: UV,
    fragmentShader: `varying vec2 vUv; uniform vec3 uColor; uniform float uT, uK;
      void main(){ vec2 p = (vUv - .5) * vec2(.86, .46) - vec2(0., .04); vec2 b = abs(p) - vec2(.2, .03); float d = length(max(b, 0.)) + min(max(b.x, b.y), 0.) - .12;
        float line = smoothstep(.016, .004, abs(d)), fill = smoothstep(.0, -.01, d) * .1, dots = 0.;
        for (int i = 0; i < 3; i++) { float f = max(0., sin(uT * 5. - float(i) * .9)); dots += smoothstep(.04, .025, length(p - vec2(float(i - 1) * .13, f * .035))) * (.4 + .6 * f); }
        float tail = smoothstep(.02, .008, length(p - vec2(-.1, -.2)) - .02);
        gl_FragColor = vec4(uColor * (line * .8 + fill + dots * 1.3 + tail) * smoothstep(.2, .6, uK), 1.); }` }));
  g.add(...solids, lines, face, bubble);
  return { group: g, hull: solids[0], lines, fire: face.material };
}

// ---------------------------------------------------------------- el agente principal
export function brain(color) {
  const g = new Group(), pts = [];
  const u = { uT: clock, uColor: { value: color.clone() }, uAct: { value: 0 }, uFlow: { value: 0 }, uPx: { value: 1 } };
  const shell = (n, r) => { for (let i = 0; i < n; i++) {
    const y = 1 - (2 * (i + 0.5)) / n, q = Math.sqrt(1 - y * y), a = i * 2.39996, k = r * (0.88 + 0.24 * ((i * 0.618) % 1));
    pts.push(new Vector3(Math.cos(a) * q * k, y * k, Math.sin(a) * q * k));
  } };
  shell(64, 1.6);
  shell(22, 0.85);
  const pos = [], e = [], seed = [], seen = new Set();
  pts.forEach((p, i) => {
    const near = pts.map((x, j) => [p.distanceTo(x), j]).sort((a, b) => a[0] - b[0]).slice(1, i < 64 ? 4 : 6);
    for (const [, j] of near) {
      const key = i < j ? `${i}-${j}` : `${j}-${i}`;
      if (seen.has(key)) continue;
      seen.add(key);
      const s = (seen.size * 0.618) % 1;
      pos.push(...p.toArray(), ...pts[j].toArray());
      e.push(0, 1);
      seed.push(s, s);
    }
  });
  const geo = new BufferGeometry();
  geo.setAttribute("position", new Float32BufferAttribute(pos, 3));
  geo.setAttribute("e", new Float32BufferAttribute(e, 1));
  geo.setAttribute("s", new Float32BufferAttribute(seed, 1));
  const cage = new LineSegments(geo, new ShaderMaterial({ ...ADD, uniforms: u,
    vertexShader: "attribute float e, s; varying float vE, vS; void main(){ vE = e; vS = s; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }",
    fragmentShader: `varying float vE, vS; uniform vec3 uColor; uniform float uFlow, uAct; void main(){ float k = fract(uFlow * 1.6 + vS * 7.); float on = step(1. - .25 - .6 * uAct, fract(vS * 13.));
      float p = exp(-pow((vE - k * 1.4 + .2) * 7., 2.)) * on; gl_FragColor = vec4(uColor * (.3 + .25 * uAct) + mix(uColor, vec3(1.), .6) * p * (.7 + 1.3 * uAct), 1.); }` }));
  const dot = new SphereGeometry(0.055, 10, 8), skin = new ShaderMaterial({ uniforms: u, vertexShader: UV,
    fragmentShader: "uniform vec3 uColor; uniform float uAct; void main(){ gl_FragColor = vec4(mix(uColor, vec3(1.), .3) * (.75 + .6 * uAct), 1.); }" });
  for (const p of pts) { const m = new Mesh(dot, skin); m.position.copy(p); cage.add(m); }
  const heart = new Mesh(new SphereGeometry(0.95, 32, 24), new ShaderMaterial({ ...ADD, uniforms: u,
    vertexShader: "varying vec3 vN, vV; void main(){ vN = normalize(normalMatrix * normal); vec4 mv = modelViewMatrix * vec4(position, 1.); vV = normalize(-mv.xyz); gl_Position = projectionMatrix * mv; }",
    fragmentShader: "varying vec3 vN, vV; uniform vec3 uColor; uniform float uAct; void main(){ gl_FragColor = vec4(uColor * pow(max(0., dot(normalize(vN), normalize(vV))), 3.) * (.22 + .6 * uAct), 1.); }" }));
  const ring = new Mesh(new RingGeometry(2.15, 2.2, 96), new ShaderMaterial(arcs(color)));
  ring.material.uniforms.uColor = u.uColor;
  ring.material.uniforms.uK = u.uAct;
  ring.rotation.x = -Math.PI / 2;
  g.add(cage, heart, ring);
  return { group: g, u, cage, rings: [ring] };
}

// ---------------------------------------------------------------- modelos
export function host(local, color) {
  const g = new Group(), mat = holoMaterial(color), line = new LineBasicMaterial({ ...ADD, color, opacity: 0.7 });
  const spin = new Mesh(new RingGeometry(0.98, 1.05, 64), new ShaderMaterial(arcs(color)));
  spin.rotation.x = -Math.PI / 2;
  spin.position.y = 0.04;
  const u = spin.material.uniforms;
  if (local) {                                         // armario: bandejas con luces que titilan al trabajar
    const box = new BoxGeometry(1, 1.9, 0.8).translate(0, 0.97, 0);
    g.add(new Mesh(box, mat), new LineSegments(new EdgesGeometry(box), line));
    g.add(new Mesh(new BoxGeometry(1.01, 1.9, 0.81).translate(0, 0.97, 0), new ShaderMaterial({ ...ADD, uniforms: { uT: clock, ...u },
      vertexShader: "varying vec2 vUv; varying float vS; void main(){ vUv = uv; vS = 1. - abs(normal.y); gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }",
      fragmentShader: `varying vec2 vUv; varying float vS; uniform vec3 uColor; uniform float uT, uK; float h(vec2 p){ return fract(sin(dot(p, vec2(12.99, 78.23))) * 43758.5); }
        void main(){ float row = floor(vUv.y * 6.), y = fract(vUv.y * 6.); float tray = step(.1, vUv.x) * step(vUv.x, .9) * (smoothstep(.05, .0, abs(y - .12)) + smoothstep(.05, .0, abs(y - .88)));
          float c = floor(vUv.x * 12.); vec2 q = vec2(fract(vUv.x * 12.) - .5, (y - .5) * 2.); float led = smoothstep(.34, .2, length(q)) * step(1.5, c) * step(c, 6.5);
          float on = step(.55 - .3 * uK, h(vec2(c, row) + floor(uT * (1. + 7. * uK) + h(vec2(row, c)) * 9.))); float bar = step(.62, vUv.x) * step(vUv.x, .88) * step(abs(y - .5), .07);
          gl_FragColor = vec4(uColor * vS * (tray * .3 + led * (.15 + on * (.5 + .9 * uK)) + bar * (.2 + .6 * uK)), 1.); }` })));
  } else {                                             // nube
    const cloud = new Group();
    for (const [x, y, z, r] of [[0, 0.14, 0, 0.56], [-0.56, -0.06, 0, 0.38], [0.56, -0.04, 0, 0.42], [0.22, -0.12, 0.2, 0.4], [-0.24, -0.12, 0.18, 0.38], [0, -0.12, -0.24, 0.42]]) {
      const m = new Mesh(new SphereGeometry(r, 28, 20), mat);
      m.position.set(x, y, z);
      cloud.add(m);
    }
    cloud.position.y = 1.35;
    const stem = new BufferGeometry().setAttribute("position", new Float32BufferAttribute([-0.2, 0.05, 0, -0.2, 0.95, 0, 0, 0.05, 0, 0, 0.9, 0, 0.2, 0.05, 0, 0.2, 0.95, 0], 3));
    g.add(cloud, new LineSegments(stem, line));
  }
  g.add(spin);
  return { group: g, mat, line, spin, u, local };
}

// ---------------------------------------------------------------- tareas, servicios y mensajes
let paper = null;
/** Tarjeta: hoja con la esquina doblada y renglones. {solid, lines}, compartidos. */
export function card() {
  if (!paper) {
    const lines = new BufferGeometry(), w = 0.19, h = 0.25, c = 0.1;
    const path = [[-w, -h], [w, -h], [w, h - c], [w - c, h], [-w, h], [-w, -h]], out = [];
    for (let i = 0; i + 1 < path.length; i++) out.push(...path[i], 0.012, ...path[i + 1], 0.012);
    out.push(w - c, h, 0.012, w - c, h - c, 0.012, w - c, h - c, 0.012, w, h - c, 0.012);
    for (const [y, r] of [[0.06, 0.11], [-0.03, 0.11], [-0.12, 0.02]]) out.push(-0.11, y, 0.012, r, y, 0.012);
    lines.setAttribute("position", new Float32BufferAttribute(out, 3));
    paper = { solid: new BoxGeometry(w * 2, h * 2, 0.01), lines };
  }
  return paper;
}

let crate = null;
/** Servicio: un contenedor. */
export function box() {
  if (!crate) { const solid = new BoxGeometry(0.62, 0.42, 0.42); crate = { solid, lines: new EdgesGeometry(solid) }; }
  return crate;
}

/** Sobre: lo que viaja entre el principal y un agente. */
export function envelope() {
  const c = document.createElement("canvas");
  c.width = c.height = 128;
  const x = c.getContext("2d");
  x.strokeStyle = x.shadowColor = "#fff";
  x.lineWidth = 7;
  x.shadowBlur = 10;
  x.lineJoin = "round";
  x.fillStyle = "rgba(255,255,255,.18)";
  x.beginPath();
  x.rect(24, 38, 80, 54);
  x.fill();
  x.stroke();
  x.beginPath();
  x.moveTo(24, 40);
  x.lineTo(64, 70);
  x.lineTo(104, 40);
  x.stroke();
  return new CanvasTexture(c);
}
