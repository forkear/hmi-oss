# HMI · Plataforma v2 — documento de diseño

> Estado: **borrador para revisar** (18/12/2026). Nada de esto está implementado todavía: es el plan.
> Proyecto open source en su propio repositorio, con historia limpia. Las instalaciones existentes de la versión anterior siguen funcionando sin cambios.

## 0. Resumen

La HMI pasa de ser "la cara de un Hermes personal en una máquina con una 3090" a una **plataforma que cualquiera
instala con un comando**, en cualquier hardware de inferencia, para un **equipo de personas** que trabaja con un
**agente principal compartido (el "CEO")** y sus subagentes.

Decisiones tomadas (ver §12 para las abiertas):

| # | Decisión | Por qué |
|---|---|---|
| D1 | El producto se llama **HMI**. El nombre del agente principal lo define cada instalación; por defecto, **Aurora**. | Open source: cada uno elige el suyo. |
| D2 | **Hermes corre en un contenedor**, versión fija y probada, dentro del stack de la HMI. | Aislado del Hermes personal, reproducible, instalable en cualquier sistema. |
| D3 | La HMI **siempre trae su propio Hermes** y **nunca toca** un Hermes que el usuario ya tenga (no hay opción "conectar el tuyo"). | Nunca pisar el agente personal de nadie, y una sola forma de instalar. |
| D4 | **Un CEO compartido** por instalación: una memoria de equipo; cada persona con su propia charla con él. | Es una software factory: el CEO coordina a todos. |
| D5 | Uso **personal = equipo de una persona**. Un solo producto. | Menos código, mismo diseño. |
| D6 | **Permisos en el sistema, no en el agente**: los comandos se niegan según el rol de quien pidió. | Lección de los bucles: forzar con la herramienta, no con la instrucción. |
| D7 | **Nodos de modelos** con adaptadores (llama.cpp, Ollama, LM Studio, MLX, API compatible OpenAI, nube). | Cualquier hardware; concurrencia según la capacidad real. |
| D8 | **Ningún contenedor del stack (salvo el runner) toca el motor de Docker.** La terminal de los agentes va por SSH a contenedores de trabajo. | Acceso a Docker = administrador de la máquina. |
| D9 | Proyecto nuevo, repositorio propio, historia limpia desde el primer commit; cada etapa, sus commits. | Publicarlo sin arrastrar historia privada. |

## 1. Objetivos y lo que no es

**Objetivos**
- Instalar todo con `./instalar` (Linux, macOS con Docker Desktop, Windows con WSL2) y un `hmi doctor` que diga qué falta.
- Funcionar con cualquier servidor de modelos y aprovechar varios a la vez.
- Varias personas, con roles, proyectos propios y compartidos, sin ver lo que no les corresponde.
- Migrar la instalación actual sin perder nada (respaldo + vuelta atrás).

**No es (por ahora)**
- Un servicio en la nube multi-empresa. Una instalación = un equipo.
- Un chat grupal: cada persona habla con el CEO en su propia charla (decisión previa del dueño).
- Un reemplazo de Hermes: se usa su imagen oficial, no se copia su código.

## 2. Arquitectura del stack

```
                        Internet / red de la casa
                                  │ HTTPS 443
┌─────────────────────────────── stack "hmi" (docker compose) ─────────────────────────────────┐
│                                                                                               │
│  ┌──────────┐   API + CLI    ┌──────────┐                                                     │
│  │   hmi    │◄──────────────►│  hermes  │  (CEO + perfiles de subagentes + kanban)            │
│  │ web/voz  │  volumen        │ gateway  │                                                     │
│  └────┬─────┘  hermes-data    └────┬─────┘                                                     │
│       │ pedidos acotados          │ SSH (terminal de cada agente)                             │
│  ┌────▼─────┐                ┌────▼──────────────────┐        ┌──────────┐                    │
│  │  runner  │──docker API───►│ talleres (1 por agente)│───────►│  proxy   │──► internet HTTP(S)│
│  │ (único con│               │ OpenCode · vistas      │ red     │ (salida) │──► nodos de modelos│
│  │  Docker)  │               │ previas · postgres     │ interna └──────────┘                    │
│  └──────────┘                └────────────────────────┘                                        │
│  volúmenes: hermes-data · hmi-data · proyectos · opencode · pgdata                            │
└───────────────────────────────────────────────────────────────────────────────────────────────┘
        Fuera del stack:  nodos de modelos (GPU, Mac, nube) · opcional: Whisper, visión, embeddings
```

| Servicio | Imagen | Hace | Acceso |
|---|---|---|---|
| **hmi** | `hmi` (base: imagen de Hermes fijada + capa HMI) | web, WebSocket, voz (Piper), equipo, reuniones, métricas | puerto 443; volúmenes `hmi-data` y `hermes-data`; habla con el runner por socket |
| **hermes** | la misma imagen, comando `gateway` | el CEO, los perfiles, el kanban y su despachador, Telegram si se configura | API solo en la red interna, con clave; terminal por SSH |
| **runner** | `hmi-runner` (chico) | crea y destruye talleres, corre OpenCode y las vistas previas, levanta postgres | **el único** con el socket de Docker; API con lista cerrada de pedidos |
| **talleres** | `hmi-taller` | terminal de cada agente (sshd), OpenCode, tests, vistas previas | red interna sin salida propia; solo carpetas de proyectos |
| **proxy** | squid | única salida: HTTP/HTTPS a internet y a los nodos de modelos | — |
| **postgres** | oficial, opcional | una base por proyecto | red interna |

Por qué **la HMI usa la misma imagen que Hermes**: la HMI ejecuta la CLI de Hermes (crear tareas, perfiles, sacar de
"por definir", medir herramientas) y lee sus bases SQLite. Con la misma versión de Hermes adentro, eso funciona igual
que hoy en la máquina (dos procesos sobre el mismo `HERMES_HOME`, SQLite en modo WAL), sin `docker exec` ni socket.

## 3. Hermes en contenedor

- **Versión fija**: el stack declara la versión de Hermes probada (tag o commit). `hmi doctor` avisa si no coincide.
  Las partes internas que usa la HMI (kanban, esquemas de herramientas, regla de compactación) se cubren con tests de
  contrato que corren contra esa versión.
- **Datos**: volumen `hermes-data` (= `HERMES_HOME`). Respaldo = copia del volumen.
- **API**: solo en la red interna del stack, con clave generada por el instalador.
- **Terminal de los agentes**: backend `ssh` de Hermes → un taller por subagente (contenedor persistente con sshd,
  clave por agente, solo sus carpetas). Reemplaza al backend `docker` actual, que necesita el motor de Docker.
- **Un Hermes que ya tenga el usuario no se toca** (D3): el stack usa solo su volumen `hermes-data`. Toda llamada a la
  CLI de Hermes pasa `HERMES_HOME` explícito, para que nunca caiga en el Hermes por defecto de la máquina.

## 4. Usuarios, roles y el CEO compartido

### Cuentas
- Usuarios con nombre, contraseña (hash) y rol; sesiones por usuario (hoy hay una sola contraseña).
- El instalador crea al **Dueño**. El Dueño invita a los demás (enlace de alta de un solo uso).

### Roles y permisos

| Acción | Dueño | Líder | Desarrollador | Observador |
|---|:-:|:-:|:-:|:-:|
| Charlar con el CEO (su propia charla) | ✓ | ✓ | ✓ | ✓ |
| Ver proyectos donde está | ✓ | ✓ | ✓ | ✓ |
| Pedir tareas, comentar, desbloquear en sus proyectos | ✓ | ✓ | ✓ | — |
| Crear proyectos | ✓ | ✓ | ✓ (propios) | — |
| Rumbo, reuniones, aprobar propuestas de sus proyectos | ✓ | ✓ | dueño del proyecto | — |
| Sumar o sacar personas y agentes de un proyecto | ✓ | ✓ | dueño del proyecto | — |
| Alta y baja de agentes, poderes, memoria de trabajo, nodos | ✓ | — | — | — |
| Terminal, memoria del CEO, sistema, usuarios | ✓ | — | — | — |

- **Proyectos con dueño y miembros humanos** (además del equipo de agentes): un proyecto es visible solo para sus
  miembros; el Dueño ve todos.
- **Cumplimiento en el servidor**: cada mensaje del WebSocket y cada comando `equipo` se valida contra el rol de quien
  pidió. Cuando el CEO actúa por un pedido de alguien, el turno lleva la identidad de esa persona (token por turno en
  el entorno de la CLI): si el CEO intenta algo que esa persona no puede, el comando se niega, diga lo que diga el
  modelo.
- **Registro**: quién aprobó, creó, borró o cambió qué (auditoría simple).

### El CEO compartido
- Una sola memoria (la del equipo) y **una charla por persona**. Cada mensaje llega con quién habla:
  `[Habla Juan · desarrollador]`. El CEO responde según el rol y atribuye decisiones.
- Guía en su personalidad: la memoria es del equipo; no guarda datos personales de nadie.
- El nombre por defecto del CEO es **Aurora**; el Dueño lo cambia charlando o en los ajustes.

### Turnos concurrentes
- Hoy la HMI atiende **un turno de charla a la vez** para todos (`hub.turn`). Pasa a **un turno por persona**.
- Prioridades de uso del modelo: charlas de personas > reuniones > subagentes > revisiones previas.

## 5. Nodos de modelos

- **Registro de nodos** (Más → Nodos): dirección, tipo, modelos, contexto por sesión, sesiones, estado, latencia.
- **Adaptadores**, todos con la misma interfaz:

  | Adaptador | Contexto | Sesiones | Contar tokens | Salud |
  |---|---|---|---|---|
  | llama.cpp | `/props` → `n_ctx` | `/slots` | `/tokenize` | `/health` |
  | Ollama | `/api/show` (num_ctx) | config `OLLAMA_NUM_PARALLEL` (declarada) | estimado | `/api/tags` |
  | LM Studio | `/api/v0/models` (loaded ctx) | declarada | estimado | `/v1/models` |
  | MLX / oMLX | según su API; si no, declarado | declarada | estimado | `/v1/models` |
  | Compatible OpenAI / nube | declarado o del catálogo | sin límite práctico (tope de gasto) | estimado | `/v1/models` |

  Lo que un servidor no informa se **declara** al sumar el nodo.
- **La memoria de trabajo se guarda por nodo + modelo** (hoy por nombre de modelo: dos nodos con el mismo modelo se
  pisarían).
- **Asignación**: el CEO, cada subagente, OpenCode y las reuniones eligen nodo (o "el que tenga lugar").
- **Capacidad = suma de sesiones libres**. El despachador de Hermes tiene un solo límite global
  (`max_in_progress`): la HMI lo ajusta a las sesiones disponibles para agentes y evita que dos agentes caigan en un
  nodo sin lugar (verificar cómo reparte Hermes con varios en paralelo).
- **Estadísticas por nodo**: tiempo, bucles y resultado por hardware.
- **Los servidores de modelos son del usuario (límite del proyecto).** La HMI **no instala, no configura ni
  administra** llama.cpp, Ollama, LM Studio, MLX ni ningún otro: cada uno los levanta por su cuenta (en la misma
  máquina, en otra de la casa, en un servidor de la empresa o en la nube). La HMI solo se conecta por la **API
  estándar compatible con OpenAI**: una dirección (`http://IP:puerto/v1`) y, si hace falta, una clave. Los
  adaptadores solo **leen** lo que el servidor informa (contexto, sesiones); nunca le cambian nada.

## 6. Red y seguridad

- Redes: `hmi-front` (solo `hmi` expuesto, 443), `hmi-interna` (hmi ↔ hermes ↔ runner), `hmi-talleres` (interna, sin
  salida) + `proxy` con salida.
- El proxy deja salir HTTP/HTTPS a internet y a los **nodos registrados** (se actualiza solo al sumar un nodo).
- **Linux**: sigue haciendo falta la regla de firewall (los contenedores ven la máquina por la IP del puente). El
  instalador la ofrece y la explica; pide `sudo` una vez.
- **macOS**: el instalador usa el motor de contenedores que ya haya (Docker Desktop, OrbStack, Colima, Podman,
  Rancher Desktop); si no hay ninguno, instala **Colima** (MIT) con Homebrew, con permiso. **Linux**: Docker Engine
  con el gestor de la distribución (apt, dnf, pacman).
- **macOS / Windows**: los contenedores corren en una máquina virtual; `host.docker.internal` llega a
  la máquina. Las redes internas sin salida + el proxy lo cubren; `hmi doctor` lo verifica desde un taller.
- Lo que ya existe y se mantiene: contenedores sin privilegios y con límites, git sin hooks, secretos tapados en
  pantalla, skills privadas apagadas en los subagentes, vistas previas en direcciones propias.

## 7. Instalación

```
./instalar
  1. detecta sistema, memoria, GPU / Apple Silicon, Docker
  2. Hermes: siempre uno propio, en el stack (si la máquina ya tiene uno, no se toca)
  3. servidor de modelos: pide la dirección (http://IP:puerto/v1) y la clave si hace falta, y la prueba;
     no instala ni configura ningún servidor de modelos (eso es del usuario)
  4. crea el usuario Dueño, certificados y claves
  5. docker compose up, instala las skills, configura el CEO
  6. hmi doctor
```
- `hmi doctor`: versión de Hermes, nodos alcanzables, contexto real, aislamiento verificado desde un taller, firewall,
  certificados, espacio en disco. Se puede correr cuando algo deja de andar.
- `INSTALAR-CON-IA.md` se reescribe para que un agente siga exactamente este instalador.

## 8. Nombres

Todo lo técnico se llama `hmi-*`: imágenes, contenedores, redes, volúmenes, servicios, carpeta de estado.
En textos, documentos y el PDF: "HMI" o el nombre que tenga el agente principal (`mainName()`).

## 9. Venir desde la versión anterior

La versión anterior (HMI sobre el Hermes de la máquina) **no se migra en el lugar**: sigue
funcionando tal cual. Para pasar a esta versión hay un **importador opcional** que copia (nunca mueve) al stack nuevo:
los perfiles de los subagentes con su memoria, nivel y mérito, los proyectos con su git, tableros y estadísticas. El
Hermes viejo, con su agente personal, queda intacto. Antes de importar se hace un respaldo.

## 10. Cómo se trabaja sin tocar producción

- Repositorio propio (este). Las instalaciones de la versión anterior no se tocan.
- El stack de prueba usa **otro nombre de proyecto de Compose, otros puertos y sus propios volúmenes**. Nunca monta
  `~/.hermes` ni `~/equipo`. Su CEO es un Hermes nuevo y descartable.
- Lección del 14/12 (una copia de prueba que leyó el tablero real e hizo un commit en un proyecto real): ninguna
  instancia de prueba apunta al Hermes ni a los proyectos de producción.

## 11. Etapas

| Etapa | Qué | Se verifica con |
|---|---|---|
| 1 | Base pública limpia: sin nombres ni datos de una instalación; el agente por defecto se llama Aurora | tests + búsqueda de datos personales sin resultados |
| 2 | `HERMES_HOME` explícito en toda llamada a Hermes; configuración por variables | tests con un Hermes de prueba aparte |
| 3 | Nodos y adaptadores; memoria de trabajo por nodo + modelo | contra tus dos 3090 y, cuando esté, oMLX |
| 4 | Stack en contenedores: imagen `hmi` sobre la de Hermes, runner, talleres por SSH | stack de prueba aislado de punta a punta |
| 5 | Usuarios, roles, permisos en el servidor, turnos por persona, CEO compartido | tests de permisos + dos usuarios de prueba |
| 6 | Instalador + `hmi doctor` | instalación de cero en una máquina virtual y en la MacBook |
| 7 | Importador opcional desde la versión anterior (copia, con respaldo) | importar una copia de una instalación real en un stack de prueba |
| 8 | Documentación por plataforma y el PDF actualizado | — |

## 12. Preguntas abiertas

1. Al importar desde la versión anterior, ¿los subagentes pasan con su historia (nivel, mérito, memoria)? *Propuesta: sí, copiados.*
2. ¿El CEO se conecta a Telegram u otras mensajerías? *Propuesta: opcional, configurable desde el instalador.*
3. ¿Límites especiales para cuentas de chicos (horarios, herramientas)? *Propuesta: rol Observador o Desarrollador
   con proyectos propios; límites, más adelante.*
4. Windows: ¿se soporta desde el inicio (WSL2) o después? *Propuesta: después de Linux y macOS.*
