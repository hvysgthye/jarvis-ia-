# JARVIS AI

> *"Las grandes inteligencias artificiales no se construyen escribiendo miles de líneas de código. Se construyen tomando buenas decisiones, documentándolas y mejorándolas durante años."*

---

# Bienvenido a JARVIS AI

JARVIS AI es un proyecto personal de ingeniería de software cuyo propósito es desarrollar un asistente de inteligencia artificial modular, escalable y mantenible, diseñado para funcionar principalmente de forma local y evolucionar durante muchos años.

Este proyecto no nació como un producto comercial ni como un experimento de corta duración. Nació con un objetivo mucho más ambicioso: aprender ingeniería de software construyendo un sistema real desde sus fundamentos.

Cada decisión arquitectónica, cada documento y cada línea de código forman parte de ese proceso.

El repositorio que estás explorando representa la fuente oficial del conocimiento del proyecto.

---

# Antes de continuar

Si es la primera vez que visitas este repositorio, **no comiences leyendo el código**.

JARVIS AI sigue una filosofía diferente: primero se comprende el proyecto y después se construye.

La documentación es la principal fuente de verdad. El código es una consecuencia de las decisiones documentadas.

Por ello, el recorrido recomendado comienza por la documentación oficial.

---

# Estado actual del proyecto

**Fase del proyecto**

> **Fase 13+ — Sistema operativo con hardening activo**

JARVIS AI cuenta con un sistema funcional, probado y en proceso continuo de hardening.

Capacidades implementadas y verificadas:

- API REST + WebSocket (FastAPI) con rate limiting por workspace y aislamiento multi-tenant.
- EventBus reactivo con pools FAST/IO_BOUND/CPU_BOUND, backpressure atómica y FIFO garantizado.
- Persistencia SQLite con WAL y aislamiento estricto por workspace.
- MemoryEngine con vector embeddings y búsqueda semántica.
- AgentEngine con swarm orquestado (LLM, OS, Obsidian, File, Health).
- CircuitBreaker, RateLimiter y Bulkhead para resiliencia en fronteras de subsistemas.
- Recuperación determinista de misiones tras fallo (crash recovery, ARB-13 Fase F).
- **Baseline Certificado (ARB-1 a ARB-13): 321 tests, 0 fallos.**
- **Suite de pruebas actual: 332 tests, 0 fallos.**
- Pipeline de CI/CD con GitHub Actions.
- Autenticación Bearer (ADR-012) implementada experimentalmente / pendiente de decisión arquitectónica formal.

> Las decisiones arquitectónicas aprobadas están registradas en el índice ADR (ADR-001 a ADR-011). ADR-012 permanece en revisión.

---

# Filosofía del proyecto

JARVIS AI se desarrolla siguiendo algunos principios fundamentales:

- Comprender antes de construir.
- Documentar antes de programar.
- Diseñar pensando en el largo plazo.
- Favorecer la modularidad sobre la complejidad.
- Mantener la independencia tecnológica.
- Construir paso a paso.
- Aprender durante todo el proceso.

Estos principios guían todas las decisiones del proyecto.

---

# ¿Qué pretende construir JARVIS AI?

No pretende reemplazar al usuario, sino potenciar sus capacidades.
La visión del proyecto es desarrollar un asistente inteligente que actúe como un **Segundo Cerebro** para su usuario.

Esto significa construir un sistema capaz de colaborar con las actividades diarias, organizar información, asistir en el aprendizaje, apoyar la programación, automatizar tareas y gestionar conocimiento, siempre respetando que la inteligencia artificial complementa al usuario, pero nunca sustituye su criterio.

Conforme evolucione el proyecto, JARVIS AI incorporará nuevas capacidades manteniendo siempre una arquitectura limpia, modular y documentada.

---

# Organización del repositorio

El repositorio está organizado para separar claramente la documentación, la arquitectura y el código fuente.

```
JARVIS IA/
├── codigo/jarvis/     ← Código fuente del sistema (namespace unificado)
├── documentacion/     ← Documentación oficial (ADRs, planos, manuales)
├── tests/             ← Suite de pruebas (321 tests, 0 fallos)
└── pyproject.toml     ← Configuración de empaquetado y herramientas
```

---

# Ruta de lectura recomendada

Para comprender correctamente JARVIS AI se recomienda seguir el siguiente orden de lectura:

1. **README.md** *(este documento)*
2. **PROY-001 — Contexto del Proyecto**
3. **Constitución del Proyecto (CONST-001)**
4. **Índice de ADR** (ADR-001 a ADR-012)
5. **ADR individuales** (decisiones arquitectónicas vigentes)
6. **Documentación técnica específica** (planos, manuales)
7. **Código fuente** (`codigo/jarvis/`)
8. **Suite de pruebas** (`tests/` — 321 tests documentan el comportamiento esperado)

Este recorrido permite entender primero el propósito del proyecto y posteriormente los detalles técnicos.


---

# Documentación oficial

La Documentación Oficial v2.0 constituye la referencia principal del proyecto.

Entre sus documentos se encuentran:

| Documento | Propósito |
|-----------|-----------|
| PROY-001 | Contexto y origen del proyecto |
| PROY-002 | Arquitectura general (proximamente)|
| Constitución | Principios fundamentales del proyecto |
| ADR | Registro de decisiones arquitectónicas |
| Documentación técnica | Especificaciones de cada componente |

Cada documento cumple una función específica y evita duplicar información.

---

**Objetivo General**

Construir un asistente de IA modular...

**Objetivos específicos**
aprender ingeniería.
desarrollar una arquitectura.
crear un segundo cerebro.
mantener independencia tecnológica.

# Cómo se toman las decisiones

JARVIS AI utiliza **Architecture Decision Records (ADR)** para registrar todas las decisiones importantes relacionadas con la arquitectura del sistema.

Antes de modificar un componente fundamental, debe analizarse si el cambio requiere la creación de un nuevo ADR.

Este enfoque permite conservar la historia técnica del proyecto y comprender el motivo de cada decisión incluso varios años después.

---

# Principios para colaborar

Toda persona o inteligencia artificial que participe en este proyecto deberá procurar:

- Comprender el contexto antes de implementar cambios.
- Respetar la arquitectura aprobada.
- Mantener actualizada la documentación.
- Evitar duplicar información.
- Registrar las decisiones importantes.
- Priorizar soluciones mantenibles.
- Conservar la coherencia del sistema.

El objetivo no es únicamente hacer que JARVIS AI funcione, sino construirlo correctamente.

---

# Visión a largo plazo

JARVIS AI ha sido concebido como un proyecto evolutivo.

Las primeras versiones estarán orientadas al funcionamiento local.

Con el tiempo podrán incorporarse integraciones con servicios externos, nuevos agentes especializados, capacidades multimodales, automatización avanzada y una mayor interacción con distintos dispositivos.

Cada nueva etapa deberá construirse sobre bases sólidas, sin comprometer la estabilidad ni la mantenibilidad del sistema.

---

# Carta al futuro colaborador

Si estás leyendo este documento, probablemente participarás en la evolución de JARVIS AI, ya sea como desarrollador, arquitecto, revisor o inteligencia artificial.

Antes de escribir una línea de código, dedica tiempo a comprender el proyecto.

Antes de modificar la arquitectura, entiende las decisiones que la hicieron posible.

Y antes de construir algo nuevo, procura dejar el sistema un poco mejor de como lo encontraste.

Ese ha sido el principio desde el nacimiento de JARVIS AI y esperamos que continúe guiando su evolución durante muchos años.

---

# Más información

Toda la información relacionada con la visión, el origen, la arquitectura y las decisiones del proyecto se encuentra en la **Documentación Oficial v2.0**.

Este README es únicamente la puerta de entrada.

La verdadera historia de JARVIS AI comienza en los documentos que siguen.

---

**JARVIS AI**

*"Construyendo inteligencia, una decisión bien documentada a la vez."*