# DIAGRAMA-009 — Flujo General de Interacción de JARVIS AI

**Código:** DIAGRAMA-009
**Nombre:** Flujo General de Interacción de JARVIS AI
**Versión:** 1.0.0
**Estado:** En revisión por el Consejo de Arquitectura
**Clasificación:** Diagrama Arquitectónico
**Ubicación:** `Documentación/06_Diagramas/`
**Última actualización:** Julio 2026

---

> *"Una arquitectura puede explicar cómo está construido un sistema. Un flujo explica cómo cobra vida cuando alguien comienza a utilizarlo."*

---

# 1. Propósito del diagrama

DIAGRAMA-009 representa el flujo general de interacción de JARVIS AI desde el momento en que el usuario realiza una petición hasta que recibe una respuesta y, cuando corresponde, el sistema procesa el aprendizaje autorizado.

Este diagrama integra conceptualmente los principales elementos definidos en los documentos arquitectónicos anteriores:

* Usuario.
* Interfaces.
* Gateway.
* Core.
* Analizador de intención.
* Memoria.
* Router.
* Agentes.
* Herramientas y servicios externos.
* Revisión del resultado.
* Confirmación del usuario.
* Aprendizaje y memoria.

Su propósito es proporcionar una visión general del comportamiento conceptual de JARVIS AI ante una interacción.

No representa código ni una implementación técnica concreta.

---

# 2. Principio fundamental

JARVIS AI no deberá entenderse como un sistema que simplemente recibe una pregunta y genera una respuesta.

Su funcionamiento conceptual consiste en un proceso de colaboración.

El usuario plantea una necesidad.

JARVIS interpreta la intención.

Consulta el contexto disponible.

Determina quién puede resolver la tarea.

Ejecuta las acciones necesarias.

Revisa el resultado.

Y, cuando una decisión o aprendizaje permanente lo requiere, vuelve a colaborar con el usuario antes de continuar.

El usuario permanece como parte activa del proceso.

---

# 3. Flujo General

```text
                         ┌──────────────────────┐
                         │       USUARIO        │
                         │  Realiza una petición │
                         └──────────┬───────────┘
                                    │
                                    ▼
                         ┌──────────────────────┐
                         │     INTERFAZ         │
                         │ Texto / Voz / Futuro │
                         └──────────┬───────────┘
                                    │
                                    ▼
                         ┌──────────────────────┐
                         │      GATEWAY         │
                         │ Punto de entrada     │
                         └──────────┬───────────┘
                                    │
                                    ▼
                         ┌──────────────────────┐
                         │        CORE          │
                         │ Coordina el proceso  │
                         └──────────┬───────────┘
                                    │
                                    ▼
                    ┌──────────────────────────────┐
                    │  ANALIZADOR DE INTENCIÓN     │
                    │ ¿Qué necesita el usuario?    │
                    └──────────────┬───────────────┘
                                   │
                                   ▼
                    ┌──────────────────────────────┐
                    │          MEMORIA              │
                    │ ¿Existe contexto relevante?  │
                    └──────────────┬───────────────┘
                                   │
                                   ▼
                    ┌──────────────────────────────┐
                    │           ROUTER              │
                    │ ¿Quién puede resolverlo?      │
                    └──────────────┬───────────────┘
                                   │
                                   ▼
                    ┌──────────────────────────────┐
                    │           AGENTE              │
                    │ Ejecuta la tarea especializada│
                    └──────────────┬───────────────┘
                                   │
                                   ▼
                    ┌──────────────────────────────┐
                    │    HERRAMIENTAS / SERVICIOS   │
                    │ IA / archivos / web / otros   │
                    └──────────────┬───────────────┘
                                   │
                                   ▼
                    ┌──────────────────────────────┐
                    │      REVISAR RESULTADO        │
                    │ ¿El resultado es correcto?    │
                    └──────────────┬───────────────┘
                                   │
                         ┌─────────┴─────────┐
                         │                   │
                        NO                  SÍ
                         │                   │
                         ▼                   ▼
                 ┌───────────────┐   ┌──────────────────┐
                 │ Repetir /     │   │ ¿Requiere       │
                 │ corregir      │   │ confirmación?   │
                 └───────┬───────┘   └────────┬─────────┘
                         │                    │
                         │             ┌──────┴──────┐
                         │             │             │
                         │            NO            SÍ
                         │             │             │
                         │             ▼             ▼
                         │      ┌────────────┐  ┌───────────────┐
                         │      │ RESPONDER  │  │   CONVERSAR   │
                         │      │ AL USUARIO │  │ CON USUARIO   │
                         │      └──────┬─────┘  └───────┬───────┘
                         │             │                │
                         │             │                ▼
                         │             │       ┌──────────────────┐
                         │             │       │ ¿Usuario aprueba?│
                         │             │       └────────┬─────────┘
                         │             │                │
                         │             │        ┌───────┴───────┐
                         │             │        │               │
                         │             │       NO              SÍ
                         │             │        │               │
                         │             │        ▼               ▼
                         │             │   ┌───────────┐  ┌──────────────┐
                         │             │   │ No guardar│  │ Guardar       │
                         │             │   │ / no actuar│  │ aprendizaje   │
                         │             │   └─────┬─────┘  └──────┬───────┘
                         │             │         │               │
                         │             └─────────┴───────┬───────┘
                         │                               │
                         └───────────────────────────────┘
                                                         │
                                                         ▼
                                              ┌────────────────────┐
                                              │       MEMORIA       │
                                              │ Información          │
                                              │ autorizada           │
                                              └─────────┬──────────┘
                                                        │
                                                        ▼
                                              ┌────────────────────┐
                                              │        FIN         │
                                              └────────────────────┘
```

---

# 4. Descripción de cada etapa

## 4.1 Usuario

El proceso comienza con el usuario.

El usuario puede realizar una petición, solicitar información, pedir una acción o iniciar una conversación.

El sistema existe para asistirlo.

---

## 4.2 Interfaz

La petición ingresa mediante una interfaz.

En la arquitectura futura podrán existir diferentes canales, por ejemplo:

* Escritorio.
* Voz.
* Telegram.
* WhatsApp.
* Aplicación móvil.
* Página web.
* Otros canales futuros.

La interfaz representa la forma mediante la cual el usuario se comunica con JARVIS.

---

## 4.3 Gateway

La petición llega al Gateway.

El Gateway funciona como la puerta principal de entrada al sistema.

Su responsabilidad es recibir y canalizar la solicitud hacia el interior de la arquitectura.

Los diferentes canales no deberán comunicarse directamente con el Core.

---

## 4.4 Core

El Core recibe la solicitud y coordina el proceso.

El Core no realiza directamente todas las tareas.

Su responsabilidad consiste en determinar qué debe suceder y coordinar los componentes necesarios.

Es el centro de coordinación de JARVIS AI.

---

## 4.5 Analizador de intención

El sistema analiza qué desea realmente el usuario.

La intención permite comprender el propósito de la solicitud y determinar qué tipo de respuesta o acción puede ser necesaria.

Por ejemplo:

```text
"Organiza mis tareas de esta semana."

Intención:
→ Organización de tareas
```

La interpretación de la intención permite continuar con el proceso adecuado.

---

## 4.6 Consulta de Memoria

JARVIS consulta la memoria cuando el contexto existente puede ser útil.

La pregunta conceptual es:

> ¿Existe información previa relevante para esta solicitud?

La memoria puede proporcionar contexto relacionado con:

* El usuario.
* Sus preferencias.
* Conversaciones anteriores.
* Proyectos.
* Workspaces.
* Documentos.
* Decisiones.
* Información previamente autorizada.

La memoria no debe utilizarse de manera indiscriminada.

Debe aportar contexto relevante.

---

## 4.7 Router

El Router determina qué capacidad o agente debe encargarse de resolver la tarea.

Puede seleccionar un agente especializado o determinar que la tarea requiere la colaboración de varios componentes.

Ejemplo conceptual:

```text
Solicitud
    │
    ▼
Router
    │
    ├── Programador
    ├── Investigador
    ├── Escritor
    ├── Organizador
    └── Automatización
```

El Router no sustituye al Core.

Forma parte de la coordinación interna del sistema.

---

## 4.8 Agente

El agente seleccionado realiza la tarea especializada.

Dependiendo del problema, podrá utilizar herramientas o servicios externos.

Los agentes son trabajadores especializados dentro de la arquitectura.

No representan la totalidad de JARVIS AI.

---

## 4.9 Herramientas y servicios externos

Cuando la tarea requiere capacidades externas, el agente podrá utilizar herramientas mediante los mecanismos definidos por la arquitectura.

Estos pueden incluir conceptualmente:

* Modelos de inteligencia artificial.
* Búsqueda web.
* Sistemas de archivos.
* Automatizaciones.
* Servicios externos.
* Herramientas especializadas.

La comunicación con proveedores externos deberá mantenerse aislada mediante Adaptadores cuando corresponda.

---

## 4.10 Revisión del resultado

Antes de entregar una respuesta definitiva, el sistema deberá evaluar conceptualmente el resultado obtenido.

La pregunta fundamental es:

> ¿El resultado obtenido es suficientemente correcto para continuar?

Si no lo es, podrá ser necesario:

* corregir;
* repetir;
* solicitar información adicional;
* utilizar otro recurso;
* cambiar de agente.

La revisión evita que todo resultado generado sea considerado automáticamente correcto.

---

## 4.11 Confirmación del usuario

No todas las acciones requieren confirmación.

Sin embargo, cuando una acción implique aprendizaje permanente o una modificación importante, JARVIS deberá colaborar con el usuario antes de proceder.

Esto mantiene vigente el principio:

> **Usuario + JARVIS = Equipo**

El sistema puede analizar y proponer.

El usuario conserva la decisión final en los casos establecidos por la arquitectura.

---

## 4.12 Aprendizaje autorizado

Cuando el usuario aprueba guardar información relevante, el sistema podrá incorporarla a la memoria correspondiente.

La información no deberá convertirse automáticamente en conocimiento permanente sin autorización cuando la naturaleza de la acción requiera confirmación.

Este mecanismo protege el control del usuario sobre su Segundo Cerebro.

---

## 4.13 Respuesta

Finalmente, JARVIS entrega el resultado al usuario mediante la interfaz utilizada.

El proceso termina con una respuesta útil para la persona que inició la interacción.

El ciclo puede volver a comenzar inmediatamente con una nueva petición.

---

# 5. Principio de colaboración

El flujo completo puede resumirse de la siguiente manera:

```text
USUARIO
   │
   ▼
PETICIÓN
   │
   ▼
JARVIS INTERPRETA
   │
   ▼
JARVIS CONSULTA CONTEXTO
   │
   ▼
JARVIS COORDINA
   │
   ▼
JARVIS EJECUTA
   │
   ▼
JARVIS REVISA
   │
   ▼
JARVIS CONVERSA SI ES NECESARIO
   │
   ▼
USUARIO DECIDE CUANDO CORRESPONDE
   │
   ▼
JARVIS APRENDE SI ES AUTORIZADO
   │
   ▼
RESPUESTA
```

Este ciclo representa la filosofía central de interacción del sistema.

JARVIS no existe para reemplazar al usuario.

Existe para colaborar con él.

---

# 6. Relación con otros documentos

DIAGRAMA-009 se relaciona directamente con:

* `CONST-001` — Constitución del Proyecto.
* `PROY-001` — Contexto del Proyecto.
* `PROY-002` — Arquitectura General de JARVIS AI.
* `ADR-001` — El Core será el centro absoluto del sistema.
* `ADR-002` — Confirmación humana antes de aprender.
* `ADR-003` — Arquitectura del Conocimiento mediante Workspaces.
* `ADR-004` — Adaptadores para proveedores de IA.
* `ADR-007` — Gateway como punto único de entrada.
* `ADR-008` — Plano Maestro v1.0.

Este diagrama no sustituye dichos documentos.

Su función es representar visualmente el flujo conceptual de interacción que se desprende de ellos.

---

# 7. Límites del diagrama

Este documento no define:

* tecnologías específicas;
* lenguajes de programación;
* APIs;
* estructuras de datos;
* algoritmos;
* implementación de agentes;
* implementación de memoria;
* mecanismos concretos de autenticación;
* protocolos de comunicación.

Estos elementos deberán definirse posteriormente en documentos técnicos especializados cuando corresponda.

---

# 8. Estado arquitectónico

DIAGRAMA-009 representa el flujo conceptual general de interacción definido para la versión actual de la arquitectura de JARVIS AI.

Cualquier modificación significativa al flujo deberá:

1. Ser analizada.
2. Revisarse respecto a la arquitectura existente.
3. Verificarse contra la Constitución del Proyecto.
4. Registrar un ADR cuando implique una nueva decisión arquitectónica.
5. Actualizar este diagrama si el cambio modifica el flujo general.

---

# Historial de Revisiones

| Versión | Fecha      | Autor                 | Descripción                                                            |
| ------- | ---------- | --------------------- | ---------------------------------------------------------------------- |
| 1.0.0   | Julio 2026 | Héctor Gómez Carranza | Primera versión oficial del Flujo General de Interacción de JARVIS AI. |

---

**Fin del documento**

**DIAGRAMA-009 — Flujo General de Interacción de JARVIS AI**
