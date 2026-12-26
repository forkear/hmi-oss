/* ============================================================
   El agente principal en el escenario, con estilo intercambiable en vivo: "robot" (el robotito en 3D)
   o uno simple que gasta menos batería (eyes-wave, eyes, wave, core).
   Guarda el ánimo, la actividad, etc. para pasárselos al estilo nuevo.
   ============================================================ */

import { LiteAvatar, LITE_STYLES } from "./avatar-lite.js";
import { MOODS, ACTIVITY, GESTURES } from "./avatar-moods.js";

export const STYLES = ["robot", ...LITE_STYLES];

export class Avatar {
  constructor(container, style = "robot") {
    this.container = container;
    this.st = { mood: "neutral", activity: "idle", monitor: false, compact: false };
    this.onpoke = null;
    this._mount(style);
  }

  _mount(style) {
    this.style = STYLES.includes(style) ? style : "robot";
    if (this.style === "robot") this._robot();
    else this._use(new LiteAvatar(this.container, this.style));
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
    if (this.st.paused) this.impl.setPaused(true);
  }

  setStyle(style) {
    if (!STYLES.includes(style) || style === this.style) return;
    this.impl.destroy();
    this.container.replaceChildren();
    this._mount(style);
  }

  setMood(m) { if (MOODS[m]) this.st.mood = m; this.impl.setMood(m); }
  setActivity(a) { if (ACTIVITY[a]) this.st.activity = a; this.impl.setActivity(a); }
  setMonitor(on) { this.st.monitor = !!on; this.impl.setMonitor(on); }
  setCompact(on) { this.st.compact = !!on; this.impl.setCompact(on); }
  setPaused(on) { this.st.paused = !!on; this.impl.setPaused(on); }
  play(name) { return this.impl.play(name); }
  setMouthLevel(v) { this.impl.setMouthLevel(v); }
  setMouthShape(s) { this.impl.setMouthShape(s); }
  setInputLevel(v) { this.impl.setInputLevel(v); }
  onPoke() { this.impl.onPoke(); }
  static get gestureNames() { return Object.keys(GESTURES); }
}
