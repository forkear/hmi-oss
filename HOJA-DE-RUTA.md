# Hoja de ruta

Lo que viene, en el orden en que pensamos encararlo. Nada de esto está hecho todavía: son ideas con un plan.

---

## 1. Instalación para cualquiera

El objetivo inmediato: que alguien clone el repositorio, corra `./instalar` y tenga la HMI andando.

- **Probar `./instalar` en máquinas limpias**: Linux (Debian/Ubuntu, Fedora) y macOS (Apple Silicon e Intel). Ya se probó
  reinstalando sobre una instalación existente; falta desde cero.
- **Appliance (imagen de máquina virtual)**: una imagen lista para bajar y arrancar (por ejemplo, para Proxmox,
  VirtualBox, UTM o una nube), con Docker y la HMI ya instalados. Al primer arranque, el mismo asistente de
  `./instalar` pide el servidor de modelos, el certificado y la cuenta de Dueño. Sería la forma más simple para quien
  no quiere tocar su sistema. Es un proyecto aparte (armado reproducible de la imagen, actualizaciones), y puede
  vivir en su propio repositorio.

---

## 2. Importar proyectos existentes

Hoy los proyectos se crean desde la HMI. La idea: traer uno que ya existe y seguir trabajándolo con el equipo.

### Primera versión (simple)

Un comando en la máquina de la HMI:

```
./hmictl importar ~/codigos/mi-proyecto
```

1. **Copia** la carpeta dentro de los proyectos de la HMI, con todo (también el `.env` de desarrollo, que los agentes
   necesitan para arrancar la app), salvo lo que se regenera: `venv/`, `.venv/`, `node_modules/`, `__pycache__/`.
2. **Si no es un repositorio git**, lo crea: `git init`, un `.gitignore` según el tipo de proyecto (`.env`, entornos,
   `__pycache__/`, `db.sqlite3`, `media/`, `staticfiles/`, `node_modules/`, logs) y un primer commit. Antes muestra
   qué queda afuera. Si ya es un repositorio, conserva su historial y su `.gitignore` (avisa si el `.env` no está
   ignorado).
3. Agrega `AGENTS.md` y `NOTAS.md` si no existen, sin tocar nada del proyecto.
4. **Detecta el tipo** (Django, Flask, FastAPI, web estática) y configura la vista previa con lo que ya existe.
5. El proyecto aparece en la HMI y el agente principal pregunta el rumbo en la charla.

El trabajo vuelve al original con git, porque están en la misma máquina:

```
cd ~/codigos/mi-proyecto && git pull ~/hmi/equipo/proyectos/mi-proyecto
```

Va por `hmictl` (en la máquina) y no por el agente porque la app y los agentes corren en contenedores que no ven tus
carpetas: es parte del aislamiento.

**Ventajas:** el original no se toca nunca; no cambia nada del aislamiento (guardián de Docker, firewall); reusa vista
previa, base de datos, tareas, reuniones y verificación; es chico.

**Desventajas:** dos copias que pueden divergir (se mezclan con git); el editor no ve los cambios en vivo; más disco.

**Límites (de cualquier versión):**
- Los agentes no alcanzan servidores de la red local (el firewall los aísla): si el `.env` apunta a una base de datos
  en la red, no llegan. Por ahora, SQLite o la base PostgreSQL de la HMI. Ojo: `localhost` dentro del contenedor es
  el contenedor, no la máquina.
- En proyectos grandes, el modelo no puede leer todo: rinde con tareas acotadas y con los tests del proyecto como
  verificación.
- Vista previa automática solo para Django, Flask, FastAPI y web estática.
- La base de la vista previa arranca vacía, salvo migraciones y datos de ejemplo.

### Después, iterando

1. **Clonar desde una URL** de git, con una clave del proyecto.
2. **Trabajar sobre la misma carpeta** (sin copia): el contenedor del agente monta solo esa carpeta (el guardián la
   permite porque se registró al importar), la HMI guarda una foto antes de cada tarea, los agentes trabajan en una
   rama `hmi`, y avisa si hay cambios tuyos sin guardar.
3. **Servidores de la red por proyecto**: permitir los que nombre el `.env` (como ya se hace con los servidores de
   modelos).
4. **Mapa del proyecto** para proyectos grandes: estructura, módulos y convenciones, para que cada tarea arranque
   sabiendo dónde tocar.
5. **Importar pidiéndoselo al agente**, desde una carpeta "para importar" dentro de la HMI.

---

## 3. Otras tecnologías

Hoy la vista previa, las plantillas y la verificación conocen Python (Django, Flask, FastAPI) y web estática; la base
para desarrollo es SQLite o PostgreSQL.

- **.NET** (ASP.NET Core): imagen de trabajo con el SDK, vista previa con `dotnet run`, verificación con `dotnet build`
  y `dotnet test`.
- **Proyectos con Domain-Driven Design**: que el mapa del proyecto y el `AGENTS.md` expliquen capas, agregados y
  dónde va cada cosa, para que las tareas respeten la arquitectura.
- Node (Express, Next.js) y otros, según se pidan.

Cada tecnología nueva necesita: cómo se instala en la imagen de trabajo, cómo arranca la vista previa, cómo se verifica
una tarea y una plantilla de proyecto.

---

## Ideas sueltas

- Que las tareas programadas entreguen a la app en lugar de a Telegram.
- Partir `public/js/main.js` en módulos más chicos.
