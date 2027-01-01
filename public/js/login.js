/* ============================================================
   HMI — el ingreso: usuario y contraseña, el segundo paso con el teléfono y los códigos de respaldo
   Lo que necesita del resto de la app le llega por initLogin().
   ============================================================ */

import { T, LANG } from "./i18n.js";
import { unlockAudio } from "./audio.js";
import { setPerms } from "./perms.js";
import { backupsView, codeAttrs, setupView } from "./twofactor.js";

const $ = (id) => document.getElementById(id);
let el, state, avatar, mk, setStatus, exitTalk, connect;

export function showLogin() {
  exitTalk();
  loginStep();
  document.body.classList.add("is-locked");
  el.login.hidden = false;
  el.login.classList.remove("is-leaving");
  avatar.setActivity("sleeping");
  setStatus("offline", T("Durmiendo"));
  setTimeout(() => el.password.focus(), 50);
}

/** El paso después de la contraseña: "code" pide el código; "enroll" asocia el teléfono; "backups" muestra los de respaldo. */
let loginAt = "";
function loginStep(at = "", data = null) {
  loginAt = at;
  const box = $("loginStep"), field = (id, on) => { $(id).closest(".login__field").hidden = !on; };
  field("password", !at);
  if (state.accounts) field("username", !at);
  box.hidden = !at;
  box.replaceChildren();
  el.loginForm.querySelector(".login__help").hidden = !!at;
  el.loginBtn.textContent = at === "backups" ? T("Ya los guardé") : at ? T("Entrar") : T("Despertar");
  el.loginError.textContent = "";
  if (!at) return;
  const title = mk("h2", "login__h", at === "code" ? T("Código de tu app") : at === "enroll" ? T("Asociá tu teléfono") : T("Tus códigos de respaldo"));
  box.append(title);
  if (at === "backups") { box.append(backupsView(data)); return; }
  if (at === "enroll") box.append(setupView(data));
  const label = mk("label", "login__field"), code = mk("input");
  for (const [k, v] of Object.entries(codeAttrs())) code.setAttribute(k, v);
  code.id = "loginCode";
  label.append(mk("span", at === "code" ? "sr-only" : "tfa-note", at === "code" ? T("Código de 6 números") : T("Después, escribí el código de 6 números que muestra:")), code);
  box.append(label);
  if (at === "code") {
    const lost = mk("details", "tfa-more");
    lost.append(mk("summary", "", T("No tengo mi teléfono")), mk("p", "tfa-note", T("Escribí ahí mismo uno de tus códigos de respaldo. Si no los tenés, en el servidor se puede quitar con: ./hmictl doble-factor quitar USUARIO")));
    box.append(lost);
  }
  const back = mk("button", "login__back", T("Volver"));
  back.type = "button";
  back.addEventListener("click", () => { el.password.value = ""; loginStep(); el.password.focus(); });
  box.append(back);
  if (at === "code") setTimeout(() => code.focus(), 50);
}

function enterApp(lang) {
  if (lang && lang !== LANG) { location.reload(); return; }     // su cuenta usa otro idioma
  el.password.value = "";
  el.login.classList.add("is-leaving");
  document.body.classList.remove("is-locked");
  setTimeout(() => (el.login.hidden = true), 600);
  avatar.setActivity("idle");
  state.greeted = false;
  fetch("/api/me", { credentials: "same-origin" }).then((x) => x.json()).then((me) => {
    state.me = me.user || null;
    setPerms(me.user?.role, me.perms);
  }).catch(() => {});
  connect();
}

let loginLang = "";

export function initLogin(app) {
  ({ el, state, avatar, mk, setStatus, exitTalk, connect } = app);
  el.loginForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    unlockAudio();
    if (loginAt === "backups") { enterApp(loginLang); return; }
    el.loginError.textContent = "";
    el.loginBtn.disabled = true;
    try {
      const r = await fetch("/api/login", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password: el.password.value, username: $("username").value.trim().toLowerCase(), code: loginAt ? $("loginCode").value : "" }),
      });
      if (r.ok) {
        const { lang, backups } = await r.json().catch(() => ({}));
        if (backups?.length) { loginLang = lang; loginStep("backups", backups); return; }
        enterApp(lang);
        return;
      }
      const body = await r.json().catch(() => ({}));
      if (body.error === "code" || body.error === "enroll") { loginStep(body.error, body.setup); return; }
      if (body.error === "bad_code") $("loginCode").value = "";
      el.loginError.textContent = body.error === "bad_code" ? (body.message ? `${body.message[0].toUpperCase()}${body.message.slice(1)}.` : T("Ese código no es, o ya se usó: esperá el siguiente.")) : r.status === 429
        ? T`Demasiados intentos. Probá en ${Math.ceil((body.retry_after || 60) / 60)} min.`
        : (state.accounts ? T("Usuario o contraseña incorrectos.") : T("Contraseña incorrecta."));
      el.loginForm.classList.remove("is-shaking");
      void el.loginForm.offsetWidth;
      el.loginForm.classList.add("is-shaking");
      avatar.onPoke();
    } catch {
      el.loginError.textContent = T("No pude conectar con el servidor.");
    } finally {
      el.loginBtn.disabled = false;
    }
  });
}
