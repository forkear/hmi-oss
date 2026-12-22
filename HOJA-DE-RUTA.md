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

**Hecho**: importar desde una carpeta de la máquina (copia) y clonar desde un repositorio, con la rama `hmi` y lo de la HMI
fuera del git del proyecto. Cómo funciona y sus límites: [EQUIPO.md, sección 20](EQUIPO.md#20-importar-un-proyecto-que-ya-existe).

### Después, iterando

1. **Trabajar sobre la misma carpeta** (sin copia): el contenedor del agente monta solo esa carpeta (el guardián la
   permite porque se registró al importar), la HMI guarda una foto antes de cada tarea, los agentes trabajan en una
   rama `hmi`, y avisa si hay cambios tuyos sin guardar.
2. **Servidores de la red por proyecto**: permitir los que nombre el `.env` (como ya se hace con los servidores de
   modelos).
3. **Comparar los tests uno por uno**, para frenar también un test nuevo roto cuando ya había otros fallando.
4. **Git LFS y submódulos.**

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

## La app en otros idiomas

**Hecho**: la app, el instalador, `./hmictl`, las guías y el manual están en español y en inglés. El idioma se elige al instalar
y cada persona puede cambiar el suyo.

**Falta**: algunos avisos del servidor y las instrucciones internas de los agentes, para que las reuniones y los informes salgan en
el idioma de la instalación. Para sumar otro idioma hace falta su catálogo (`public/js/lang/` y `hmi/lang/`).

---

## Ideas sueltas

- Que las tareas programadas entreguen a la app en lugar de a Telegram.
- Partir `public/js/main.js` en módulos más chicos.
