# DIAGRAMA-005 — Flujo de Ejecución de una Tarea en JARVIS AI

**Código:** DIAGRAMA-005
**Nombre:** Flujo de Ejecución de una Tarea en JARVIS AI
**Versión:** 1.0.0
**Estado:** En revisión por el Consejo de Arquitectura
**Clasificación:** Diagrama Arquitectónico
**Ubicación:** `Documentación/06_Diagramas/`
**Última actualización:** Julio 2026

---

> *"JARVIS no debe limitarse a recibir una orden. Debe comprenderla, organizarla, ejecutar lo necesario y entregar un resultado coherente al usuario."*

---

# 1. Propósito

DIAGRAMA-005 representa el flujo conceptual que sigue JARVIS AI desde que el usuario solicita una tarea hasta que recibe el resultado.

El objetivo es mostrar cómo los diferentes componentes arquitectónicos colaboran durante la ejecución de una tarea.

Este diagrama representa el comportamiento conceptual del sistema.

No define código.

No establece algoritmos.

No determina tecnologías específicas.

No representa una implementación técnica definitiva.

Su función consiste en mostrar el recorrido general de una tarea dentro de la arquitectura de JARVIS AI.

---

# 2. Principio Fundamental

Toda tarea deberá seguir un flujo organizado en el que cada componente cumpla una responsabilidad específica.

De manera conceptual:

```text
Usuario
   │
   ▼
Gateway
   │
   ▼
Core
   │
   ▼
Comprender
   │
   ▼
Consultar contexto
   │
   ▼
Planificar
   │
   ▼
Seleccionar capacidad
   │
   ▼
Ejecutar
   │
   ▼
Revisar
   │
   ▼
Responder
   │
   ▼
Usuario
```

El flujo podrá variar dependiendo de la naturaleza de la tarea, pero la arquitectura deberá conservar la separación de responsabilidades.

---

# 3. Diagrama Principal

```text
                         ┌─────────────────────────┐
                         │         USUARIO         │
                         │                         │
                         │ "Necesito realizar      │
                         │  una tarea"             │
                         └────────────┬────────────┘
                                      │
                                      ▼
                         ┌─────────────────────────┐
                         │        GATEWAY          │
                         │                         │
                         │ Recibe la solicitud     │
                         │ desde el canal utilizado│
                         └────────────┬────────────┘
                                      │
                                      ▼
                         ┌─────────────────────────┐
                         │          CORE           │
                         │                         │
                         │ Coordina la solicitud   │
                         └────────────┬────────────┘
                                      │
                                      ▼
                         ┌─────────────────────────┐
                         │  ANÁLISIS DE INTENCIÓN   │
                         │                         │
                         │ ¿Qué necesita realmente │
                         │ el usuario?             │
                         └────────────┬────────────┘
                                      │
                                      ▼
                         ┌─────────────────────────┐
                         │   CONSULTAR CONTEXTO    │
                         │                         │
                         │ Memoria                 │
                         │ Workspace               │
                         │ Documentos              │
                         │ Historial relevante     │
                         └────────────┬────────────┘
                                      │
                                      ▼
                         ┌─────────────────────────┐
                         │       PLANIFICACIÓN     │
                         │                         │
                         │ ¿Qué pasos son          │
                         │ necesarios?             │
                         └────────────┬────────────┘
                                      │
                                      ▼
                         ┌─────────────────────────┐
                         │   SELECCIÓN DE CAPACIDAD│
                         │                         │
                         │ Agente                  │
                         │ Herramienta             │
                         │ Workspace               │
                         │ Servicio externo        │
                         └────────────┬────────────┘
                                      │
                                      ▼
                         ┌─────────────────────────┐
                         │       EJECUCIÓN         │
                         │                         │
                         │ Se realiza la tarea     │
                         │ correspondiente        │
                         └────────────┬────────────┘
                                      │
                                      ▼
                         ┌─────────────────────────┐
                         │    REVISIÓN DEL         │
                         │       RESULTADO         │
                         │                         │
                         │ ¿El resultado cumple    │
                         │ con el objetivo?        │
                         └────────────┬────────────┘
                                      │
                         ┌────────────┴────────────┐
                         │                         │
                        NO                        SÍ
                         │                         │
                         ▼                         ▼
              ┌───────────────────┐    ┌──────────────────────┐
              │ Ajustar o repetir  │    │ Preparar respuesta   │
              │ la ejecución      │    │ para el usuario      │
              └─────────┬─────────┘    └──────────┬───────────┘
                        │                           │
                        └─────────────┐             │
                                      │             │
                                      ▼             ▼
                               ┌─────────────────────────┐
                               │       RESPUESTA         │
                               │                         │
                               │ Resultado final         │
                               └────────────┬────────────┘
                                            │
                                            ▼
                               ┌─────────────────────────┐
                               │         USUARIO         │
                               └─────────────────────────┘
```

---

# 4. Descripción del Flujo

## 4.1 El Usuario

Toda ejecución comienza con una necesidad expresada por el usuario.

La solicitud puede consistir en:

* una pregunta;
* una tarea;
* una instrucción;
* una solicitud de investigación;
* una acción;
* una petición de organización;
* una necesidad relacionada con un Workspace.

El sistema existe para asistir al usuario.

---

## 4.2 Gateway

El Gateway representa el punto de entrada de la solicitud.

La petición puede llegar desde cualquiera de los canales disponibles.

Por ejemplo:

* Escritorio.
* Voz.
* Telegram.
* WhatsApp.
* Aplicación móvil.
* Página web.
* Otros canales futuros.

El Gateway recibe la solicitud y la entrega al Core.

---

## 4.3 Core

El Core coordina el proceso.

No ejecuta directamente todas las tareas.

Su función consiste en comprender el flujo general y coordinar los componentes necesarios.

El Core determina qué partes del sistema deberán participar.

---

## 4.4 Análisis de Intención

JARVIS deberá comprender qué desea realmente el usuario.

La misma frase puede tener diferentes significados dependiendo del contexto.

Por ello, antes de ejecutar una tarea deberá identificarse la intención correspondiente.

Conceptualmente:

```text
Solicitud
   │
   ▼
¿Qué quiere el usuario?
   │
   ├── Preguntar
   ├── Investigar
   ├── Crear
   ├── Modificar
   ├── Organizar
   ├── Ejecutar
   └── Aprender
```

La clasificación de la intención permitirá determinar el siguiente paso.

---

## 4.5 Consulta de Contexto

Una vez comprendida la intención, JARVIS podrá consultar información relevante.

El contexto puede provenir de:

* Memoria.
* Workspace actual.
* Documentos.
* Decisiones previas.
* Historial relevante.
* Preferencias autorizadas por el usuario.

El objetivo consiste en evitar que JARVIS trate cada solicitud como si fuera completamente independiente.

---

## 4.6 Planificación

Dependiendo de la complejidad de la tarea, JARVIS podrá determinar los pasos necesarios para alcanzar el resultado.

Una tarea sencilla podría requerir una sola acción.

Una tarea compleja podría requerir varias.

Conceptualmente:

```text
Objetivo
   │
   ▼
Dividir en pasos
   │
   ├── Paso 1
   ├── Paso 2
   ├── Paso 3
   └── Resultado esperado
```

La planificación deberá mantenerse proporcional a la complejidad de la tarea.

No deberá introducirse complejidad innecesaria.

---

## 4.7 Selección de Capacidad

El Core coordinará la participación de las capacidades necesarias.

Estas pueden incluir:

* Agentes especializados.
* Workspaces.
* Herramientas.
* Adaptadores.
* Servicios externos.
* Modelos de inteligencia artificial.

La selección dependerá de la naturaleza de la tarea.

---

## 4.8 Ejecución

Durante esta etapa se realiza el trabajo correspondiente.

Los agentes y herramientas involucrados ejecutan sus responsabilidades.

El Core mantiene la coordinación general del proceso.

Los Adaptadores permiten utilizar servicios externos cuando sea necesario, manteniendo aisladas las dependencias externas.

---

## 4.9 Revisión del Resultado

Antes de entregar el resultado, JARVIS deberá determinar si la tarea fue completada correctamente.

Conceptualmente:

```text
Resultado
    │
    ▼
¿Cumple el objetivo?
    │
 ┌──┴──┐
 │     │
NO    SÍ
 │     │
 ▼     ▼
Ajustar Responder
 │
 ▼
Reintentar
```

Si el resultado no es suficiente, el sistema podrá ajustar el proceso y volver a ejecutar la tarea correspondiente.

---

## 4.10 Respuesta

Una vez obtenido un resultado satisfactorio, JARVIS prepara la respuesta para el usuario.

La respuesta regresará a través del Gateway hacia el canal correspondiente.

El proceso finaliza con la entrega del resultado al usuario.

---

# 5. Flujo Simplificado

Para comprender el funcionamiento de manera rápida:

```text
┌──────────┐
│ Usuario  │
└────┬─────┘
     │
     ▼
┌──────────┐
│ Gateway  │
└────┬─────┘
     │
     ▼
┌──────────┐
│   Core   │
└────┬─────┘
     │
     ▼
┌──────────────┐
│ Comprender   │
└──────┬───────┘
       │
       ▼
┌──────────────┐
│   Contexto   │
└──────┬───────┘
       │
       ▼
┌──────────────┐
│ Planificar   │
└──────┬───────┘
       │
       ▼
┌──────────────┐
│   Ejecutar   │
└──────┬───────┘
       │
       ▼
┌──────────────┐
│   Revisar    │
└──────┬───────┘
       │
       ▼
┌──────────────┐
│  Responder   │
└──────┬───────┘
       │
       ▼
┌──────────┐
│ Usuario  │
└──────────┘
```

---

# 6. Relación con la Arquitectura General

El flujo de ejecución representa cómo los componentes definidos en **PROY-002 — Arquitectura General de JARVIS AI** colaboran durante una tarea.

La relación conceptual es:

```text
Usuario
   │
   ▼
Interfaces
   │
   ▼
Gateway
   │
   ▼
Core
   │
   ├──────────────► Memoria
   │
   ├──────────────► Workspaces
   │
   ├──────────────► Agentes
   │
   └──────────────► Adaptadores
                         │
                         ▼
                Servicios Externos
```

El flujo de ejecución no modifica la arquitectura general.

Representa una aplicación concreta de sus principios.

---

# 7. Principios Representados

Este diagrama refleja los siguientes principios establecidos en la documentación oficial:

### El Core coordina

El Core dirige el proceso, pero no asume todas las responsabilidades.

### El Gateway es la entrada

Las solicitudes llegan al sistema mediante el Gateway.

### La Memoria aporta contexto

El conocimiento existente puede utilizarse cuando resulte relevante.

### Los Workspaces mantienen el contexto

Las tareas se realizan dentro del contexto correspondiente.

### Los Agentes ejecutan capacidades especializadas

Cada agente participa según su responsabilidad.

### Los Adaptadores aíslan servicios externos

Las dependencias externas permanecen separadas del núcleo del sistema.

### El usuario conserva el control

Las acciones que impliquen aprendizaje permanente o decisiones importantes deberán respetar el principio de confirmación establecido en **ADR-002**.

---

# 8. Relación con Otros Documentos

Este diagrama se relaciona principalmente con:

* **CONST-001 — Constitución del Proyecto**
* **PROY-002 — Arquitectura General de JARVIS AI**
* **ADR-001 — El Core será el centro absoluto del sistema**
* **ADR-002 — Confirmación humana antes de aprender**
* **ADR-003 — Arquitectura del Conocimiento mediante Workspaces**
* **ADR-004 — Adaptadores para proveedores de IA**
* **ADR-006 — Arquitectura preparada para múltiples canales**
* **ADR-007 — Gateway como punto único de entrada**
* **ADR-008 — Plano Maestro v1.0**

Este documento representa visualmente el flujo conceptual de ejecución derivado de dichas decisiones.

---

# 9. Interpretación Arquitectónica

El flujo de ejecución de JARVIS AI puede resumirse de la siguiente manera:

> **El usuario plantea una necesidad. El Gateway la recibe. El Core coordina su procesamiento. JARVIS comprende la intención, consulta el contexto necesario, planifica la solución, selecciona las capacidades correspondientes, ejecuta la tarea, revisa el resultado y finalmente responde al usuario.**

Este proceso permite mantener una separación clara entre:

* recibir;
* comprender;
* recordar;
* planificar;
* ejecutar;
* revisar;
* responder.

Esta separación será fundamental para mantener una arquitectura modular y evolutiva.

---

# Historial de Revisiones

| Versión | Fecha      | Autor                 | Descripción                                                                    |
| ------- | ---------- | --------------------- | ------------------------------------------------------------------------------ |
| 1.0.0   | Julio 2026 | Héctor Gómez Carranza | Primera versión del Diagrama del Flujo de Ejecución de una Tarea en JARVIS AI. |

---

**Fin del documento**

**DIAGRAMA-005 — Flujo de Ejecución de una Tarea en JARVIS AI**
