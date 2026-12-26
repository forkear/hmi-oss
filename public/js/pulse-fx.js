// Piezas visuales del panel "Estado" (pulse.js): sombreadores, naves, rayos y resplandor. Acá no hay datos del equipo:
// cada pieza recibe un color, una intensidad y el reloj (`clock`, compartido), y se dibuja en la placa del dispositivo.

import {
  AdditiveBlending, BackSide, BufferGeometry, Color, ConeGeometry, CylinderGeometry, DoubleSide, EdgesGeometry, Float32BufferAttribute,
  Group, HalfFloatType, IcosahedronGeometry, LinearFilter, LineBasicMaterial, LineSegments, Mesh, OrthographicCamera, PlaneGeometry,
  Points, RingGeometry, Scene, ShaderMaterial, SphereGeometry, UnsignedByteType, Vector2, Vector3, Vector4, WebGLRenderTarget,
} from "/vendor/three/three.module.js";

/** Reloj de todos los sombreadores. */
export const clock = { value: 0 };
const TAU = Math.PI * 2;
export const ADD = { transparent: true, depthWrite: false, blending: AdditiveBlending };

const NOISE = `
float hash(vec3 p){ p = fract(p * .3183099 + .1); p *= 17.; return fract(p.x * p.y * p.z * (p.x + p.y + p.z)); }
float noise(vec3 x){ vec3 i = floor(x), f = fract(x); f = f * f * (3. - 2. * f);
  return mix(mix(mix(hash(i), hash(i + vec3(1,0,0)), f.x), mix(hash(i + vec3(0,1,0)), hash(i + vec3(1,1,0)), f.x), f.y),
             mix(mix(hash(i + vec3(0,0,1)), hash(i + vec3(1,0,1)), f.x), mix(hash(i + vec3(0,1,1)), hash(i + vec3(1,1,1)), f.x), f.y), f.z); }
float fbm(vec3 p){ float a = .5, s = 0.; for (int i = 0; i < 4; i++) { s += a * noise(p); p = p * 2.03 + 7.1; a *= .5; } return s; }`;

// ---------------------------------------------------------------- resplandor (bloom) y salida a pantalla
const QUAD_V = "varying vec2 vUv; void main(){ vUv = uv; gl_Position = vec4(position.xy, 0., 1.); }";
const DOWN = `varying vec2 vUv; uniform sampler2D tSrc; uniform vec2 uPx; uniform float uCut;
vec3 s(vec2 o){ return min(texture2D(tSrc, vUv + o * uPx).rgb, vec3(6.)); }
void main(){ vec3 c = s(vec2(0)) * 4. + s(vec2(-1,-1)) + s(vec2(1,-1)) + s(vec2(-1,1)) + s(vec2(1,1)); c /= 8.;
  float l = max(c.r, max(c.g, c.b)); c *= uCut > 0. ? smoothstep(uCut, uCut + .5, l) : 1.; gl_FragColor = vec4(c, 1.); }`;
const UP = `varying vec2 vUv; uniform sampler2D tSrc, tAdd; uniform vec2 uPx; uniform float uMix;
vec3 s(vec2 o){ return texture2D(tSrc, vUv + o * uPx).rgb; }
void main(){ vec3 c = s(vec2(-2,0)) + s(vec2(2,0)) + s(vec2(0,-2)) + s(vec2(0,2)) + 2. * (s(vec2(-1,-1)) + s(vec2(1,-1)) + s(vec2(-1,1)) + s(vec2(1,1)));
  gl_FragColor = vec4(c / 12. * uMix + texture2D(tAdd, vUv).rgb, 1.); }`;
const OUT = `varying vec2 vUv; uniform sampler2D tSrc, tBloom; uniform float uBloom, uT, uJump;
float h(vec2 p){ return fract(sin(dot(p, vec2(12.99, 78.23))) * 43758.5); }
void main(){ vec2 d = vUv - .5; vec3 c = texture2D(tSrc, vUv).rgb + texture2D(tBloom, vUv).rgb * uBloom;
  c *= 1. - dot(d, d) * .75; c += vec3(.5, .8, 1.) * uJump;
  c = 1. - exp(-c * 1.35); gl_FragColor = vec4(c, 1.);
  #include <colorspace_fragment>
  gl_FragColor.rgb += (h(gl_FragCoord.xy + fract(uT)) - .5) / 160.; }`;

export class Glow {
  constructor(renderer) {
    this.r = renderer;
    this.on = true;
    const ext = renderer.extensions;
    this.type = ext.has("EXT_color_buffer_float") || ext.has("EXT_color_buffer_half_float") ? HalfFloatType : UnsignedByteType;
    this.cam = new OrthographicCamera(-1, 1, 1, -1, 0, 1);
    this.scene = new Scene();
    this.quad = new Mesh(new PlaneGeometry(2, 2));
    this.quad.frustumCulled = false;
    this.scene.add(this.quad);
    const mat = (f, u) => new ShaderMaterial({ vertexShader: QUAD_V, fragmentShader: f, depthTest: false, depthWrite: false,
      uniforms: { tSrc: { value: null }, uPx: { value: new Vector2() }, ...u } });
    this.down = mat(DOWN, { uCut: { value: 0 } });
    this.up = mat(UP, { tAdd: { value: null }, uMix: { value: 0.9 } });
    this.out = mat(OUT, { tBloom: { value: null }, uBloom: { value: 0.75 }, uT: clock, uJump: { value: 0 } });
    this.levels = [];
  }

  _rt(w, h, samples = 0) {
    return new WebGLRenderTarget(Math.max(2, w | 0), Math.max(2, h | 0), { type: this.type, minFilter: LinearFilter, magFilter: LinearFilter,
      depthBuffer: samples > 0, samples });
  }

  setSize(w, h) {
    if (this.main?.width === (w | 0) && this.main?.height === (h | 0)) return;
    this.main?.dispose();
    for (const l of this.levels) { l.a.dispose(); l.b.dispose(); }
    this.main = this._rt(w, h, 4);
    this.levels = [2, 4, 8, 16, 32].map((k) => ({ a: this._rt(w / k, h / k), b: this._rt(w / k, h / k) }));
  }

  _pass(mat, src, to) {
    mat.uniforms.tSrc.value = src.texture;
    mat.uniforms.uPx.value.set(1 / src.width, 1 / src.height);
    this.quad.material = mat;
    this.r.setRenderTarget(to);
    this.r.render(this.scene, this.cam);
  }

  render(scene, camera) {
    this.r.setRenderTarget(this.main);
    this.r.render(scene, camera);
    const L = this.levels;
    if (this.on) {
      let src = this.main;
      L.forEach((l, i) => { this.down.uniforms.uCut.value = i ? 0 : 0.22; this._pass(this.down, src, l.a); src = l.a; });
      for (let i = L.length - 2; i >= 0; i--) {
        this.up.uniforms.tAdd.value = L[i].a.texture;
        this._pass(this.up, i === L.length - 2 ? L[i + 1].a : L[i + 1].b, L[i].b);
      }
    }
    this.out.uniforms.tBloom.value = L[0].b.texture;
    this.out.uniforms.uBloom.value = this.on ? 0.75 : 0;
    this._pass(this.out, this.main, null);
  }
}

// ---------------------------------------------------------------- el espacio
/** Nebulosa: se calcula una sola vez en una imagen y después es un fondo barato. */
export function nebula(renderer) {
  const rt = new WebGLRenderTarget(1024, 512, { minFilter: LinearFilter, magFilter: LinearFilter, depthBuffer: false });
  const bake = new Mesh(new PlaneGeometry(2, 2), new ShaderMaterial({ vertexShader: QUAD_V, depthTest: false, fragmentShader: `varying vec2 vUv; ${NOISE}
    void main(){ float a = vUv.x * 6.28318, b = (vUv.y - .5) * 3.14159; vec3 d = vec3(cos(b) * cos(a), sin(b), cos(b) * sin(a));
      float n = fbm(d * 2.2 + fbm(d * 3.1) * 1.6), m = fbm(d * 4.3 + 11.); float band = exp(-pow(d.y * 2.1 + (n - .5) * 1.3, 2.) * 2.2);
      vec3 c = vec3(.004, .006, .016) + mix(vec3(.01, .05, .13), vec3(.11, .02, .15), smoothstep(.35, .65, m)) * pow(n, 2.2) * band * 2.4;
      c += vec3(.0, .09, .12) * pow(max(0., n * m * 2.4 - .5), 2.) * band; gl_FragColor = vec4(sqrt(c), 1.); }` }));
  bake.frustumCulled = false;
  const s = new Scene();
  s.add(bake);
  renderer.setRenderTarget(rt);
  renderer.render(s, new OrthographicCamera(-1, 1, 1, -1, 0, 1));
  renderer.setRenderTarget(null);
  bake.geometry.dispose();
  bake.material.dispose();
  const sky = new Mesh(new SphereGeometry(190, 32, 20), new ShaderMaterial({ side: BackSide, depthWrite: false, uniforms: { t: { value: rt.texture } },
    vertexShader: "varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }",
    fragmentShader: "varying vec2 vUv; uniform sampler2D t; void main(){ vec3 c = texture2D(t, vUv).rgb; gl_FragColor = vec4(c * c, 1.); }" }));
  sky.renderOrder = -2;
  return sky;
}

export function starfield(n = 1500) {
  const pos = [], col = [], size = [];
  const c = new Color();
  for (let i = 0; i < n; i++) {
    const r = 70 + Math.random() * 100, th = Math.random() * TAU, y = (2 * Math.random() - 1) * (Math.random() < 0.6 ? 0.35 : 1), q = Math.sqrt(1 - y * y);
    pos.push(r * q * Math.cos(th), r * y, r * q * Math.sin(th));
    c.setHSL(Math.random() < 0.7 ? 0.58 : 0.08, 0.5, 0.75);
    col.push(c.r, c.g, c.b);
    size.push(0.6 + Math.pow(Math.random(), 6) * 3.2);
  }
  const g = new BufferGeometry();
  g.setAttribute("position", new Float32BufferAttribute(pos, 3));
  g.setAttribute("color", new Float32BufferAttribute(col, 3));
  g.setAttribute("size", new Float32BufferAttribute(size, 1));
  return new Points(g, new ShaderMaterial({ ...ADD, vertexColors: true, uniforms: { uT: clock, uPx: { value: 2 } },
    vertexShader: `attribute float size; uniform float uT, uPx; varying vec3 vC; void main(){ vC = color * (.55 + .45 * sin(uT * (.4 + size) + position.x));
      gl_PointSize = size * uPx * 1.5; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }`,
    fragmentShader: "varying vec3 vC; void main(){ float d = length(gl_PointCoord - .5); gl_FragColor = vec4(vC * smoothstep(.5, 0., d), 1.); }" }));
}

/** Salto de llegada: las estrellas se estiran hacia la cámara. `u.uK` va de 0 a 1. */
export function jumpLines(n = 420) {
  const pos = [], end = [];
  for (let i = 0; i < n; i++) {
    const a = Math.random() * TAU, r = 1.2 + Math.random() * 13, z = -Math.random() * 90;
    for (const e of [0, 1]) { pos.push(Math.cos(a) * r, Math.sin(a) * r, z); end.push(e); }
  }
  const g = new BufferGeometry();
  g.setAttribute("position", new Float32BufferAttribute(pos, 3));
  g.setAttribute("e", new Float32BufferAttribute(end, 1));
  const l = new LineSegments(g, new ShaderMaterial({ ...ADD, depthTest: false, uniforms: { uK: { value: 0 } },
    vertexShader: `attribute float e; uniform float uK; varying float vE; void main(){ vE = e; vec3 p = position; float go = uK * uK * 150.;
      p.z = mod(p.z + go, 90.) - 90. - e * 34. * sin(uK * 3.14159); gl_Position = projectionMatrix * vec4(p, 1.); }`,
    fragmentShader: "uniform float uK; varying float vE; void main(){ gl_FragColor = vec4(vec3(.55, .85, 1.) * (1. - vE) * sin(uK * 3.14159) * 1.6, 1.); }" }));
  l.frustumCulled = false;
  l.renderOrder = 9;
  return l;
}

// ---------------------------------------------------------------- mesa holográfica
export const WAVES = 6;
export function holoTable(R = 17) {
  const m = new Mesh(new PlaneGeometry(R * 2, R * 2), new ShaderMaterial({ ...ADD, side: DoubleSide,
    uniforms: { uT: clock, uR: { value: R }, uColor: { value: new Color("#00f0ff") }, uBusy: { value: 0 }, uSweep: { value: 1 },
      uWave: { value: Array.from({ length: WAVES }, () => new Vector4(0, 0, 99, 0)) }, uWaveC: { value: Array.from({ length: WAVES }, () => new Color()) } },
    vertexShader: "varying vec2 vP; void main(){ vP = vec2(position.x, -position.y); gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }",
    fragmentShader: `varying vec2 vP; uniform float uT, uR, uBusy, uSweep; uniform vec3 uColor; uniform vec4 uWave[${WAVES}]; uniform vec3 uWaveC[${WAVES}];
      float hexa(vec2 p){ p *= 1.15; vec2 s = vec2(1., 1.7320508); vec2 a = mod(p, s) - s * .5, b = mod(p - s * .5, s) - s * .5; vec2 g = abs(dot(a, a) < dot(b, b) ? a : b);
        float e = .5 - max(g.x, dot(g, s * .5)); return 1. - smoothstep(.0, .05, e); }
      void main(){ float r = length(vP); if (r > uR) discard; float px = length(fwidth(vP)) * .75, a = atan(vP.y, vP.x);
        float ring = 1. - smoothstep(px * .4, px * 1.5, abs(fract(r / 3. - .5) - .5) * 3.);
        float k = 24.; float rad = 1. - smoothstep(px * .4, px * 1.4, abs(fract(a / 6.28318 * k - .5) - .5) * 6.28318 * r / k);
        rad *= smoothstep(3.4, 6., r) * step(r, 15.);
        float tick = step(abs(fract(a / 6.28318 * 180.) - .5), .16) * step(15.15, r) * step(r, mod(floor(a / 6.28318 * 180.), 15.) < .5 ? 15.8 : 15.4);
        float sw = fract((a + uT * .5) / 6.28318); float trail = pow(1. - sw, 7.) * step(r, 15.) * uSweep;
        float hx = hexa(vP); vec3 c = uColor * (ring * .16 + rad * .07 + tick * .5 + trail * (.05 + hx * .22));
        c += uColor * exp(-r * .42) * (.1 + .12 * uBusy);
        for (int i = 0; i < ${WAVES}; i++) { vec4 w = uWave[i]; if (w.z > 2.2) continue; float d = distance(vP, w.xy), f = w.z * 6.; float e = 1. - w.z / 2.2;
          c += uWaveC[i] * (exp(-pow((d - f) * 1.8, 2.)) * (.35 + hx * .9) + exp(-pow((d - f) * 7., 2.)) * .8) * e * e; }
        gl_FragColor = vec4(c * smoothstep(uR, uR * .72, r), 1.); }` }));
  m.rotation.x = -Math.PI / 2;
  return m;
}

// ---------------------------------------------------------------- núcleo (el agente principal)
export function reactor(color) {
  const g = new Group();
  const u = { uT: clock, uColor: { value: color.clone() }, uAct: { value: 0 }, uTalk: { value: 0 }, uFlow: { value: 0 } };
  const VS = `varying vec3 vN, vV, vP; void main(){ vP = position; vN = normalize(normalMatrix * normal); vec4 mv = modelViewMatrix * vec4(position, 1.);
    vV = normalize(-mv.xyz); gl_Position = projectionMatrix * mv; }`;
  const ball = new Mesh(new SphereGeometry(1.05, 48, 32), new ShaderMaterial({ uniforms: u, vertexShader: VS,
    fragmentShader: `varying vec3 vN, vV, vP; uniform float uFlow, uAct; uniform vec3 uColor; ${NOISE}
      void main(){ float f = 1. - max(0., dot(normalize(vN), normalize(vV))); vec3 q = vP * 2.1 + vec3(0., uFlow, uFlow * .4); float n = fbm(q + fbm(q * 1.7) * 1.5);
        float v = pow(1. - abs(n * 2. - 1.), 9.); vec3 hot = mix(uColor, vec3(1.), .6);
        vec3 c = uColor * (.05 + .2 * n) + hot * v * (.2 + 1.5 * uAct) + uColor * pow(f, 2.6) * (1.1 + uAct); gl_FragColor = vec4(c, 1.); }` }));
  const halo = new Mesh(new SphereGeometry(1.75, 32, 24), new ShaderMaterial({ ...ADD, uniforms: u, side: BackSide, vertexShader: VS,
    fragmentShader: `varying vec3 vN, vV; uniform vec3 uColor; uniform float uAct; void main(){ float d = max(0., -dot(normalize(vN), normalize(vV)));
      gl_FragColor = vec4(uColor * pow(d, 3.2) * (.35 + .5 * uAct), 1.); }` }));
  const cage = new LineSegments(new EdgesGeometry(new IcosahedronGeometry(1.5, 1)), new LineBasicMaterial({ ...ADD, color, opacity: 0.32 }));
  // anillos de instrumentos: marcas y tramos, como los de un astrolabio
  const ring = (r0, r1, marks, gap, tilt) => {
    const m = new Mesh(new RingGeometry(r0, r1, 128, 1), new ShaderMaterial({ ...ADD, side: DoubleSide, uniforms: { ...u, uM: { value: new Vector4(r0, r1, marks, gap) } },
      vertexShader: "varying vec2 vP; void main(){ vP = position.xy; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }",
      fragmentShader: `varying vec2 vP; uniform vec4 uM; uniform vec3 uColor; uniform float uAct;
        void main(){ float a = atan(vP.y, vP.x) / 6.28318 + .5, h = (length(vP) - uM.x) / (uM.y - uM.x); float t = step(.55, fract(a * uM.z)); float big = step(fract(a * uM.z / 6.), .167);
          float edge = 1. - smoothstep(.0, .14, h); float arc = step(uM.w, fract(a * 3.)); gl_FragColor = vec4(uColor * (edge + t * step(h, .35 + big * .6) * .55) * arc * (.4 + .7 * uAct), 1.); }` }));
    m.rotation.set(...tilt);
    g.add(m);
    return m;
  };
  const rings = [ring(2.0, 2.22, 96, 0.08, [-Math.PI / 2, 0, 0]), ring(2.4, 2.54, 60, 0.3, [-1.15, 0.45, 0]), ring(2.72, 2.84, 72, 0.45, [-2.0, -0.4, 0])];
  // columna de luz hacia arriba
  const col = new Mesh(new CylinderGeometry(0.5, 0.95, 7, 32, 1, true).translate(0, 3.5, 0), new ShaderMaterial({ ...ADD, side: DoubleSide, uniforms: u,
    vertexShader: "varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }",
    fragmentShader: `varying vec2 vUv; uniform vec3 uColor; uniform float uAct, uT; void main(){ float s = .7 + .3 * sin(vUv.y * 60. - uT * 5.);
      gl_FragColor = vec4(uColor * pow(1. - vUv.y, 2.2) * s * (.05 + .22 * uAct), 1.); }` }));
  g.add(ball, halo, cage, col);
  return { group: g, u, ball, halo, cage, rings };
}

/** La última hora alrededor del núcleo: una barra por minuto, en su lugar del reloj. */
export function hourRing(r = 3.5) {
  const pos = [], id = [], top = [];
  for (let i = 0; i < 60; i++) {
    const w = 0.036, at = (a, y) => { pos.push(Math.sin(a) * r, 0, -Math.cos(a) * r); id.push(i); top.push(y); };
    const a = (i / 60) * TAU, A = a - w, B = a + w;
    at(A, 0); at(B, 0); at(B, 1); at(A, 0); at(B, 1); at(A, 1);
  }
  const g = new BufferGeometry();
  g.setAttribute("position", new Float32BufferAttribute(pos, 3));
  g.setAttribute("i", new Float32BufferAttribute(id, 1));
  g.setAttribute("e", new Float32BufferAttribute(top, 1));
  const values = new Array(60).fill(0);
  const m = new Mesh(g, new ShaderMaterial({ ...ADD, side: DoubleSide, uniforms: { uV: { value: values }, uNow: { value: 0 }, uColor: { value: new Color("#00f0ff") } },
    vertexShader: `attribute float i, e; uniform float uV[60], uNow; varying float vE, vA, vV; void main(){ float v = uV[int(i + .5)]; vE = e; vV = v; vA = mod(uNow - i + 60., 60.) / 60.;
      gl_Position = projectionMatrix * modelViewMatrix * vec4(position + vec3(0., e * (.05 + v * 1.5), 0.), 1.); }`,
    fragmentShader: `uniform vec3 uColor; varying float vE, vA, vV; void main(){ vec3 c = mix(mix(uColor, vec3(1.), .55), uColor * .5, sqrt(vA)); if (vA < .012) c = vec3(1., .93, .3);
      gl_FragColor = vec4(c * (vV > 0. ? .25 + .75 * vE : .22) * (vA < .012 ? 1.3 : .8), 1.); }` }));
  m.frustumCulled = false;
  return { mesh: m, values, now: m.material.uniforms.uNow };
}

// ---------------------------------------------------------------- naves
// Cada casco es una lista de tramos: secciones [z, x, y, ancho, alto] unidas de a dos, con `n` lados.
function loft(out, sections, n = 6, turn = 0) {
  const ringOf = ([z, x, y, w, h]) => Array.from({ length: n }, (_, i) => {
    const a = (i / n) * TAU + turn;
    return [x + Math.cos(a) * w, y + Math.sin(a) * h, z];
  });
  const rs = sections.map(ringOf);
  const tri = (a, b, c) => out.push(...a, ...b, ...c);
  for (let k = 0; k + 1 < rs.length; k++) for (let i = 0; i < n; i++) {
    const j = (i + 1) % n, a = rs[k], b = rs[k + 1];
    tri(a[i], b[i], b[j]);
    tri(a[i], b[j], a[j]);
  }
  const cap = (r, flip) => { for (let i = 1; i + 1 < n; i++) (flip ? tri(r[0], r[i + 1], r[i]) : tri(r[0], r[i], r[i + 1])); };
  cap(rs[0], false);
  cap(rs[rs.length - 1], true);
}
/** Ala o aleta: cuatro esquinas [x, y, z] con un espesor; con `both`, también la del otro lado. */
function fin(out, corners, t = 0.025, both = true) {
  for (const s of both ? [1, -1] : [1]) {
    const up = corners.map(([x, y, z]) => [x * s, y + t, z]), dn = corners.map(([x, y, z]) => [x * s, y - t, z]);
    const q = (a, b, c, d) => (s > 0 ? out.push(...a, ...b, ...c, ...a, ...c, ...d) : out.push(...a, ...c, ...b, ...a, ...d, ...c));
    q(up[3], up[2], up[1], up[0]);
    q(...dn);
    for (let i = 0; i < 4; i++) q(up[i], up[(i + 1) % 4], dn[(i + 1) % 4], dn[i]);
  }
}
/** Aro alrededor del eje: radio, ancho del tubo, y dónde está a lo largo. */
function ring(out, r, w, z, d, n = 24) {
  const pt = (i, k) => { const a = (i / n) * TAU, b = (k / 4) * TAU, q = r + Math.cos(b) * d; return [Math.cos(a) * q, Math.sin(a) * q, z + Math.sin(b) * w * 1.6]; };
  for (let i = 0; i < n; i++) for (let k = 0; k < 4; k++) out.push(...pt(i, k), ...pt(i + 1, k), ...pt(i + 1, k + 1), ...pt(i, k), ...pt(i + 1, k + 1), ...pt(i, k + 1));
}
const HULLS = {          // proa hacia −z. Devuelve dónde van los motores
  dev(o) {               // caza de trabajo: fuselaje, alas en flecha, dos motores
    loft(o, [[-1.05, 0, 0, 0.03, 0.02], [-0.55, 0, 0.02, 0.13, 0.08], [0.1, 0, 0.04, 0.21, 0.13], [0.6, 0, 0.03, 0.17, 0.11]], 6);
    loft(o, [[-0.4, 0, 0.12, 0.05, 0.01], [-0.12, 0, 0.17, 0.09, 0.06], [0.22, 0, 0.16, 0.06, 0.03]], 6);
    fin(o, [[0.16, 0.02, -0.18], [0.98, -0.06, 0.42], [0.98, -0.06, 0.62], [0.16, 0.02, 0.5]]);
    fin(o, [[0.96, -0.05, -0.05], [1.02, -0.05, -0.05], [1.02, -0.05, 0.66], [0.96, -0.05, 0.66]], 0.05);
    for (const s of [1, -1]) loft(o, [[0.05, s * 0.33, 0.03, 0.07, 0.07], [0.3, s * 0.33, 0.03, 0.12, 0.12], [0.72, s * 0.33, 0.03, 0.1, 0.1]], 8);
    return [[0.33, 0.03, 0.74], [-0.33, 0.03, 0.74]];
  },
  eye(o) {               // observatorio: cuerpo fino adentro de un anillo de sensores, con tres radios
    loft(o, [[-0.95, 0, 0, 0.17, 0.17], [-0.8, 0, 0, 0.1, 0.1], [-0.3, 0, 0, 0.13, 0.13], [0.45, 0, 0, 0.19, 0.19], [0.8, 0, 0, 0.12, 0.12]], 8);
    ring(o, 0.68, 0.075, 0.2, 0.05);
    for (let k = 0; k < 3; k++) {
      const a = (k / 3) * TAU + Math.PI / 2, c = Math.cos(a), d = Math.sin(a), at = (r, w) => [c * r - d * w, d * r + c * w];
      const [p, q, u, v] = [at(0.12, 0.035), at(0.62, 0.035), at(0.62, -0.035), at(0.12, -0.035)];
      for (const z of [0.02, 0.3]) { o.push(...p, z, ...q, z, ...u, z, ...p, z, ...u, z, ...v, z); }
      for (const [m, n] of [[p, q], [q, u], [u, v], [v, p]]) o.push(...m, 0.02, ...n, 0.02, ...n, 0.3, ...m, 0.02, ...n, 0.3, ...m, 0.3);
    }
    return [[0, 0, 0.82]];
  },
  guard(o) {             // guardiana: escudo curvo adelante, cuerpo corto y dos brazos con motor
    const at = (k, z, r) => { const a = (k / 8 - 0.5) * 2.3; return [Math.sin(a) * r, 0, z - Math.cos(a) * r]; };
    for (let k = 0; k < 8; k++) {
      const a = at(k, 0.12, 0.98), b = at(k + 1, 0.12, 0.98), c = at(k, 0.2, 0.9), d = at(k + 1, 0.2, 0.9);
      const h = (i) => 0.34 - Math.abs(i / 8 - 0.5) * 0.36, up = (p, y) => [p[0], y, p[2]];
      const A = up(a, h(k)), B = up(b, h(k + 1)), C = up(a, -h(k)), D = up(b, -h(k + 1)), E = up(c, h(k)), F = up(d, h(k + 1)), G = up(c, -h(k)), H = up(d, -h(k + 1));
      for (const q of [[A, B, D, C], [F, E, G, H], [E, F, B, A], [C, D, H, G]]) o.push(...q[0], ...q[1], ...q[2], ...q[0], ...q[2], ...q[3]);
    }
    loft(o, [[-0.62, 0, 0, 0.12, 0.1], [-0.3, 0, 0.02, 0.26, 0.2], [0.35, 0, 0.02, 0.24, 0.18], [0.55, 0, 0, 0.14, 0.12]], 8, Math.PI / 8);
    fin(o, [[0.2, 0, -0.12], [0.56, 0, 0.02], [0.56, 0, 0.24], [0.2, 0, 0.2]], 0.04);
    for (const s of [1, -1]) loft(o, [[-0.18, s * 0.6, 0, 0.07, 0.07], [0.1, s * 0.6, 0, 0.12, 0.12], [0.62, s * 0.6, 0, 0.1, 0.1]], 6);
    return [[0.6, 0, 0.64], [-0.6, 0, 0.64]];
  },
  any(o) {               // carguero: cabina, viga y cuatro contenedores
    loft(o, [[-0.98, 0, 0.02, 0.1, 0.07], [-0.82, 0, 0.03, 0.2, 0.15], [-0.56, 0, 0.02, 0.2, 0.16]], 8, Math.PI / 8);
    loft(o, [[-0.56, 0, 0, 0.07, 0.07], [0.6, 0, 0, 0.07, 0.07]], 4, Math.PI / 4);
    for (const s of [1, -1]) for (const z of [-0.44, 0.05]) loft(o, [[z, s * 0.27, 0, 0.26, 0.24], [z + 0.42, s * 0.27, 0, 0.26, 0.24]], 4, Math.PI / 4);
    loft(o, [[0.54, 0, 0, 0.3, 0.2], [0.76, 0, 0, 0.24, 0.15]], 8, Math.PI / 8);
    return [[0.13, 0, 0.78], [-0.13, 0, 0.78]];
  },
};
const shapes = new Map();
function shape(kind) {
  if (!shapes.has(kind)) {
    const out = [], engines = HULLS[kind](out);
    const geo = new BufferGeometry();
    geo.setAttribute("position", new Float32BufferAttribute(out, 3));
    geo.computeVertexNormals();
    shapes.set(kind, { geo, edges: new EdgesGeometry(geo, 24), engines });
  }
  return shapes.get(kind);
}

/** Superficie de holograma: cuerpo oscuro, borde encendido y líneas de barrido. */
export function holoMaterial(color) {
  return new ShaderMaterial({ side: DoubleSide, uniforms: { uT: clock, uColor: { value: color.clone() }, uPower: { value: 0.5 } },
    vertexShader: `varying vec3 vN, vV, vW; void main(){ vec4 w = modelMatrix * vec4(position, 1.); vW = w.xyz; vN = normalize(normalMatrix * normal); vec4 mv = viewMatrix * w;
      vV = normalize(-mv.xyz); gl_Position = projectionMatrix * mv; }`,
    fragmentShader: `varying vec3 vN, vV, vW; uniform vec3 uColor; uniform float uPower, uT; void main(){ vec3 n = normalize(vN); float q = dot(n, normalize(vV)); n *= q < 0. ? -1. : 1.; float d = abs(q);
      float key = max(0., dot(n, normalize(vec3(.3, .9, .4)))); float s = .82 + .18 * sin(vW.y * 46. - uT * 4.);
      vec3 c = vec3(.006, .012, .024) + uColor * (.035 + .2 * key + .75 * pow(1. - d, 2.4)) * s * (.35 + .85 * uPower); gl_FragColor = vec4(c, 1.); }` });
}

export function ship(kind, color) {
  const s = shape(HULLS[kind] ? kind : "any");
  const g = new Group();
  const hull = new Mesh(s.geo, holoMaterial(color));
  const lines = new LineSegments(s.edges, new LineBasicMaterial({ ...ADD, color, opacity: 0.6 }));
  g.add(hull, lines);
  const fire = new ShaderMaterial({ ...ADD, side: DoubleSide, uniforms: { uT: clock, uColor: { value: color.clone() }, uK: { value: 0 } },
    vertexShader: "varying vec2 vUv; uniform float uK, uT; void main(){ vUv = uv; vec3 p = position; p.z *= uK * (.9 + .1 * sin(uT * 31.)); gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 1.); }",
    fragmentShader: "varying vec2 vUv; uniform vec3 uColor; uniform float uK; void main(){ float a = 1. - vUv.y; gl_FragColor = vec4(mix(vec3(1.), uColor, smoothstep(0., .45, vUv.y)) * a * a * uK * 1.7, 1.); }" });
  const cone = new ConeGeometry(0.085, 0.95, 12, 1, true).rotateX(Math.PI / 2).translate(0, 0, 0.475);
  for (const [x, y, z] of s.engines) { const f = new Mesh(cone, fire); f.position.set(x, y, z); g.add(f); }
  return { group: g, hull, lines, fire };
}

/** Medidor en el piso: cuánto le queda antes de contarlo como trabado (arco que se vacía). */
export function gauge(r = 1.45) {
  const u = { uT: clock, uColor: { value: new Color("#39ff88") }, uFrac: { value: 0 }, uOn: { value: 0 }, uSel: { value: 0 } };
  const m = new Mesh(new PlaneGeometry(r * 2.5, r * 2.5), new ShaderMaterial({ ...ADD, side: DoubleSide, uniforms: u,
    vertexShader: "varying vec2 vP; void main(){ vP = uv * 2. - 1.; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }",
    fragmentShader: `varying vec2 vP; uniform vec3 uColor; uniform float uFrac, uOn, uSel, uT; void main(){ float r = length(vP) * 1.25; float a = fract(atan(vP.x, vP.y) / 6.28318 + 1.);
      float seg = smoothstep(.1, .16, abs(fract(a * 36.) - .5) * 2. < .74 ? 1. : 0.); float band = smoothstep(.86, .88, r) * smoothstep(1., .98, r);
      float lit = step(a, uFrac); float thin = smoothstep(.02, .0, abs(r - .78)); float q = step(abs(fract(a * 4. + .5) - .5), .06 + uSel * .1) * smoothstep(1.04, 1.06, r) * smoothstep(1.16, 1.14, r);
      vec3 c = uColor * (band * seg * mix(.07, .75, lit) * (.35 + uOn * .65) + thin * (.12 + .2 * uOn) + q * (.35 + uSel * .9) + exp(-r * 3.) * (.1 + .25 * uOn)); gl_FragColor = vec4(c, 1.); }` }));
  m.rotation.x = -Math.PI / 2;
  return { mesh: m, u };
}

// ---------------------------------------------------------------- modelos y servicios
/** Un servidor de modelo: columna hexagonal si está en casa; portal (aro parado) si está en internet. */
export function server(local, color) {
  const g = new Group();
  const mat = holoMaterial(color);
  const line = new LineBasicMaterial({ ...ADD, color, opacity: 0.7 });
  const add = (geo) => { g.add(new Mesh(geo, mat), new LineSegments(new EdgesGeometry(geo, 20), line)); };
  let spin;
  if (local) {
    add(new CylinderGeometry(0.62, 0.78, 0.22, 6).translate(0, 0.11, 0));
    for (let i = 0; i < 3; i++) add(new CylinderGeometry(0.44, 0.44, 0.34, 6).translate(0, 0.5 + i * 0.46, 0));
    add(new CylinderGeometry(0.2, 0.5, 0.2, 6).translate(0, 1.82, 0));
    spin = new Mesh(new RingGeometry(0.72, 0.8, 48), new ShaderMaterial(arcs(color)));
    spin.rotation.x = -Math.PI / 2;
    spin.position.y = 1.05;
  } else {
    add(new CylinderGeometry(0.3, 0.5, 0.18, 6).translate(0, 0.09, 0));
    spin = new Mesh(new RingGeometry(0.72, 0.92, 64), new ShaderMaterial(arcs(color)));
    spin.position.y = 1.25;
    const veil = new Mesh(new RingGeometry(0, 0.72, 48), new ShaderMaterial({ ...ADD, side: DoubleSide, uniforms: { uT: clock, uColor: spin.material.uniforms.uColor, uK: spin.material.uniforms.uK },
      vertexShader: "varying vec2 vP; void main(){ vP = position.xy; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }",
      fragmentShader: `varying vec2 vP; uniform vec3 uColor; uniform float uT, uK; void main(){ float r = length(vP) / .72, a = atan(vP.y, vP.x);
        float s = .5 + .5 * sin(a * 3. + r * 9. - uT * (1. + 3. * uK)); gl_FragColor = vec4(uColor * (.06 + .5 * uK * s * r + .1 * r), 1.); }` }));
    veil.position.y = 1.25;
    g.add(veil);
  }
  const beam = new Mesh(new CylinderGeometry(0.06, 0.3, 5, 16, 1, true).translate(0, 2.5, 0), new ShaderMaterial({ ...ADD, side: DoubleSide,
    uniforms: { uT: clock, uColor: spin.material.uniforms.uColor, uK: spin.material.uniforms.uK },
    vertexShader: "varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }",
    fragmentShader: "varying vec2 vUv; uniform vec3 uColor; uniform float uT, uK; void main(){ gl_FragColor = vec4(uColor * pow(1. - vUv.y, 1.8) * uK * (.35 + .3 * sin(vUv.y * 40. - uT * 9.)), 1.); }" }));
  beam.position.y = local ? 1.9 : 2.1;
  g.add(spin, beam);
  return { group: g, mat, line, spin, u: spin.material.uniforms, local };
}
export function arcs(color) {
  return { ...ADD, side: DoubleSide, uniforms: { uColor: { value: color.clone() }, uK: { value: 0 } },
    vertexShader: "varying vec2 vP; void main(){ vP = position.xy; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }",
    fragmentShader: "varying vec2 vP; uniform vec3 uColor; uniform float uK; void main(){ float a = fract(atan(vP.y, vP.x) / 6.28318 * 4.); gl_FragColor = vec4(uColor * step(.18, a) * (.35 + .9 * uK), 1.); }" };
}

// ---------------------------------------------------------------- rayos de datos
const strip = new PlaneGeometry(1, 1, 40, 1);
/** Cinta curva entre dos puntos, siempre de frente, por la que corren pulsos: `flow` de A hacia B y `back` de B hacia A. */
export function dataBeam(color) {
  const u = { uT: clock, uA: { value: new Vector3() }, uC: { value: new Vector3() }, uB: { value: new Vector3() }, uColor: { value: color.clone() },
    uBase: { value: 0.1 }, uFlow: { value: 0 }, uBack: { value: 0 }, uN: { value: 3 }, uS: { value: 0.8 } };
  const m = new Mesh(strip, new ShaderMaterial({ ...ADD, side: DoubleSide, uniforms: u,
    vertexShader: `uniform vec3 uA, uB, uC; varying vec2 vUv; vec3 bz(float t){ float k = 1. - t; return k * k * uA + 2. * k * t * uC + t * t * uB; }
      void main(){ vUv = uv; vec3 p = bz(uv.x), d = bz(uv.x + .01) - bz(uv.x - .01); vec4 mv = viewMatrix * vec4(p, 1.); vec3 s = cross((viewMatrix * vec4(d, 0.)).xyz, mv.xyz);
        float l = length(s); s = l < 1e-5 ? vec3(1., 0., 0.) : s / l; mv.xyz += s * (uv.y - .5) * .5; gl_Position = projectionMatrix * mv; }`,
    fragmentShader: `varying vec2 vUv; uniform vec3 uColor; uniform float uT, uBase, uFlow, uBack, uN, uS; void main(){ float y = (vUv.y - .5) * 2.; float line = smoothstep(.13, .0, abs(y));
      float go = pow(fract(vUv.x * uN - uT * uS), 7.) * uFlow, back = pow(fract((1. - vUv.x) * uN - uT * uS * .8 + .4), 7.) * uBack;
      float end = smoothstep(0., .07, vUv.x) * smoothstep(1., .93, vUv.x); vec3 hot = mix(uColor, vec3(1.), .55);
      gl_FragColor = vec4((uColor * line * uBase + (uColor * exp(-y * y * 7.) * .8 + hot * line * 1.5) * (go + back)) * end, 1.); }` }));
  m.frustumCulled = false;
  return { mesh: m, u };
}
