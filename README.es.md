# gtm-engine (Código Abierto)

<p align="center">
  <strong>Idioma / Language:</strong>
  <a href="README.md">English</a> |
  <a href="README.zh-CN.md">简体中文</a> |
  <a href="README.ja.md">日本語</a> |
  <strong>Español</strong> |
  <a href="README.de.md">Deutsch</a> |
  <a href="README.ko.md">한국어</a>
</p>

<p align="center">
  <a href="https://github.com/henryroxstar/gtm-engine/stargazers"><img src="https://img.shields.io/github/stars/henryroxstar/gtm-engine?style=flat&label=Stars" alt="Stars" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache_2.0-blue.svg" alt="License: Apache 2.0" /></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/python-3.12+-3776AB.svg" alt="Python 3.12+" /></a>
  <a href="https://docs.anthropic.com/en/api/agent-sdk/overview"><img src="https://img.shields.io/badge/built%20with-Claude%20Agent%20SDK-d97757.svg" alt="Built with Claude Agent SDK" /></a>
  <a href="https://modelcontextprotocol.io/"><img src="https://img.shields.io/badge/connectivity-MCP--first-6E56CF.svg" alt="MCP-first" /></a>
  <a href="#por-qué-está-construido-de-esta-manera"><img src="https://img.shields.io/badge/human%20gates-puertas%20de%20aprobaci%C3%B3n%20obligatorias-2ea44f.svg" alt="Human Gates" /></a>
  <a href="#soporte-de-entornos-y-espacios-de-trabajo"><img src="https://img.shields.io/badge/workspaces-Claude%20%7C%20Antigravity%20%7C%20Cursor%20%7C%20Codex-orange.svg" alt="Harness Support" /></a>
</p>

![Flujo de Arquitectura de GTM Engine](docs/assets/gtm-hero-architecture.svg)

> 📖 **Guías para operadores e integración**: Si no eres técnico, consulta la [Guía de inicio para usuarios](END-USER-ONBOARDING.md) y las [Preguntas frecuentes de ventas](docs/onboarding/SALES-FAQ.md) · Para prospección saliente, consulta la [Guía de prospección](PROSPECTING.md) · Para preventa y POCs, consulta la [Guía de preventa](PRESALES.md) · Para despliegue autónomo en VPS, consulta la [Guía de despliegue](docs/DEPLOY.md).

*El entorno de ejecución de agentes de Go-To-Market (GTM) de código abierto para startups de software B2B. Diseñado para multiplicar por 10 la productividad en ventas, preventa y marketing.*

```
      .-"""-.
     /  o o  \        un solo cerebro, muchas manos cuidadosas —
     \   ^   /        tú apruebas cada contacto y publicación
      )-----(
     / /| |\ \
    ( ( | | ) )
     \_/ | \_/
        `-`
```

### Eres el fundador. También eres todo el equipo de Go-To-Market (GTM).

Llevas todos los roles, trabajas con recursos ajustados y buscas incansablemente el ajuste producto-mercado (PMF). Cerrar tratos nunca ha sido la única tarea: tienes que construir activamente el embudo de ventas; trasladar la voz del cliente al equipo de ingeniería; explicar con solvencia un producto en evolución cuya documentación quedó desactualizada hace dos semanas (sin tener que arrastrar a un ingeniero a cada reunión); y probar nuevos mensajes cada semana para destacar en el mercado.

Son cinco puestos completos. El consejo habitual es "contrata a cinco personas". Lo que realmente tienes es tu portátil, tu suscripción a un entorno de IA (Claude Desktop, Google Antigravity, Cursor o Codex) y el tiempo de esta semana.

**gtm-engine es el sistema que asume esos cinco trabajos contigo.** Prospección en frío, preparación de reuniones, planes estratégicos de cuentas, presentaciones comerciales, radares de mercado semanales y contenido multicanal adaptado a tu marca (publicaciones de LinkedIn, artículos de blog, guiones de podcast, infografías) — todo activado mediante una simple frase en el chat, con la voz auténtica de tu empresa y basado en tu base de conocimiento real.

Y lo que es fundamental: **está diseñado de tal manera que el agente no puede físicamente enviar correos, publicar contenido ni filtrar información de forma autónoma.** No te pide confianza ciega: su arquitectura garantiza que no puede extralimitarse.

Tres principios inmutables:
1. **Nada se envía ni se publica sin tu aprobación explícita.**
2. **Los datos de cada empresa se mantienen física y estrictamente aislados en su propio perfil.**
3. **El agente no tiene acceso a llamadas HTTP directas sin control ni a ejecución de comandos Shell arbitrarios.** Toda interacción exterior se canaliza a través de herramientas MCP (Model Context Protocol).

---

### ¿Por qué GTM Engine? (Comparativa Arquitectónica)

| Capacidad | Plataformas comerciales "AI SDR" (11x, Artisan) | Diálogo directo con Prompts (ChatGPT / Claude) | Frameworks genéricos de agentes (CrewAI / LangChain) | **GTM Engine (Este sistema)** |
|---|---|---|---|---|
| **Coste base** | Suscripción por usuario o por contacto | \$20 / mes (con copiado y pegado manual continuo) | Consumo de tokens + costes de servidor | **Tu plan de IA actual**, más el proveedor de datos que decidas conectar — cada llamada de pago se compara con tu límite antes de ejecutarse |
| **Seguridad de salida** | Envío automático de emails fríos (riesgo de reputación) | Copiado y revisión manual | Permisos amplios concedidos a herramientas | **Puertas de aprobación humana obligatorias** (imposible el autoenvío) |
| **Contexto de la empresa** | Extracción web superficial | Reexplicar el contexto en cada prompt | Requiere configurar bases de datos vectoriales complejas | **Segundo Cerebro en Perfiles** (configura una vez, hereda en todos los flujos) |
| **Variedad de flujos** | Limitado a email frío | Limitado a texto plano | Requiere programar grafos complejos a medida | **90 habilidades y 12 paquetes integrados** (37 variantes de flujo de trabajo) |
| **Privacidad de datos** | En la nube del proveedor | Se pega en cada chat | Depende de la configuración del usuario | **Archivos locales, en .gitignore** — los datos solo salen por las herramientas que conectes |

- **Segundo Cerebro corporativo verificado**: Extraído desde `knowledge/MESSAGING-INTAKE.md` y compilado en registros de hechos (`claims.toml`, `proof.toml`, `angles.toml`), con soporte para `learn` y modo multiproducto (`--product <slug>`).
- **Motor visual composable y autoridad BrandKit**: Renderizador fuera de línea CVE, reglas de diseño en `BRAND.toml` (`[design_system]`), escenas de movimiento en HTML/HyperFrames y validación de contraste con `gtm_core.brandkit check`.
- **Puertas de calidad rigurosas e intenciones de envío seguras**: Puntuación de calidad de señales 3D (`gtm_core.signal_quality`), filtro estricto de directivos CxO (`kept.csv`) e intenciones de despacho a prueba de duplicados (`gtm_core/dispatch_intents.py`).

---

### Inicio rápido en 30 segundos

```bash
# 1. Clona el repositorio
git clone https://github.com/henryroxstar/gtm-engine.git && cd gtm-engine

# 2. Abre esta carpeta en tu entorno de IA favorito (Claude Desktop, Google Antigravity, Cursor o Codex)

# 3. Escribe en el chat:
"set me up — here's our site: tuempresa.com"
```
*Sin Docker, sin servidores en segundo plano y sin claves API para tu primer resultado. Para outreach que se pueda enviar necesitas además un proveedor de contactos.*

---

## Míralo en acción (See it work)

Sin comandos complicados ni tediosos archivos de configuración previos. Abres la carpeta y escribes una sola frase. Observa cómo se transforma una tarea de lunes por la mañana:

![Míralo en acción: De la instrucción a la aprobación humana](docs/assets/see-it-work-workflows.png)

Hace un minuto tenías un documento en blanco; ahora dispones de una publicación impecable, respaldada por fuentes reales y aprobada palabra por palabra por ti.

La misma sencillez aplica para todas tus prioridades semanales:

---

## ¿Por dónde empezar?

| Tu perfil | Punto de partida recomendado | Tiempo estimado |
|---|---|---|
| **No técnico** —— Enfocado en negocio y ventas, no en código | Consulta [`END-USER-ONBOARDING.md`](END-USER-ONBOARDING.md) (sin terminal ni comandos) | 30 min |
| **Técnico / Desarrollador** —— Cómodo trabajando en el entorno local | Consulta la guía [Primeros pasos (Modo Chat)](#primeros-pasos-modo-chat) | 10 min |
| **Evaluador de Arquitectura** —— Enfocado en seguridad, flujo de control y diseño | Consulta [Por qué está construido de esta manera](#por-qué-está-construido-de-esta-manera) | 10 min |

---

## Modos de ejecución e integración

Un solo núcleo compartido (`gtm_core`), dos superficies de integración. **Elige una — no las mezcles.**

| Modo | Para quién | Cómo se ejecuta | Qué NO hacer |
|---|---|---|---|
| **1 · Modo Chat** *(predeterminado, cero infraestructura)* | Fundadores, ventas y marketing que trabajan desde el chat. Esto es lo que la mayoría necesita | Abre esta carpeta en **Claude Desktop**, **Google Antigravity**, **Cursor** o **Codex** → escribe `"set me up"`. Todas las habilidades se ejecutan localmente, contra tu perfil y con tu voz → [Primeros pasos](#primeros-pasos-modo-chat) | **No** inicies Docker ni despliegues un VPS. El modo Chat no necesita ningún servidor en segundo plano |
| **2 · Agente autoalojado** | Equipos que quieren ejecución de grafos desatendida 24/7 | El entorno **Claude Agent SDK**, en local o en tu propio VPS, ejecutando cualquier pack que hayas activado y deteniéndose en las puertas humanas de Telegram. Una ejecución puede arrancar por reloj, por una señal o por un mensaje tuyo. Requiere Docker y un gestor de secretos → [`docs/DEPLOY.md`](docs/DEPLOY.md) | **No** esperes chat interactivo aquí; corre desatendido detrás de las puertas de Telegram |

### Soporte de entornos y espacios de trabajo

| Entorno / Plataforma | Nivel de soporte | Carga de habilidades | Observaciones |
|---|---|---|---|
| **Claude Desktop / Code** | Nativo | Plugin (`plugin/`) | Soporte integral para las 90 habilidades, MCPs y puertas interactivas |
| **Google Antigravity** | Nativo | Autodescubrimiento vía `.agents/` | Flujos multiagente, `run_command` nativo y herramientas de archivos |
| **Cursor / Codex** | Totalmente compatible| `.agents/AGENTS.md` + reglas | Modo conversacional; llamada a habilidades por convención de prompts |
| **Headless VPS (Agent SDK)**| Entorno dedicado | Bucle de agente en contenedor | Ejecución continua 24/7 supervisada mediante bots de Telegram |

---

## Primeros pasos (Modo Chat)

**Requisitos previos:** Python 3.12+ y [`uv`](https://docs.astral.sh/uv/). En el Modo Chat, el agente te guiará en la instalación automáticamente en el Paso 1.

**Paso 1 — Inicialización del motor y del Perfil de empresa (Profile)**
Escribe en el chat `"set me up"`. El sistema verificará el entorno y, mediante una breve interacción basada en la URL de tu empresa, extraerá tu perfil corporativo (marca, propuesta de valor, ICP, competidores y productos).

**Paso 2 — Configuración de herramientas y claves (opcional)**
Todas las conexiones con proveedores externos son opcionales (por defecto se recurre a búsqueda web pública sin claves):
- **Conectores de prospección** (Vibe, RocketReach, Apollo): Permiten obtener correos verificados y señales de intención de compra.
- **Conector de extracción web** (Firecrawl): Para renderizado profundo de páginas dinámicas en JavaScript.
- **Definición de límites presupuestarios**: Configura topes mensuales y por ejecución para asegurar que ninguna llamada de pago supere tu presupuesto establecido.

#### Comprobación de salud del entorno (`check_env`)
Ejecuta la herramienta de diagnóstico para verificar que tu perfil, herramientas y presupuestos estén listos:
```bash
uv run python -m gtm_core.check_env
```

---

## ¿Qué necesitas hacer hoy? (Índice rápido de tareas)

| Tu objetivo inmediato | Qué escribir en el chat | Habilidades activadas | Entregables generados |
|---|---|---|---|
| **Identificar cuentas ideales y decisores** | `"find prospects in [sector/mercado]"` | `prospect`, `draft-outreach` | Dossier evaluado, CSV para CRM, contactos verificados |
| **Preparar una llamada comercial clave** | `"prep me for my call with [empresa]"` | `call-prep`, `account-dossier` | Resumen ejecutivo en 5 min, preguntas SPIN, casos de éxito |
| **Publicar contenido de alto valor en LinkedIn**| `"draft my LinkedIn post about [tema]"` | `content-radar`, `content-studio` | 3 ganchos (Puerta 1) $\rightarrow$ borrador revisado (Puerta 2) |
| **Crear vídeos cortos y demos de producto** | `"make a video about [tema]"` / `"clip my video"` | `video-router`, `creator-brief`, `video-storyboard` | 8 rutas de vídeo (con previsualización de storyboard) |
| **Generar carruseles e infografías de datos** | `"make a carousel about [tema]"` / `"make a data infographic"` | `carousel-pdf`, `infographic-data` | Decks PDF/PNG verticales y tarjetas visuales CVE |
| **Participar en debates técnicos del sector** | `"reply to this post: [URL]"` | `linkedin-reply`, `reddit-reply` | Respuestas de alto valor sin tono promocional (a revisar) |
| **Elaborar una propuesta técnica de solución** | `"design the solution for [empresa]"` | `solution-discovery`, `solution-design`| Documento formal de Arquitectura de Solución (SAD) |
| **Diseñar el plan estratégico de una cuenta** | `"build an account plan for [empresa]"` | `account-plan` | Cuadro de mando MEDDPICC, mapa de influencia, plan de acción |
| **Aprender de nuevo material y productos** | `"learn from my new material"` | `learn` (`--product <slug>`) | Actualización por diff de conocimiento y registros `claims.toml` |
| **Consultar estado, funciones y presupuesto** | `"where do I stand"` · `"what can you help me with"` · `"what's my budget"` | `status`, `capabilities`, `budget`, `check_env` | Estado de prospectos, herramientas conectadas y gasto mensual |

> Para consultar el catálogo completo de las 90 habilidades, revisa [`docs/SKILLS.md`](docs/SKILLS.md).

---

## Por qué está construido de esta manera

![Por qué lo peor que puede pasar es un borrador que rechazas: publicar y enviar no están en el esquema de herramientas del modelo](docs/assets/capability-boundary.png)

| Propiedad | Qué significa | Por qué existe |
|---|---|---|
| **Las puertas humanas no se pueden saltar** | Nada se publica, envía ni inscribe por sí solo. `autopublish` es `false` en todas partes, el destino está fijado en el servidor donde el agente no lo alcanza, y un pack que *declara* una puerta se detiene estructuralmente, no porque la habilidad coopere. **No todos los flujos tienen dos puertas**: 6 de los 12 packs solo producen documentos y no tienen ninguna puerta externa | El resultado GTM lleva tu nombre y los datos de tus clientes. Una persona aprueba los bytes exactos |
| **El estado de cada tenant está aislado por construcción** | Cada empresa tiene su propio perfil, estado, libros de registro y datos de clientes; la resolución de rutas vincula cada lectura y escritura automática al tenant activo. El backend alojado añade seguridad a nivel de fila en la base de datos | Un solo motor sirve a muchas empresas sin que sus datos se mezclen en silencio. El error de mayor riesgo en la automatización GTM es *contenido correcto, empresa equivocada* |
| **El modelo es el cerebro; MCP son las únicas manos** | El agente no hace ninguna llamada HTTP directa: cada scraping, consulta, render y publicación pasa por una herramienta MCP | Mínimo privilegio por construcción. Las credenciales viven con las herramientas, no en el contexto del modelo, así que una instrucción maliciosa en una página scrapeada no puede exfiltrar una clave ni alcanzar un endpoint que la superficie de herramientas no expone |
| **Todo se rige por el perfil** | Marca, ICP, personas, voz, mercados y presupuesto se cargan del perfil activo en tiempo de ejecución. Cero cadenas de empresa codificadas, verificado en CI | Un motor para muchas empresas, y el error de empresa equivocada se vuelve estructuralmente difícil de cometer en silencio |
| **Los flujos nuevos son datos, no código** | Añadir un flujo significa escribir un pack — un grafo de nodos que conecta habilidades existentes — que el motor valida y ejecuta sin modificarse. Sin tocar el motor, sin desplegar | La lógica de dominio que más cambias vive en configuración versionada y revisable, mientras la gobernanza que nunca debe romperse queda fija en el motor |

## Historial de estrellas (Star History)

[![Star History Chart](https://api.star-history.com/svg?repos=henryroxstar/gtm-engine&type=Date)](https://star-history.com/#henryroxstar/gtm-engine&Date)

---

## Licencia

Este proyecto está disponible bajo la licencia **Apache License 2.0** — consulta [`LICENSE`](LICENSE) para más detalles.
