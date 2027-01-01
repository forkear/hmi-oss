/* ============================================================
   Más → Usuarios: las cuentas, los permisos y la entrada a cada una (hmi/users.py)
   Son métodos de TeamView (team.js): se suman con mix().
   ============================================================ */

import { LANG, LANGS, T } from "./i18n.js";
import { AGENT_ROLE, PICK_ICONS, iconOf, roleIcon, roleSvg } from "./roles.js";
import { backupsView, codeAttrs, setupView } from "./twofactor.js";
import { can, terminalWho } from "./perms.js";
import { mainName } from "./names.js";
import { skeleton } from "./skeleton.js";
import { mix } from "./mix.js";

export function installAccounts(TeamView, kit) {
  const { OC_GROUPS, ROLE_HINT, ago, display, field, h, hue, svg } = kit;

  mix(TeamView, class {
    // La lista; cada cosa se hace en su propia pantalla (vAccount), que guarda lo escrito aunque se redibuje.
    _askUsers() { if (!this.accounts && !this._usersAsked) { this._usersAsked = true; this.d.send({ type: "users" }); } }

    usersSection() {
      this._askUsers();
      const a = this.accounts;
      if (!a) return [skeleton("rows", 3)];
      const me = a.me || {};
      const go = (id, user) => () => this.openAccount(id, user);
      const item = (icon, title, sub, on) => h("button.tv-row.tv-acct", { type: "button", on: { click: on } },
        h("span.tv-acct__i", { html: svg(icon) }), h("span.tv-row__main", h("span.tv-row__title", title), h("span.tv-row__meta", sub)), h("span.tv-chev", { html: svg("chev") }));
      const person = (u) => {
        const self = u.username === me.username;
        const av = h("span.tv-av.tv-av--sm", { "aria-hidden": "true" }, (u.name || u.username)[0].toUpperCase());
        av.style.setProperty("--h", hue(u.username));
        return h("button.tv-row.tv-acct", { type: "button", on: { click: self ? go("password") : go("user", u.username) } }, av,
          h("span.tv-row__main", h("span.tv-row__title", u.name, self ? h("small.tv-acct__me", T("vos")) : null), h("span.tv-row__meta", u.username, u.two_factor === "on" ? ` · ${T("doble factor")}` : "")),
          h("span.tv-user__role", u.role_label), h("span.tv-chev", { html: svg("chev") }));
      };
      const users = a.users || [];
      const notes = (a.my_notes || []).length, keys = (a.mcp_keys || []).length;
      return [
        me.role === "dueno" ? this.section(T`Personas · ${users.length}`,
          h("div.tv-list", users.map(person)),
          this.btn(h("span", { html: T`${svg("plus")} Sumar a alguien` }), "tv-btn--add tv-btn--wide", go("add")),
          h("p.tv-hint", T`Cada persona entra con su usuario y tiene su propia charla con ${mainName()}, que comparte lo del equipo y los proyectos.`)) : null,
        me.role === "dueno" ? this.section(T("Terminal de los proyectos"),
          h("label.tv-field", h("span.tv-field__label", T("Quién puede escribir comandos")),
            h("select.tv-input", { on: { change: (e) => this.d.send({ type: "term_who", who: e.target.value }) } },
              [["dev", T("Desarrolladores, Líderes y Dueños")], ["lider", T("Líderes y Dueños")], ["dueno", T("Solo Dueños")], ["off", T("Nadie")]].map(([k, v]) => h("option", { value: k, selected: k === terminalWho() }, v)))),
          h("p.tv-hint", T("Los demás igual ejecutan los programas y les contestan. Al cambiarlo se cierran las terminales de quien ya no puede."))) : null,
        this.section(T("Mi cuenta"),
          me.role === "dueno" ? null : h("p.tv-hint", h("b", me.name || me.username || ""), ` · ${me.role_label || ""}: ${ROLE_HINT[me.role] || ""}.`),
          h("div.tv-list",
            item("lock", T("Cambiar mi contraseña"), me.username || "", go("password")),
            item("lock", T("Doble factor"), a.tfa?.on ? T`Activado · ${a.tfa.left} códigos de respaldo` : T("Sin activar: pedí también un código de tu teléfono"), go("tfa")),
            item("people", T`Lo que ${mainName()} sabe de vos`, notes ? `${notes} ${notes === 1 ? T("cosa") : T("cosas")}` : T("todavía nada"), go("notes")),
            item("link", T("Conectar un asistente (MCP)"), keys ? `${keys} ${keys === 1 ? T("clave") : T("claves")}` : T("Hermes, Claude, OpenCode…"), go("mcp"))),
          me.username ? h("label.tv-field", h("span.tv-field__label", T("Idioma de la app")),
            h("select.tv-input", { "aria-label": T("Idioma de la app"), on: { change: (e) => this.d.send({ type: "ui_lang", lang: e.target.value }) } },
              Object.entries(LANGS).map(([k, v]) => h("option", { value: k, selected: k === LANG }, v))),
            me.role === "dueno" ? h("p.tv-hint", T("El de quien instaló HMI es también el de los agentes y el de quienes no eligieron otro.")) : null) : null),
      ];
    }

    openAccount(id, user = "") {
      if (this.accounts) this.accounts.new_key = this.accounts.backups = "";              // una clave nueva se ve una sola vez
      this.acct = { id, user, busy: false, error: "", role: id === "add" ? "dev" : (this.accounts?.users || []).find((u) => u.username === user)?.role, show: false };
      this.push({ kind: "account", id: user ? `${id}:${user}` : id });
    }

    vAccount() {
      this._askUsers();
      const a = this.accounts, st = this.acct;
      if (!a || !st) return { title: T("Cuentas y permisos"), body: [skeleton("rows", 3)] };
      const me = a.me || {}, roles = a.roles || {};
      const send = (m) => { if (st.busy) return; st.busy = m.type; st.error = ""; this.d.send(m); this.render(); };
      const err = st.error ? h("p.tv-result.is-bad", { role: "alert" }, st.error) : null;
      const text = (key, attrs) => h("input.tv-input", { value: st[key] || "", ...attrs, on: { input: (e) => { st[key] = e.target.value; attrs.after?.(e); } } });
      const secret = (key, extra = {}) => {
        const i = h("input.tv-input", { type: st.show ? "text" : "password", value: st[key] || "", autocomplete: "new-password", autocapitalize: "none", spellcheck: "false", maxLength: 200, ...extra,
          on: { input: (e) => { st[key] = e.target.value; } } });
        return h("div.tv-secret", i, h("button.tv-btn.tv-btn--sm", { type: "button", "aria-pressed": String(st.show), on: { click: () => { st.show = !st.show; this.render(); } } }, st.show ? T("Ocultar") : T("Ver")));
      };
      const generate = this.btn(T("Generar una"), "tv-btn--sm", () => {
        const abc = "abcdefghijkmnpqrstuvwxyz23456789";
        const r = crypto.getRandomValues(new Uint32Array(12));
        st.pw = [...r].map((n, k) => (k && k % 4 === 0 ? "-" : "") + abc[n % abc.length]).join("");
        st.show = true;
        this.render();
        navigator.clipboard?.writeText(st.pw).then(() => this.d.toast(T("Contraseña generada y copiada.")), () => {});
      });
      const rolePick = () => h("div.tv-pick.tv-pick--col", { role: "group", "aria-label": T("Rol") }, Object.entries(roles).map(([k, v]) =>
        h("button.tv-option", { type: "button", "aria-pressed": String(st.role === k), disabled: !!st.busy, on: { click: () => { st.role = k; st.error = ""; this.render(); } } },
          h("b", v), h("small", ROLE_HINT[k] || ""))));
      const short = (p) => (p || "").length < 8;

      if (st.id === "add") {
        const auto = (n) => n.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().trim().split(/\s+/)[0]?.replace(/[^a-z0-9._-]/g, "").slice(0, 31) || "";
        const user = text("username", { autocapitalize: "none", autocomplete: "off", spellcheck: "false", maxLength: 31, placeholder: T("ej. juan"), after: () => { st.typed = true; } });
        const name = text("name", { autocomplete: "off", maxLength: 40, placeholder: T("ej. Juan Pérez"), after: () => { if (!st.typed) { st.username = auto(st.name); user.value = st.username; } } });
        return { title: T("Sumar a alguien"), body: [err,
          field(T("Nombre"), name),
          field(T("Usuario"), user, T("Con este entra a la app. Minúsculas y números, sin espacios ni acentos.")),
          h("div.tv-field", h("span.tv-field__label", T("Contraseña inicial")), secret("pw", { placeholder: T("mínimo 8 caracteres"), "aria-label": T("Contraseña inicial") }),
            h("div.tv-actions", generate), h("p.tv-hint", T("Anotala para pasársela: después no se puede ver. La puede cambiar desde su cuenta."))),
          h("div.tv-field", h("span.tv-field__label", T("Rol")), rolePick())],
        bar: this.btn(st.busy ? T("Creando…") : h("span", { html: T`${svg("plus")} Crear la cuenta` }), "tv-btn--add tv-btn--wide", () => {
          const u = (st.username || "").trim().toLowerCase();
          st.error = !/^[a-z0-9][a-z0-9._-]{1,30}$/.test(u) ? T("Usuario: de 2 a 31 letras minúsculas o números, sin espacios ni acentos.")
            : short(st.pw) ? T("La contraseña tiene que tener al menos 8 caracteres.") : "";
          if (st.error) { this.render(); this.body.scrollTop = 0; return; }
          send({ type: "user_add", username: u, name: (st.name || "").trim(), role: st.role, password: st.pw });
        }, { disabled: !!st.busy }) };
      }
      if (st.id === "user") {
        const u = (a.users || []).find((x) => x.username === st.user);
        if (!u) return { title: T("Cuenta"), body: [this.empty(T("Esa cuenta ya no existe."))] };
        return { title: u.name, sub: u.username, body: [err,
          this.section(T("Rol"), rolePick(),
            st.role !== u.role ? h("div.tv-actions", this.btn(st.busy === "user_role" ? T("Guardando…") : T`Pasar a ${roles[st.role]}`, "tv-btn--primary", () => send({ type: "user_role", username: u.username, role: st.role }), { disabled: !!st.busy }),
              this.btn(T("Dejar como estaba"), "", () => { st.role = u.role; this.render(); }, { disabled: !!st.busy })) : null),
          this.section(T("Contraseña nueva"), h("p.tv-hint", T("Para cuando se la olvidó. Se cierran sus sesiones abiertas.")),
            secret("pw", { placeholder: T("mínimo 8 caracteres"), "aria-label": T("Contraseña nueva") }),
            h("div.tv-actions", generate, this.btn(st.busy === "user_password" ? T("Guardando…") : T("Guardar"), "tv-btn--sm tv-btn--primary", () => {
              if (short(st.pw)) { this.d.toast(T("Al menos 8 caracteres.")); return; }
              send({ type: "user_password", username: u.username, password: st.pw });
            }, { disabled: !!st.busy }))),
          h("section.tv-sec.tv-danger", h("h3.tv-label", T("Zona peligrosa")),
            st.sure ? [h("p", T`${u.name} deja de poder entrar y se cierran sus sesiones.`),
              h("div.tv-actions", this.btn(st.busy === "user_remove" ? T("Dando de baja…") : T("Sí, dar de baja"), "tv-btn--danger", () => send({ type: "user_remove", username: u.username }), { disabled: !!st.busy }),
                this.btn(T("Cancelar"), "", () => { st.sure = false; this.render(); }, { disabled: !!st.busy }))]
              : this.btn(T("Dar de baja"), "tv-btn--danger tv-btn--wide", () => { st.sure = true; this.render(); }))] };
      }
      if (st.id === "password") return { title: T("Cambiar mi contraseña"), sub: me.username, body: [err,
        h("div.tv-field", h("span.tv-field__label", T("Contraseña actual")), secret("cur", { autocomplete: "current-password", "aria-label": T("Contraseña actual") })),
        h("div.tv-field", h("span.tv-field__label", T("Contraseña nueva")), secret("pw", { placeholder: T("mínimo 8 caracteres"), "aria-label": T("Contraseña nueva") })),
        h("div.tv-field", h("span.tv-field__label", T("Repetila")), secret("rep", { "aria-label": T("Repetir la contraseña nueva") }))],
      bar: this.btn(st.busy ? T("Cambiando…") : T("Cambiar la contraseña"), "tv-btn--primary tv-btn--wide", () => {
        st.error = !st.cur ? T("Escribí tu contraseña actual.") : short(st.pw) ? T("La nueva tiene que tener al menos 8 caracteres.") : st.pw !== st.rep ? T("Las dos nuevas no coinciden.") : "";
        if (st.error) return this.render();
        send({ type: "me_password", current: st.cur, password: st.pw });
      }, { disabled: !!st.busy }) };
      if (st.id === "tfa") {
        const t = a.tfa || {}, title = T("Doble factor"), sub = me.username;
        const code = () => text("code", codeAttrs()), pass = () => h("div.tv-field", h("span.tv-field__label", T("Tu contraseña")), secret("cur", { autocomplete: "current-password", "aria-label": T("Tu contraseña") }));
        if (a.backups?.length) return { title: T("Tus códigos de respaldo"), sub, body: [backupsView(a.backups)],
          bar: this.btn(T("Ya los guardé"), "tv-btn--primary tv-btn--wide", () => { a.backups = null; this.acct = null; this.stack.pop(); this.render(); }) };
        if (t.on) return { title, sub, body: [err,
          h("p.tv-hint", T`Está activado: para entrar hacen falta tu contraseña y el código de tu teléfono. Te quedan ${t.left} códigos de respaldo.`),
          h("p.tv-hint", T("Para cambiar de teléfono o tener códigos de respaldo nuevos, desactivalo y volvé a activarlo.")),
          pass(), field(T("Código de tu app, o uno de respaldo"), code())],
        bar: this.btn(st.busy ? T("Desactivando…") : T("Desactivar"), "tv-btn--danger tv-btn--wide", () => send({ type: "tfa_off", current: st.cur || "", code: st.code || "" }), { disabled: !!st.busy }) };
        if (st.setup) return { title: T("Asociá tu teléfono"), sub, body: [err, setupView(st.setup),
          field(T("Después, escribí el código de 6 números que muestra:"), code())],
        bar: this.btn(st.busy ? T("Comprobando…") : T("Activar"), "tv-btn--primary tv-btn--wide", () => send({ type: "tfa_on", code: st.code || "" }), { disabled: !!st.busy }) };
        return { title, sub, body: [err,
          h("p.tv-hint", T("Además de tu contraseña, HMI te va a pedir un código de 6 números que cambia cada 30 segundos y solo está en tu teléfono. Si alguien descubre tu contraseña, no le alcanza para entrar.")),
          me.username && (a.users?.length || me.role !== "dueno") ? pass() : h("p.tv-hint", T("Primero creá tu cuenta de Dueño."))],
        bar: this.btn(st.busy ? T("Preparando…") : T("Empezar"), "tv-btn--primary tv-btn--wide", () => send({ type: "tfa_begin", current: st.cur || "" }), { disabled: !!st.busy }) };
      }
      if (st.id === "notes") return { title: T`Lo que ${mainName()} sabe de vos`, body: [err,
        h("p.tv-hint", T`Lo que aprende charlando con vos: cómo querés que te hable, tus gustos, tu rol. Es solo tuyo: no lo usa con las demás personas.`),
        (a.my_notes || []).length ? h("div.tv-list", a.my_notes.map((n, k) => h("div.tv-card.tv-acct__note", h("p", n.text),
          h("div", h("small", ago(n.ts)), this.btn(T("Olvidar"), "tv-btn--sm", () => send({ type: "me_note_forget", n: k + 1 }), { disabled: !!st.busy })))))
          : this.empty(T("Todavía nada."))] };
      // Conectar un asistente (MCP)
      const copy = (t, what) => async () => { try { await navigator.clipboard.writeText(t); this.d.toast(`${what} copiada.`); } catch { this.d.toast(T("No pude copiarla: seleccionala a mano.")); } };
      return { title: T("Conectar un asistente"), sub: "MCP", body: [err,
        h("p.tv-hint", T("Para manejar la fábrica desde otro asistente (tu Hermes, Claude, OpenCode…). Configurá en él un servidor MCP por HTTP con esta dirección y el encabezado ")
          + T("Authorization: Bearer <clave>. Tiene los permisos de tu rol.")),
        this.section(T("Dirección"), h("p.tv-mono.tv-mcp__url", a.mcp_url || "/mcp"), this.btn(T("Copiar dirección"), "tv-btn--sm", copy(a.mcp_url || "", T("Dirección")))),
        this.section(T("Clave nueva"), a.new_key ? h("div.tv-card.tv-mcp__new", h("p", h("b", T("Copiala ahora, no se vuelve a mostrar:"))), h("p.tv-mono.tv-mcp__key", a.new_key),
          this.btn(T("Copiar clave"), "tv-btn--primary", copy(a.new_key, T("Clave")))) : null,
        field(T("Para qué es"), text("label", { maxLength: 60, placeholder: T("ej. Hermes de casa"), autocomplete: "off" })),
        this.btn(st.busy === "mcp_key_new" ? T("Creando…") : T("Crear clave"), "tv-btn--wide", () => send({ type: "mcp_key_new", label: (st.label || "").trim() }), { disabled: !!st.busy })),
        (a.mcp_keys || []).length ? this.section(T`Claves · ${a.mcp_keys.length}`, h("div.tv-list", a.mcp_keys.map((k) => h("div.tv-card.tv-acct__note", h("p", k.label || T("asistente")),
          h("div", h("small", T`creada ${ago(k.created)}${k.used ? T` · usada ${ago(k.used)}` : T(" · sin usar")}`),
            this.btn(st.revoke === k.id ? T("¿Seguro? Revocar") : T("Revocar"), "tv-btn--sm tv-btn--danger", () => { if (st.revoke !== k.id) { st.revoke = k.id; this.render(); return; } send({ type: "mcp_key_revoke", id: k.id }); }, { disabled: !!st.busy })))))) : null] };
    }

    agentEyes(p) {
      if (!this.nodes) {
        if (!this._nodesAsked && can("nodes")) { this._nodesAsked = true; this.d.send({ type: "nodes" }); }
        return null;
      }
      const short = (m) => (m || "").split("/").pop().replace(/\.gguf$/i, "").replace(/-0000\d-of-0000\d$/i, "");
      const cur = p.eyes || {}, key = `agenteyes:${p.id}`;
      const seeing = this.nodes.filter((n) => n.ok).flatMap((n) => (n.vision || []).map((m) => ({ v: `${n.url}|${m}`, label: `${n.name} · ${short(m)}` })));
      if (!seeing.length && !cur.url && p.class !== "vision") return null;
      const now = cur.url ? `${cur.url}|${cur.model}` : "";
      const opts = [{ v: "", label: T`Lo mismo que ${mainName()}` }, ...seeing];
      if (now && !opts.some((o) => o.v === now)) opts.push({ v: now, label: `${cur.url.replace(/^https?:\/\//, "")} · ${short(cur.model)}` });
      const chosen = this.drafts.get(key) ?? now;
      const sel = h("select.tv-input", { "aria-label": T`Con qué mira ${display(p)}`,
        on: { change: (e) => { this.drafts.set(key, e.target.value); this.render(); } } },
        opts.map((o) => h("option", { value: o.v, selected: o.v === chosen }, o.label)));
      return this.section(T("Mira con"),
        h("p.tv-hint", seeing.length
          ? T("El modelo de visión al que le pasa las imágenes (capturas, fotos) con la herramienta «mirar». Programa con su modelo y mira con este, aunque tenga poco contexto.")
          : T("Ningún servidor tiene un modelo que vea imágenes. Sumá uno en Más → Servidores.")),
        sel,
        chosen !== now ? h("div.tv-actions",
          this.btn(T("Guardar"), "tv-btn--primary", () => {
            const [url, ...rest] = chosen.split("|");
            this.d.send({ type: "node_eyes", agent: p.id, url, model: rest.join("|") });
            this.drafts.delete(key);
          }),
          this.btn(T("Cancelar"), "", () => { this.drafts.delete(key); this.render(); })) : null);
    }

    agentModel(p) {
      if (!this.oc) return this.section(T("Programa con"), skeleton("items", 1));
      const key = `agentmodel:${p.id}`;
      const chosen = this.drafts.has(key) ? this.drafts.get(key) : p.opencode;
      const sel = this.modelSelect(chosen, { withDefault: true, label: T`Modelo de OpenCode de ${display(p)}` });
      sel.addEventListener("change", (e) => { this.drafts.set(key, e.target.value); this.render(); });
      const changed = (chosen || "") !== (p.opencode || "");
      const effective = chosen || this.oc.model;
      return this.section(T("Programa con"),
        h("p.tv-hint", (p.opencode ? T`Elegido: ${p.opencode}.` : T`Ahora usa el predeterminado (${this.oc.model || T("sin definir")}).`)
          + T(" De tus servidores, gratis de OpenCode o de tus cuentas (Más → Servidores).")),
        !changed && p.runs?.state === "sub" ? h("div.tv-swap", { role: "status" },
          h("p", h("b", T`Ahora trabaja con ${p.runs.model}.`), " ", T`El que elegiste, ${p.runs.wants}, no puede: ${p.runs.why}. Cuando pueda, vuelve solo.`),
          p.runs.id ? this.btn(T`Dejar ${p.runs.model}`, "", () => this.d.send({ type: "agent_opencode", agent: p.id, model: p.runs.id })) : null) : null,
        sel,
        h("div.tv-actions",
          this.btn(this.ocTesting === effective ? T("Probando…") : T("Probar"), "", () => this.test(effective), { disabled: this.ocTesting === effective }),
          changed ? this.btn(T("Guardar"), "tv-btn--primary", () => { this.d.send({ type: "agent_opencode", agent: p.id, model: chosen || "" }); this.drafts.delete(key); }) : null),
        this.testResult(effective));
    }

    /** El programa con que escribe el código. El modelo se elige aparte. */
    agentCoder(p) {
      const list = this.data?.coders || [], now = list.find((c) => c.id === p.coder);
      if (list.length < 2 || !now) return null;
      if (now.id === "syndicoder") this._askNodes();
      const uses = this._programs(p), at = (this.nodes || []).flatMap((n) => (n.models || []).filter((m) => this._ocId(n, m) === uses).map((m) => `${n.url}|${m}`))[0];
      return this.section(T("Herramienta para programar"),
        h("div.tv-filter", { role: "group", "aria-label": T`Con qué herramienta programa ${display(p)}` },
          list.map((c) => h("button.tv-fchip", { type: "button", "aria-pressed": String(c.id === p.coder), disabled: !can("agent_coder") || (!c.ok && c.id !== p.coder),
            on: { click: () => { if (c.id !== p.coder) { p.coder = c.id; this.d.send({ type: "agent_coder", agent: p.id, coder: c.id }); this.render(); } } } }, c.label))),
        now.id === "opencode"
          ? h("p.tv-hint", T("OpenCode es la de siempre: usa todas las herramientas de HMI."))
          : [h("p.tv-hint", T("Syndicoder es liviano y está hecho para modelos que corren en tu casa. Es experimental: no mira imágenes, no saca capturas, no usa la base de datos ni los planos."), " ",
              T("Si no puede con una tarea, por el modelo o por el tipo de proyecto, la hace OpenCode y te avisa.")),
            at ? h("div.tv-actions", this.btn(T("Ver con qué valores trabaja"), "", () => this.push({ kind: "model", id: at }))) : null,
            h("p.tv-hint", T("Lo creó S4MPL3BI4S y es de código abierto (MIT):"), " ", h("a", { href: now.url, target: "_blank", rel: "noopener" }, "github.com/SampleBias/Syndicoder"))]);
    }

    /** Cambiarle el rol: con qué instrucciones trabaja y si puede modificar archivos. */
    agentRole(p) {
      const roles = this.data?.roles || [];
      if (!can("team_role") || !roles.length) return null;
      const ask = this.roleAsk?.id === p.id ? roles.find((r) => r.id === this.roleAsk.role) : null;
      const waiting = this.allTasks.filter((t) => t.assignee === p.id && ["todo", "ready", "scheduled", "blocked", "triage"].includes(t.status)).length;
      const pick = (role) => { this.roleAsk = role ? { id: p.id, role } : null; this.render(); };
      return this.section(T("Rol"),
        h("div.tv-filter.tv-roles", roles.map((r) => h("button.tv-fchip", { type: "button", "aria-pressed": String((ask?.id || p.class) === r.id), disabled: !!p.current || !!this.roleBusy,
          on: { click: () => pick(r.id === p.class ? null : r.id) } }, h("span.tv-rolei", { html: r.id === "custom" && p.class === "custom" ? iconOf(p) : roleIcon(r.id) }), AGENT_ROLE[r.id] || r.label))),
        p.current ? h("p.tv-hint", T("Está trabajando: se puede cambiar cuando termine.")) : null,
        ask ? h("div.tv-card",
          h("p", h("b", T`${display(p)} pasa a ${AGENT_ROLE[ask.id] || ask.label}`)),
          ask.description ? h("p", ask.description) : null,
          h("p.tv-hint", ["security", "research"].includes(ask.id) ? T("En el código solo va a leer e informar: no modifica archivos.") : T("Va a poder modificar los archivos de sus proyectos."),
            " ", T("Conserva su nombre, voz, modelo, proyectos e historial.")),
          p.own_soul ? h("p.tv-hint", T("Tiene instrucciones propias o de una versión anterior: se reemplazan por las del rol nuevo (queda una copia).")) : null,
          waiting ? h("p.tv-hint", T`Tiene ${waiting} tareas pendientes de su rol actual: si no van con el nuevo, pasáselas a otro.`) : null,
          h("div.tv-actions", this.btn(T("Cambiar el rol"), "tv-btn--primary", () => { this.roleBusy = true; this.d.send({ type: "team_role", agent: p.id, role: ask.id }); this.render(); }, { disabled: !!this.roleBusy }),
            this.btn(T("Cancelar"), "", () => pick(null)))) : p.class === "custom" ? this.agentLook(p) : null);
    }

    /** Rol propio («Especial»): cómo se llama y con qué ícono se lo reconoce. `st`: {label, icon}. */
    rolePicker(st, changed = () => {}) {
      const now = st.icon || "spark";
      return [
        field(T("¿Cómo se llama su rol?"), h("input.tv-input", { value: st.label || "", maxLength: 24, placeholder: T("ej. Contabilidad"), autocomplete: "off",
          on: { input: (e) => { st.label = e.target.value; changed(); } } })),
        field(T("Ícono"), h("div.tv-icons", { role: "group", "aria-label": T("Ícono") }, PICK_ICONS.map(([id, name]) => h("button.tv-icons__b", { type: "button", title: name, "aria-label": name,
          "aria-pressed": String(id === now), html: roleSvg(id), on: { click: () => { st.icon = id; this.render(); } } })))),
      ];
    }

    /** Cambiarle el nombre y el ícono a un rol propio que ya existe. */
    agentLook(p) {
      const key = `look:${p.id}`, was = { label: p.look?.label || "", icon: p.look?.icon || "" };
      if (!this.drafts.has(key)) this.drafts.set(key, { ...was });
      const st = this.drafts.get(key);
      const save = this.btn(T("Guardar"), "tv-btn--primary", () => { this.d.send({ type: "team_role", look: true, agent: p.id, icon: st.icon, label: st.label.trim() });
        p.look = { icon: st.icon, label: st.label.trim() }; this._dirty(); this.drafts.delete(key); this.render(); });
      const sync = () => { save.disabled = st.label.trim() === was.label && (st.icon || "spark") === (was.icon || "spark"); };
      sync();
      return h("div.tv-look", this.rolePicker(st, sync), h("div.tv-actions", save));
    }

    dangerZone(p) {
      const box = h("section.tv-sec.tv-danger");
      const draw = (confirm) => {
        if (!confirm) {
          box.replaceChildren(...[h("h3.tv-label", T("Zona peligrosa")), this.btn(T`Dar de baja a ${display(p)}`, "tv-btn--danger tv-btn--wide", () => draw(true), { disabled: !!p.current }),
            p.current ? h("p.tv-hint", T("Está trabajando: esperá a que termine.")) : null].filter(Boolean));
          return;
        }
        const chk = h("input", { type: "checkbox" });
        const perm = h("input", { type: "checkbox" });
        const info = h("p"), folder = h("span"), go = this.btn("", "tv-btn--danger", (e) => {
          e.currentTarget.disabled = true; e.currentTarget.textContent = perm.checked ? T("Eliminando…") : T("Dando de baja…");
          this.d.send({ type: "team_delete", name: p.id, workspace: chk.checked, permanent: perm.checked });
        });
        const sync = () => {
          info.textContent = perm.checked
            ? T("Se borran su memoria, sus conversaciones y su configuración para siempre. No queda copia ni se puede restaurar.")
            : T("Se borran su memoria y sus conversaciones. Queda una copia 30 días en la papelera del equipo.");
          folder.textContent = perm.checked ? T` Borrar también su carpeta ~/equipo/${p.id}` : T` Mandar también su carpeta ~/equipo/${p.id} a la papelera`;
          go.textContent = perm.checked ? T("Sí, eliminar para siempre") : T("Sí, dar de baja");
        };
        perm.addEventListener("change", sync);
        sync();
        box.replaceChildren(h("h3.tv-label", T("Zona peligrosa")), info,
          h("label.tv-check", perm, T(" Eliminar definitivamente (sin papelera)")),
          h("label.tv-check", chk, folder),
          h("div.tv-actions", go, this.btn(T("Cancelar"), "", () => draw(false))));
      };
      draw(false);
      return box;
    }

    /** <select> con los modelos de OpenCode agrupados por servidor (con "predeterminado" opcional). */
    modelSelect(value, { withDefault = false, label = T("Modelo de OpenCode") } = {}) {
      const m = this.oc || {};
      const tidy = (id) => (/\.gguf$/i.test(id) ? id.split("/").pop().replace(/(-0000\d-of-0000\d)?\.gguf$/i, "") : id);     // el archivo, sin la ruta
      const names = new Map([...(m.providers || []), ...(m.accounts || [])].map((p) => [p.id, p.name]));
      const groups = new Map();
      for (const id of m.models || []) { const g = id.split("/")[0]; if (!groups.has(g)) groups.set(g, []); groups.get(g).push(id); }
      const order = [...OC_GROUPS.map(([k]) => k), ...[...groups.keys()].filter((k) => !OC_GROUPS.some(([g]) => g === k))];
      return h("select.tv-input", { "aria-label": label },
        withDefault ? h("option", { value: "", selected: !value }, T`El predeterminado${m.model ? ` (${tidy(m.model)})` : ""}`) : null,
        order.filter((g) => groups.has(g)).map((g) => h("optgroup", { label: (OC_GROUPS.find(([k]) => k === g) || [g, names.get(g) || g])[1] },
          groups.get(g).filter((id, i, all) => id === value || !all.some((x, j) => x !== id && tidy(x) === tidy(id) && (x === value || j < i))).map((id) => h("option", { value: id, selected: id === value }, tidy(id.slice(g.length + 1)))))));
    }

    testResult(model) {
      const r = this.ocResult;
      if (this.ocTesting === model) return h("p.tv-result", T`Probando ${model}… (puede tardar un minuto)`);
      if (!r || r.model !== model) return null;
      return h(`p.tv-result${r.ok ? ".is-ok" : ".is-bad"}`, r.ok ? T`✓ Respondió en ${String(r.took).replace(".", ",")} s.` : `✗ ${r.error}`);
    }

    test(model) {
      if (!model) model = this.oc?.model || "";
      if (!model) return;
      this.ocTesting = model;
      this.ocResult = null;
      this.d.send({ type: "opencode_test", model });
      clearTimeout(this._ocTimer);              // el servidor corta a los 120 s: si no llegó nada, no queda trabado
      this._ocTimer = setTimeout(() => this.ocTested({ model, ok: false, error: T("no llegó la respuesta: probá de nuevo") }), 140000);
      this.render();
    }
  });
}
