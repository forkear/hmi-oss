/* ============================================================
   La muestra de un estilo: una aplicación de ejemplo hecha con las piezas (hmi/estilos/), para verla y tocarla antes de
   elegir. Vive en su propio árbol (shadow DOM): su hoja no se mezcla con la de la página que la muestra.
   La usan la pantalla de Estilos de HMI y la galería de la página web.
   ============================================================ */

const TEXT = {
  es: { home: "Gastos", months: "Meses", set: "Ajustes", nav: "Secciones de la aplicación de ejemplo", add: "Anotar gasto", all: "Todo", kinds: ["Casa", "Comida", "Viajes"], items: ["Supermercado", "Alquiler del garaje", "Nafta", "Luz"], days: ["Hoy", "Ayer", "Lunes", "Lunes"],
    of: "de $ 400.000", month: "Este mes", left: "Te queda", where: "En qué se va", chart: "Gasto por mes", thousands: "En miles de pesos", names: ["Sep", "Oct", "Nov", "Dic", "Ene"], top: "Tope del mes", err: "Escribí un monto mayor que cero.", from: "Empieza a contar", opts: ["El primer día del mes", "El día que cobro"],
    warn: "Avisarme al llegar al 80 %", save: "Guardar", saved: "Guardado.", tip: "Borrá el tope y tocá Guardar para ver un error.", what: "¿En qué?", much: "¿Cuánto?", ph: "Verdulería", cancel: "Cancelar", added: "Anotado: ", del: "Se borró ", undo: "Deshacer", none: "Nada por acá", noneSub: "Cuando anotes un gasto de este tipo, aparece en esta lista.", remove: "Borrar este gasto", change: "Gasto", whatErr: "Poné en qué se gastó." },
  en: { home: "Expenses", months: "Months", set: "Settings", nav: "Sections of the sample app", add: "Add expense", all: "All", kinds: ["Home", "Food", "Travel"], items: ["Groceries", "Garage rent", "Fuel", "Electricity"], days: ["Today", "Yesterday", "Monday", "Monday"],
    of: "of $ 4,000", month: "This month", left: "Left to spend", where: "Where it goes", chart: "Spending by month", thousands: "In dollars", names: ["Sep", "Oct", "Nov", "Dec", "Jan"], top: "Monthly limit", err: "Enter an amount above zero.", from: "Start counting", opts: ["On the first of the month", "On payday"],
    warn: "Tell me when I reach 80%", save: "Save", saved: "Saved.", tip: "Clear the limit and tap Save to see an error.", what: "What for?", much: "How much?", ph: "Bakery", cancel: "Cancel", added: "Added: ", del: "Deleted ", undo: "Undo", none: "Nothing here", noneSub: "When you add an expense of this kind, it shows up in this list.", remove: "Delete this expense", change: "Expense", whatErr: "Say what it was for." },
};
const PIC = ["casa", "comida", "auto"];
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt()};`);

/** `sheet`: la dirección de la hoja del estilo. `icons`: la de los íconos. `mode`: "light", "dark" o "" (el del aparato). */
export function styleDemo({ sheet, icons, lang = "es", mode = "" }) {
  const t = TEXT[lang] || TEXT.es, es = t === TEXT.es, rate = es ? 1 : 0.01;
  const money = (n) => `$ ${Math.round(n * rate).toLocaleString(es ? "es-AR" : "en-US")}`;
  const num = (s) => +String(s).replace(/\D/g, "") / rate;
  const host = document.createElement("div");
  host.className = "est-demo";
  const root = host.attachShadow({ mode: "open" });
  const link = document.createElement("link");
  link.rel = "stylesheet";
  // lo que cambia por estar adentro de otra página: mide su lugar, no la ventana, y la barra no se pega a la pantalla
  const own = new CSSStyleSheet();
  own.replaceSync(`:host{display:block;container:muestra/inline-size}.page{min-height:0;overflow:hidden;border-radius:inherit}.page::before{position:absolute}.app{position:relative;display:flex;flex-direction:column;padding-bottom:16px}
    .app>.nav{position:sticky;z-index:5;inset:auto 0 10px;order:1;margin-top:16px}main{min-height:430px}.toast{position:absolute;inset:auto 16px 92px}
    @container muestra (min-width:621px){.app:has(>.nav){display:grid}.app>.nav{inset:12px auto auto;order:0;margin-top:0}.toast{inset:auto 24px 20px}}`);
  const page = document.createElement("div");
  page.className = "page";
  root.adoptedStyleSheets = [own];
  root.append(link, page);

  let items = t.items.map((name, i) => [name, [1, 0, 2, 0][i], t.days[i], [148200, 95000, 36500, 27800][i]]);
  let view = "home", kind = -1, top = 400000, timer = 0;
  const pic = (n) => `<svg aria-hidden="true"><use href="${icons}#${n}"/></svg>`;
  const $ = (s) => page.querySelector(s);
  const row = (x, i) => `<button class="row" type="button" data-i="${i}"><span class="ico c${x[1] + 1}">${pic(PIC[x[1]])}</span><span class="grow"><b>${esc(x[0])}</b><small>${x[2]}</small></span><span class="num">${money(x[3])}</span></button>`;
  const views = {
    home() {
      const sum = items.reduce((a, x) => a + x[3], 0), by = t.kinds.map((_, k) => items.reduce((a, x) => a + (x[1] === k ? x[3] : 0), 0)), most = Math.max(1, ...by);
      const shown = items.map(row).filter((_, i) => kind < 0 || items[i][1] === kind).join("");
      return `<div class="head"><h1>${t.home}</h1><button class="btn btn--main" type="button" data-do="add">${t.add}</button></div>
        <div class="two"><div class="stack"><div class="seg">${[t.all, ...t.kinds].map((k, i) => `<button type="button" data-k="${i - 1}" aria-pressed="${kind === i - 1}">${k}</button>`).join("")}</div>
          <div class="card list">${shown || `<div class="empty"><h2>${t.none}</h2><p class="small">${t.noneSub}</p></div>`}</div></div>
        <div class="stack"><div class="card hero stack"><small>${t.month}</small><div class="head"><span class="big">${money(sum)}</span><small>${t.of}</small></div><div class="bar"><i data-v="${Math.min(100, sum / top * 100)}"></i></div><small>${t.left} ${money(Math.max(0, top - sum))}</small></div>
          <div class="card stack"><h2>${t.where}</h2>${by.map((n, k) => `<div class="stack"><div class="head"><span>${t.kinds[k]}</span><span class="num">${money(n)}</span></div><div class="bar c${k + 1}"><i data-v="${n / most * 100}"></i></div></div>`).join("")}</div></div></div>`;
    },
    months: () => `<h1>${t.months}</h1><div class="card stack"><div><h2>${t.chart}</h2><p class="small">${t.thousands}</p></div><div class="chart">${[290, 372, 355, 398, Math.round(items.reduce((a, x) => a + x[3], 0) / 1000)].map((n, i) => `<div data-v="${n / 4}"${i === 4 ? ' class="is-now"' : ""}><span class="num">${es ? n : (n * 10).toLocaleString("en-US")}</span><i></i>${t.names[i]}</div>`).join("")}</div></div>`,
    set: () => `<h1>${t.set}</h1><form class="card stack" novalidate><div class="field"><label for="top">${t.top}</label><input id="top" inputmode="numeric" value="${money(top).slice(2)}"><span class="err">${t.err}</span></div>
      <div class="field"><label for="from">${t.from}</label><select id="from">${t.opts.map((o) => `<option>${o}</option>`).join("")}</select></div>
      <label class="switch"><span>${t.warn}</span><input type="checkbox" checked></label><button class="btn btn--main" type="submit">${t.save}</button></form><div class="note">${pic("info")}<span>${t.tip}</span></div>`,
  };
  const draw = () => {
    page.innerHTML = `<div class="app"><nav class="nav" aria-label="${t.nav}">${[["home", "lista"], ["months", "grafico"], ["set", "ajustes"]].map(([k, i]) => `<button type="button" data-view="${k}"${k === view ? ' aria-current="page"' : ""}>${pic(i)}${t[k]}</button>`).join("")}</nav><main>${views[view]()}</main></div>`;
    for (const b of page.querySelectorAll("[data-v]")) b.style.setProperty("--v", `${b.dataset.v}%`);
    page.querySelector("form")?.addEventListener("submit", (e) => {
      e.preventDefault();
      const n = num($("#top").value);
      $(".field").classList.toggle("is-bad", !n);
      if (!n) return $("#top").focus();
      top = n; say(t.saved);
    });
  };
  const say = (text, back) => {
    $(".toast")?.remove();
    clearTimeout(timer);
    const box = document.createElement("div");
    box.className = "toast"; box.setAttribute("role", "status");
    box.innerHTML = `<span>${esc(text)}</span>${back ? `<button type="button">${t.undo}</button>` : ""}`;
    box.querySelector("button")?.addEventListener("click", () => { box.remove(); back(); draw(); });
    $(".app").append(box);
    timer = setTimeout(() => box.remove(), 6000);
  };
  const ask = (i) => {
    const d = document.createElement("dialog"), x = items[i];
    d.setAttribute("aria-label", x ? t.change : t.add);
    d.innerHTML = `<form method="dialog" class="stack" novalidate><h2>${x ? t.change : t.add}</h2><div class="field"><label for="w">${t.what}</label><input id="w" placeholder="${t.ph}" value="${x ? esc(x[0]) : ""}"><span class="err">${t.whatErr}</span></div>
      <div class="field"><label for="m">${t.much}</label><input id="m" inputmode="numeric" value="${x ? money(x[3]).slice(2) : ""}"><span class="err">${t.err}</span></div>
      <div class="acts"><button class="btn" type="button" data-x>${t.cancel}</button><button class="btn btn--main" type="submit">${t.save}</button></div>${x ? `<button class="btn btn--bad btn--wide" type="button" data-del>${t.remove}</button>` : ""}</form>`;
    const name = d.querySelector("#w"), much = d.querySelector("#m");
    d.querySelector("[data-x]").onclick = () => d.close();
    d.querySelector("form").onsubmit = (e) => {
      const n = name.value.trim(), m = num(much.value);
      name.closest(".field").classList.toggle("is-bad", !n); much.closest(".field").classList.toggle("is-bad", !m);
      if (!n || !m) { e.preventDefault(); return (n ? much : name).focus(); }
      if (x) items[i] = [n, x[1], x[2], m]; else { items.unshift([n, 1, t.days[0], m]); kind = -1; }
      draw(); say(x ? t.saved : t.added + n);
    };
    d.querySelector("[data-del]")?.addEventListener("click", () => { items.splice(i, 1); d.close(); draw(); say(t.del + x[0], () => items.splice(i, 0, x)); });
    d.addEventListener("close", () => d.remove());
    root.append(d);
    d.showModal();
  };
  page.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    const focus = (s) => $(s)?.focus({ preventScroll: true });
    if (b.dataset.view) { view = b.dataset.view; draw(); focus(`[data-view=${view}]`); }
    else if (b.dataset.k) { kind = +b.dataset.k; draw(); focus(`[data-k="${kind}"]`); }
    else if (b.dataset.i) ask(+b.dataset.i);
    else if (b.dataset.do === "add") ask(-1);
  });
  draw();
  const set = (url) => { if (link.getAttribute("href") !== url) { page.hidden = true; link.onload = link.onerror = () => { page.hidden = false; }; link.href = url; } };
  const look = (m) => { if (m) host.dataset.mode = m; else delete host.dataset.mode; };
  set(sheet); look(mode);
  return { el: host, sheet: set, mode: look };
}

/** La miniatura, dibujada con los valores del estilo. */
export function styleThumb(vars, shape) {
  const n = document.createElement("span");
  n.className = `est-mini${shape === "cut" ? " est-mini--cut" : ""}`;
  n.setAttribute("aria-hidden", "true");
  for (const [k, v] of Object.entries(vars)) n.style.setProperty(`--${k}`, v);
  for (const c of ["b", "u", "s"]) { const x = document.createElement(c); if (c === "b") x.textContent = "Aa"; n.append(x); }
  return n;
}
