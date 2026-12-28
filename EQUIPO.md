# El equipo de agentes

Cómo trabajan los agentes, cómo elegir sus modelos y qué hacer cuando algo se traba. Para instalar y usar la app, mirá [Cómo se usa](GUIA.md).

## Índice

1. [Quién es quién](#1-quién-es-quién)
2. [Una tarea, paso a paso](#2-una-tarea-paso-a-paso)
3. [Los agentes y sus roles](#3-los-agentes-y-sus-roles)
4. [Los modelos](#4-los-modelos)
5. [Cuántos trabajan a la vez](#5-cuántos-trabajan-a-la-vez)
6. [Cuando algo se traba](#6-cuando-algo-se-traba)
7. [Importar un proyecto que ya existe](#7-importar-un-proyecto-que-ya-existe)
8. [Rumbo y reuniones](#8-rumbo-y-reuniones)
9. [Skills](#9-skills)
10. [Voces](#10-voces)
11. [Consumo](#11-consumo)
12. [El entorno aislado](#12-el-entorno-aislado)
13. [Conectar otros asistentes](#13-conectar-otros-asistentes)

---

## 1. Quién es quién

| | Qué hace |
|---|---|
| **El agente principal** | Habla con vos. Entiende el pedido, arma el plan, reparte las tareas y te cuenta cómo van. No programa. |
| **Los agentes del equipo** | Hacen las tareas. Cada uno tiene un rol, una personalidad, un modelo y una voz. Trabajan con OpenCode, un programa especializado en escribir código. |
| **La HMI** | Pone las reglas: corre cada tarea aislada, comprueba el resultado, reparte los turnos de cada modelo y frena lo que se traba. |

Los agentes del equipo no se hablan directo. Se coordinan con lo que cada tarea deja escrito, con el plan y en las reuniones.

---

## 2. Una tarea, paso a paso

1. **El plan.** Le contás al agente principal qué querés. Si lleva varias tareas, arma un plan: quién hace qué, qué puede ir a la vez y en qué tienen que coincidir las partes. Antes de mostrártelo, la HMI lo compara con lo que pediste, para que no falte nada.
2. **Tu visto bueno.** No arranca hasta que digas que sí.
3. **La cola.** Cada tarea espera a las que necesita antes y a que su modelo tenga lugar.
4. **El trabajo.** El agente recibe el pedido, el rumbo del proyecto, lo que dejaron las tareas anteriores y tus comentarios. Lo seguís en vivo.
5. **La comprobación.** La HMI la hace con programas, no con la palabra del agente: que el código no tenga errores, que pasen los tests, que la app abra en un navegador, que una pieza mida lo pedido o que los planos cierren. Si falla, el agente corrige, hasta tres veces.
6. **El cierre.** Queda un resumen, un guardado en el historial del proyecto y una segunda comparación con lo que pediste. Si algo no coincide, lo ves en la tarea.

| Estado | Qué significa | ¿Tenés que hacer algo? |
|---|---|---|
| **En cola** | espera su turno, un modelo u otra tarea | no |
| **Trabajando** | un agente la está haciendo | no |
| **A revisar** | terminó y pide tu aprobación | sí: aprobar o pedir cambios |
| **Bloqueada** | no pudo seguir y dice por qué | sí: contestar y **Desbloquear** |
| **Por definir** | se trabó dos veces por lo mismo | sí: aclarar el pedido y volverla a la cola |
| **Hecha** | terminada y comprobada | no; si querés algo distinto, **Pedir cambios** |

---

## 3. Los agentes y sus roles

Se suman desde **Equipo**, o pidiéndoselo al agente principal: él lo propone y vos lo confirmás.

| Rol | Para qué |
|---|---|
| **Desarrollador** | programar y corregir |
| **Investigador** | buscar en la web y contrastar, con fuentes |
| **Redactor** | escribir y corregir textos |
| **Seguridad informática** | revisar código y configuración; informa, no cambia nada |
| **Visión** | mirar capturas e imágenes y decir qué se ve mal |
| **Arquitecto** | distribuir una casa y entregar sus planos y su maqueta |
| **Diseñador 3D** | modelar piezas para imprimir y maquetas |
| **Personalizado** | lo que le escribas; le ponés nombre al rol y le elegís un ícono |

El rol le da instrucciones de su especialidad. Se cambia en la ficha del agente → **Ajustes**, igual que su personalidad, su voz, sus skills y cuánto piensa antes de contestar. Dar de baja a un agente guarda una copia durante 30 días.

---

## 4. Los modelos

Todos están en **Más → Modelos**, con tres orígenes:

| | Dónde corre | Qué hace falta |
|---|---|---|
| **Tus servidores** | en tu red | la dirección. Sirven llama.cpp, Ollama, LM Studio, MLX y cualquiera compatible con la API de OpenAI |
| **Gratis de OpenCode** | en internet | nada; tienen un cupo que se comparte entre todos |
| **Tus cuentas** | en internet, pagos | la clave de OpenRouter, DeepSeek, Anthropic, OpenAI, Google, Groq, Mistral, xAI u OpenCode Zen |

En la ficha de cada agente hay dos campos:

- **Programa con**: el modelo con el que trabaja.
- **Mira con**: el que usa para ver imágenes, si el suyo no puede.

**Probar un modelo** (Más → Modelos → el modelo) comprueba de verdad si contesta, a qué velocidad, si usa herramientas y si ve imágenes.

**El contexto** es cuánto texto puede tener presente. Se elige en la ficha del modelo. Más no siempre es mejor: con modelos chicos, después de unos 50.000 a 90.000 tokens empiezan a repetirse. 64.000 es un buen comienzo. La misma pantalla muestra cómo anduvieron las tareas con cada valor.

**Un tope de gasto por día** se le puede poner a cada cuenta paga. Al llegar, el agente sigue con uno de tus servidores, o espera.

### Si un modelo deja de responder

Puede quedarse sin cupo o sin saldo, apagarse o estar cargado con poco contexto. La HMI reconoce el motivo, conserva lo hecho y sigue la tarea con otro: primero uno de tus servidores, y si era uno gratis, otro gratis. Cuando el elegido vuelve, el agente vuelve a usarlo.

**Nunca al revés**: un agente que trabaja con un modelo tuyo no pasa solo a uno de internet ni a uno pago. Cada cambio, con su motivo, queda en Equipo → el agente → **Seguimiento**.

---

## 5. Cuántos trabajan a la vez

Lo calcula la HMI con lo que tengas:

- En **cada servidor tuyo**, tantos agentes como pedidos a la vez pueda atender, menos uno en el del agente principal, para que la charla no espere. Si nadie habla con él durante diez minutos, ese lugar lo usa otro agente.
- Si un servidor está lleno y **otro tuyo tiene el mismo modelo**, la tarea va al que está libre.
- Los que usan **modelos de internet** no ocupan lugar en tus servidores: trabajan en paralelo.

Por ejemplo, con una sola placa que atiende dos pedidos trabaja un agente y vos podés seguir charlando. Si sumás otro servidor, o un agente con un modelo de internet, trabajan dos a la vez.

Las dos cosas se manejan en **Más → Modelos**: podés dejar de prestar el lugar de la charla, o permitir que una tarea use otro modelo de los tuyos en vez de esperar. Para descargar trabajo nunca se usa uno de internet.

Si tu servidor no informa cuántos pedidos atiende, anotalo en **Más → Modelos**, en la ficha del servidor. Si dos agentes trabajan a la vez en el mismo proyecto, cada uno lo hace en una copia y la HMI une los cambios al terminar.

---

## 6. Cuando algo se traba

La HMI mira cada paso:

- **Repite lo mismo**: si hace la misma acción cinco veces seguidas, la corta y le explica qué no repetir.
- **No da señales** por diez minutos: la corta y la retoma.
- **Tarda mucho**: a los 25 minutos la corta si no avanza. Si avanza, puede seguir hasta 60.
- **Falló**: la reintenta sola dos veces antes de pedir ayuda. Si falla igual, prueba de otra forma en vez de insistir.
- **Se reinició la máquina**: las tareas vuelven a la cola.

Cuando de verdad te necesita, la tarea queda **bloqueada**, dice qué pasó y qué podés hacer, y te llega un aviso. Abrila, contestá en un comentario y tocá **Desbloquear**. Si el mismo problema vuelve, suele servir partir el pedido en partes más chicas, dar un ejemplo o probar con otro modelo.

---

## 7. Importar un proyecto que ya existe

En **Proyectos → Importar**, en tres pasos:

1. **De dónde.** Un repositorio (GitHub, GitLab o cualquier otro Git) o una carpeta de la máquina, que solo puede elegir el Dueño.
2. **Cuál.** De un repositorio pegás la dirección como la ves en el navegador: la HMI comprueba si puede entrar y pide una clave solo si hace falta. De las carpetas, primero aparecen las que parecen proyectos, con un buscador.
3. **Confirmar.** Ves qué se copia y cuánto ocupa, y elegís el nombre y quiénes trabajan. Al terminar, un agente lo recorre para conocerlo; se puede destildar en *Más opciones*.

- **Tu original no se toca.** El equipo trabaja en una copia, en una rama llamada `hmi`, con un guardado por tarea.
- **Se respeta lo tuyo**: si hay un `AGENTS.md`, los agentes lo siguen. Lo que ya fallaba antes no frena las tareas.
- **Los `.env` nunca van a git**, pero los agentes los pueden leer: usá uno de desarrollo, sin claves reales.

Por seguridad, la app no ve tus archivos: solo la carpeta que elijas, con todo lo que tenga adentro. Se elige una vez, en la máquina:

```bash
./hmictl importar-desde ~/codigos
```

Queda de solo lectura, y solo para la app: los agentes no la ven.

**Para llevarte el trabajo**: en el proyecto → **Ajustes → Código** está el comando exacto si vino de una carpeta, o *Subir ahora* si vino de un repositorio. *Traer lo nuevo* suma lo que hayas cambiado vos.

**Límites**: vista previa automática solo para webs estáticas, Flask, Django y FastAPI; los programas de consola se ejecutan en la terminal. Hasta 3 GB o 200.000 archivos. Sin submódulos ni Git LFS. Los agentes no llegan a las bases de datos de tu red.

---

## 8. Rumbo y reuniones

**El rumbo** es lo que el equipo tiene que saber siempre de un proyecto: el objetivo, las prioridades, qué no hacer y cuándo está terminado. Se escribe en sus Ajustes o se lo decís al agente principal. Orienta cada tarea y cada reunión, y los agentes no lo pueden cambiar.

**En una reunión** cada agente cuenta qué hizo, propone ideas y puntúa de 1 a 5 las de los demás. Se escucha, cada uno con su voz. Al final decidís qué propuestas se convierten en tareas, tocándolas o hablando («aprobá la uno y la tres»).

**Las anteriores** quedan guardadas, hasta 200 por proyecto. En el proyecto → **Anteriores** abrís cualquiera: la minuta, cada propuesta con sus votos y la tarea que salió de ahí, y la charla, para leerla o escucharla. Mirarla no cambia nada.

**Las automáticas** se configuran en el proyecto y son sin voz:

- **En horarios fijos**, los días y a las horas que digas.
- **Cuando no haya trabajo**: el equipo se reúne, propone, trabaja y se vuelve a reunir, hasta que no queda nada por hacer.

Se aprueban solas las mejores propuestas: por defecto, hasta tres por reunión y con 3,5 puntos o más. Los dos valores se cambian. Las que no llegan quedan para que las decidas vos. Para que no se vayan en revisiones sin fin, hay como mucho una auditoría por reunión, y ninguna si no hubo código nuevo.

Se frenan cuando quieras, en el proyecto → **Automáticas**. Lo que ya estaba encargado se detiene aparte, en Tareas.

### Que el equipo proponga proyectos

En **Proyectos → ¿Qué hacemos ahora?** le pedís ideas al equipo. Es una reunión corta: cada agente propone un proyecto nuevo, votan y quedan hasta tres. Si nada vale la pena, lo dicen.

![Las ideas del equipo, para decidir](docs/img/es/tel-ideas.webp)

1. **Contales qué te sirve.** En el *lineamiento general* decís, hablando o escribiendo, a qué te dedicás, qué te interesa y qué no. Se guarda para las próximas.
2. **Escuchá las ideas.** Cada una dice qué es, para quién, por qué ahora y en qué se apoya, y trae su plan completo.
3. **Decidí.** Un proyecto nuevo **nunca se aprueba solo**. Si descartás una idea, podés decir por qué, y lo tienen en cuenta la próxima vez. 

**Dura lo que la necesites.** Con **Ir a las propuestas** se callan y te muestran las ideas en cuanto terminan. Al tocar **Terminar**, lo que no aprobaste se borra. Si te vas sin terminar, las ideas te esperan 24 horas. Solo se recuerdan los títulos y tus motivos, para no volver a proponerte lo mismo.

**Al tocar «Crear el proyecto» el equipo arranca y sigue solo.** Quedan puestos el objetivo, las prioridades, qué no hacer, cuándo está terminado, quiénes trabajan, las primeras tareas y las reuniones automáticas. Cuando se quedan sin trabajo se reúnen, votan, aprueban las mejores mejoras y siguen, hasta que una reunión no propone nada más.

Para las ideas usan los proyectos que hay, lo que se decidió antes y, si no lo destildás, lo que el agente principal recuerda de quien pidió la reunión. Se les pide que no lo nombren, pero no es una garantía: la reunión la pueden ver las demás cuentas.

**El flujo automático** (Ajustes del proyecto) hace que otro agente revise cada tarea terminada y que se corrija lo que objete.

---

## 9. Skills

Una skill es un texto con instrucciones para hacer algo de cierta forma: el estilo de tu empresa, cómo se arma un informe, cómo se usa una herramienta. Están en **Más → Skills**:

- **Verlas**: son texto, se leen enteras.
- **Prenderlas o apagarlas** para el agente principal, para todos los que programan, o solo en un proyecto.
- **Sumar las tuyas**: escribirlas ahí, subirlas o traerlas de un repositorio Git. Nacen apagadas.

Antes de prender una, la app busca señales de peligro: que lea claves, mande datos afuera, borre cosas, esconda texto o pida ignorar las reglas. Muestra el renglón, y podés pedirle a tu modelo que la explique. **No encontrar señales no garantiza que sea segura**: si es de otra persona, leela.

Las skills que ya vienen dentro de un proyecto quedan apagadas hasta que un Dueño las apruebe. Si una se llama igual que una tuya, se usa la tuya. Y si cambia después de aprobada, se apaga sola.

---

## 10. Voces

Cada agente tiene una voz, que se elige en **Más → Voz** o en su ficha:

| | Dónde corre | Qué hace falta |
|---|---|---|
| **Piper** | en la HMI, sin internet | nada: el catálogo tiene más de 180 voces en decenas de idiomas |
| **Un servidor de voz** | donde lo tengas | su dirección; sirve cualquiera con el formato de OpenAI, como Kokoro-FastAPI |
| **ElevenLabs** | en internet, pago | tu clave |

Los pagos tienen un tope de caracteres por mes. Si un servicio falla o llega al tope, habla Piper. Cada voz de Piper tiene **su propia licencia**, enlazada en la lista: algunas no permiten uso comercial. Las que se instalan solas sí.

**Para escucharte** usa un Whisper que corre en la misma máquina. Si tenés un servidor de transcripción más rápido, se elige en Más → Voz → *Con qué te escucha*.

---

## 11. Consumo

Los modelos miden el texto en **tokens**, pedacitos de palabra. En **Más → Estadísticas**, y en cada proyecto y cada agente, se ve cuántos se usaron:

- **Leyó** y **escribió**: texto nuevo.
- **Releyó**: lo que se vuelve a enviar en cada paso, que cuesta mucho menos.
- **Costo**: en dólares, solo en modelos pagos con precio conocido. Es lo que gastó la HMI, no tu cuenta entera.

**Para comparar modelos**, mirá primero cuántas tareas salieron bien a la primera. El que menos gasta no siempre es el que mejor trabaja. Con menos de ocho tareas, la app avisa que todavía no alcanza para comparar. La comparación entre agentes está en **Equipo → Rendimiento**.

---

## 12. El entorno aislado

Un agente puede instalar un paquete con código malicioso, o correr un comando que leyó en una página. Por eso nada de lo que hace corre directo en tu máquina:

- **Un contenedor por tarea**, sin permisos especiales, con límites de memoria, procesador y disco. Ve la carpeta del proyecto y nada más. La terminal de los proyectos corre igual.
- **Lo que baja con pip y npm** queda guardado por proyecto: uno malicioso no puede cambiar lo que instala otro.
- **Una sola salida a internet**, por un proxy que no deja llegar a tu red. La excepción son tus servidores de modelos.
- **Un guardián** es el único que maneja Docker. Solo permite crear contenedores de trabajo con esas reglas y rechaza todo lo demás.
- **Un firewall** (en Linux) impide que los contenedores se conecten a tu máquina. El instalador lo ofrece, y `./hmictl doctor` comprueba que esté.

**Lo que no evita**: un agente puede estropear los archivos de su proyecto (por eso cada tarea queda en el historial), y puede leer la clave del modelo de internet con el que trabaja. Usá claves con límite de gasto.

Un proyecto puede pedir una base **PostgreSQL**: la HMI le crea una, separada de las demás.

---

## 13. Conectar otros asistentes

La HMI habla **MCP**, así que otro asistente (Claude, OpenCode, tu propio Hermes) puede ver tus proyectos y encargarle trabajo al equipo.

En **Más → Cuentas y permisos → Conectar un asistente** creás una clave. El asistente la usa en `https://TU-HMI/mcp`, con el encabezado `Authorization: Bearer CLAVE`, y tiene los mismos permisos que tu cuenta. La clave se borra desde el mismo lugar.
