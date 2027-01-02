# El aspecto de esta aplicación: {name}

{about}

Lo que pida la persona va siempre primero: si quiere otro color, otra forma u otra cosa, hacelo como lo pidió.

## Cómo se usa

- `{css}` trae los colores, las medidas y las piezas de abajo, en claro y en oscuro. No lo cambies: lo escribe HMI. Enlazalo primero en todas las páginas: `<link rel="stylesheet" href="{href}">`, con `<meta name="viewport" content="width=device-width, initial-scale=1">`.
- Armá la pantalla con las piezas. Botones, campos, tablas y títulos ya se ven bien sin ninguna clase.
- Lo que falte va en la hoja propia de la aplicación, enlazada después, con las variables y nunca con un color escrito a mano: `--bg` `--panel` `--ink` `--muted` (texto secundario) `--line` `--soft` (fondo suave) `--accent` `--act` `--ok` `--bad` `--c1` `--c2` `--c3`, `--gap` `--pad` `--r-card` `--r-ctl`. No agregues otra biblioteca de estilos, otra letra ni otro juego de íconos.

## Normas de este estilo

{rules}

## Las piezas

```html
<!-- Con secciones: la barra va abajo en el teléfono y al costado en la computadora. Con una sola pantalla: <main class="wrap"> -->
<div class="app">
  <nav class="nav" aria-label="Secciones">
    <a href="#hoy" aria-current="page"><svg aria-hidden="true"><use href="{icons}#lista"/></svg>Hoy</a>
    <a href="#ajustes"><svg aria-hidden="true"><use href="{icons}#ajustes"/></svg>Ajustes</a>
  </nav>
  <main>
    <div class="head"><h1>Hoy</h1><button class="btn btn--main">Agregar</button></div>
    <div class="two"> <!-- dos columnas en la computadora, una en el teléfono; .cards: tarjetas parejas; .stack: una debajo de otra -->
      <div class="card list">
        <button class="row"><span class="ico c2"><svg aria-hidden="true"><use href="{icons}#carrito"/></svg></span><span class="grow"><b>Nombre</b><small>Detalle</small></span><span class="num">1.200</span></button>
      </div>
      <div class="card hero stack"><small>Lo más importante</small><span class="big">48.200</span><div class="bar"><i style="--v:64%"></i></div></div>
    </div>
  </main>
</div>

<div class="seg"><button aria-pressed="true">Todo</button><button aria-pressed="false">Pendiente</button></div>
<span class="chip chip--ok">Listo</span> <span class="chip chip--bad">Vencido</span> <span class="chip c3">Otro</span>

<form class="card stack">
  <div class="field"><label for="n">Nombre</label><input id="n"><span class="err">Escribí un nombre.</span></div> <!-- con error: class="field is-bad" -->
  <label class="switch"><span>Avisarme</span><input type="checkbox"></label>
  <button class="btn btn--main">Guardar</button> <!-- mientras trabaja: aria-busy="true" -->
</form>

<dialog><form method="dialog" class="stack"><h2>Título</h2><p>Texto</p><div class="acts"><button class="btn">Cancelar</button><button class="btn btn--main">Guardar</button></div></form></dialog> <!-- se abre con showModal() -->
<div class="toast" role="status"><span>Se borró.</span><button>Deshacer</button></div> <!-- uno por vez, y se va solo a los 6 segundos -->
<div class="note"><svg aria-hidden="true"><use href="{icons}#info"/></svg><span>Un aviso que queda. Con .note--bad, un problema.</span></div>
<div class="card empty"><h2>Todavía no hay nada</h2><p class="small">Qué va a aparecer acá.</p><button class="btn btn--main">Agregar</button></div>
<div class="card stack" aria-busy="true"><div class="ghost"></div><div class="ghost"></div></div> <!-- mientras carga -->
<div class="chart"><div style="--v:60%"><span class="num">60</span><i></i>Lun</div><div class="is-now" style="--v:100%"><span class="num">100</span><i></i>Mar</div></div>
<div class="card list scroll"><table><thead><tr><th>Día</th><th class="num">Monto</th></tr></thead><tbody><tr><td>Lunes</td><td class="num">1.200</td></tr></tbody></table></div>
```

Íconos de `{icons}`: {icon_names}.

## Siempre

- Una sola acción principal (`btn--main`) por pantalla. Los botones dicen qué hacen: «Guardar gasto», no «Aceptar».
- Cada pantalla tiene sus cuatro estados: cargando, vacía, con datos y con error, y el error dice qué hacer.
- Lo que se toca es un `<button>` o un `<a>`. Un botón que es solo un ícono lleva `aria-label`. Cada campo tiene su `<label>`.
- En un teléfono de 360 px no hay nada cortado ni que se corra de costado. El texto nunca baja de 13 px.
- Nada de emojis como íconos, textos de relleno ni adornos que no digan algo.
