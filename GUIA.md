# Cómo se usa la HMI

Desde instalarla hasta usarla todos los días. En los ejemplos, `192.168.1.50` es la máquina de la HMI y `192.168.1.20` la que corre el modelo: cambialas por las tuyas.

## Índice

1. [Qué es](#1-qué-es)
2. [Qué hace falta](#2-qué-hace-falta)
3. [El modelo](#3-el-modelo)
4. [Instalación](#4-instalación)
5. [En una máquina virtual](#5-en-una-máquina-virtual)
6. [Cuentas y roles](#6-cuentas-y-roles)
7. [Direcciones y certificado](#7-direcciones-y-certificado)
8. [En el teléfono](#8-en-el-teléfono)
9. [Los primeros pasos](#9-los-primeros-pasos)
10. [Pantalla por pantalla](#10-pantalla-por-pantalla)
11. [El día a día](#11-el-día-a-día)
12. [Actualizar, respaldar y volver atrás](#12-actualizar-respaldar-y-volver-atrás)
13. [Seguridad y privacidad](#13-seguridad-y-privacidad)
14. [Problemas comunes](#14-problemas-comunes)

---

## 1. Qué es

Una app web para trabajar con un equipo de agentes de IA. Hablás con uno, el **agente principal** (Aurora, si no le ponés otro nombre). Él entiende lo que querés, arma un plan, te lo muestra y reparte las tareas entre los demás agentes. Vos mirás cómo va, decidís lo importante y recibís el resultado.

Hay tres partes:

- **La HMI**: la app y los programas que la acompañan, en una máquina tuya.
- **El modelo**: el programa que piensa. Lo elegís vos y puede estar en otra máquina o en internet.
- **Tus dispositivos**: el teléfono, la tableta o la compu desde donde la usás.

---

## 2. Qué hace falta

| | Mínimo | Comentario |
|---|---|---|
| Sistema | Linux (Debian, Ubuntu, Fedora, Arch) o macOS | En Windows, WSL2 con Ubuntu. Puede ser una máquina virtual. |
| Procesador y memoria | 4 núcleos y 8 GB | Alcanza para la app, la voz y un par de agentes trabajando. No usa placa de video. |
| Disco | 40 GB libres | Unos 10 GB son de la instalación. El resto es para tus proyectos y las actualizaciones. |
| Modelo | uno compatible con la API de OpenAI | Ver [la sección que sigue](#3-el-modelo). |
| Teléfono | iPhone con iOS 16.4 o más, o Android con Chrome | Opcional: también anda en cualquier navegador de escritorio. |

---

## 3. El modelo

La HMI no trae modelos ni los instala: le das la dirección de uno que ya funcione. Sirve cualquiera de estos caminos:

| | A favor | En contra |
|---|---|---|
| **En tu red** (llama.cpp, Ollama, LM Studio, MLX) | nada sale de tu casa y no se paga por uso | hace falta una placa de video de 16 a 24 GB, o una Mac con Apple Silicon y bastante memoria |
| **En internet** (OpenRouter, DeepSeek, OpenAI, Anthropic y otros) | no hace falta equipo | se paga por uso, y lo que lee el agente sale de tu red |
| **Los dos** | cada agente usa el que le asignes | |

Que el modelo **sepa usar herramientas** (*tool calling*) y tenga **64.000 tokens de contexto o más**. Con menos, los agentes se pierden en las tareas largas. Si tu servidor puede atender dos pedidos a la vez (en llama.cpp, `-np 2`), la charla no espera detrás de una tarea.

Antes de instalar, comprobá que responda:

```bash
curl http://192.168.1.20:8080/v1/models
```

Dos cosas que suelen fallar:

- **El servidor escucha solo en su propia máquina.** Arrancalo para que escuche en la red (`--host 0.0.0.0`; en Ollama, la variable `OLLAMA_HOST=0.0.0.0`).
- **El modelo está en la misma máquina que la HMI.** Entonces su dirección es `http://host.docker.internal:PUERTO/v1`, no `localhost`.

---

## 4. Instalación

```bash
git clone https://github.com/forkear/hmi-oss.git hmi && cd hmi
./instalar
```

El instalador muestra cada comando que necesita permisos y te pregunta antes de correrlo. Hace esto:

1. **Docker.** Si falta, lo instala. En Linux puede pedirte cerrar la sesión, volver a entrar y correr `./instalar` otra vez. En una Mac usa el que tengas o instala Colima.
2. **Las imágenes.** La primera vez baja y arma todo: tarda unos minutos.
3. **Tus datos.** Cómo se llama el agente principal, la dirección del modelo (la prueba ahí mismo), por qué nombres o IP vas a entrar, y tu usuario y contraseña de Dueño.
4. **El arranque.** En Linux ofrece dos cosas con `sudo`: una regla de firewall para que los agentes no vean los programas de tu máquina, y un servicio chico para poder actualizar desde la app. Conviene aceptar las dos.
5. **La revisión.** Corre `./hmictl doctor` y te dice qué dirección abrir.

Todo lo tuyo queda en una carpeta, `~/hmi`: las charlas, los proyectos, las cuentas y los certificados. Correr `./instalar` de nuevo no la borra.

Otras formas de instalarla: `./install` (en inglés), `./instalar --carpeta DIR --puerto N`, o sin preguntas con un archivo de respuestas ([INSTALAR-CON-IA.md](INSTALAR-CON-IA.md)).

---

## 5. En una máquina virtual

Es una buena forma de probarla: no toca tu sistema y se borra entera si no te convence. Sirve VirtualBox, VMware, Proxmox, KVM, UTM u otro.

1. **Creá la máquina** con Debian o Ubuntu Server de 64 bits, 4 procesadores, 8 GB de memoria y 40 GB de disco.
2. **Poné la red en modo puente** (*bridge*, *adaptador puente*). Es lo más importante: así tiene una IP de tu red y el teléfono puede entrar. Con NAT, que es lo que viene elegido en VirtualBox y KVM, solo entra la compu donde corre.
3. **Dale una IP fija.** Alcanza con una reserva en el router. El certificado vale para la IP con la que instalaste.
4. **Entrá a la máquina** e instalá:

   ```bash
   sudo apt update && sudo apt install -y git curl
   git clone https://github.com/forkear/hmi-oss.git hmi && cd hmi
   ./instalar
   ```

5. **El modelo va afuera de la máquina virtual**, porque adentro casi nunca se puede usar la placa de video. Si corre en la compu anfitriona, dale a la HMI la IP de esa compu en tu red (`http://192.168.1.20:8080/v1`), y que el servidor escuche en la red.
6. **Abrí** `https://IP-DE-LA-MÁQUINA:8443` desde otro dispositivo.

Sacale una instantánea (*snapshot*) recién instalada: si algo sale mal, volvés a ese punto.

En un contenedor LXC de Proxmox puede andar con *nesting* activado, pero no está probado. Usá una máquina virtual.

---

## 6. Cuentas y roles

El Dueño suma personas en **Más → Cuentas y permisos**. Cada una tiene su usuario, su charla y un rol:

| Rol | Puede |
|---|---|
| **Dueño** | todo: modelos, agentes, cuentas, skills y el sistema |
| **Líder** | crear proyectos, decidir su rumbo, hacer reuniones, aprobar y asignar tareas |
| **Desarrollador** | hablar con el agente principal, comentar tareas y pedir cambios |
| **Observador** | solo mirar |

Los permisos los controla la app en cada pedido, no el agente: convencer al agente no sirve para saltearlos.

- **El idioma** lo elige cada persona en Cuentas y permisos → *Mi cuenta*. El agente principal le contesta en ese idioma. Las tareas, las reuniones y los informes, que son de todos, salen en el idioma de la instalación.
- **Lo que el agente recuerda de vos** (cómo te gusta que te hable, a qué te dedicás) lo ves y lo borrás en el mismo lugar. Cuando anota algo, te avisa y lo podés olvidar en ese momento. Nunca lo usa con otra persona.
- **Cambiar tu contraseña** cierra tus otras sesiones. **Dar de baja** a alguien borra sus claves y sus notas.
- **Quién escribe comandos** en la terminal de los proyectos lo elige el Dueño ahí mismo: desde los Desarrolladores hasta nadie. Los demás igual ejecutan los programas y les contestan.

**El doble factor** es opcional y conviene activarlo, sobre todo en la cuenta del Dueño: además de la contraseña, para entrar pide un código de 6 números que solo está en tu teléfono. Se activa en Cuentas y permisos → *Doble factor*.

1. Instalá en el teléfono una app de códigos, como Google Authenticator.
2. **En la computadora**, leé el QR con esa app. **En el propio teléfono** no hace falta: tocá *Agregar a mi app de códigos*. Si no se abre nada, copiá la clave y pegala en la app.
3. Escribí el código que muestra y guardá los 8 códigos de respaldo **fuera de ese teléfono**: si lo perdés, entrás con uno de esos. Cada uno sirve una vez.

Si alguien perdió el teléfono y no tiene los códigos, se resuelve en la máquina, sin frenar a los agentes:

```bash
./hmictl doble-factor                  # quién lo tiene
./hmictl doble-factor quitar USUARIO   # entra solo con su contraseña
./hmictl doble-factor pedir USUARIO    # la próxima vez que entre, asocia su teléfono
```

Los dos últimos cierran las sesiones que tenga abiertas.

---

## 7. Direcciones y certificado

No hace falta un dominio. Recién instalada se entra por la IP de la máquina:

| | Por IP (como viene) | Con tu dominio (opcional) |
|---|---|---|
| La app | `https://192.168.1.50:8443` | `https://hmi.casa.lan` |
| La vista previa de un proyecto | `https://192.168.1.50:8450` a `8469` | `https://p-tienda.casa.lan` |

Si la máquina tiene firewall, abrí esos puertos para tu red.

**El certificado.** El navegador solo deja usar el micrófono y la cámara en una conexión segura, así que la HMI crea su propio certificado. La primera vez el navegador avisa que no lo conoce: se instala una vez en cada dispositivo desde `https://192.168.1.50:8443/ca.html`, que explica cómo. Solo vale para direcciones de redes locales.

**Si cambia la IP**, rehacé el certificado con la nueva. Los dispositivos no necesitan nada:

```bash
docker exec hmi-app python -c 'import os, pathlib; from hmi.stack_init import certs; certs(pathlib.Path(os.environ["HMI_HOME"]), ["192.168.1.60"])'
./hmictl reiniciar hmi
```

**Desde afuera de tu casa**, entrá con una VPN a tu red (WireGuard, Tailscale u otra). No abras los puertos en el router.

### Con nginx y tu dominio

Si ya tenés nginx y un certificado que cubra el dominio, por ejemplo `*.casa.lan`:

```bash
sudo deploy/instalar-nginx.sh --dominio hmi.casa.lan \
     --cert /ruta/certificado.crt --key /ruta/clave.key --vistas casa.lan
./hmictl arrancar
```

El script prueba la configuración antes de aplicarla: si falla, no toca nada. Tu DNS tiene que apuntar `*.casa.lan` a la máquina (en dnsmasq, `address=/casa.lan/192.168.1.50`). Muchos routers hogareños no permiten comodines: en ese caso quedate con la IP, que funciona todo igual.

---

## 8. En el teléfono

Se instala como una app más, con su ícono:

**iPhone** (con Safari)

1. Abrí `https://192.168.1.50:8443/ca.html`, bajá el certificado e instalalo en Ajustes → General → VPN y gestión de dispositivos.
2. Activalo en Ajustes → General → Información → **Ajustes de confianza de certificados**. Sin este paso no andan el micrófono ni la app.
3. Entrá a la HMI y tocá Compartir → **Agregar a pantalla de inicio**.

**Android** (con Chrome)

1. Bajá el certificado de `/ca.html` e instalalo en Ajustes → Seguridad → Credenciales → Certificado de CA.
2. Entrá a la HMI y elegí **Instalar app** en el menú de Chrome.

Para recibir avisos con la app cerrada: **Más → Avisos**. En iPhone solo funciona con la app instalada en la pantalla de inicio.

---

## 9. Los primeros pasos

1. **Saludá.** Si el agente contesta, el modelo está bien conectado. Si no, mirá [Problemas comunes](#14-problemas-comunes).
2. **Probá el modelo** en **Más → Modelos → Probar**. Comprueba si contesta, a qué velocidad y si sabe usar herramientas.
3. **Sumá agentes** en **Equipo**, o pedíselo: «sumá un desarrollador que se llame Nova». Con uno que programe alcanza para empezar.
4. **Pedí algo chico y concreto**: «haceme una página con un reloj y un botón para cambiar el color de fondo». El agente crea el proyecto, te muestra el plan y espera tu visto bueno.
5. **Mirá cómo trabaja** en **Estado**, y el resultado en **Proyectos → Vista previa**.

Cuanto más concreto el pedido, mejor sale. Decí también qué no querés y cuándo lo das por terminado.

---

## 10. Pantalla por pantalla

![La charla con el agente principal](docs/img/es/tel-charla.webp)

### Charla

- **Escribir**: Enter baja de renglón y el botón envía (con teclado, Ctrl o ⌘ + Enter). Lo que no enviaste queda guardado.
- **Hablar**: una nota de voz, o el modo **conversación**, manos libres: hablás, te contesta y vuelve a escuchar. Si lo interrumpís, se calla.
- **Mostrar**: una foto de la cámara o de la galería. Un modelo que ve la describe y la imagen no se guarda.
- **Terminal**: lo que hace el agente mientras contesta. Las claves se tapan.
- **Conversaciones**: buscar, renombrar, borrar o *Resumir y seguir*, que abre una nueva con lo importante de la anterior.
- **El aspecto** se elige en Más → el agente: el robotito, o cuatro estilos simples que gastan menos batería.

### Proyectos

![La pantalla de un proyecto](docs/img/es/tel-proyecto.webp)

Cada proyecto es una carpeta con su historial de cambios. Para crear uno, tocá **Nuevo proyecto** y contá qué querés, hablando o escribiendo: la HMI propone el nombre, el tipo, quiénes trabajan y las prioridades. Lo revisás y lo creás. Con **Crear y empezar** también se arman las primeras tareas, para que las revises. Podés completarlo a mano, y si tenés muchos, arriba hay un buscador.

El tipo define qué entrega:

| Tipo | Qué entrega |
|---|---|
| **Web estática, Flask, Django, FastAPI** | una web o una aplicación, con vista previa |
| **Programa de consola** | un programa, un comando o un script, para ejecutarlo en una terminal dentro de la app |
| **Investigación y documentos** | informes con sus fuentes |
| **Piezas 3D y planos (CAD)** | piezas en STL para imprimir, medidas, y planos en SVG y DXF |
| **Planos de casas** | láminas en PDF, DXF con cotas y la maqueta en 3D |

Desde el proyecto se ven los archivos, los PDF y los modelos 3D sin salir de la app. Se puede bajar todo en un ZIP, pedir una reunión del equipo, repasar las anteriores, subirlo a un repositorio Git o cambiarle el tipo. Con el lápiz de arriba le cambiás el nombre. También se puede [importar uno que ya existe](EQUIPO.md#7-importar-un-proyecto-que-ya-existe).

**¿No sabés qué hacer?** En **¿Qué hacemos ahora?**, arriba de la lista, el equipo te propone proyectos nuevos. Si aprobás uno, lo arma y sigue solo hasta terminarlo: [cómo funciona](EQUIPO.md#que-el-equipo-proponga-proyectos).

**Para un programa** alcanza con decir qué hace y, si te importa, en qué lenguaje: «un ordenamiento por burbuja en C que muestre cada paso», «mi propio grep en Rust», «un script de Bash que diga el clima».

![Un programa en C, en la terminal de la app](docs/img/es/tel-consola.webp)

- **Ejecutar** lo compila y lo corre. Al lado le agregás opciones; si te pregunta algo, contestás abajo. Los ejemplos que deja el equipo se prueban con un toque.
- **Si falla**, *Pedir que lo arreglen* arma la tarea con el error. Antes de entregarlo, la HMI lo compila y corre esos ejemplos.
- **Abrir la terminal** te deja escribir comandos en la carpeta del proyecto. En el teléfono, tocala para usarla a pantalla completa. Al salir se cierra y la próxima empieza limpia, salvo que haya un programa andando. Lo que guardes en la carpeta del proyecto queda.
- **Lenguajes**: C, C++, Python, JavaScript, Bash, PHP, Ruby, Perl y Lua ya vienen. Go, Rust, Java y C# (.NET) se descargan la primera vez que un proyecto los usa: ves cuánto falta, y los agentes arrancan cuando está listo.
- **Corre aislado**, en un contenedor que solo ve la carpeta de ese proyecto. Sale a internet por http y https, y no llega a tu red. No sirve para programas con ventanas.

**Para una casa** alcanza con decir los ambientes y lo que sepas: «una casa de playa de dos plantas, tres dormitorios, el principal con baño en suite, y el living mirando al mar». La HMI ubica los ambientes, las puertas, las ventanas y la escalera, y controla que las medidas cierren. Es un anteproyecto para charlar con un profesional, no un plano para construir.

![Los planos de una casa](docs/img/es/tel-planos.webp)

### Tareas

La cola de trabajo: qué se está haciendo, qué espera, cuánto le falta más o menos y qué necesita que decidas. Las que están en curso se agrupan por proyecto.

Para sumar una, tocá **Nueva tarea** y contala, hablando o escribiendo: se separa en partes y cada una se le encarga a quien corresponde del equipo del proyecto. Lo revisás antes de asignarla.

En cada tarea ves el pedido, los pasos, el resultado y cómo se comprobó. Podés comentar, pedir cambios, pausarla, pasársela a otro agente o frenarla.

### Equipo

Tiene tres pestañas:

- **Organigrama**: el agente principal arriba y los demás agrupados por rol, por modelo o por proyecto. Cada uno con el ícono de su rol, su modelo y en qué anda.
- **Rendimiento**: tareas terminadas por día y la comparación entre agentes: cuántas hicieron, cuántas salieron bien a la primera, cuánto tardan y cuánto se traban.
- **Consejos**: lo que conviene mirar, como un agente que no trabaja hace mucho o un modelo que no responde. No cambia nada solo.

Al tocar un agente ves en qué anda, sus ajustes y su **Seguimiento**: cuándo cambió de modelo y por qué. Cómo trabajan está en [El equipo de agentes](EQUIPO.md).

### Estado

Todo el sistema, en vivo. Se elige cómo verlo en **Más → Cómo se ve Estado**: una animación simple, una espacial o un **tablero** con números y gráficos.

![El tablero de Estado](docs/img/es/tablero.webp)

### Más

| | |
|---|---|
| **El agente principal** | su nombre, aspecto, voz, modelo y memoria |
| **Modelos** | tus servidores, los gratis y tus cuentas; probarlos y elegir el contexto |
| **Skills** | lo que saben hacer los agentes; verlas, prenderlas y sumar las tuyas |
| **Voz** | la voz de cada agente y cómo te escuchan |
| **Avisos** | cuándo enterarte de las tareas |
| **Cuentas y permisos** | quién entra, tu idioma, tu contraseña, el doble factor, quién usa la terminal y las claves para otros asistentes |
| **Sistema** | si todo funciona, temperatura, espacio en disco, versiones y tareas programadas |
| **Fondo** y **Vidrio** | la imagen de atrás (Tron, Código, Ciudad o ninguna) y cuánto se transparentan los paneles, en cada dispositivo. En Automático, si el teléfono anda lento pasa solo al vidrio simple |
| **Estadísticas** | cuánto gasta cada agente y qué modelo resuelve mejor |
| **Ayuda y guías** | estas guías, con buscador |

---

## 11. El día a día

En la máquina de la HMI, dentro de la carpeta que clonaste:

Los comandos también tienen su nombre en inglés (`./hmictl update` es lo mismo que `./hmictl actualizar`):

```bash
./hmictl                   # los comandos y cómo está
./hmictl estado            # qué está corriendo
./hmictl doctor            # revisa todo y dice cómo arreglarlo
./hmictl logs hmi          # los mensajes (hmi, hermes, guard, proxy, postgres)
./hmictl reiniciar         # todo, o un servicio: ./hmictl reiniciar hermes
./hmictl parar             # y ./hmictl arrancar
./hmictl doble-factor      # quién lo tiene, y quitarlo si alguien perdió el teléfono
./hmictl limpiar           # borra las imágenes viejas (con --cache, también lo que Docker guardó para armar)
```

- **Reiniciar corta lo que se esté haciendo.** Mirá antes que no haya tareas trabajando.
- **El espacio en disco** se libera también desde la app, en **Más → Sistema → Liberar espacio**. Nunca toca proyectos, charlas ni respaldos.

---

## 12. Actualizar, respaldar y volver atrás

**La HMI.** Nada se actualiza solo. Desde la app, en **Más → Sistema → Versiones**, o con:

```bash
./hmictl actualizar
```

Antes hace un respaldo rápido de lo que una versión nueva podría romper: las charlas, las cuentas y la configuración. Se guardan los tres últimos.

**Respaldos completos**, con tus proyectos:

```bash
./hmictl respaldar         # hace uno
./hmictl respaldos         # los que hay
./hmictl restaurar NOMBRE  # vuelve a uno
```

Quedan en `~/hmi-respaldos`, y los que hacés vos no se borran solos. Copialos cada tanto a **otro disco**: tienen claves, así que guardalos en un lugar seguro.

**OpenCode**, el programa con el que trabajan los agentes, se actualiza con un botón en la misma pantalla. Se prueba antes de usarlo y se puede volver al anterior.

**Hermes**, el programa del agente principal, se cambia desde la máquina:

```bash
./hmictl actualizar hermes
./hmictl volver hermes     # la versión anterior, con los datos de ese momento
```

La versión nueva se prueba con una copia de tus datos antes de cambiar nada. Volver a la anterior pierde las charlas y las tareas posteriores al cambio; tus proyectos no se tocan.

---

## 13. Seguridad y privacidad

**Qué sale de tu red.** Con un modelo tuyo y las voces incluidas, nada de lo que hablás. Sale lo que vos elijas:

- Con un **modelo de internet**, lo que lee y escribe el agente que lo usa. La app lo indica en cada agente.
- Con un **servicio de voz de internet**, el texto que dice.
- Cuando un agente **busca en la web**, lo que busca.
- Para **buscar versiones nuevas y descargar voces**, pedidos comunes, sin datos tuyos.

La HMI no manda estadísticas de uso ni tiene cuentas en ningún lado.

**Cómo está protegida:**

- El código de los proyectos corre en contenedores sin permisos especiales, que no ven tu máquina ni tu red. Detalles en [El entorno aislado](EQUIPO.md#12-el-entorno-aislado).
- Las contraseñas se guardan cifradas de forma que no se pueden recuperar, y los intentos fallidos se frenan.
- Cada persona puede sumar [el doble factor](#6-cuentas-y-roles): con su contraseña sola, nadie entra a su cuenta.
- Los comandos riesgosos del agente principal piden permiso.
- Las imágenes de internet que aparezcan en la charla se abren solo si las tocás.

**Qué tenés que cuidar vos:**

- No publiques la HMI en internet: usá una VPN.
- Activá el doble factor, al menos en las cuentas de Dueño.
- En las cuentas de modelos de internet, poné un límite de gasto. Los agentes usan esa clave para trabajar.
- Antes de prender una skill de otra persona, leela. La app marca señales de peligro, pero no encontrar ninguna no garantiza que sea segura.

---

## 14. Problemas comunes

Empezá siempre por `./hmictl doctor`: revisa todo y dice cómo arreglar lo que falle.

| Qué pasa | Qué hacer |
|---|---|
| La página no abre | `./hmictl estado`. Si está en marcha, revisá la IP, el firewall y que en una máquina virtual la red esté en modo puente. |
| «La conexión no es privada» | Falta instalar el certificado en ese dispositivo ([sección 7](#7-direcciones-y-certificado)). |
| El micrófono o la cámara no piden permiso | Lo mismo: falta el certificado. En iPhone, falta activarlo en los ajustes de confianza. |
| El agente no contesta | Probá el modelo en Más → Modelos. Lo más común: el servidor está apagado o escucha solo en su máquina ([sección 3](#3-el-modelo)). |
| Contesta muy lento | Más → Modelos → Probar muestra la velocidad. Un modelo que no entra entero en la placa de video es varias veces más lento. |
| No se escucha la voz | Tocá la pantalla una vez: el navegador no deja sonar nada antes. Mirá que la voz esté prendida arriba. La primera voz se descarga sola al instalar y necesita internet. |
| Una tarea quedó bloqueada | Abrila: dice el motivo. Si preguntó algo, contestale y tocá **Desbloquear**. |
| Un agente trabaja con otro modelo | El suyo dejó de responder y siguió con otro. El motivo está en Equipo → el agente → Seguimiento. |
| Los agentes repiten lo mismo o se pierden | El modelo es chico para la tarea, o tiene poco contexto. Pedí cosas más chicas o probá otro modelo. |
| Queda poco disco | Más → Sistema → Liberar espacio, o `./hmictl limpiar --cache`. |
| Olvidé la contraseña | Otra cuenta de Dueño la cambia en Cuentas y permisos. Si no hay otra: `./hmictl contrasena`, en la máquina. |
| Perdí el teléfono del doble factor | Entrá con un código de respaldo. Si no los tenés: `./hmictl doble-factor quitar USUARIO`, en la máquina. |
| No acepta el código del doble factor | Tiene que ser el que se ve en ese momento, y cada uno sirve una sola vez. Mirá que el teléfono tenga la hora automática. |
| Un programa se detuvo por el disco | Pasó el tope de 5 GB. Lo que escribió en la carpeta del proyecto sigue ahí: borrá lo que sobre. El tope se cambia con `HMI_DISK_CAP`: está en la [guía técnica](TECNICO.md#7-configuración). |
| Docker: «permission denied» | Cerrá la sesión y volvé a entrar: tu usuario recién se sumó al grupo `docker`. |
