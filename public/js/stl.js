// Vista 3D de una pieza (STL): se gira con un dedo y se acerca con dos. Dibuja solo cuando algo cambia.
import { AmbientLight, Box3, BufferAttribute, BufferGeometry, Color, DirectionalLight, GridHelper, Mesh, MeshStandardMaterial,
  PerspectiveCamera, Scene, Vector3, WebGLRenderer } from "/vendor/three/three.module.js";
import { OrbitControls } from "/vendor/three/OrbitControls.js";
import { T } from "./i18n.js";

/** Vértices de un STL binario o de texto. */
export function parseStl(buf) {
  const v = new DataView(buf);
  const n = buf.byteLength >= 84 ? v.getUint32(80, true) : 0;
  if (n && buf.byteLength >= 84 + n * 50) {
    const out = new Float32Array(n * 9);
    for (let i = 0; i < n; i++) for (let k = 0; k < 9; k++) out[i * 9 + k] = v.getFloat32(84 + i * 50 + 12 + k * 4, true);
    return out;
  }
  const nums = [...new TextDecoder().decode(buf).matchAll(/vertex\s+(\S+)\s+(\S+)\s+(\S+)/g)].flatMap((m) => [+m[1], +m[2], +m[3]]);
  if (!nums.length || nums.some(Number.isNaN)) throw new Error("STL");
  return new Float32Array(nums);
}

/** Dibuja la pieza en `box` y devuelve cómo soltar todo. */
export function showStl(box, buf) {
  const geo = new BufferGeometry();
  geo.setAttribute("position", new BufferAttribute(parseStl(buf), 3));
  geo.computeVertexNormals();
  const bounds = new Box3().setFromBufferAttribute(geo.getAttribute("position"));
  const dim = bounds.getSize(new Vector3()), mid = bounds.getCenter(new Vector3());
  geo.translate(-mid.x, -mid.y, -bounds.min.z);
  geo.rotateX(-Math.PI / 2);                       // en CAD, z es para arriba
  const big = Math.max(dim.x, dim.y, dim.z) || 1;
  const renderer = new WebGLRenderer({ antialias: true, alpha: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  const scene = new Scene();
  const mat = new MeshStandardMaterial({ color: new Color(0x5fd4e6), roughness: 0.55, metalness: 0.1, side: 2 });
  const step = 10 ** Math.floor(Math.log10(big));
  const grid = new GridHelper(step * Math.ceil((big * 2) / step), Math.ceil((big * 2) / step), 0x4a6a80, 0x27394a);
  const key = new DirectionalLight(0xffffff, 2.2), fill = new DirectionalLight(0xffffff, 0.8);
  key.position.set(1, 2, 1.5); fill.position.set(-1.5, 0.5, -1);
  scene.add(new Mesh(geo, mat), grid, new AmbientLight(0xffffff, 0.7), key, fill);
  const cam = new PerspectiveCamera(40, 1, big / 100, big * 50);
  cam.position.set(big * 1.3, big * 1.2 + dim.z / 2, big * 1.7);
  const ctl = new OrbitControls(cam, renderer.domElement);
  ctl.target.set(0, dim.z / 2, 0);
  let raf = 0;
  const draw = () => { raf = 0; renderer.render(scene, cam); };
  const ask = () => { raf ||= requestAnimationFrame(draw); };
  ctl.addEventListener("change", ask);
  const fit = () => {
    const w = canvas.clientWidth, hgt = canvas.clientHeight;
    if (!w || !hgt) return;
    renderer.setSize(w, hgt, false);
    cam.aspect = w / hgt; cam.fov = w < hgt ? 55 : 40; cam.updateProjectionMatrix(); ask();
  };
  const canvas = renderer.domElement;
  const ro = new ResizeObserver(fit);
  const mm = (x) => +x.toFixed(2);
  const note = document.createElement("p");
  note.className = "tv-hint";
  note.textContent = T`${mm(dim.x)} × ${mm(dim.y)} × ${mm(dim.z)} mm (ancho × profundidad × alto). Girala con el dedo; acercala con dos.`;
  box.replaceChildren(canvas, note);
  ro.observe(canvas);
  ctl.update(); fit();
  return () => { ro.disconnect(); cancelAnimationFrame(raf); ctl.dispose(); geo.dispose(); mat.dispose(); renderer.dispose(); renderer.forceContextLoss(); };
}
