# HMI

**Español** · [English](docs/en/README.md)

Tu propio equipo de agentes de inteligencia artificial, en tu casa o en tu empresa. Le hablás a un agente principal, por texto o con la voz, y él reparte el trabajo entre otros agentes que programan, investigan, escriben, diseñan piezas 3D o dibujan planos. Lo ves todo en vivo desde el teléfono o la compu.

Corre en una máquina tuya y usa los modelos que vos elijas: los de tu red, los de internet o los dos. Es software libre, con licencia MIT.

![La HMI en la compu: el estado del equipo](docs/img/es/tablero.webp)

| En el teléfono | Un proyecto | Planos de una casa |
|---|---|---|
| ![La charla con el agente principal](docs/img/es/tel-charla.webp) | ![La pantalla de un proyecto](docs/img/es/tel-proyecto.webp) | ![Los planos, dentro de la app](docs/img/es/tel-planos.webp) |

## Qué hace

- **Se le habla.** Texto, notas de voz o manos libres. Te contesta con voz y con un robotito que reacciona.
- **Trabaja en equipo.** El agente principal arma un plan, te lo muestra y reparte las tareas. Las que no dependen entre sí van a la vez, hasta donde den tus modelos.
- **También propone.** El equipo se reúne, vota mejoras y sigue trabajando solo. Si le pedís ideas, propone proyectos nuevos: vos elegís cuál, y lo frenás cuando quieras.
- **Comprueba lo que entrega.** Corre los tests, abre la app en un navegador y compara el resultado con lo que pediste. Si algo falla, el agente lo corrige.
- **No se queda parado.** Si un modelo se queda sin cupo o se apaga, la tarea sigue con otro de los tuyos. Si un agente repite lo mismo, lo frena y lo reintenta.
- **Hace más que programas.** Webs y aplicaciones con vista previa, programas de consola en C, Python, Go, Rust, Java o C# con su terminal, informes con fuentes, piezas para imprimir en 3D, y planos de casas en PDF y DXF con su maqueta.
- **Está aislado.** El código de los proyectos corre en contenedores que no ven tu máquina ni tu red.
- **Es para varias personas.** Cada una con su cuenta, su rol, su charla y su idioma (español o inglés).

## Qué hace falta

| | |
|---|---|
| **Una máquina siempre prendida** | Linux o macOS (en Windows, WSL2 con Ubuntu), también virtual. 4 núcleos, 8 GB de memoria y 40 GB de disco. **No necesita placa de video.** |
| **Un modelo de lenguaje** | Uno tuyo, en esa máquina o en otra (llama.cpp, Ollama, LM Studio, MLX…), o uno de internet compatible con la API de OpenAI. Que sepa usar herramientas y tenga 64.000 tokens de contexto o más. |
| **Docker** | Si falta, el instalador lo instala. |

La HMI no trae modelos ni los instala: se conecta al que le digas. Con uno tuyo, una placa de 16 a 24 GB anda bien.

## Instalación

```bash
git clone https://github.com/forkear/hmi-oss.git hmi && cd hmi
./instalar
```

El instalador te pregunta el idioma, la dirección de tu modelo y tu cuenta, y al final te dice qué dirección abrir. La primera vez tarda unos minutos. Se puede correr de nuevo sin perder nada.

El paso a paso, también para una máquina virtual, está en la [guía de uso](GUIA.md#4-instalación). Si preferís que lo haga un agente de IA, dale [INSTALAR-CON-IA.md](INSTALAR-CON-IA.md).

Después, para el día a día:

```bash
./hmictl              # todos los comandos
./hmictl doctor       # revisa todo y dice cómo arreglar lo que falle
./hmictl actualizar   # la versión nueva; tus datos quedan
```

## Documentación

| | |
|---|---|
| [Cómo se usa](GUIA.md) | Instalarla, entrar desde el teléfono, cada pantalla, respaldos y problemas comunes |
| [El equipo de agentes](EQUIPO.md) | Tareas, modelos, proyectos, reuniones, skills y aislamiento |
| [Cómo funciona por dentro](TECNICO.md) | Arquitectura, código, configuración y cómo colaborar |
| [Lo que viene](HOJA-DE-RUTA.md) | La hoja de ruta |
| [Manual en PDF](docs/manual/HMI-manual.pdf) | Las dos primeras guías, para leer sin conexión |

Las guías también están dentro de la app, en **Más → Ayuda y guías**.

## Estado del proyecto

Es una versión **beta** (0.9): se usa todos los días, pero todavía se instaló en pocas máquinas. Si algo falla, contalo con lo que diga `./hmictl doctor`.

Está pensada para tu red. **No la publiques en internet**: para usarla desde afuera, entrá con una VPN. Los agentes se equivocan, y los planos de casas son anteproyectos: para construir hace falta un profesional.

## Licencia

[MIT](LICENSE). Está hecha sobre [Hermes Agent](https://github.com/NousResearch/hermes-agent), [OpenCode](https://github.com/sst/opencode), [Piper](https://github.com/OHF-Voice/piper1-gpl), [Whisper](https://github.com/openai/whisper), [three.js](https://threejs.org) y otros proyectos libres, cada uno con su licencia: la lista completa está en [THIRD-PARTY-LICENSES.md](THIRD-PARTY-LICENSES.md). Piper tiene licencia GPL-3.0; el resto de lo que se instala con la app es permisivo.
