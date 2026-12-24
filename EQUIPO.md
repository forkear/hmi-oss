# Cómo trabaja el equipo de subagentes

Qué pasa por dentro cuando el agente principal (en los ejemplos, Aurora) le pasa trabajo a un subagente: quién hace
qué, cómo se cuida la memoria de trabajo de un modelo local, qué puede y qué no puede tocar cada uno, y qué hace
falta para instalarlo en otra máquina.

> Resumen: los subagentes trabajan con **OpenCode**, cada uno con su propia memoria, y la HMI verifica lo que entregan.
> Trabajan tantos a la vez como permitan tus servidores de modelos; con una sola GPU, **de a uno**. Todo el código de los
> proyectos corre **dentro de contenedores Docker**, sin acceso a tu máquina ni a tu red.

## Índice

1. [Las piezas](#1-las-piezas)
2. [Una tarea, paso a paso](#2-una-tarea-paso-a-paso)
3. [Estados de una tarea y el flujo](#3-estados-de-una-tarea-y-el-flujo)
4. [`equipo programar` y `equipo revisar`](#4-equipo-programar-y-equipo-revisar-agentes-con-motor-hermes--opencode)
5. [Por turnos: una GPU, un subagente a la vez](#5-por-turnos-una-gpu-un-subagente-a-la-vez)
6. [Memoria de trabajo (contexto)](#6-memoria-de-trabajo-contexto)
7. [Poderes: skills y herramientas de cada agente](#7-poderes-skills-y-herramientas-de-cada-agente)
8. [Bucles y tareas trabadas](#8-bucles-y-tareas-trabadas)
9. [Tareas que dependen de otras](#9-tareas-que-dependen-de-otras)
10. [Entorno aislado (Docker) y firewall](#10-entorno-aislado-docker-y-firewall)
11. [Qué hace falta para instalarlo](#11-qué-hace-falta-para-instalarlo)
12. [Dónde queda cada cosa](#12-dónde-queda-cada-cosa)
13. [Reuniones: equilibrio de las propuestas](#13-reuniones-equilibrio-de-las-propuestas)
14. [Modelos: servidores, gratis y cuentas](#14-modelos-servidores-gratis-y-cuentas)
15. [El guardián de Docker](#15-el-guardián-de-docker)
16. [El revisor visual: piensa con un modelo, mira con otro](#16-el-revisor-visual-piensa-con-un-modelo-mira-con-otro)
17. [La reunión en la pantalla y los proyectos terminados](#17-la-reunión-en-la-pantalla-y-los-proyectos-terminados)
18. [El agente principal coordina, no programa](#18-el-agente-principal-coordina-no-programa)
19. [Arquitectura 3: OpenCode directo, verificación, MCP, episodios y avisos](#19-arquitectura-3-opencode-directo-verificación-mcp-episodios-y-avisos)
20. [Importar un proyecto que ya existe](#20-importar-un-proyecto-que-ya-existe)
21. [Voces: idiomas y servicios](#21-voces-idiomas-y-servicios)
22. [Consumo, modelos y cuánto piensa cada agente](#22-consumo-modelos-y-cuánto-piensa-cada-agente)

---

## 1. Las piezas

| Pieza | Qué es | Qué hace |
|---|---|---|
| **Agente principal** | El perfil principal de Hermes | Habla con vos, crea proyectos, reparte tareas, sigue el avance y te cuenta. Usa las herramientas de la HMI por MCP (sección 19). |
| **Subagentes** | Fichas de la HMI (`~/hmi/data/crew/<nombre>`: descripción, personalidad, servidor y modelo), cada uno con su rol (desarrollo, seguridad, investigación, redacción, visión) | Con **OpenCode directo** (el motor recomendado, sección 19): cada tarea la hace OpenCode con la personalidad del agente y la HMI la verifica con pruebas. Los de antes pueden seguir como perfiles de Hermes que le piden el código a OpenCode. |
| **Kanban de Hermes** | El tablero de tareas (`~/hmi/hermes/kanban.db`) | Cola, dependencias, quién trabaja en qué. Las tareas de los agentes con OpenCode directo las toma el trabajador de la HMI; las de los perfiles de Hermes, el despachador de Hermes. |
| **OpenCode** | Un agente especializado en código | Escribe y lee el código de los proyectos, en un contenedor aislado. |
| **HMI** | Esta app | Te muestra todo, corre y verifica las tareas de los agentes, reparte los lugares de cada servidor y vigila que nadie quede trabado. |
| **Servidor de modelos** | llama.cpp (u otro compatible con OpenAI), puede estar en otra máquina | El "cerebro" de todos. Puede haber varios: cada agente elige en cuál piensa. |

## 2. Una tarea, paso a paso

1. **Alguien la crea**: vos desde la HMI, el agente principal por chat, o una reunión del equipo. La HMI le agrega al
   pedido las **reglas** de cómo trabajar (ver 4) y la carpeta donde trabaja (la del proyecto, con su git).
2. **Hace cola** en el kanban. Si depende de otra, espera a que esa termine.
3. **La toma el trabajador de la HMI** (agentes con OpenCode directo) cuando el servidor de ese agente tiene un lugar
   libre, o el despachador de Hermes (perfiles de Hermes).
4. **Trabaja**: con OpenCode directo, OpenCode recibe la personalidad del agente, el pedido, lo que dejaron las tareas
   anteriores y los comentarios, y lee solo el rumbo del proyecto (`AGENTS.md`). Un perfil de Hermes, en cambio, llama a
   `equipo programar` o `equipo revisar` las veces que haga falta.
5. **Se verifica con código** (OpenCode directo): sintaxis, tests y, si el proyecto muestra algo, que la app arranque y
   cargue en el navegador sin errores. Si falla, el agente lo corrige (hasta 3 vueltas).
6. **Termina**: la tarea se cierra con el resumen y la verificación como comentario (o se bloquea con el motivo). La
   HMI hace un commit en el repositorio del proyecto y te avisa (también en el teléfono, sección 19).

Mientras tanto, la HMI mira cada paso: si el subagente repite lo mismo, lo frena (ver 8).

## 3. Estados de una tarea y el flujo

| Estado | Qué significa | ¿Tenés que hacer algo? |
|---|---|---|
| **En cola** | Espera su turno, o que termine otra tarea de la que depende. | No |
| **Preparando** | Es de análisis: OpenCode está leyendo el código y armando el informe para el agente (ver 4). Arranca cuando nadie trabaja. | No: se libera sola |
| **Trabajando** | Un agente la está haciendo. | No |
| **Bloqueada** | Se frenó: el agente preguntó algo, o la HMI lo detuvo por un bucle (ver 8). | Si la detuvo la HMI por primera vez, no: la reintenta sola una vez. Si el agente preguntó algo, sí: respondé y desbloqueá. |
| **Por definir** | Se trabó **dos veces** por el mismo motivo y Hermes la apartó (`triage`). Ni ella ni las que dependen de ella avanzan. | **Sí**: «Volver a la cola», con una nota si querés |
| **A revisar** | El agente terminó y pide tu aprobación. | Sí: aprobar o pedir cambios |
| **Hecha** | Terminada (la HMI hace el commit en el proyecto). | No |

```
Se crea la tarea
   ├─ ¿es de análisis? ──► Preparando (OpenCode revisa) ──┐
   └─ si no ──────────────────────────────────────────────┤
                                                           ▼
                                          En cola ──► Trabajando ──► Hecha
                                                           │
                                         se traba o repite │
                                                           ▼
                                                      Bloqueada
                                     1.ª vez: la HMI la reintenta sola
                                     (si es de análisis, pasa por Preparando)
                                                           │
                                          2.ª vez por lo mismo
                                                           ▼
                                                     Por definir ──► vos: «Volver a la cola»
                                                                     (si es de análisis, pasa por Preparando)
```

**Un caso real**: dos auditorías de seguridad llevaban horas trabadas porque el agente leía el código a mano.
Con la revisión previa, cada una terminó en 1 o 2 minutos, y la cadena que dependía de ellas (consolidar el informe,
las correcciones, actualizar NOTAS.md) siguió sola. La última auditoría era vieja, creada antes de la revisión
previa: arrancó sin informe, volvió a leer a mano, la detección de relecturas la frenó a los 6 minutos (antes eran 25 o
más), y como ya se había trabado el día anterior quedó "Por definir". Al volverla a la cola pasó por "Preparando" y
terminó en 5 minutos.

## 4. `equipo programar` y `equipo revisar` (agentes con motor Hermes + OpenCode)

Son dos comandos de la HMI (`scripts/equipo`) que **llaman a OpenCode**. Son el intermediario: arman el pedido para
OpenCode, lo corren y le devuelven al subagente una respuesta corta con el **SIGUIENTE PASO**, así el subagente nunca
tiene que leerse todo el código.

| | `equipo programar` | `equipo revisar` |
|---|---|---|
| Modo de OpenCode | escritura (agente `build`) | solo lectura (agente `plan`) |
| Para qué | crear o cambiar código, estilos, configuración, tests | entender, revisar o auditar código |
| Qué devuelve | qué archivos cambiaron, la verificación (sintaxis, tests) y el siguiente paso | un INFORME y el siguiente paso |

**Cómo corre OpenCode:**

- **Cada llamada abre un proceso nuevo** (un contenedor que se borra al terminar). OpenCode no queda corriendo de fondo.
- **La conversación se guarda por tarea.** La segunda llamada en la misma tarea retoma la sesión anterior, así
  recuerda lo que hizo. Programar y revisar llevan conversaciones separadas. Una tarea nueva empieza de cero.
- El subagente espera la respuesta: no es una charla en vivo, es pedido → resultado.

**Las reglas que lleva cada tarea:**

- Toda tarea lleva la *Regla obligatoria*: el código lo escribe OpenCode con `equipo programar`; nada de escribir
  código a mano ni llamar a `opencode` directo.
- Las **tareas de análisis** (las que empiezan con revisar, auditar, analizar, inventariar…, y las del agente de
  seguridad que no son de programar) llevan **primero** otra regla: el código lo lee OpenCode con `equipo revisar`;
  nada de leer el proyecto archivo por archivo ni de probar cosas con scripts de Python a mano.
- Si una tarea vieja no trae las reglas (por ejemplo, la armó Hermes al dividir otra), la HMI se las agrega al
  desbloquearla o reencolarla.

**Revisión previa automática (tareas de análisis):** con un modelo local, la regla escrita no alcanza: el agente de
seguridad la ignoraba y volvía a leer el código a mano. Por eso el primer paso no se le deja al agente:

1. La tarea de análisis nace frenada y aparece como **"Preparando"** (no cuenta como algo que espera tu decisión).
2. Cuando nadie está trabajando (es la misma GPU) y lo que espera ya terminó, la HMI le pide a OpenCode, con
   `equipo revisar`, el análisis completo que pide la tarea.
3. El INFORME queda como comentario («REVISIÓN PREVIA») y el pedido suma una nota: *escribí el entregable con ese
   informe; si falta algo puntual, `equipo revisar` solo eso*. La sesión de OpenCode es la misma, así que recuerda lo
   que leyó.
4. La tarea vuelve sola a la cola. Si la revisión falla, vuelve igual, con su regla de siempre.

Pasa al crearla, al desbloquearla o volverla a la cola, y antes del reintento automático después de un bucle. Una
revisión a la vez; el estado queda en `data/prereview.json`.

**Por qué importa:** en los datos reales, el subagente de desarrollo (que siempre usaba `equipo programar`) se trabó
1 vez en 109 ejecuciones; el de seguridad, que leía todo a mano, 10 de 19. Leer a mano llena la memoria del modelo
coordinador y, pasado cierto punto, empieza a repetir el mismo comando.

## 5. Por turnos: una GPU, un subagente a la vez

Con un solo servidor de 2 sesiones, trabaja **una tarea por vez** (la otra sesión queda para charlar con el agente
principal). El trabajador de la HMI cuenta los lugares de **cada servidor**, sumando las tareas de los dos motores; el
de Hermes usa `kanban.max_in_progress` (lo calcula la HMI, sección 14). El agente principal, los subagentes y OpenCode comparten la misma GPU; si trabajaran varios a la vez, todos
irían mucho más lento o se quedarían sin memoria. Las tareas hacen fila y, cuando una termina, arranca la siguiente.

Con más GPU (o un modelo en la nube) se puede subir ese número.

**Ajustes del servidor que recomendamos** (llama.cpp, una GPU de 24 GB, modelo tipo 35B-A3B en 4 bits):
`-c 163840 -np 2 -fa on --cache-type-k q8_0 --cache-type-v q4_0 --temp 0.6 --top-p 0.95 --top-k 20 --min-p 0
--presence-penalty 0.5`. La parte K de la memoria de contexto a 4 bits hace que el modelo "recuerde peor" en charlas
largas; a 8 bits es más fiel, y bajando el contexto total a 2 × 80K ocupa menos que 2 × 128K en 4 bits. Medido: la
lectura de contexto no cambia y la respuesta es ~15-20 % más lenta (la penalización de repetición baja los aciertos de
la predicción anticipada).

**Sesiones del servidor (llama.cpp):** aunque trabajen por turnos, conviene que el servidor tenga **2 sesiones**
(`-np 2`), no una sola más grande:

- Mientras OpenCode trabaja, el subagente espera. Con 2 sesiones, la conversación del subagente queda cargada en una y
  sigue al instante cuando OpenCode termina. Con 1 sola, OpenCode la desplaza y el servidor tiene que releer toda la
  conversación del subagente (decenas de segundos por cada llamada).
- El agente principal (cuando le hablás), las reuniones y los resúmenes de Hermes también usan el servidor.
- Más contexto por sesión no ayuda: un modelo local chico se degrada mucho antes de llenarlo (ver 6).
- Opcional: con `--kv-unified` (llama.cpp reciente) las sesiones comparten un solo bolsillo de memoria en vez de
  tener mitades fijas.

## 6. Memoria de trabajo (contexto)

Cada uno tiene su propia memoria de trabajo: no se suman ni compiten, porque no corren al mismo tiempo.

| | Qué ocupa al arrancar (medido) | Qué la llena después |
|---|---|---|
| **Subagente** (Hermes) | ~21K tokens: herramientas ~15K (6,6K son las del kanban), instrucciones de Hermes ~4K, skills ~2K, personalidad y memoria ~1K | el pedido, los comandos y sus salidas, las respuestas de OpenCode |
| **OpenCode** | ~7,5K tokens (sus instrucciones y herramientas) | el código que lee, los comandos y los cambios |

**Resumir (compactar):** cuando la conversación se acerca al límite, cada uno la reemplaza por un resumen y sigue.
Se pierde detalle, pero no se corta.

- **Hermes** compacta al **75 %** de la memoria que cree tener (con modelos de menos de 512K no deja hacerlo antes,
  aunque la configuración diga 50 %).
- **OpenCode** compacta cuando lo que le queda libre es menos que su reserva para responder (`limit.output`).

**Por qué no conviene mucha memoria con un modelo local:** los bucles aparecieron entre los **50 y 90 mil tokens**,
con lugar de sobra. Si el subagente cree tener 128K, recién resume a los ~96K: ya adentro de la zona donde el modelo
repite.

**Los sliders** (Más → *Memoria de trabajo*):

- Uno por cada modelo que usan los subagentes y uno por cada modelo de OpenCode. El límite va **por modelo**: un modelo
  de afuera con 1M de contexto tiene el suyo (ahí el límite sirve para gastar menos, porque cada token releído se paga).
- Debajo de cada slider: cuánto es y a cuántos tokens resume.
- **Subagentes:** se guarda como `model.context_length` en el `config.yaml` de cada subagente que usa ese modelo.
- **OpenCode:** se guarda en una **copia de la configuración de OpenCode solo para el equipo**
  (`data/opencode-team.json`, con `limit.context`). Tu `~/.config/opencode/opencode.json` no se toca: la copia se le
  monta a OpenCode adentro del contenedor (sin contenedor, va por `OPENCODE_CONFIG`). Con poca memoria, la reserva para
  responder se achica sola (a lo sumo un cuarto de la memoria, mínimo 4K).
- Vale desde la próxima tarea.

**Cambios en el servidor de modelos** (cuantización de la memoria de contexto, temperatura…): anotalos con
`equipo memoria --servidor "qué cambiaste"` y las estadísticas arrancan un grupo nuevo con esa nota, así se compara
antes y después aunque el slider no se mueva.

**Estadísticas** (Más → *Estadísticas del equipo*): arriba, la configuración de **ahora** con sus números; debajo, gráficos que comparan cada período (cada cambio de memoria o del servidor abre uno) y una tira con un cuadradito de color por tarea. En detalle: por cada combinación de valores, cuántas ejecuciones hubo, qué porcentaje
terminó bien, cuántas se cortaron por bucle o fallaron, el tiempo promedio y hasta dónde llegó la conversación del
subagente y la de OpenCode. Cada cambio arranca un grupo nuevo: para comparar bien, dejá cada valor unas 20 tareas.

**Para empezar:** 64K deja al subagente unos 27K libres para la tarea antes de resumir (resume a los 48K). Si ves que
resume demasiado y pierde el hilo, probá 80K (resume a los 60K); si sigue habiendo bucles, bajalo.

Por chat: `equipo memoria` (ver) y `equipo memoria --subagentes 80K --opencode 64K` (cambiar, solo el principal).

## 7. Poderes: skills y herramientas de cada agente

Cada subagente es un perfil clonado del principal, así que nace con **todas** sus skills y herramientas. En la ficha
de cada agente (Equipo → el agente → *Poderes*) se prende y apaga cada una, con lo que ocupa y qué deja de poder hacer.

- **Herramientas** (navegador, buscar en internet, ejecutar Python, control de escritorio…): son lo que más pesa en la
  memoria al arrancar. Cada una muestra cuánto se ahorra al apagarla (medido con el tokenizador del servidor).
  Terminal, archivos y skills no se pueden apagar: sin eso no puede trabajar. Se guardan en
  `platform_toolsets.cli` del perfil.
- **Skills**: de cada una, Hermes pone solo una línea en el índice (nombre y descripción); la lee entera si la usa.
  Apagarlas ahorra poco, pero el agente se confunde menos y no ve lo que no le corresponde. Se guardan en
  `skills.disabled`.
- **Privadas, apagadas por defecto** en cada subagente nuevo (y una vez en los que ya existían): cuentas (mail,
  redes, Google), proyectos propios del principal, la red de la casa, contraseñas. Se detectan por categoría y por la
  descripción (rutas `~/`, "Use when <nombre> asks…", wallet, wifi, inbox…). Para prenderlas pide confirmación.
- **Las que chocan con las reglas**, también apagadas: las que enseñan a llamar a OpenCode, Claude Code o Codex
  directo, a configurar Hermes, o la de coordinar el equipo (eso es del principal).
- **De su clase**: las recomendadas para el rol aparecen marcadas; apagarlas pide confirmación.
- Para un especialista (por ejemplo, un programador de otro lenguaje), da de alta otro agente y sumale skills de
  catálogo solo a ese perfil: `hermes -p <nombre> skills install …`.

Por chat: `equipo poderes <agente>` (ver) y `equipo poderes <agente> --apagar browser --prender pdf`.

## 8. Bucles y tareas trabadas

- **La HMI vigila** cada paso del subagente. La misma acción repetida: aviso a las 5, corte a las 8. La misma
  secuencia de 2 a 6 pasos en círculo: aviso a las 3 vueltas, corte a las 5.
- **Relecturas**: el bucle largo de las tareas de análisis. El agente lee 15 o 20 archivos o fragmentos, la charla se
  llena, se resume, se olvida de lo leído y vuelve a leer lo mismo. Cada vuelta es larga y no es idéntica, así que lo
  anterior no la ve. La HMI cuenta cuántas lecturas distintas se repiten en lo último que hizo: con 6 leídas 2 veces,
  aviso; con 6 leídas 3 veces, corte. (Repasado sobre las sesiones reales: habría frenado al de seguridad en el paso 57 de
  204, y no habría cortado ninguna de las 112 sesiones del de desarrollo.)
- **Primer corte**: la tarea vuelve a la cola **una vez**, con una sesión nueva y una nota de qué no repetir. Si es de
  análisis, antes pasa por la revisión previa.
- **Segundo corte**: Hermes aparta la tarea como **"por definir"** (`triage`). Lo hace con toda tarea que se bloquea
  dos veces por el mismo motivo. Ahí nadie la toma sola, ni las que dependen de ella.
- **"Volver a la cola"**: el botón de una tarea "por definir". Si antes escribís un comentario, queda como nota para el
  agente. (Hermes no tiene comando para esto sin pasar la tarea por un LLM que la reescribe; la HMI usa la misma
  función interna sin cambiar nada.)
- En la ficha del agente, una tarea "por definir" cuenta como algo que **espera tu decisión** (globito **!**), no como
  "en cola".

## 9. Tareas que dependen de otras

En Tareas (y en las activas de cada proyecto) las tareas se agrupan en **flujos**: la que va primero arriba y, debajo
y con sangría, las que la esperan, unidas por una línea. Si un flujo tiene algo que espera tu decisión, va entero
arriba, en "Esperan tu decisión", para que veas qué está frenando.

## 10. Entorno aislado (Docker) y firewall

El miedo concreto: un paquete de npm o pip con código malicioso, o un comando que un agente corre porque lo leyó en
una página. Corriendo con tu usuario, llegaría a tus claves, a la memoria de Hermes, a `~/.ssh` y a tu red.

**Qué corre en contenedores** (imagen `hmi-sandbox:1`, sin privilegios, con límites de memoria, CPU y procesos):

- **OpenCode** (`equipo programar` y `equipo revisar`) y sus verificaciones: un contenedor por llamada, que se borra al
  terminar. Solo ve la carpeta de ese proyecto.
- **La terminal de los subagentes**: terminal, archivos y `execute_code` de Hermes corren en un contenedor por
  subagente, con las carpetas del equipo.
- **Las vistas previas con servidor** (Django, Flask, Node…), su instalación de dependencias y sus migraciones. Se
  apagan solas tras 30 minutos sin uso.
- **Las vistas previas estáticas** no ejecutan nada en el servidor: la HMI entrega los archivos y el JavaScript corre en
  tu navegador, en una **dirección propia** (`p-<proyecto>--<sesión>.<dominio>`), así no ve tu sesión de la HMI ni otros
  proyectos.
- **PostgreSQL** (si un proyecto lo pide con `equipo base-de-datos`): una base y un usuario por proyecto.

**La red:** los contenedores están en una red interna sin salida propia. Todo sale por `hmi-proxy`, que deja ir a
internet (HTTP/HTTPS) y a los servidores de modelos de tu red, y corta el resto de la red local.

**El firewall** (`sudo sandbox/install-firewall.sh`, una sola vez): desde la red interna, la máquina se ve por la IP del
puente de Docker, y por ahí un contenedor podía conectarse a su SSH o a la HMI. El script instala una regla:
*cualquier conexión nueva que venga de la red de los contenedores hacia esta máquina se descarta*. Lo que la máquina le
pide a un contenedor (la vista previa) sigue andando, porque son respuestas. Además deja un servicio
(`hmi-sandbox-firewall`) que la vuelve a aplicar en cada arranque. Necesita `sudo` porque toca el firewall. Para
deshacerlo: `sudo systemctl disable --now hmi-sandbox-firewall` y quitar la regla
(`sudo iptables -D INPUT -s 172.31.250.0/24 -m conntrack --ctstate NEW -j DROP`).

## 11. Qué hace falta para instalarlo

Lo instala `./instalar` con el resto de la HMI (ver [README.md](README.md#instalación)): la imagen de trabajo con
OpenCode, la red interna, el proxy, el guardián de Docker, el comando `equipo` para el agente principal, y en Linux
la regla de firewall (pide `sudo` una vez). Los subagentes que se crean después ya nacen aislados.

Lo que pone cada uno:

| Qué | Para qué | Cómo |
|---|---|---|
| **Servidor de modelos** con contexto por sesión de 64K o más | subagentes y OpenCode | el tuyo (llama.cpp, Ollama, LM Studio, MLX, la nube); con 2 sesiones o más, la charla no espera detrás de una tarea |
| **Más servidores** (opcional) | varios agentes a la vez | Más → Modelos, y en la ficha de cada agente, "Programa con" |

El tablero se configura solo: `kanban.max_in_progress` según las sesiones de los servidores (sección 14) y
`kanban.auto_decompose: false` (si no, Hermes divide solo las tareas que se traban, sin las reglas del equipo).

Después, en Más → Memoria de trabajo, elegí la memoria (64K es un buen comienzo) y revisá los poderes de cada
agente.

## 12. Dónde queda cada cosa

| Archivo | Qué guarda |
|---|---|
| `~/hmi/hermes/profiles/<agente>/config.yaml` | modelo, memoria (`model.context_length`), skills apagadas, herramientas, terminal aislada |
| `data/usage.db` | consumo: tokens por llamada, con su agente, proyecto y modelo (sección 22) |
| `data/context-limits.json` | memoria elegida por modelo y el historial de cambios (para las estadísticas) |
| `data/opencode-team.json` | la copia de la configuración de OpenCode para el equipo |
| `data/prereview.json` | revisiones previas: en espera, en curso, hechas o fallidas |
| `data/agent-roles.json` | el rol con que se dio de alta cada agente |
| `data/project-members.json` | quién trabaja en cada proyecto |
| `~/.local/share/hmi-sandbox/` | sesiones de OpenCode del equipo, cachés de npm/pip, socket del comando `equipo` |
| `data/backups/` | copias de la configuración de los perfiles antes de cambios masivos |

Código: `hmi/opencode_bridge.py` (programar y revisar), `hmi/sandbox.py` (contenedores), `hmi/context_limits.py` y
`hmi/context_stats.py` (memoria y estadísticas), `hmi/powers.py` (poderes), `hmi/team_actions.py` (altas, reglas de
las tareas, "por definir"), `hmi/live.py` y `hmi/app.py` (bucles).

## 13. Reuniones: equilibrio de las propuestas

En una reunión, cada agente propone ideas desde su especialidad. Con dos agentes que revisan (seguridad, calidad) y uno
que programa, las reuniones proponían sobre todo auditar; cada auditoría traía arreglos y después "re-auditar para
confirmar". En un proyecto de prueba, de 26 tareas solo un tercio fue producto. Por eso las reuniones tienen reglas
(`hmi/proposals.py`), para cualquier proyecto:

- **Como máximo una revisión o auditoría por reunión** (dos si las prioridades del rumbo hablan de seguridad, calidad
  o revisión), y **ninguna si desde la reunión anterior no hubo código nuevo** (commits que no vengan de una revisión).
  Se le avisa a cada agente antes de proponer; si igual propone una de más, queda fuera y se ve abajo, en "Quedaron
  fuera por el equilibrio", con el motivo. Primero van las funcionalidades que acercan el objetivo.
- **Tipo de cada propuesta**: Funcionalidad, Calidad o Seguridad. Lo decide el título (revisar, auditar, tests,
  documentar…); lo que dice el agente solo desempata, porque los modelos tienden a llamar "funcionalidad" a una
  auditoría. Arriba de las propuestas, el contador de la reunión.
- **A qué prioridad sirve**: cada propuesta lo dice ("Sirve a: …"). Si el rumbo no tiene prioridades, el agente
  principal lo dice al abrir, la pantalla lo avisa, y al terminar le queda una novedad para preguntártelas en la
  próxima charla (una pregunta) y guardarlas con `equipo rumbo-cambio`.
- **Parecidas**: si una propuesta se parece a otra de la misma reunión o a una tarea del proyecto de los últimos 30
  días, queda marcada "parecida" con cuál. Al votar, una parecida vale 1 o 2.

## 14. Modelos: servidores, gratis y cuentas

Todo está en una sola pantalla, **Más → Modelos**, con tres orígenes:

- **Tus servidores**: las máquinas de tu red que corren modelos (cada una es un **nodo**; también `equipo nodos`
  por chat). Se cargan **una sola vez** y sirven para todo: el modelo del agente principal, para programar (la HMI
  las anota sola en OpenCode, con todos sus modelos de charla; los de embeddings no) y, si tienen un modelo que ve
  imágenes, para mirar. Quitar un servidor lo saca también de OpenCode (salvo que tenga el modelo predeterminado).
- **Gratis de OpenCode**: andan sin configurar nada; corren en internet.
- **Tus cuentas**: OpenRouter, DeepSeek, Anthropic, OpenAI, etc. Se pega la clave una vez (queda en el `auth.json`
  de OpenCode del equipo) y aparecen todos sus modelos.

En la ficha de cada agente de OpenCode hay dos campos: **Programa con** (cualquier modelo de los tres orígenes) y
**Mira con** (el modelo de visión que usa la herramienta `mirar`). Lo que se ve en la ficha es lo que se usa: el
servidor en el que trabaja un agente sale de su "Programa con", y si es un modelo de internet no ocupa lugar en
ningún servidor de la casa (no espera turno). Los agentes de antes que programaban con el servidor de su "Dónde
piensa" pasaron solos, una vez, a tenerlo como "Programa con".

Aparecen solos los servidores que usa Hermes (agente principal) y OpenCode; se pueden sumar otros de la red.

Lo que la HMI necesita saber de un nodo (contexto por sesión, cuántas sesiones atiende, si sabe contar tokens) no está
en la API compatible con OpenAI, así que cada tipo de servidor tiene su **adaptador** (`hmi/nodes.py`):

| Servidor | Se reconoce por | Contexto por sesión | Sesiones | Contar tokens |
|---|---|---|---|---|
| **llama.cpp** | `/props` | lo informa (`n_ctx`) | lo informa (`/slots`, también cuántas están ocupadas) | exacto (`/tokenize`) |
| **Ollama** | `/api/tags` | `num_ctx` del modelo (o su máximo) | declarado | estimado |
| **LM Studio** | `/api/v0/models` | el contexto con que está cargado | declarado | estimado |
| **MLX / oMLX** | `owned_by` mlx | declarado | declarado | estimado |
| **Cualquier API compatible con OpenAI / nube** | `/v1/models` | declarado | declarado | estimado |

- **Declarado**: lo que un servidor no informa se anota en su tarjeta ("Declarar contexto y sesiones") o con
  `equipo nodos --declarar URL --contexto 64K --sesiones 2`. Queda en `data/nodes.json` (con permisos solo para el
  dueño, porque puede tener claves; las claves nunca se muestran en la app).
- **La memoria de trabajo va por nodo + modelo**: dos máquinas con el mismo modelo (por ejemplo, dos 3090 con Qwen)
  tienen cada una su valor, y las estadísticas también los distinguen.
- Lo que usan la memoria de trabajo, el medidor de contexto de la charla y la medición de los poderes pasa por los
  adaptadores: ya no le hablan a llama.cpp directo.

### Quién trabaja dónde, y cuántos a la vez

- **Cada subagente elige su modelo** en su ficha (Ajustes → *Programa con*); el servidor es el de ese modelo.
  Vale desde su próxima tarea. (Los que todavía usan Hermes eligen servidor y modelo en *Dónde piensa*, o con
  `equipo nodos --asignar AGENTE --servidor URL [--modelo M]`.) Los de modelos de internet trabajan sin esperar
  turno de ningún servidor.
- **Cuántos trabajan a la vez** sale solo de las sesiones de los servidores que usan: en cada servidor, tantos
  como sesiones tenga, **menos una en el servidor del agente principal**, para que la charla con las personas
  no espere detrás de una tarea. Con una sola GPU de 2 sesiones: 1 subagente a la vez; con una segunda GPU y un
  subagente en ella: 2.
- La HMI lo anota en su Hermes (`kanban.max_in_progress`, y como máximo una tarea por agente). Hermes lo lee al
  arrancar: cuando cambia, la pantalla de servidores ofrece **Reiniciar Hermes ahora** (corta las tareas que
  estén trabajando, así que conviene hacerlo con el equipo quieto).
- **Ejemplo**: Qwen en la PC de la GPU (2 sesiones, una para la charla) y otro Qwen en una segunda máquina
  (1 sesión). Si el programador piensa en la primera y el de seguridad en la segunda, trabajan los dos a la vez
  (2). Si los dos piensan en la primera, se turnan (1). Un servidor de **visión** no suma: los agentes solo lo
  usan para mirar imágenes, no para pensar.
- **Dónde se ve**: la portada del Equipo dice "hasta N a la vez", y Más → Modelos muestra el detalle
  por servidor, con los pasos para sumar más.
- **Límite conocido**: Hermes cuenta el total, no cada servidor. Si dos agentes comparten un servidor de una
  sesión y el total es mayor que 1 por otro servidor, pueden arrancar juntos: el servidor los atiende de a uno y
  el segundo espera (más lento, pero no falla). Repartir los agentes por servidor lo evita.
- **Estadísticas por servidor**: con más de un servidor en uso, Estadísticas muestra minutos por tarea y cuántas
  terminaron bien en cada servidor + modelo, para comparar hardware.
- El reinicio usa `HMI_HERMES_RESTART` (en el stack, `docker restart hmi-hermes`, a través del guardián): siempre el
  Hermes de la HMI, nunca uno que el usuario tenga para él.

## 15. El guardián de Docker

En el stack, ni la app ni Hermes tienen el Docker de la máquina: tener ese acceso equivale a tener la máquina entera
(se puede crear un contenedor privilegiado o montar `/`). Le piden los contenedores de trabajo al **guardián**
(`hmi/docker_guard.py`, servicio `guard`), que atiende la API de Docker y deja pasar solo esto:

- consultar (contenedores, imágenes, redes, eventos);
- crear contenedores **de trabajo**: imagen `hmi-sandbox`, etiqueta `hmi-sandbox=1`, en la red aislada o sin red, sin
  privilegios, sin dispositivos, sin compartir procesos, red ni IPC con la máquina, sin publicar puertos, y montando
  solo carpetas de la HMI: escribibles `equipo/`, `sandbox/` y las carpetas de trabajo que arma Hermes; el resto, de
  solo lectura; `data/` y `certs/`, nunca. Un enlace simbólico que lleve afuera se rechaza;
- manejar (arrancar, ejecutar, copiar, borrar) solo contenedores de trabajo;
- reiniciar servicios del stack y ejecutar `psql` en la base de los proyectos.

Todo lo demás (construir imágenes, crear redes, bajar imágenes, `docker run` de cualquier cosa) vuelve con 403 y queda
en `./hmictl logs guard`. `./hmictl doctor` prueba que rechace un contenedor privilegiado. Como cada conexión lleva un
solo pedido revisado, no se puede "colar" un segundo pedido en la misma conexión.

## 16. El revisor visual: piensa con un modelo, mira con otro

El tipo de agente **Visión** mira capturas de las apps del equipo e imágenes, y entrega un informe de lo que ve
(qué se ve mal, qué no se lee, qué se rompe en pantalla chica). No toca el código salvo que se le pida.

**Cerebro y ojos separados.** Piensa con su modelo de siempre (el de texto, con mucho contexto) y las imágenes se
las pasa a un modelo de visión aparte con la herramienta `vision_analyze` de Hermes. El modelo de visión solo recibe
una imagen y una pregunta, así que alcanza con uno chico y con poco contexto (un Qwen-VL de 8B con 8K anda bien).
En el perfil queda como `auxiliary.vision` (`provider: custom`, `base_url`, `model`).

- **Qué modelos ven:** la HMI lo averigua al consultar cada servidor (LM Studio: tipo `vlm`; llama.cpp:
  `/props` → `modalities.vision`; Ollama: `capabilities` de `/api/show`) o, si el servidor no lo dice, por el
  nombre (VL, LLaVA, Gemma 3, MiniCPM-V, Pixtral…). En `equipo nodos` aparecen con "(ve imágenes)".
- **Al darlo de alta** se le ponen como ojos el primer modelo de visión de la red. Se cambia en su ficha
  ("Con qué mira") o por chat (`equipo nodos --ojos AGENTE --servidor URL`). Cualquier otro agente puede tener ojos
  también: la sección aparece en su ficha cuando hay algún modelo que ve.
- **`equipo captura`** (en la carpeta del proyecto de la tarea): en un contenedor de trabajo prepara el entorno si
  hace falta, arranca la app (o sirve los archivos, si es estática) y Chromium sin ventana saca dos capturas:
  teléfono (390 px) y escritorio (1366 px). `--ruta /pagina` para otra página, `--completa` para la página larga en
  teléfono. Quedan en `<proyecto>/.capturas/` (fuera de git; se guardan las últimas 24).
- **Sus tareas** llevan la regla visual (capturas → `vision_analyze` con una pregunta concreta por vez → informe
  `revision-visual.md` con las capturas marcadas `MEDIA:`), no la de `equipo revisar`, y no pasan por la revisión
  previa de OpenCode.

---

## 17. La reunión en la pantalla y los proyectos terminados

- **Silenciar no corta**: el botón *Silenciar* baja el volumen a cero pero la reunión sigue al mismo ritmo (se ve
  quién habla y el subtítulo). *Activar voz* vuelve a sonar desde la frase en curso. *Cortar* sí la detiene.
- **Decidir propuestas**: cada una que aprobás o descartás se va de la lista y queda resumida abajo en
  "Decididas". Cuando no queda ninguna sin decidir (y las aprobadas ya tienen su tarea creada), la reunión se cierra
  sola y vuelve a la pantalla anterior.
- **Una reunión nueva es nueva**: "Reunión sobre este proyecto", o la tarjeta del Equipo cuando no queda nada por
  decidir, cierran la reunión anterior ya terminada y muestran la preparación de una nueva. Lo que quedó sin decidir
  no se pierde: sale de su minuta y aparece en la próxima reunión.
- **Proyecto terminado**: si una reunión termina sin propuestas nuevas, sin nada pendiente de antes y el proyecto no
  tiene tareas abiertas, el equipo no ve nada más para hacer y el proyecto queda **terminado** (se ve en la lista y en
  su ficha). Mientras esté terminado no hay reuniones automáticas. Se reabre solo cuando le pedís algo nuevo (una
  tarea o un cambio de rumbo), o a mano con *Reabrir*. El agente principal se entera y te lo cuenta.
- **Dictar** (rumbo, reuniones automáticas, tareas): mientras escucha se ven barras que siguen tu voz y un reloj;
  al terminar, "Procesando lo que dijiste…" y después lo que entendió, hasta que se completan los campos.

## 18. El agente principal coordina, no programa

Al instalar (y al arrancar, si todavía tiene las instrucciones genéricas de Hermes) la HMI le escribe al agente
principal su `SOUL.md`: es la coordinadora del equipo, no programa ni crea carpetas a mano, crea los proyectos con
`equipo proyecto-nuevo`, le pasa el trabajo al equipo con `equipo tarea`, si `equipo` falla cuenta el error en vez
de buscar otro camino, y respeta el rol de quien le habla. Si ya le escribiste unas instrucciones propias, no se
tocan. El comando `equipo` está en el PATH del contenedor de Hermes, y la skill `equipo` se activa también cuando
le pedís hacer algo nuevo (un proyecto, una app, un juego).

## 19. Arquitectura 3: OpenCode directo, verificación, MCP, episodios y avisos

**Por qué.** Un subagente de Hermes era un modelo que le daba órdenes a OpenCode, que es otro modelo: dos ciclos que se
podían trabar, dos instrucciones que se podían ignorar y unos 6K de contexto gastados antes de empezar. Gran parte del
código de la HMI eran parches para eso. Hermes se queda para lo que hace bien: la charla con el agente principal.

**Agentes con OpenCode directo** (`hmi/crew.py`, `hmi/worker.py`). La ficha del agente vive en `data/crew/<nombre>/`
(mismos archivos que un perfil: `profile.yaml`, `config.yaml` con servidor y modelo, `SOUL.md`). Como no es un perfil de
Hermes, su despachador la saltea y la toma la HMI:
1. elige las tareas listas cuyo servidor tiene lugar (sesiones de cada servidor, una tarea por agente) y las toma con
   `hermes kanban claim`;
2. corre OpenCode en el contenedor de trabajo con la personalidad, el pedido, lo de las tareas anteriores y los
   comentarios. Los roles de solo lectura (seguridad, investigación) usan el agente `plan` de OpenCode;
3. mira los pasos y corta una corrida que repite la misma acción;
4. verifica con código (sintaxis, tests y la **prueba de humo**: la app arranca y carga en el navegador sin errores de
   JavaScript y no en blanco); si falla, le devuelve los errores en la misma sesión, hasta 3 vueltas;
5. cierra o bloquea la tarea y deja la verificación como comentario.
- **Una rama por tarea**: si otra tarea ya trabaja en el mismo proyecto, esta trabaja en una copia (`git worktree`, rama
  `tarea/<id>`) y se integra al terminar bien.
- **Motor por agente**: en su ficha (Ajustes → Motor), con `equipo motor`, o todos juntos desde la portada del Equipo.
  Pasar a OpenCode directo archiva el perfil de Hermes (`hermes/profiles-archivados/`); volver lo restaura.
- **Tareas huérfanas**: si Hermes se reinicia, las tareas que tenía trabajando vuelven a la cola solas.

**Medición** (instalación de prueba, mismo modelo local): con OpenCode directo, tareas reales de 37 a 57 segundos, todas
verificadas al primer intento (un contador web, un arreglo de un error de sintaxis, una API Flask con 9 tests, una
auditoría de seguridad). La misma API Flask con un perfil de Hermes: 67 segundos, 4 tests, sin verificar y sin resumen.
Antes, en producción, con Hermes: 18 % de las tareas necesitaba reintentos, y hubo 21 corridas bloqueadas y 10 que
se pasaron de tiempo, sobre 131 tareas.

**El servidor MCP de la HMI** (`hmi/mcp_server.py`): la fábrica como herramientas (`equipo_estado`, `proyectos`,
`proyecto_crear`, `tarea_asignar`, `tarea_ver`, `tarea_comentar`, `tarea_decidir`, `rumbo_ver`, `rumbo_cambiar`,
`reunion_empezar`, `reuniones_minutas`, `persona_anotar`, `vista_previa`), por HTTP con JSON-RPC.
- El **agente principal** está conectado (puerto interno 8790, solo redes de Docker) y actúa **con el rol de quien le
  habla**. Usa estas herramientas en vez de escribir comandos en la terminal.
- **Asistentes de afuera** (tu Hermes, Claude, OpenCode…): Cuentas y permisos → *Conectar un asistente*. Se crea una clave y
  se usa `https://<la HMI>/mcp` con `Authorization: Bearer <clave>`; tiene los permisos del rol de esa cuenta.
- **Los agentes de adentro** reciben en cada corrida una clave que vale solo para su tarea (se borra al terminar), con
  `captura`, `mirar` (una imagen a un modelo de visión) y `base_de_datos`. El proxy de los contenedores deja pasar solo
  ese puerto de la HMI.

**Estado del equipo para el agente principal** (`hmi/brief.py`): al empezar cada charla y cuando cambia, recibe los
agentes y qué hace cada uno, los proyectos, lo que espera una decisión y los pedidos pendientes, armado del tablero. Así no
depende de recordarlo y las charlas no se llenan.

**Reuniones como episodios**: la minuta guarda el guion entero. Una reunión anterior se vuelve a escuchar con las voces
(Reuniones anteriores → *Escuchar*), y las automáticas avisan cuando están listas. Las propuestas pendientes van numeradas
y se deciden con la voz («aprobá la uno y la tres, descartá la dos»).

**Avisos en el teléfono** (Web Push, `hmi/push.py`, `public/sw.js`): Más → Avisos de tareas → *Activar los avisos acá*.
Llegan con la app cerrada: tareas terminadas, trabadas o a revisar, y reuniones listas. En iPhone, solo con la app instalada
en la pantalla de inicio.

**Más liviano**: la memoria se ve en una lista (no la constelación 3D) y el reconocimiento de voz local usa
faster-whisper (sin PyTorch).

**Decisión sobre Hermes**: con estos datos se queda **solo para el agente principal** (charla, resumen de charlas largas,
skills, memoria, Telegram). Los subagentes trabajan con OpenCode directo, que es el motor con que nacen los nuevos.

---

## 20. Importar un proyecto que ya existe

En **Proyectos → Importar uno que ya existe**, de dos formas:

| | Carpeta de esta máquina | Repositorio Git |
|---|---|---|
| De dónde | una carpeta de las que la app puede leer | GitHub, GitLab, Gitea… por https (con token si es privado) o ssh (con una clave del proyecto) |
| Quién puede | el Dueño | Dueño y Líder |
| Qué trae | todo el historial, las ramas y también lo que no guardaste en git | todo el historial, desde su rama principal |
| El `.env` | se copia (se puede elegir que no) | no viene: se pega en la misma pantalla |

A Aurora también se le puede pedir que importe un repositorio público. Los privados y las carpetas se importan desde
la pantalla, porque ahí se cargan las claves y se elige qué se lee.

### Qué se respeta

- **El original no se toca.** El equipo trabaja en su copia. De la carpeta solo se lee.
- **Tu rama principal tampoco.** El equipo trabaja en la rama `hmi`, con un commit por tarea. En un importado no se puede
  cambiar de rama desde la app, para que nadie termine trabajando sobre la principal.
- **Tu git queda limpio.** La guía, las notas y la configuración de la vista previa viven en `.hmi/`, afuera del git del
  proyecto. Si ya tenés un `AGENTS.md`, los agentes lo siguen y no lo cambian.
- **Los `.env` nunca van a git**, aunque tu `.gitignore` no los nombre. Las claves privadas sueltas (`*.pem`, `id_rsa`…) no se
  copian. Los agentes sí pueden leer el `.env`: que sea el de desarrollo.
- **Tus convenciones.** Cada tarea lleva la indicación de seguirlas y de hacer el cambio más chico que resuelva el pedido.

No se copia lo que se regenera (`venv`, `node_modules`, cachés), ni enlaces que lleven afuera de la carpeta, ni otros
repositorios que haya adentro. Al terminar, la app dice qué quedó afuera.

### El primer paso: conocerlo

Si queda marcado, un agente que programa recorre el proyecto sin cambiar el código y completa las notas: qué hay en cada
carpeta, cómo se corre y se prueba, y qué convenciones usa. Los demás arrancan leyendo eso.

### La verificación no te cobra lo que ya estaba roto

Antes de cada tarea, la HMI corre las verificaciones del proyecto (check y tests de Django, pytest, `npm test`). Lo que ya
fallaba se informa pero no frena la tarea ni se le pide al agente que lo arregle. **Límite:** se compara por
verificación, no test por test: si pytest ya fallaba, un test nuevo roto queda avisado en el informe, pero no frena la
tarea. Conviene que el primer trabajo sea dejar los tests en verde.

### Llevarte el trabajo y traer lo nuevo

En el proyecto, **Ajustes → Código**:

- **De una carpeta:** muestra el comando exacto para traerlo, por ejemplo
  `cd ~/codigos/tienda && git pull --no-rebase ~/hmi/equipo/proyectos/tienda hmi`. Si tenés cambios sin guardar,
  guardalos antes en git (si no, git se niega y no toca nada).
- **De un repositorio:** *Subir ahora* sube la rama `hmi`; ahí la revisás y la integrás con un pull request.
- **Traer lo nuevo:** suma a la rama del equipo lo que hayas guardado en tu rama principal. Si algo choca no toca nada y dice
  qué archivos.

### Elegir qué carpeta puede leer la app

La app corre aislada y no ve tus carpetas. En la máquina de la HMI, una vez:

```
./hmictl importar-desde ~/codigos
```

La monta de solo lectura y solo en la app: ni los contenedores de los agentes ni Hermes la ven. Sin eso, se puede importar
lo que se deje en la carpeta `importar/` de la HMI.

### Límites

- Vista previa automática para Django, Flask, FastAPI y web estática. Con otras tecnologías las tareas funcionan igual.
- Los agentes no llegan a servidores de tu red: si el `.env` apunta a una base de ahí, usá SQLite o la base PostgreSQL de la
  HMI. `localhost` adentro del contenedor es el contenedor.
- Si un agente programa con un modelo de internet, el código que lee sale de tu red. La pantalla lo avisa.
- Sin Git LFS (desde una carpeta) ni submódulos. Hasta 3 GB o 200.000 archivos.

---

## 21. Voces: idiomas y servicios

Cada agente tiene **una** voz, la misma para todas las personas y en las reuniones. Se elige en **Más → Voz** o en su ficha
(Líder y Dueño). Puede venir de:

| | Dónde corre | Qué hace falta |
|---|---|---|
| **Piper** | en la HMI, sin internet | nada: viene incluido; se bajan más voces del catálogo oficial |
| **Servidor de voz** | donde lo tengas | su dirección. Cualquiera con el formato de OpenAI (`/v1/audio/speech`): Kokoro-FastAPI, LocalAI, openedai-speech… o la cuenta de OpenAI |
| **ElevenLabs** | en internet, pago | la clave de tu cuenta |

La HMI **se conecta** a esos servicios: no los instala ni los configura.

### Sumar un servicio

Más → Voz → *Sumar un servicio* (solo el Dueño).

- **Servidor de voz:** la dirección, por ejemplo `http://192.168.1.30:8880/v1`. Si corre en la misma máquina que la HMI,
  `http://host.docker.internal:PUERTO/v1`. Se prueba con una palabra antes de guardarlo. Las voces se leen solas
  (`/v1/audio/voices`); si el servidor no las informa, se escriben a mano.
- **ElevenLabs:** la clave, con permiso para Text to Speech y para leer las voces. Aparecen las voces de tu cuenta.
  El modelo **Rápido** contesta antes (para charlar); **Mejor calidad** tarda más en empezar.

Las claves quedan en `data/voice-services.json` (solo las lee la HMI) y no se vuelven a mostrar.

### Con qué te escucha

Más → Voz → *Con qué te escucha* (solo el Dueño). De fábrica es el **Whisper de la HMI** (modelo `base`, en CPU, sin internet).
También puede ser un **servidor de transcripción**: cualquiera con el formato de OpenAI (`/v1/audio/transcriptions`), por ejemplo
uno en una máquina con GPU o NPU. Alcanza con la dirección (`http://192.168.1.30:8001/v1`); la clave y el modelo son opcionales.

*Probar* le manda una frase dicha por Piper y muestra qué entendió y cuánto tardó. Solo se guarda si la prueba sale bien, y vale
desde la próxima frase, para todas las personas. Si después el servidor falla, escucha el Whisper de la HMI, aparece un aviso y se
vuelve a intentar al minuto. Se guarda en `data/stt.json`. `HMI_STT_URL` vale mientras no elijas nada en la app.

### Si falla, habla Piper

Si el servicio no responde, se queda sin crédito, rechaza la clave o llega al tope, la frase la dice Piper con la última voz
de Piper que tuvo ese agente. Aparece un aviso, y el motivo queda en Más → Voz. La HMI vuelve a intentar al minuto.

### El gasto

Los servicios pagos cobran por lo que se habla, y una reunión son varios agentes hablando. Cada servicio lleva la cuenta de
caracteres del mes y un **tope**: los que están en internet arrancan en 30.000; los de tu red, sin tope. Es la cuenta de la
HMI, no la del proveedor: lo que uses por fuera no figura.

### Qué sale de tu red

Con Piper o un servidor tuyo, nada. Con ElevenLabs, OpenAI u otro servidor en internet, **el texto que dicen los agentes que
lo usan** se manda a ese servicio. Lo que decís por el micrófono va
aparte: lo escucha el Whisper de la HMI y no sale de ahí, salvo que elijas un servidor de transcripción en internet.

### Límites

- El idioma de la voz no cambia el idioma en que contesta el agente: para que hable inglés, hablale o pedíselo en inglés.
- Algunas voces de Piper (japonés, tailandés y dos en chino) necesitan piezas que la HMI no trae: no aparecen en el catálogo.
- Las instrucciones internas de los agentes están escritas en castellano, pero contestan, se reúnen y escriben informes en el idioma de la instalación.

## 22. Consumo, modelos y cuánto piensa cada agente

### Qué se cuenta

Los modelos miden el texto en **tokens** (pedacitos de palabra). La HMI anota cada llamada con cuatro números:

| | Qué es |
|---|---|
| **Leyó** | texto nuevo que le llegó al modelo: el pedido, los archivos, lo que devolvió cada herramienta |
| **Escribió** | lo que contestó, incluido lo que pensó |
| **Releyó** | lo mismo de antes, que se reenvía en cada paso. El modelo ya lo tiene y cuesta mucho menos: por eso va aparte |
| **Costo** | en dólares, solo con modelos pagos de los que OpenCode sabe el precio |

Sale de tres lugares: la base de OpenCode (las tareas), las sesiones de Hermes (la charla con el agente principal y los
agentes con motor Hermes) y lo que la HMI le pide directo a un modelo (reuniones, borradores, mirar imágenes). Lo último
se cuenta desde esta versión; lo demás, también para atrás, mientras esas bases lo tengan. Un modelo que no informa sus
tokens no se puede contar. Los títulos que OpenCode les pone a sus sesiones no quedan en su base y no se suman.

El historial es propio (`data/usage.db`): queda aunque se borre la tarea o el proyecto.

### Dónde se ve

- **Más → Estadísticas → Consumo:** todo el equipo, por día, agente, proyecto y modelo. 7 días, 30 días o todo.
- **En cada proyecto, pestaña Consumo:** el proyecto entero, de principio a fin, con su balance: tareas, tiempo y modelos.
- **En cada agente, pestaña Consumo.**
- **Por chat:** «¿cuánto gastó tal proyecto?», «¿qué modelo anda mejor?» (`equipo consumo`).

### Comparar modelos

**Más → Estadísticas → Modelos.** De cada modelo: cuántas tareas salieron **bien a la primera**, minutos por tarea, tokens
por tarea terminada, bucles y bloqueos. Conviene mirar primero lo que sale bien a la primera: el que menos gasta no es
necesariamente el que mejor trabaja. Minutos y tokens son la mediana. Lo que pausó o detuvo una persona no cuenta como error.
Con menos de 8 tareas la app avisa que no alcanza para comparar. Si un agente trabaja con distintos niveles de pensamiento,
cada nivel se compara por separado.

### Cuánto piensa

En la ficha del agente → **Ajustes → Cuánto piensa** (Líder y Dueño), o por chat (`equipo esfuerzo AGENTE NIVEL`). Vale
desde su próxima tarea. Solo aparecen los niveles que el modelo acepta, porque pedirle otro puede dar error:

- **llama.cpp:** los que dice la plantilla del modelo.
- **Ollama:** si el modelo piensa, se le puede pedir que no lo haga.
- **Modelos de internet:** los que informa OpenCode.
- **Los demás servidores** (LM Studio, MLX…) no lo informan: piensan como vienen.

Con los servidores de tu red, al elegir un nivel la HMI le hace un pedido mínimo al modelo: si lo rechaza, no se guarda.

*Normal* es no pedirle nada. Si después el agente cambia a un modelo que no tiene el nivel elegido, trabaja en Normal.
Vale para los agentes con OpenCode directo.
