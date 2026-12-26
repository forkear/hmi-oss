/* ============================================================
   El robotito: el agente principal en 3D, con cara de pantalla y el pulso de HMI en el pecho.
   Hereda de LiteAvatar el estado y el ritmo (ánimo, actividad, mirada, parpadeo, gestos, pausa);
   acá está solo el muñeco: cuerpo, cara, brazos, antena y luces. Se carga recién cuando se elige.
   Quieto dibuja unas 15 veces por segundo; durmiendo, 10; con algo que hacer, 30.
   ============================================================ */

import {
  ACESFilmicToneMapping, BufferAttribute, BufferGeometry, AdditiveBlending, CanvasTexture, CapsuleGeometry, Color, CylinderGeometry, DirectionalLight, DoubleSide,
  ExtrudeGeometry, Group, HemisphereLight, Matrix4, Mesh, MeshBasicMaterial, MeshPhysicalMaterial, PCFShadowMap, PerspectiveCamera, PlaneGeometry, PMREMGenerator,
  PointLight, Scene, Shape, SphereGeometry, Sprite, SpriteMaterial, SRGBColorSpace, TorusGeometry, Vector3, WebGLRenderer,
} from "/vendor/three/three.module.js";
import { LiteAvatar } from "./avatar-lite.js";

const lerp = (a, b, t) => a + (b - a) * t;
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const TAU = Math.PI * 2;
const ease = (dt, k) => 1 - Math.exp(-dt * k);

/* Cada cara: color de las luces, ladeo de la cabeza [x, z], antena caída, rubor y dónde van las manos (izquierda; la derecha es el espejo). */
const LOOKS = {
  neutral:   { color: [77, 234, 255],  head: [0.02, 0.05],  lean: 0.18,  blush: 0.5, hand: [-1, -0.62, 0.25] },
  joy:       { color: [109, 255, 176], head: [-0.1, -0.07], lean: -0.12, blush: 0.8, hand: [-1.15, 0.42, 0.25] },
  love:      { color: [255, 92, 147],  head: [0.04, 0.14],  lean: 0.1,   blush: 0.7, hand: [-0.56, -0.4, 0.56] },
  sad:       { color: [95, 168, 255],  head: [0.24, 0.07],  lean: 0.55,  blush: 0,   hand: [-0.72, -0.88, 0.2] },
  tired:     { color: [127, 163, 201], head: [0.18, 0.12],  lean: 0.5,   blush: 0,   hand: [-0.75, -0.86, 0.22] },
  angry:     { color: [255, 74, 74],   head: [0.12, 0],     lean: 0.05,  blush: 0,   hand: [-0.86, -0.5, 0.42] },
  surprised: { color: [199, 155, 255], head: [-0.08, 0],    lean: 0,     blush: 0,   hand: [-1.12, 0.02, 0.45] },
  work:      { color: [255, 216, 74],  head: [0.16, 0],     lean: 0.12,  blush: 0,   hand: [-0.45, -0.46, 0.8] },
  sleep:     { color: [96, 124, 205],  head: [0.3, 0.2],    lean: 0.8,   blush: 0.3, hand: [-0.42, -0.62, 0.62] },
};
/* El latido del pecho: puntos (0…1 a lo largo, −1…1 de alto). */
const BEATS = {
  neutral: [[0.27, 0], [0.39, 0.8], [0.54, -0.75], [0.64, 0.3], [0.7, 0]],
  joy: [[0.17, 0], [0.26, 0.75], [0.38, -0.6], [0.48, 0.45], [0.57, -0.5], [0.67, 0.7], [0.77, 0]],
  sad: [[0.33, 0], [0.42, 0.3], [0.51, -0.45], [0.59, 0]],
  tired: [[0.39, 0], [0.46, 0.18], [0.52, -0.14], [0.58, 0]],
  angry: [[0.05, 0], [0.1, 0.8], [0.22, -0.8], [0.34, 0.85], [0.45, -0.8], [0.57, 0.85], [0.68, -0.8], [0.8, 0.8], [0.9, -0.5], [0.97, 0]],
  surprised: [[0.39, 0], [0.48, 1], [0.59, -0.95], [0.67, 0]],
};
const SKIN = "#eef2f6", DARK = "#2a3344", GOLD = "#ffd21a";
/* El sable de luz, momento a momento: [progreso, mano, hacia dónde apunta la hoja]. */
const SABER = [
  [0, [1, -0.6, 0.3], [0.3, 1, 0.2]], [0.13, [1.02, -0.3, 0.75], [0.22, 1, 0.1]], [0.28, [1.02, -0.3, 0.75], [0.22, 1, 0.1]],
  [0.38, [1.3, 0.35, 0.5], [0.35, 1, -0.25]], [0.49, [0.1, -0.5, 1], [-1, -0.12, 0.3]], [0.56, [0.1, -0.5, 1], [-1, -0.2, 0.25]],
  [0.68, [1.15, 0.05, 0.8], [0.55, 0.85, 0.25]], [0.8, [0.86, -0.25, 0.9], [0.12, 1, 0.1]], [1, [0.95, -0.4, 0.7], [0.2, 1, 0.1]],
];
const BLADE = 1.3, UP = new Vector3(0, 1, 0), WHITE = new Color("#ffffff");
const IDLE = ["nod", "wink", "present", "wave", "antenna"];

/* ------------------------------------------------------------ formas */

/** Caja de bordes redondos (superelipsoide), sin costura atrás. */
function blob(a, b, c, e1 = 0.55, e2 = 0.55, n = 40) {
  const cols = Math.floor(n * 1.5), g = new SphereGeometry(1, cols, n), p = g.attributes.position;
  const s = (v, e) => Math.sign(v) * Math.abs(v) ** e;
  for (let i = 0; i < p.count; i++) {
    const x = p.getX(i), y = p.getY(i), z = p.getZ(i), q = Math.hypot(x, z) || 1e-6, cv = s(q, e1);
    p.setXYZ(i, a * cv * s(x / q, e2), b * s(y, e1), c * cv * s(z / q, e2));
  }
  g.computeVertexNormals();
  const nn = g.attributes.normal, v = new Vector3();
  for (let r = 0; r <= n; r++) {
    const i = r * (cols + 1), j = i + cols;
    v.set(nn.getX(i) + nn.getX(j), nn.getY(i) + nn.getY(j), nn.getZ(i) + nn.getZ(j)).normalize();
    nn.setXYZ(i, v.x, v.y, v.z);
    nn.setXYZ(j, v.x, v.y, v.z);
  }
  return g;
}

/** Plano apoyado sobre una caja redonda: la cara en el vidrio, la pantallita en el pecho. */
function decal(w, h, [a, b, c, e1, e2], dy = 0, lift = 0.01) {
  const g = new PlaneGeometry(w, h, 40, 30), p = g.attributes.position;
  for (let i = 0; i < p.count; i++) {
    const cv = Math.max(0, 1 - Math.min(1, Math.abs(p.getY(i) + dy) / b) ** (2 / e1)) ** (e1 / 2);
    const x = Math.min(1, Math.abs(p.getX(i)) / a / Math.max(cv, 1e-3));
    p.setZ(i, c * cv * Math.max(0, 1 - x ** (2 / e2)) ** (e2 / 2) + lift);
  }
  g.computeVertexNormals();
  return g;
}

/** Tubo flexible entre tres puntos (brazos y antena): se vuelve a curvar sin crear nada nuevo. */
class Bend {
  constructor(radius, mat, rings = 16, sides = 10) {
    Object.assign(this, { radius, rings, sides });
    const n = (rings + 1) * (sides + 1), idx = [];
    for (let i = 0; i < rings; i++) for (let j = 0; j < sides; j++) {
      const a = i * (sides + 1) + j, b = a + sides + 1;
      idx.push(a, b, a + 1, b, b + 1, a + 1);
    }
    const g = new BufferGeometry();
    g.setAttribute("position", new BufferAttribute(new Float32Array(n * 3), 3));
    g.setAttribute("normal", new BufferAttribute(new Float32Array(n * 3), 3));
    g.setIndex(idx);
    this.mesh = new Mesh(g, mat);
    this.mesh.castShadow = this.mesh.receiveShadow = true;
    this.mesh.frustumCulled = false;
    this.v = Array.from({ length: 5 }, () => new Vector3());
  }

  set(a, m, b) {
    const [u, w, bin, nor, tan] = this.v, { position, normal } = this.mesh.geometry.attributes;
    bin.crossVectors(u.subVectors(m, a), w.subVectors(b, m));          // la curva es plana: su perpendicular no cambia
    if (bin.lengthSq() < 1e-8) bin.set(-u.y, u.x, 0.001);
    bin.normalize();
    let k = 0;
    for (let i = 0; i <= this.rings; i++) {
      const t = i / this.rings, q = 1 - t;
      tan.copy(u).multiplyScalar(q).addScaledVector(w, t).normalize();
      nor.crossVectors(tan, bin).normalize();
      const px = q * q * a.x + 2 * q * t * m.x + t * t * b.x, py = q * q * a.y + 2 * q * t * m.y + t * t * b.y, pz = q * q * a.z + 2 * q * t * m.z + t * t * b.z;
      for (let j = 0; j <= this.sides; j++, k++) {
        const c = Math.cos((j / this.sides) * TAU), s = Math.sin((j / this.sides) * TAU);
        const nx = nor.x * c + bin.x * s, ny = nor.y * c + bin.y * s, nz = nor.z * c + bin.z * s;
        position.setXYZ(k, px + nx * this.radius, py + ny * this.radius, pz + nz * this.radius);
        normal.setXYZ(k, nx, ny, nz);
      }
    }
    position.needsUpdate = normal.needsUpdate = true;
  }
}

/** Lienzo que se usa como textura. */
function screen(w, h) {
  const cv = document.createElement("canvas");
  cv.width = w;
  cv.height = h;
  const tex = new CanvasTexture(cv);
  tex.colorSpace = SRGBColorSpace;
  tex.anisotropy = 4;
  tex.generateMipmaps = false;
  tex.minFilter = tex.magFilter;
  return { cv, x: cv.getContext("2d"), tex };
}

/* ------------------------------------------------------------ el robotito */

export class RobotAvatar extends LiteAvatar {
  constructor(container) {
    super(container, "robot");
    this.idleMs = 66;
    this.look = "neutral";
    this.swap = 1;                     // 0→1: cierra los ojos, cambia de cara y los abre
    this.pointer = null;
    this.nextGesture = 30;
    this._onMove = (e) => {
      if (this.paused || this.activity === "sleeping" || !Number.isFinite(e.clientX)) return;
      const r = this.cv.getBoundingClientRect();
      if (!r.width) return;
      this.pointer = { x: clamp((e.clientX - r.left - r.width / 2) / (r.width / 2), -1, 1), y: clamp((e.clientY - r.top - r.height * 0.4) / (r.height / 2), -1, 1), until: this.t + 2.5 };
      this.kick();
    };
    window.addEventListener("pointermove", this._onMove, { passive: true });
    window.addEventListener("pointerdown", this._onMove, { passive: true });
  }

  /* ---------- armado ---------- */

  initCanvas() {
    const R = this.renderer = new WebGLRenderer({ canvas: this.cv, antialias: true, alpha: true, powerPreference: "low-power" });
    R.toneMapping = ACESFilmicToneMapping;
    R.toneMappingExposure = 1.05;
    R.shadowMap.enabled = true;
    R.shadowMap.type = PCFShadowMap;
    this.arms = [];
    this.lean = { a: 0.18, v: 0 };
    this.pose = { hx: 0, hz: 0, nod: 0, zoom: 0, sleep: 0 };
    this.build();
    this.light();
    this._restored = () => { this.light(); this.kick(); };               // el teléfono puede soltar la placa de video en segundo plano
    this.cv.addEventListener("webglcontextrestored", this._restored);
  }

  /** Estudio: paneles de luz que se reflejan en el casco y el vidrio. */
  light() {
    const room = new Scene();
    room.background = new Color(0.012, 0.018, 0.035);
    for (const [c, k, w, h, x, y, z] of [["#fff4e6", 9, 5, 4, -4, 6, 5], ["#bfe6ff", 3.2, 3, 7, 7, 1, 3], ["#00d5ff", 5, 2, 7, -7, 0, -3], ["#ff3d8b", 4, 2, 6, 7, 1, -5]]) {
      const m = new Mesh(new PlaneGeometry(w, h), new MeshBasicMaterial({ color: new Color(c).multiplyScalar(k), side: DoubleSide }));
      m.position.set(x, y, z);
      m.lookAt(0, 0, 0);
      room.add(m);
    }
    const gen = new PMREMGenerator(this.renderer);
    this.envRT?.dispose();
    this.envRT = gen.fromScene(room, 0.03);
    gen.dispose();
    room.traverse((o) => { o.geometry?.dispose(); o.material?.dispose(); });
    for (const m of this.mats) m.envMap = this.envRT.texture;
  }

  build() {
    const phys = (color, roughness, o = {}) => new MeshPhysicalMaterial({ color, roughness, metalness: 0, ...o });
    const skin = phys(SKIN, 0.32, { clearcoat: 0.8, clearcoatRoughness: 0.18, envMapIntensity: 0.75 });
    const dark = phys(DARK, 0.42, { metalness: 0.45, clearcoat: 0.4 });
    const glass = phys("#03060c", 0.07, { clearcoat: 1, envMapIntensity: 0.8 });
    const gold = phys(GOLD, 0.3, { clearcoat: 0.8 });
    this.mats = [skin, dark, glass, gold];
    const lit = this.lit = new MeshBasicMaterial({ toneMapped: false });
    const add = (p, geo, mat, x = 0, y = 0, z = 0) => {
      const o = new Mesh(geo, mat);
      o.position.set(x, y, z);
      o.castShadow = o.receiveShadow = mat !== lit;
      p.add(o);
      return o;
    };
    const s3 = this.scene = new Scene();
    const root = this.root = new Group();                // todo: gira y salta
    const up = this.up = new Group();                    // de la cadera para arriba: respira y se inclina
    up.position.y = -0.75;
    const g = new Group();
    g.position.y = 0.75;
    up.add(g);
    root.add(up);
    s3.add(root);

    // cabeza
    const head = this.head = new Group();
    head.position.y = 1.02;
    g.add(head);
    add(head, blob(1.02, 0.82, 0.8, 0.62, 0.62, 56), skin);
    add(head, blob(0.86, 0.64, 0.72, 0.5, 0.55, 56), glass, 0, -0.03, 0.17);
    add(head, blob(0.9, 0.68, 0.66, 0.5, 0.55, 48), dark, 0, -0.03, 0.135);
    this.face = screen(640, 480);
    const flat = (tex, o = {}) => new MeshBasicMaterial({ map: tex, transparent: true, depthWrite: false, toneMapped: false, ...o });
    const f = new Mesh(decal(1.5, 1.125, [0.86, 0.64, 0.72, 0.5, 0.55], 0, 0.012), flat(this.face.tex));
    f.position.set(0, -0.03, 0.17);
    head.add(f);

    // orejas: perillas de tablero, con su marca
    for (const s of [-1, 1]) {
      const k = new Group();
      k.position.set(s * 1.02, -0.02, -0.02);
      k.rotation.z = (-s * Math.PI) / 2;
      head.add(k);
      add(k, new CylinderGeometry(0.3, 0.33, 0.12, 40), dark);
      const n = 22, sh = new Shape();
      for (let i = 0; i <= n * 6; i++) {
        const a = (i / (n * 6)) * TAU, r = 0.245 + 0.012 * Math.cos(a * n);
        i ? sh.lineTo(Math.cos(a) * r, Math.sin(a) * r) : sh.moveTo(r, 0);
      }
      add(k, new ExtrudeGeometry(sh, { depth: 0.1, bevelEnabled: true, bevelSize: 0.018, bevelThickness: 0.02, bevelSegments: 2 }), gold, 0, 0.06, 0).rotation.x = -Math.PI / 2;
      add(k, new TorusGeometry(0.305, 0.018, 10, 48), lit, 0, 0.062, 0).rotation.x = Math.PI / 2;
      add(k, new CylinderGeometry(0.17, 0.17, 0.02, 40), skin, 0, 0.19, 0);
      add(k, new CapsuleGeometry(0.022, 0.09, 6, 12), dark, -s * 0.08, 0.2, 0.05).rotation.set(Math.PI / 2, 0, s * 0.9);
    }

    // antena: se dobla con el ánimo y rebota con los movimientos
    this.stalk = new Bend(0.042, dark);
    head.add(this.stalk.mesh);
    add(head, new CylinderGeometry(0.11, 0.17, 0.09, 36), gold, 0, 0.81, 0);
    this.bulb = add(head, new SphereGeometry(0.12, 28, 20), lit);

    // cuerpo
    const body = new Group();
    body.position.y = -0.28;
    g.add(body);
    add(g, new CylinderGeometry(0.2, 0.26, 0.3, 28), dark, 0, 0.2, 0);
    add(g, new TorusGeometry(0.27, 0.04, 14, 48), gold, 0, 0.21, 0).rotation.x = Math.PI / 2;
    add(body, blob(0.62, 0.56, 0.5, 0.75, 0.8), skin, 0, -0.05, 0);
    add(body, blob(0.635, 0.075, 0.515, 0.6, 0.8), dark, 0, -0.34, 0);
    const hip = blob(0.628, 0.568, 0.508, 0.75, 0.8), ix = hip.index.array, hp = hip.attributes.position, keep = [];
    for (let i = 0; i < ix.length; i += 3) if ([0, 1, 2].every((k) => hp.getY(ix[i + k]) < -0.26)) keep.push(ix[i], ix[i + 1], ix[i + 2]);
    hip.setIndex(keep);
    add(body, hip, dark, 0, -0.05, 0);
    this.chest = screen(384, 240);
    const c = new Mesh(decal(0.62, 0.388, [0.62, 0.56, 0.5, 0.75, 0.8], 0.04), flat(this.chest.tex));
    c.position.y = -0.01;
    body.add(c);

    // brazos y manos
    for (const s of [-1, 1]) {
      const shoulder = new Vector3(s * 0.56, -0.16, 0);
      add(g, new SphereGeometry(0.16, 28, 20), skin, ...shoulder);
      const arm = new Bend(0.075, dark);
      g.add(arm.mesh);
      const hand = new Group();
      hand.scale.setScalar(1.22);
      add(hand, blob(0.15, 0.15, 0.17, 0.8, 0.8, 26), skin, 0, 0, 0.07);
      add(hand, new TorusGeometry(0.105, 0.03, 10, 28), gold, 0, 0, -0.06);
      add(hand, new CapsuleGeometry(0.05, 0.08, 6, 14), skin, -s * 0.15, 0.05, 0.08).rotation.z = s * 0.9;
      g.add(hand);
      this.arms.push({ s, shoulder, arm, hand, at: new Vector3(s, -0.62, 0.25), to: new Vector3(), mid: new Vector3(), aim: new Vector3(), turn: new Matrix4() });
    }

    // sable de luz: empuñadura, hoja y la estela de los cortes (escondido hasta que lo saca)
    const saber = this.saber = new Group();
    saber.visible = false;
    add(saber, new CylinderGeometry(0.052, 0.06, 0.4, 24), dark, 0, -0.03, 0);
    for (const y of [-0.2, 0.14]) add(saber, new CylinderGeometry(0.068, 0.068, 0.05, 24), gold, 0, y, 0);
    const light = (o) => new MeshBasicMaterial({ transparent: true, depthWrite: false, toneMapped: false, ...o });
    const long = (r) => { const q = new CapsuleGeometry(r, BLADE, 8, 18); q.translate(0, BLADE / 2, 0); return q; };
    const halo = long(0.085), wide = long(0.15);
    this.auras = [[halo, 0.5], [wide, 0.2]].map(([geo, opacity]) => new Mesh(geo, light({ opacity, blending: AdditiveBlending })));
    this.blade = new Group();
    this.blade.position.y = 0.17;
    this.blade.add(new Mesh(long(0.042), new MeshBasicMaterial({ color: "#ffffff", toneMapped: false })), ...this.auras);
    saber.add(this.blade);
    g.add(saber);
    this.trail = Array.from({ length: 7 }, (_, i) => {
      const m = new Mesh(halo, light({ opacity: 0.26 * (1 - i / 7), blending: AdditiveBlending }));
      m.visible = false;
      g.add(m);
      return m;
    });
    this.past = [];

    // piernas: quedan apoyadas aunque el cuerpo se incline
    for (const s of [-1, 1]) {
      add(root, new CylinderGeometry(0.1, 0.1, 0.24, 20), dark, s * 0.26, -0.89, 0);
      add(root, blob(0.23, 0.15, 0.31, 0.7, 0.8, 30), skin, s * 0.28, -1.07, 0.08);
      add(root, blob(0.24, 0.05, 0.32, 0.5, 0.8, 30), gold, s * 0.28, -1.17, 0.08);
    }

    // luces
    const key = new DirectionalLight("#fff1de", 2.1);
    key.position.set(-3, 5, 5);
    key.castShadow = true;
    key.shadow.mapSize.set(1024, 1024);
    Object.assign(key.shadow.camera, { left: -3, bottom: -3, right: 3, top: 3 });
    Object.assign(key.shadow, { radius: 4, bias: -0.0006, normalBias: 0.02 });
    const left = new DirectionalLight("#19d9ff", 2.6), right = new DirectionalLight("#ff3d8b", 2.2);
    left.position.set(-4, 1.5, -4);
    right.position.set(4, 2, -4);
    this.keyLight = key;
    this.glow = new PointLight("#fff", 1.2, 3);
    this.glow.position.set(0, -0.2, 1.3);
    s3.add(key, left, right, this.glow, new HemisphereLight("#a9c8ff", "#0b1020", 0.5));

    // piso: sombra, aro de luz y el anillo que se abre al tocarlo
    const sh = screen(128, 128), grd = sh.x.createRadialGradient(64, 64, 4, 64, 64, 64);
    grd.addColorStop(0, "rgba(0,0,0,.8)");
    grd.addColorStop(1, "rgba(0,0,0,0)");
    sh.x.fillStyle = grd;
    sh.x.fillRect(0, 0, 128, 128);
    const floor = (geo, mat, y) => { const m = new Mesh(geo, mat); m.rotation.x = -Math.PI / 2; m.position.y = y; s3.add(m); return m; };
    this.shade = floor(new PlaneGeometry(2.6, 1.7), flat(sh.tex), -1.225);
    const thin = (o) => new MeshBasicMaterial({ transparent: true, depthWrite: false, toneMapped: false, ...o });
    this.halo = floor(new TorusGeometry(1.25, 0.008, 6, 96), thin({ opacity: 0.45 }), -1.22);
    this.wave = floor(new TorusGeometry(1.25, 0.014, 6, 96), thin({ opacity: 0 }), -1.215);

    // «Z» que suben mientras duerme
    const z = screen(96, 96);
    z.x.font = "800 84px system-ui, sans-serif";
    z.x.textAlign = "center";
    z.x.textBaseline = "middle";
    z.x.fillStyle = "#fff";
    z.x.fillText("Z", 48, 52);
    this.zzz = [0, 1, 2].map(() => {
      const p = new Sprite(new SpriteMaterial({ map: z.tex, transparent: true, depthWrite: false, depthTest: false, toneMapped: false }));
      p.visible = false;
      s3.add(p);
      return p;
    });
    this.camera = new PerspectiveCamera(26, 1, 0.1, 60);
  }

  /* ---------- API ---------- */

  setMouthShape(s) { this.shapeIn = s; if (s?.open > 0.01) this.kick(); }

  setActivity(a) {
    const woke = this.activity === "sleeping" && a !== "sleeping";
    super.setActivity(a);
    if (woke) { this.surpriseUntil = this.t + 0.9; this.lean.v += 5; }     // se despierta de golpe
  }

  setCompact(on) { this.compact = !!on; this.kick(); }

  destroy() {
    window.removeEventListener("pointermove", this._onMove);
    window.removeEventListener("pointerdown", this._onMove);
    this.cv.removeEventListener("webglcontextrestored", this._restored);
    super.destroy();
    this.scene.traverse((o) => { o.geometry?.dispose(); o.material?.map?.dispose(); o.material?.dispose(); });
    this.keyLight.dispose();
    this.envRT.dispose();
    this.renderer.dispose();
    this.renderer.forceContextLoss();
  }

  /* ---------- estado ---------- */

  /** Qué cara toca ahora. */
  lookNow() {
    const now = this.t, act = this.activity;
    if (act === "sleeping") return "sleep";
    if (now < this.poke.annoyedUntil) return "angry";
    if (now < this.surpriseUntil) return "surprised";
    if (now < this.poke.happyUntil || (this.g?.happy || 0) > 0.5) return "joy";
    if (act === "working") return "work";
    return LOOKS[this.mood] ? this.mood : "neutral";
  }

  targets() {
    const T = super.targets();
    T.accent = LOOKS[this.lookNow()].color;
    return T;
  }

  busy() { return super.busy() || this.swap < 1 || this.moving || (this.pointer && this.t < this.pointer.until); }

  /** ¿Este equipo no da abasto? Menos resolución y sin sombras, una sola vez. */
  pace(dt) {
    if (this.light3d || this.t < 3) return;
    this.lag = lerp(this.lag || 0, this.wasBusy && dt > 0.075 ? 1 : 0, 0.06);
    this.wasBusy = this.busy();
    if (this.lag < 0.7) return;
    this.light3d = true;
    this.keyLight.castShadow = false;
    this.resize();
  }

  update(dt) {
    super.update(dt);
    this.pace(dt);
    const g = this.g, act = this.activity, name = this.gestures[0]?.name || "", t = this.t, still = this.reduced ? 0 : 1;
    this.idleMs = act === "sleeping" ? 100 : 66;
    if (this.pointer && t < this.pointer.until && act !== "thinking" && act !== "working") {
      this.gaze.tx = this.pointer.x;
      this.gaze.ty = this.pointer.y;
      this.gaze.next = t + 1;
    }
    // de vez en cuando, un gesto propio
    const calm = act === "idle" && !name && still && performance.now() - this.lastActive < 110_000;
    if (!calm) this.nextGesture = Math.max(this.nextGesture, t + 12);
    else if (t > this.nextGesture) {
      this.nextGesture = t + 25 + Math.random() * 30;
      const list = { joy: ["dance", "jump", "wave"], love: ["shy", "wink"], sad: ["sigh"], tired: ["sigh"], angry: ["shake"], surprised: [] }[this.mood] || IDLE;
      if (list.length) this.play(list[Math.floor(Math.random() * list.length)]);
    }

    // cambio de cara
    const want = this.lookNow();
    if (want !== this.look && this.swap >= 1) this.swap = 0;
    if (this.swap < 1) {
      this.swap = Math.min(1, this.swap + dt / 0.24);
      if (this.swap >= 0.5) this.look = want;
    }
    const L = LOOKS[want], sleep = act === "sleeping", P = this.pose, k = ease(dt, sleep ? 2.5 : 7);

    // boca
    const sh = this.shapeIn;
    const m = (this.lips ??= { open: 0, wide: 0, round: 0 });
    m.open = lerp(m.open, clamp((sh ? sh.open : this.mouth * 1.1) + (g.mouthAdd || 0), 0, 1), ease(dt, 24));
    for (const q of ["wide", "round"]) m[q] = lerp(m[q], sh?.[q] || 0, ease(dt, 18));

    // cuerpo: respira, se inclina, salta y gira
    const slow = sleep ? 0.9 : 1.7 * (this.p.speed || 1);
    const breath = Math.sin(t * slow) * still;
    P.sleep = lerp(P.sleep, sleep ? 1 : 0, ease(dt, 3));
    P.hx = lerp(P.hx, L.head[0], k);
    P.hz = lerp(P.hz, (act === "listening" ? 0.13 : act === "thinking" ? -0.1 : L.head[1]), k);
    P.zoom = lerp(P.zoom, this.compact ? 1 : 0, ease(dt, 7));
    const deg = Math.PI / 180, talk = act === "speaking" ? Math.sin(t * 3.1) * (0.02 + 0.05 * m.open) : 0;
    const turn = name === "spin" || name === "celebrate" ? g.haloSpin * deg : 0;
    this.root.position.set(g.dx * 0.018, Math.max(0, -g.dy) * 0.018, 0);
    this.root.rotation.set(0, turn - 0.1, 0);
    const bow = name === "bow" ? g.w * 0.5 : 0, squash = Math.max(0, g.dy) * 0.012 + this.poke.amt * 0.12;
    this.up.rotation.set(bow + P.sleep * 0.08, 0, g.rot * deg * 1.6 + (name === "dance" ? g.dx * 0.012 : 0));
    this.up.scale.set(1 + squash * 0.5, 1 + breath * 0.007 * (sleep ? 2.2 : 1) - squash, 1 + squash * 0.5);
    this.head.rotation.set(
      P.hx + this.gaze.y * 0.16 + g.headDy * 0.022 + talk + breath * (sleep ? 0.05 : 0.012),
      this.gaze.x * 0.34 + g.headDx * 0.05,
      P.hz + g.headRot * deg * 1.8 + Math.sin(t * 0.8) * 0.018 * still + talk * 0.6);

    // antena: resorte
    this.lean.v += this.antenna.v * 0.12;
    this.antenna.v = 0;
    const pull = L.lean + g.headRot * 0.03 - g.headDx * 0.05 + this.poke.amt * 0.8;
    const steps = Math.ceil(dt / 0.02), d = dt / steps;
    for (let i = 0; i < steps; i++) {
      this.lean.v += ((pull - this.lean.a) * 120 - this.lean.v * 8) * d;
      this.lean.a += this.lean.v * d;
    }
    const a = clamp(this.lean.a, -1.1, 1.1);
    const [p0, p1, p2] = (this.antPts ??= [new Vector3(0, 0.76, 0), new Vector3(0, 1.02, 0), new Vector3()]);
    p2.set(a * 0.55, 1.2 - Math.abs(a) * 0.25, 0);
    this.stalk.set(p0, p1, p2);
    this.bulb.position.set(p2.x, p2.y + 0.05, 0);

    // manos
    const cut = this.cut(g.saber || 0);
    this.up.rotation.y = cut ? clamp(-cut.dir.x * 0.22, -0.2, 0.22) : 0;
    let far = 0;
    for (const A of this.arms) {
      this.reach(A, L.hand, name, g, m.open, still);
      if (cut && A.s > 0) A.to.copy(cut.hand);
      A.at.lerp(A.to, ease(dt, cut ? 26 : sleep ? 3 : 11));
      far = Math.max(far, A.at.distanceToSquared(A.to));
      A.mid.lerpVectors(A.shoulder, A.at, 0.5);
      A.mid.x += A.s * 0.24;
      A.mid.y -= 0.14;
      A.mid.z -= 0.05;
      A.arm.set(A.shoulder, A.mid, A.at);
      A.hand.position.copy(A.at);
      A.aim.copy(A.at).multiplyScalar(2).sub(A.mid);
      A.hand.quaternion.setFromRotationMatrix(A.turn.lookAt(A.aim, A.at, A.hand.up));
    }
    this.swing(cut);
    this.moving = far > 0.0004 || Math.abs(this.lean.v) > 0.05 || Math.abs(P.zoom - (this.compact ? 1 : 0)) > 0.01;
  }

  /** Dónde va cada mano: la del ánimo, la de lo que está haciendo o la del gesto. */
  reach(A, [hx, hy, hz], name, g, open, still) {
    const { s, to } = A, t = this.t, act = this.activity, right = s > 0, w = g.w || 0;
    to.set(-s * hx, hy, hz);
    const go = (x, y, z, k = w) => { to.x = lerp(to.x, x, k); to.y = lerp(to.y, y, k); to.z = lerp(to.z, z, k); };
    if (act === "working") { to.y += Math.max(0, Math.sin(t * 9 + (right ? Math.PI : 0))) * 0.13 * still; to.x += Math.sin(t * 2.3 + s) * 0.05 * still; }   // teclea
    else if (act === "thinking" && right) go(0.4, 0.02, 0.98, 1);                                          // mano al mentón
    else if (act === "speaking") { to.y += (0.16 + 0.22 * open) * (0.5 + 0.5 * Math.sin(t * 2.2 + (right ? 0 : 2))) * still; to.z += 0.18; }
    else if (act === "idle" && still) to.y += Math.sin(t * 1.5 + s) * 0.015;
    if (name === "wave" && right) go(1.62 + Math.sin(t * 11) * 0.17, 0.62, 0.35);
    else if (name === "jump" || name === "celebrate") go(s * 1.2, 0.62, 0.3);
    else if (name === "dance") go(s * 1.15, 0.1 + s * 0.45 * Math.sin(g.dx * 0.13), 0.4);
    else if (name === "shy" || name === "kiss") go(s * (name === "kiss" ? 0.3 : 0.22), name === "kiss" ? 0.1 : -0.2, name === "kiss" ? 1.02 : 0.75);
    else if (name === "present" && right) go(1.55, -0.02, 0.6);
    else if (name === "saber" && !right) go(-0.95, -0.2, 0.35, 1);
    else if (name === "antenna" && right) go(1.1, 1.65, 0.3);
    else if (name === "bow") go(right ? 0.25 : -0.95, -0.35, right ? 0.72 : -0.1);
    else if (name === "shiver") go(s * 0.35, -0.2, 0.68);
    else if (name === "shake") go(s * 0.95, -0.25, 0.5);
  }

  /** El sable en el momento p: mano, dirección y cuánto salió la hoja. */
  cut(p) {
    if (!p) return null;
    let i = 1;
    while (i < SABER.length - 1 && SABER[i][0] < p) i++;
    const [t0, h0, d0] = SABER[i - 1], [t1, h1, d1] = SABER[i], step = (a, b) => { const x = clamp((p - a) / (b - a), 0, 1); return x * x * (3 - 2 * x); };
    const k = step(t0, t1), c = (this.cutNow ??= { hand: new Vector3(), dir: new Vector3() });
    c.hand.set(...h0.map((v, n) => lerp(v, h1[n], k)));
    c.dir.set(...d0.map((v, n) => lerp(v, d1[n], k))).normalize();
    c.show = step(0.03, 0.1) * (1 - step(0.94, 0.99));
    c.blade = step(0.15, 0.23) * (1 - step(0.86, 0.93));
    return c;
  }

  /** Lleva el sable en la mano derecha y deja la estela de los últimos cuadros. */
  swing(c) {
    const { saber, past } = this;
    saber.visible = !!c && c.show > 0.02;
    if (!saber.visible) {
      past.length = 0;
      for (const m of this.trail) m.visible = false;
      return;
    }
    const hand = this.arms[1];
    saber.position.copy(hand.at).addScaledVector(hand.aim.clone().sub(hand.at).normalize(), 0.1);
    saber.quaternion.setFromUnitVectors(UP, c.dir);
    saber.scale.setScalar(Math.max(0.01, c.show));
    this.blade.visible = c.blade > 0.01;
    this.blade.scale.set(1, Math.max(0.01, c.blade), 1);
    past.unshift({ at: saber.position.clone().addScaledVector(c.dir, 0.17), turn: saber.quaternion.clone() });
    past.length = Math.min(past.length, 5);
    // entre cuadro y cuadro se rellena, para que la estela se vea continua
    this.trail.forEach((m, i) => {
      const f = ((i + 1) * 4) / this.trail.length, n = Math.min(Math.floor(f), 3), a = past[n], b = past[n + 1];
      m.visible = !!b && c.blade > 0.6 && !this.reduced;
      if (!m.visible) return;
      m.position.lerpVectors(a.at, b.at, f - n);
      m.quaternion.slerpQuaternions(a.turn, b.turn, f - n);
      m.scale.copy(this.blade.scale);
    });
  }

  /* ---------- dibujo ---------- */

  resize() {
    const r = this.container.getBoundingClientRect();
    this.W = r.width;
    this.H = r.height;
    if (!r.width || !r.height) return;
    this.renderer.setPixelRatio(this.light3d ? 1 : Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.setSize(r.width, r.height, false);
    if (this.painted) this.draw();                 // cambiar de tamaño borra el lienzo: se repinta en el acto
  }

  draw() {
    if (!this.W || !this.H || !this.lips) return;
    this.painted = true;
    const [r, g, b] = this.accent, t = this.t, P = this.pose;
    const breath = 0.5 + 0.5 * Math.sin(t * (this.activity === "sleeping" ? 0.9 : 1.8));
    const voice = Math.max(this.mouth, this.input);
    const power = clamp((this.p.power * (0.86 + 0.14 * breath) + voice * 0.25) * (1 - P.sleep * 0.25 * (1 - breath)), 0.45, 1.15);
    this.lit.color.setRGB(r / 255, g / 255, b / 255, SRGBColorSpace).multiplyScalar(power);
    for (const m of [this.halo, this.wave]) m.material.color.setRGB(r / 255, g / 255, b / 255, SRGBColorSpace);
    this.glow.color.copy(this.halo.material.color);
    this.glow.intensity = 1.2 * power;
    this.halo.material.opacity = 0.25 + 0.3 * power * (0.6 + 0.4 * breath) + voice * 0.2;
    this.halo.scale.setScalar(1 + voice * 0.05);
    if (this.saber.visible) {
      for (const m of [...this.auras, ...this.trail]) m.material.color.copy(this.halo.material.color);
      this.blade.children[0].material.color.copy(this.halo.material.color).lerp(WHITE, 0.82);
    }
    const k = (t - this.ringAt) / 1.1, on = k >= 0 && k <= 1 && !this.reduced;
    this.wave.visible = on;
    if (on) { this.wave.scale.setScalar(0.7 + k * 0.7); this.wave.material.opacity = (1 - k) * 0.8; }
    const jump = this.root.position.y;
    this.shade.material.opacity = 1 - Math.min(0.7, jump * 1.2);
    this.shade.scale.setScalar(1 - jump * 0.5);
    this.zzz.forEach((z, i) => {
      z.visible = P.sleep > 0.3;
      if (!z.visible) return;
      const q = (t * 0.16 + i / 3) % 1, size = 0.16 + q * 0.2;
      z.position.set(1.12 + q * 0.3 + Math.sin(q * 5 + i) * 0.06, 1.2 + q * 0.85, 0.6);
      z.scale.set(size, size, 1);
      z.material.opacity = Math.sin(Math.PI * q) * P.sleep;
      z.material.color.copy(this.halo.material.color).lerp(WHITE, 0.35);
    });

    this.drawFace();
    this.drawChest();
    // encuadre: entero; en la barra angosta, de cerca (cabeza y manos)
    const cam = this.camera, asp = this.W / this.H, z = P.zoom;
    const half = lerp(1.98, 1.32, z), wide = 1.95, y = lerp(0.55, 1.12, z), tan = Math.tan((cam.fov * Math.PI) / 360);
    cam.aspect = asp;
    cam.position.set(0, y + 0.28, Math.max(half, wide / asp) / tan + 0.9);
    cam.lookAt(0, y, 0);
    cam.updateProjectionMatrix();
    this.renderer.render(this.scene, cam);
  }

  rgb(a = 1) { const [r, g, b] = this.accent; return `rgba(${r | 0},${g | 0},${b | 0},${a})`; }

  drawFace() {
    const { cv, x, tex } = this.face, look = this.look, g = this.g || {}, t = this.t, m = this.lips, U = cv.width / 1024;
    const blink = this.blink.phase >= 0 && look !== "sleep" ? Math.sin(Math.PI * this.blink.phase) : 0;
    const flip = this.swap < 1 ? Math.abs(1 - this.swap * 2) : 1;
    const lid = clamp(this.p.open / 0.9, 0.35, 1.15) * clamp(g.open ?? 1, 0.1, 1.2);
    const col = this.rgb(), PI = Math.PI;
    x.setTransform(1, 0, 0, 1, 0, 0);
    x.clearRect(0, 0, cv.width, cv.height);
    x.setTransform(U * 1.32, 0, 0, U * 1.32, 512 * U * (1 - 1.32), (384 - 372 * 1.32) * U);
    x.lineCap = x.lineJoin = "round";
    const glow = (c, b) => { x.strokeStyle = x.fillStyle = x.shadowColor = c; x.shadowBlur = b * U; };
    const arc = (r, a, b, cy = 0) => { x.beginPath(); x.arc(0, cy, r, a, b); x.stroke(); };
    const line = (...p) => { x.beginPath(); p.forEach(([a, b], i) => (i ? x.lineTo(a, b) : x.moveTo(a, b))); x.stroke(); };
    const gx = this.gaze.x * 38, gy = this.gaze.y * 26, thinking = this.activity === "thinking" && look !== "sleep";

    for (const s of [-1, 1]) {
      x.save();
      x.translate(512 + s * 162 + gx, 330 + gy);
      glow(col, 46);
      const wink = s > 0 && (g.wink || 0) > 0.45;
      const squeeze = look === "sleep" || wink ? flip : flip * (1 - blink);
      x.scale(1, Math.max(0.09, squeeze));
      x.lineWidth = 40;
      if (wink || look === "joy") arc(74, PI * 1.08, -PI * 0.08, 40);
      else if (look === "sleep") { x.lineWidth = 32; arc(66, 0.14 * PI, 0.86 * PI, -10); }
      else if (look === "love") {
        const beat = 1 + 0.07 * Math.sin(t * 6);
        x.scale(beat, beat);
        x.beginPath();
        x.moveTo(0, 78);
        x.bezierCurveTo(-130, -10, -78, -104, 0, -34);
        x.bezierCurveTo(78, -104, 130, -10, 0, 78);
        x.fill();
      } else if (look === "surprised") {
        x.lineWidth = 26;
        arc(78, 0, 7);
        x.beginPath(); x.arc(0, 0, 26, 0, 7); x.fill();
      } else if (look === "work") {
        x.lineWidth = 36;
        line([-s * 40, -70], [s * 40, 0], [-s * 40, 70]);
        // «<  >»: miran hacia afuera, como en el código
      } else {
        const angry = look === "angry", sad = look === "sad", tired = look === "tired";
        const w = angry ? 66 : sad ? 54 : 58, h = angry ? 80 : sad ? 70 : 84 * lid;
        x.save();
        if (angry) { x.beginPath(); x.moveTo(s * 110, -90); x.lineTo(-s * 120, 10); x.lineTo(-s * 120, 130); x.lineTo(s * 110, 130); x.clip(); }
        if (tired) { x.beginPath(); x.rect(-120, 2, 240, 140); x.clip(); }
        x.beginPath(); x.ellipse(0, sad ? 16 : angry ? 4 : 0, w, tired ? 78 : h, 0, 0, 7); x.fill();
        x.restore();
        if (tired) { x.lineWidth = 18; line([-74, 0], [74, 0]); }
        if (sad) { x.lineWidth = 20; line([s * 92, -92], [-s * 32, -134]); }
        if (!angry && !tired && h > 50) {
          x.shadowBlur = 0; x.fillStyle = "#fff";
          x.beginPath(); x.ellipse(20, -36 * (h / 84), 17, 21, 0, 0, 7); x.fill();
          x.beginPath(); x.arc(-20, 34 * (h / 84), 8, 0, 7); x.fill();
        }
      }
      x.restore();
    }
    // lágrima que cae
    if (look === "sad") {
      const q = (t * 0.35) % 1, y = 40 + q * 90;
      x.save();
      x.globalAlpha = Math.sin(PI * q);
      x.translate(726, 370 + y);
      glow("#8fdcff", 30);
      x.beginPath(); x.moveTo(0, -36); x.quadraticCurveTo(36, 24, 0, 36); x.quadraticCurveTo(-36, 24, 0, -36); x.fill();
      x.restore();
    }
    // rubor
    const blush = Math.max(LOOKS[look].blush, g.blush || 0) * flip;
    if (blush > 0.05) {
      x.save();
      x.globalAlpha = clamp(blush, 0, 1);
      glow("#ff6f9f", 40);
      for (const s of [-1, 1]) { x.beginPath(); x.ellipse(512 + s * 280 + gx * 0.5, 470 + gy * 0.5, 52, 26, 0, 0, 7); x.fill(); }
      x.restore();
    }
    // boca
    x.save();
    x.translate(512 + gx * 0.7, 480 + gy * 0.7);
    glow(col, 40);
    const round = (w, h, y = 0) => { x.beginPath(); x.ellipse(0, y, w, h, 0, 0, 7); };
    if (look !== "sleep" && m.open > 0.05) {                 // hablando
      const w = 62 * (1 + 0.4 * m.wide - 0.45 * m.round) * (0.8 + 0.2 * m.open), h = 14 + 82 * m.open, top = lerp(-8, 6, m.round);
      x.beginPath();
      x.moveTo(-w, top);
      x.quadraticCurveTo(0, top - 34 * m.round - (look === "sad" || look === "angry" ? 22 : 0), w, top);
      x.bezierCurveTo(w, top + h * 1.15, -w, top + h * 1.15, -w, top);
      x.fill();
    } else if ((g.kiss || 0) > 0.3) {
      x.scale(0.42, 0.42);
      x.beginPath(); x.moveTo(0, 78); x.bezierCurveTo(-130, -10, -78, -104, 0, -34); x.bezierCurveTo(78, -104, 130, -10, 0, 78); x.fill();
    } else if (look === "joy") {
      x.beginPath(); x.moveTo(-82, -25); x.lineTo(82, -25); x.quadraticCurveTo(72, 90, 0, 90); x.quadraticCurveTo(-72, 90, -82, -25); x.fill();
    } else if (look === "sleep") {                            // globito que respira
      const q = 0.5 + 0.5 * Math.sin(t * 0.9);
      x.lineWidth = 16;
      round(14 + 10 * q, 12 + 14 * q, 20); x.stroke();
    } else if (look === "surprised") { x.lineWidth = 20; round(28, 36, 30); x.stroke(); }
    else if (look === "angry") { x.lineWidth = 20; line([-72, 20], [-36, -4], [0, 20], [36, -4], [72, 20]); }
    else if (look === "work" || thinking) {                   // puntitos: está en eso
      for (let i = 0; i < 3; i++) { x.beginPath(); x.arc((i - 1) * 60, 20, 13 + 8 * Math.max(0, Math.sin(t * 5 - i * 1.1)), 0, 7); x.fill(); }
    } else {
      const w = 48, curve = look === "sad" ? -46 : look === "tired" ? 4 : 44 + 20 * (g.smile || 0);
      x.lineWidth = 22;
      x.beginPath(); x.moveTo(-w, 0); x.quadraticCurveTo(0, curve, w, 0); x.stroke();
    }
    x.restore();
    tex.needsUpdate = true;
  }

  /** El pulso del pecho: corre siempre; con la voz se vuelve onda, con cariño es un corazón que late. */
  drawChest() {
    const { cv, x, tex } = this.chest, W = cv.width, H = cv.height, t = this.t, look = this.look, sleep = look === "sleep";
    x.shadowBlur = 0;
    x.clearRect(0, 0, W, H);
    x.fillStyle = DARK;
    x.beginPath(); x.roundRect(3, 3, W - 6, H - 6, 64); x.fill();
    x.fillStyle = "#04070d";
    x.beginPath(); x.roundRect(19, 19, W - 38, H - 38, 50); x.fill();
    x.strokeStyle = this.rgb(0.13);
    x.lineWidth = 1.5;
    for (let i = 1; i < 8; i++) { x.beginPath(); x.moveTo(19 + i * 43, 26); x.lineTo(19 + i * 43, H - 26); x.stroke(); }
    x.lineCap = x.lineJoin = "round";
    x.strokeStyle = x.fillStyle = x.shadowColor = this.rgb();
    x.shadowBlur = 13;
    x.lineWidth = 14;
    const voice = Math.max(this.mouth, this.input);
    if (look === "love" && voice < 0.04) {
      const k = 0.9 + 0.13 * Math.abs(Math.sin(t * 3.4));
      x.save();
      x.translate(W / 2, 122);
      x.scale(k, k);
      x.beginPath(); x.moveTo(0, 62); x.bezierCurveTo(-105, -4, -64, -83, 0, -28); x.bezierCurveTo(64, -83, 105, -4, 0, 62); x.fill();
      x.restore();
      tex.needsUpdate = true;
      return;
    }
    const x0 = 50, w = W - 100, y0 = H / 2, amp = 70;
    let pts;
    if (voice >= 0.04) {
      pts = Array.from({ length: 41 }, (_, i) => {
        const f = i / 40;
        return [f, (Math.sin(f * 19 + t * 13) * 0.6 + Math.sin(f * 33 - t * 17) * 0.4) * Math.sin(Math.PI * f) * Math.min(1, voice * 1.5)];
      });
    } else pts = [[0, 0], ...(sleep ? BEATS.tired : BEATS[look] || BEATS.neutral), [1, 0]];
    const draw = () => { x.beginPath(); pts.forEach(([f, v], i) => (i ? x.lineTo(x0 + f * w, y0 - v * amp) : x.moveTo(x0, y0 - v * amp))); x.stroke(); };
    if (voice >= 0.04 || this.reduced) draw();
    else {
      // la línea queda tenue y un tramo brillante la recorre, como en un monitor
      const speed = sleep ? 0.28 : look === "angry" ? 1.1 : look === "work" || look === "joy" ? 0.8 : 0.55, q = ((t * speed) % 1.5) - 0.1;
      x.globalAlpha = 0.45;
      draw();
      x.globalAlpha = 1;
      x.save();
      x.beginPath(); x.rect(x0 + (q - 0.42) * w, 0, 0.42 * w, H); x.clip();
      draw();
      x.restore();
    }
    tex.needsUpdate = true;
  }
}
