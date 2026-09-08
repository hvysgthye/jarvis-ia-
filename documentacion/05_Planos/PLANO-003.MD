# PLANO-003 — Arquitectura del Sistema de Memoria de JARVIS AI

**Código:** PLANO-003
**Nombre:** Arquitectura del Sistema de Memoria de JARVIS AI
**Versión:** 1.0.0
**Estado:** En revisión por el Consejo de Arquitectura
**Clasificación:** Plano Arquitectónico
**Ubicación:** `Documentación/03_Arquitectura/Planos/`
**Última actualización:** Julio 2026

---

> *"Un segundo cerebro no consiste en recordar todo. Consiste en saber qué recordar, dónde conservarlo y cuándo volver a utilizarlo."*

---

# Índice

1. Propósito del plano
2. La memoria dentro de JARVIS AI
3. Principios fundamentales de la memoria
4. Vista general del sistema de memoria
5. Memoria de Conversación
6. Memoria Temporal
7. Memoria Permanente
8. Memoria de Preferencias
9. Biblioteca
10. Historial
11. Memoria de Workspaces
12. Ciclo de vida de la información
13. Clasificación del conocimiento
14. Flujo de almacenamiento
15. Flujo de recuperación
16. Relación entre memoria y Core
17. Autorización del usuario
18. Organización del conocimiento
19. Eliminación y olvido
20. Independencia tecnológica
21. Evolución futura
22. Relación con otros documentos
23. Conclusión
24. Historial de revisiones

---

# 1. Propósito del Plano

PLANO-003 define la arquitectura conceptual del sistema de memoria de JARVIS AI.

La memoria constituye uno de los componentes fundamentales del proyecto debido a que representa la base del concepto de **Segundo Cerebro**.

Su propósito no consiste simplemente en almacenar información.

Su finalidad consiste en permitir que JARVIS pueda:

* recordar;
* organizar;
* recuperar;
* relacionar;
* conservar;
* archivar;
* eliminar conocimiento.

La memoria deberá permitir que el sistema pueda aprender de manera controlada y utilizar el conocimiento acumulado para proporcionar una asistencia más útil a lo largo del tiempo.

Este plano define la organización conceptual de la memoria.

No define todavía:

* bases de datos concretas;
* tecnologías de almacenamiento;
* modelos de embeddings;
* sistemas vectoriales;
* estructuras de código;
* algoritmos de recuperación.

Esos elementos pertenecerán a documentos técnicos posteriores y a la fase de implementación.

---

# 2. La Memoria dentro de JARVIS AI

Dentro de la arquitectura general, la Memoria pertenece a la **Capa de Conocimiento**.

Su relación conceptual es:

```text
                    USUARIO
                       │
                       ▼
                    GATEWAY
                       │
                       ▼
                      CORE
                       │
             ┌─────────┴─────────┐
             │                   │
             ▼                   ▼
         CAPACIDADES          MEMORIA
             │                   │
             │                   │
             └─────────┬─────────┘
                       │
                       ▼
                  CONOCIMIENTO
```

La Memoria proporciona contexto al sistema.

Las capacidades generan nueva información.

El Core coordina ambas partes.

De esta manera, JARVIS no funciona únicamente como un sistema que responde solicitudes aisladas.

Puede utilizar el conocimiento acumulado para comprender mejor el contexto de trabajo del usuario.

---

# 3. Principios Fundamentales de la Memoria

El sistema de memoria deberá respetar los siguientes principios.

## Principio 1. No todo debe recordarse

La memoria no deberá convertirse en un depósito infinito de información sin organización.

La información deberá evaluarse antes de conservarse como conocimiento permanente.

---

## Principio 2. El usuario conserva el control

JARVIS deberá respetar la decisión del usuario respecto a qué información debe conservarse.

La información importante no deberá convertirse automáticamente en memoria permanente sin considerar la autorización correspondiente.

Este principio se encuentra relacionado directamente con **ADR-002**.

---

## Principio 3. La memoria debe estar organizada

La información deberá conservarse dentro de una estructura comprensible.

Los Workspaces representan uno de los principales mecanismos de organización.

Este principio se encuentra establecido en **ADR-003**.

---

## Principio 4. La memoria debe tener ciclo de vida

La información podrá:

```text
Nacer
  │
  ▼
Ser utilizada
  │
  ▼
Ser clasificada
  │
  ├──────────► Activa
  │
  ├──────────► Archivada
  │
  └──────────► Eliminada
```

La memoria no deberá considerarse estática.

---

## Principio 5. La memoria debe ser recuperable

Guardar información sin poder encontrarla posteriormente no constituye una memoria útil.

El sistema deberá permitir recuperar conocimiento relevante cuando resulte necesario.

---

## Principio 6. La memoria debe conservar contexto

La información aislada tiene menos valor que la información relacionada con su contexto.

Siempre que sea posible, el conocimiento deberá conservar relaciones relevantes con:

* usuario;
* Workspace;
* proyecto;
* conversación;
* fecha;
* decisión;
* documento;
* tarea.

---

# 4. Vista General del Sistema de Memoria

La arquitectura conceptual del sistema será:

```text
                     SISTEMA DE MEMORIA
                            │
        ┌───────────────────┼────────────────────┐
        │                   │                    │
        ▼                   ▼                    ▼
 Memoria de            Memoria              Memoria de
 Conversación         Temporal              Preferencias
        │                   │                    │
        └───────────────────┼────────────────────┘
                            │
                            ▼
                    Clasificación
                            │
              ┌─────────────┼──────────────┐
              │             │              │
              ▼             ▼              ▼
           Activa       Archivada       Eliminada
              │             │
              └──────┬──────┘
                     │
                     ▼
              CONOCIMIENTO
                     │
        ┌────────────┼────────────┐
        │            │            │
        ▼            ▼            ▼
    Biblioteca   Historial    Workspaces
```

Cada componente representa una función distinta dentro del sistema de conocimiento.

No todos los elementos deberán almacenar información de la misma manera.

---

# 5. Memoria de Conversación

La Memoria de Conversación representa el contexto inmediato de una interacción.

Su propósito consiste en permitir que JARVIS comprenda lo que está ocurriendo dentro de una conversación activa.

Por ejemplo:

```text
Usuario:
"Quiero continuar con el proyecto."

JARVIS necesita conocer:

¿Qué proyecto?
¿Qué se estaba haciendo?
¿Cuál fue la última decisión?
¿En qué punto se quedó la conversación?
```

La Memoria de Conversación proporciona ese contexto inmediato.

## Responsabilidades

* Mantener contexto de la conversación.
* Relacionar mensajes recientes.
* Facilitar continuidad.
* Permitir comprensión de referencias inmediatas.

## Característica

Esta memoria no representa necesariamente conocimiento permanente.

Una conversación puede terminar sin que toda su información deba conservarse indefinidamente.

---

# 6. Memoria Temporal

La Memoria Temporal conserva información útil durante un periodo limitado.

Puede utilizarse para:

* tareas actuales;
* contexto de una sesión;
* información provisional;
* resultados intermedios;
* procesos en ejecución.

Su propósito consiste en proporcionar contexto sin convertir automáticamente cada dato en conocimiento permanente.

Conceptualmente:

```text
Información temporal
        │
        ▼
      Uso
        │
        ▼
    Evaluación
        │
    ┌───┴────┐
    │        │
    ▼        ▼
Descartar  Conservar
              │
              ▼
        Memoria permanente
```

---

# 7. Memoria Permanente

La Memoria Permanente contiene información que ha sido considerada suficientemente importante para conservarse a largo plazo.

Puede incluir:

* conocimientos importantes;
* decisiones relevantes;
* información autorizada por el usuario;
* datos fundamentales del contexto personal o de proyectos.

La Memoria Permanente deberá utilizarse con criterio.

No deberá convertirse en un depósito indiscriminado.

La información deberá tener una razón para permanecer.

---

# 8. Memoria de Preferencias

La Memoria de Preferencias representa información relacionada con la manera en que el usuario desea trabajar con JARVIS.

Puede incluir preferencias como:

* estilo de interacción;
* organización;
* formato de respuestas;
* hábitos de trabajo;
* preferencias de proyectos.

El objetivo consiste en permitir que JARVIS adapte su comportamiento sin obligar al usuario a repetir constantemente las mismas instrucciones.

La información de preferencias deberá mantenerse organizada y podrá ser modificada o eliminada por el usuario.

---

# 9. Biblioteca

La Biblioteca representa el espacio destinado a conservar recursos y conocimiento estructurado.

Puede contener:

* documentos;
* referencias;
* archivos;
* información relevante;
* materiales de consulta.

La Biblioteca no debe confundirse con la memoria conversacional.

Su función consiste en conservar recursos que pueden ser consultados posteriormente.

Conceptualmente:

```text
Memoria
   │
   ├── Conocimiento
   │
   └── Contexto
          │
          ▼
       Biblioteca
          │
          ├── Documentos
          ├── Archivos
          └── Recursos
```

La Biblioteca forma parte del ecosistema de conocimiento de JARVIS AI.

---

# 10. Historial

El Historial conserva el registro de actividades relevantes realizadas dentro del sistema.

Puede permitir conocer:

* qué ocurrió;
* cuándo ocurrió;
* qué decisiones se tomaron;
* qué acciones se realizaron.

El Historial tiene una función principalmente retrospectiva.

Mientras la Memoria busca proporcionar conocimiento útil para el presente y futuro, el Historial permite comprender el pasado del sistema.

---

# 11. Memoria de Workspaces

Los Workspaces representan el principal mecanismo de separación contextual del conocimiento.

Cada Workspace podrá mantener su propio conjunto de información.

```text
                 JARVIS
                    │
        ┌───────────┼────────────┐
        │           │            │
        ▼           ▼            ▼
    Workspace A  Workspace B  Workspace C
        │           │            │
        ▼           ▼            ▼
     Memoria     Memoria      Memoria
     propia      propia       propia
```

Por ejemplo:

```text
Workspace: JARVIS AI
├── Documentación
├── Decisiones
├── Tareas
└── Memoria

Workspace: ConectaTech
├── Documentación
├── Finanzas
├── Investigación
└── Memoria

Workspace: Proyecto Escolar
├── Tareas
├── Recursos
└── Memoria
```

El objetivo consiste en evitar que la información de proyectos diferentes se mezcle innecesariamente.

Un conocimiento perteneciente a un Workspace deberá permanecer asociado a su contexto salvo que exista una razón para compartirlo.

---

# 12. Ciclo de Vida de la Información

Toda información almacenada deberá poder atravesar un ciclo de vida.

```text
                INFORMACIÓN
                     │
                     ▼
                  Captura
                     │
                     ▼
                 Evaluación
                     │
          ┌──────────┼──────────┐
          │          │          │
          ▼          ▼          ▼
       Temporal    Activa     Descartada
          │          │
          │          ▼
          │       Archivada
          │          │
          └──────────┼──────────┐
                     │          │
                     ▼          ▼
                  Reactivar   Eliminar
```

Los estados principales establecidos por **ADR-003** son:

### 🟢 Activa

Información utilizada frecuentemente o relevante para el trabajo actual.

### 🟡 Archivada

Información que debe conservarse, pero que ya no forma parte del trabajo cotidiano.

### 🔴 Eliminada

Información que ha sido eliminada definitivamente.

La clasificación deberá permitir mantener la memoria organizada y evitar acumulación innecesaria.

---

# 13. Clasificación del Conocimiento

Antes de convertirse en conocimiento permanente, la información deberá ser evaluada.

Conceptualmente:

```text
Información nueva
       │
       ▼
¿Es relevante?
       │
   ┌───┴───┐
   │       │
  NO      SÍ
   │       │
   ▼       ▼
Descartar ¿Debe conservarse?
               │
          ┌────┴────┐
          │         │
         NO        SÍ
          │         │
          ▼         ▼
       Temporal  Confirmación
                      │
                      ▼
                Memoria autorizada
```

La evaluación deberá considerar:

* relevancia;
* utilidad futura;
* contexto;
* duración esperada;
* autorización del usuario cuando corresponda.

---

# 14. Flujo de Almacenamiento

El flujo conceptual para conservar información será:

```text
Información
    │
    ▼
    Core
    │
    ▼
Evaluación del conocimiento
    │
    ▼
Clasificación
    │
    ├────────► Temporal
    │
    ├────────► Activa
    │
    ├────────► Archivada
    │
    └────────► Eliminada
    │
    ▼
Memoria correspondiente
```

Cuando la información implique aprendizaje permanente o una modificación importante, deberá aplicarse el principio establecido en **ADR-002**:

> JARVIS deberá confirmar con el usuario antes de incorporar dicho conocimiento de manera permanente.

---

# 15. Flujo de Recuperación

Cuando JARVIS necesite información para resolver una solicitud, el flujo conceptual será:

```text
Solicitud del usuario
        │
        ▼
       Core
        │
        ▼
Identificación de contexto
        │
        ▼
Consulta de memoria
        │
        ├──────────────┐
        │              │
        ▼              ▼
Workspace         Memoria general
        │              │
        └───────┬──────┘
                ▼
          Información relevante
                │
                ▼
               Core
                │
                ▼
           Procesamiento
                │
                ▼
             Respuesta
```

La recuperación deberá priorizar información relevante para el contexto actual.

Por ejemplo, si el usuario trabaja dentro de un Workspace específico, la información perteneciente a ese espacio deberá tener prioridad frente a información no relacionada.

---

# 16. Relación entre Memoria y Core

El Core representa el coordinador central.

La Memoria representa el conocimiento.

Su relación conceptual será:

```text
              CORE
                │
        ┌───────┴────────┐
        │                │
        ▼                ▼
   Consultar         Almacenar
   conocimiento     conocimiento
        │                │
        └───────┬────────┘
                ▼
              MEMORIA
```

El Core podrá solicitar información a la Memoria.

La Memoria podrá proporcionar información relevante.

El Core podrá solicitar que nueva información sea evaluada para su conservación.

Sin embargo, la Memoria no deberá convertirse en responsable de coordinar el sistema completo.

Cada componente mantiene su responsabilidad.

---

# 17. Autorización del Usuario

JARVIS AI reconoce al usuario como autoridad final sobre su conocimiento personal.

Por ello, cuando una acción implique:

* aprendizaje permanente;
* modificación importante de memoria;
* conservación de información sensible para el funcionamiento del usuario;

JARVIS deberá solicitar confirmación cuando corresponda.

Este principio representa la aplicación arquitectónica de **ADR-002**.

La relación será:

```text
JARVIS detecta información relevante
             │
             ▼
       Evalúa importancia
             │
             ▼
 ¿Requiere aprendizaje permanente?
             │
        ┌────┴────┐
        │         │
       NO        SÍ
        │         │
        ▼         ▼
  Continuar    Preguntar
                  │
                  ▼
             Usuario decide
                  │
          ┌───────┴───────┐
          │               │
          ▼               ▼
        Acepta          Rechaza
          │               │
          ▼               ▼
       Guardar         No guardar
```

La memoria deberá respetar la decisión tomada.

---

# 18. Organización del Conocimiento

El conocimiento de JARVIS deberá organizarse considerando múltiples dimensiones.

```text
                    CONOCIMIENTO
                         │
       ┌─────────────────┼─────────────────┐
       │                 │                 │
       ▼                 ▼                 ▼
    Workspace         Tipo            Estado
       │                 │                 │
       ▼                 ▼                 ▼
   Proyecto          Documento         Activo
   Contexto          Preferencia       Archivado
   Tareas            Decisión          Eliminado
   Memoria            Evento
```

Esto permite que una misma información pueda ser comprendida desde diferentes perspectivas.

Por ejemplo:

```text
Decisión
   │
   ├── Workspace: JARVIS AI
   ├── Tipo: Arquitectura
   ├── Estado: Activa
   └── Fecha: determinada
```

La organización contextual será fundamental para evitar que el Segundo Cerebro se convierta en una colección desordenada de datos.

---

# 19. Eliminación y Olvido

La memoria debe contemplar la capacidad de olvidar.

No conservar información indefinidamente constituye también una decisión arquitectónica.

La información podrá eliminarse cuando:

* haya dejado de tener valor;
* el usuario solicite eliminarla;
* sea redundante;
* haya sido reemplazada;
* su conservación ya no sea necesaria.

Conceptualmente:

```text
Información almacenada
        │
        ▼
¿Debe permanecer?
        │
   ┌────┴────┐
   │         │
  SÍ        NO
   │         │
   ▼         ▼
Conservar  Eliminar
```

La eliminación deberá distinguirse claramente del archivado.

Archivar significa conservar fuera del trabajo cotidiano.

Eliminar significa retirar definitivamente la información.

---

# 20. Independencia Tecnológica

La arquitectura del sistema de memoria deberá permanecer independiente de una tecnología específica.

El sistema podrá evolucionar utilizando diferentes mecanismos de almacenamiento.

Por ejemplo, en el futuro podrían utilizarse:

* almacenamiento local;
* bases de datos;
* sistemas vectoriales;
* sistemas distribuidos;
* tecnologías futuras.

Sin embargo, estos mecanismos representan detalles de implementación.

La arquitectura conceptual de la memoria deberá permanecer estable aunque la tecnología cambie.

Esto mantiene coherencia con:

* CONST-001;
* PROY-002;
* ADR-004.

---

# 21. Evolución Futura

La memoria representa uno de los componentes que más evolucionará durante la vida del proyecto.

Su desarrollo podrá avanzar progresivamente.

La evolución conceptual podrá incluir:

```text
Memoria básica
      │
      ▼
Memoria organizada
      │
      ▼
Memoria contextual
      │
      ▼
Memoria relacionada
      │
      ▼
Segundo Cerebro
```

Sin embargo, cada evolución deberá mantener los principios fundamentales:

* organización;
* control del usuario;
* separación de contextos;
* ciclo de vida;
* capacidad de recuperación;
* independencia tecnológica.

La complejidad de la memoria deberá aumentar únicamente cuando exista una necesidad real.

---

# 22. Relación con Otros Documentos

PLANO-003 se relaciona directamente con:

### PROY-002

Define la arquitectura general donde la Memoria pertenece a la Capa de Conocimiento.

### PLANO-001

Presenta la visión general del sistema y ubica la Memoria dentro del Plano Maestro.

### PLANO-002

Define la arquitectura de capas donde la Memoria forma parte de la Capa de Conocimiento.

### CONST-001

Establece los principios permanentes de documentación, evolución, calidad y control del usuario.

### ADR-002

Establece la confirmación del usuario antes del aprendizaje permanente.

### ADR-003

Establece la organización del conocimiento mediante Workspaces y el ciclo de vida de la información.

### ADR-017

Establece que la documentación oficial representa la fuente única de verdad del proyecto.

Los documentos técnicos futuros podrán desarrollar la implementación específica del sistema de memoria.

---

# 23. Conclusión

La Memoria representa uno de los pilares fundamentales de JARVIS AI.

Sin memoria, JARVIS podría responder.

Con memoria, JARVIS puede aprender del contexto.

Pero el objetivo no consiste en recordar absolutamente todo.

El objetivo consiste en construir un sistema capaz de conservar conocimiento útil, organizado y recuperable.

La arquitectura definida en este plano establece una base conceptual para lograrlo mediante:

* Memoria de Conversación;
* Memoria Temporal;
* Memoria Permanente;
* Memoria de Preferencias;
* Biblioteca;
* Historial;
* Workspaces;
* ciclo de vida de la información.

Todas estas piezas forman parte de un mismo propósito:

> **Convertir la información acumulada en conocimiento organizado que pueda ayudar al usuario a pensar, recordar y trabajar mejor.**

Ese es el fundamento arquitectónico del concepto de **Segundo Cerebro de JARVIS AI**.

---

# 24. Historial de Revisiones

| Versión | Fecha      | Autor                 | Descripción                                                                            |
| ------- | ---------- | --------------------- | -------------------------------------------------------------------------------------- |
| 1.0.0   | Julio 2026 | Héctor Gómez Carranza | Primera versión oficial del plano de Arquitectura del Sistema de Memoria de JARVIS AI. |

---

**Fin del documento**

**PLANO-003 — Arquitectura del Sistema de Memoria de JARVIS AI**
