# PLANO-001 — ARQUITECTURA GENERAL DE JARVIS AI

**Código:** PLANO-001
**Nombre:** Arquitectura General de JARVIS AI
**Versión:** 1.0.0
**Estado:** En revisión por el Consejo de Arquitectura
**Clasificación:** Plano Arquitectónico Oficial
**Ubicación:** `Documentación/05_Planos/`
**Última actualización:** Julio 2026

---

> *"Un plano no construye la casa. Pero sin él, nadie sabe exactamente qué casa está construyendo."*

---

# Índice

1. Propósito
2. Alcance
3. Relación con la Arquitectura General
4. Principio Arquitectónico Central
5. Vista General de la Arquitectura
6. Capas Conceptuales del Sistema
7. Componentes Arquitectónicos Principales
8. Relaciones entre Componentes
9. Flujo Arquitectónico General
10. Flujo de una Solicitud
11. Flujo del Conocimiento
12. Fronteras del Sistema
13. Independencia y Sustitución
14. Evolución Arquitectónica
15. Límites Arquitectónicos
16. Trazabilidad con las Decisiones Arquitectónicas
17. Conclusión
18. Historial de Revisiones

---

# 1. Propósito

PLANO-001 constituye el primer plano arquitectónico detallado de JARVIS AI.

Su propósito es representar la organización general del sistema y establecer una visión estructural común para comprender cómo se relacionan sus principales componentes.

Este documento desarrolla la arquitectura definida en:

* **PROY-002 — Arquitectura General de JARVIS AI**
* **CONST-001 — Constitución del Proyecto**
* **ADR-001 a ADR-009**

El plano no describe código fuente.

No define lenguajes de programación.

No establece tecnologías concretas de implementación.

No define clases, funciones ni estructuras internas de código.

Su propósito es representar la estructura arquitectónica conceptual sobre la cual posteriormente se desarrollarán los componentes individuales.

---

# 2. Alcance

Este plano comprende la arquitectura general de JARVIS AI.

Su alcance incluye:

* Usuario.
* Interfaces y canales.
* Gateway.
* Core.
* Memoria.
* Agentes.
* Workspaces.
* Adaptadores.
* Herramientas y servicios externos.
* Flujo general de información.
* Flujo del conocimiento.
* Fronteras entre componentes.
* Principios de independencia y evolución.

Los detalles internos de cada componente serán desarrollados posteriormente en sus respectivos planos arquitectónicos.

---

# 3. Relación con la Arquitectura General

PROY-002 establece la visión general de la arquitectura de JARVIS AI.

PLANO-001 transforma esa visión conceptual en una representación arquitectónica estructurada.

La relación entre ambos documentos es:

```text
PROY-002
Arquitectura General
       │
       ▼
PLANO-001
Arquitectura General Detallada
       │
       ├── PLANO-002
       │   Arquitectura del Core
       │
       ├── PLANO-003
       │   Arquitectura de Memoria
       │
       ├── PLANO-004
       │   Arquitectura de Agentes
       │
       ├── PLANO-005
       │   Arquitectura de Workspaces
       │
       ├── PLANO-006
       │   Arquitectura de Adaptadores
       │
       └── PLANO-007
           Arquitectura de Interfaces y Canales
```

PLANO-001 constituye, por tanto, el punto de referencia arquitectónico común para los planos posteriores.

---

# 4. Principio Arquitectónico Central

La arquitectura de JARVIS AI se organiza alrededor de un principio fundamental:

> **El usuario interactúa con JARVIS a través de un punto de entrada controlado, el Gateway comunica la solicitud con el Core, y el Core coordina los componentes especializados necesarios para resolverla.**

El sistema puede representarse conceptualmente de la siguiente manera:

```text
                         USUARIO
                            │
                            ▼
                 INTERFACES Y CANALES
                            │
                            ▼
                        GATEWAY
                            │
                            ▼
                          CORE
                            │
             ┌──────────────┼──────────────┐
             │              │              │
             ▼              ▼              ▼
          MEMORIA        AGENTES       WORKSPACES
             │              │              │
             └──────────────┼──────────────┘
                            │
                            ▼
                       ADAPTADORES
                            │
                            ▼
                SERVICIOS EXTERNOS
```

Esta estructura representa la organización conceptual principal del sistema.

Cada componente posee una responsabilidad propia.

Ningún componente debe asumir innecesariamente las responsabilidades de otro.

---

# 5. Vista General de la Arquitectura

La arquitectura general de JARVIS AI puede dividirse en cinco grandes zonas:

```text
┌──────────────────────────────────────────────────────────────┐
│                         USUARIO                              │
└──────────────────────────────┬───────────────────────────────┘
                               │
                               ▼
┌──────────────────────────────────────────────────────────────┐
│                   CAPA DE INTERACCIÓN                        │
│                                                              │
│  Escritorio │ Voz │ Telegram │ WhatsApp │ Web │ Móvil │ ... │
└──────────────────────────────┬───────────────────────────────┘
                               │
                               ▼
┌──────────────────────────────────────────────────────────────┐
│                         GATEWAY                              │
│                 Punto único de entrada                       │
└──────────────────────────────┬───────────────────────────────┘
                               │
                               ▼
┌──────────────────────────────────────────────────────────────┐
│                           CORE                               │
│                Centro de coordinación                       │
│                                                              │
│  Analizador de intención │ Router │ Gestor de eventos        │
└───────────────┬──────────────────────┬───────────────────────┘
                │                      │
                ▼                      ▼
┌──────────────────────────┐  ┌────────────────────────────────┐
│        MEMORIA           │  │            AGENTES              │
│                          │  │                                │
│ Contexto                 │  │ Programación                   │
│ Conocimiento             │  │ Investigación                  │
│ Conversaciones           │  │ Escritura                      │
│ Preferencias             │  │ Organización                   │
│ Historial                │  │ Automatización                 │
│ Workspaces               │  │ Futuros agentes                │
└──────────────┬───────────┘  └───────────────┬────────────────┘
               │                              │
               └──────────────┬───────────────┘
                              ▼
                    ┌──────────────────────┐
                    │     ADAPTADORES      │
                    │                      │
                    │ IA │ Herramientas    │
                    │ Servicios externos   │
                    └──────────┬───────────┘
                               │
                               ▼
                    ┌──────────────────────┐
                    │ SERVICIOS EXTERNOS   │
                    │                      │
                    │ Claude               │
                    │ Gemini               │
                    │ Modelos locales      │
                    │ APIs                  │
                    │ Herramientas         │
                    └──────────────────────┘
```

Esta representación define la arquitectura conceptual general.

Los componentes podrán evolucionar internamente siempre que mantengan sus responsabilidades y límites arquitectónicos.

---

# 6. Capas Conceptuales del Sistema

La arquitectura puede comprenderse mediante diferentes capas conceptuales.

## 6.1 Capa de Usuario

Representa a la persona que utiliza JARVIS AI.

El usuario constituye el origen y destino de toda interacción.

El sistema existe para asistir al usuario y ampliar sus capacidades.

El usuario conserva la autoridad final sobre decisiones importantes.

---

## 6.2 Capa de Interacción

Está formada por los diferentes medios mediante los cuales el usuario puede comunicarse con JARVIS.

Entre ellos pueden existir:

* Escritorio.
* Voz.
* Telegram.
* WhatsApp.
* Aplicación móvil.
* Página web.
* Otros canales futuros.

Estos canales no representan diferentes versiones de JARVIS.

Representan diferentes puertas de acceso al mismo sistema.

---

## 6.3 Capa de Entrada

El Gateway representa la frontera de entrada al sistema.

Su responsabilidad consiste en recibir y canalizar las solicitudes.

El Gateway evita que cada interfaz necesite conocer directamente la arquitectura interna.

---

## 6.4 Capa de Coordinación

El Core constituye el centro de coordinación.

Su responsabilidad consiste en interpretar la solicitud, determinar qué capacidades deben participar y coordinar la respuesta.

El Core no ejecuta directamente todas las tareas.

Coordina los componentes especializados.

---

## 6.5 Capa de Capacidades

Esta zona comprende los componentes que aportan capacidades específicas al sistema.

Incluye:

* Memoria.
* Agentes.
* Workspaces.

Cada uno aporta una función diferente.

---

## 6.6 Capa de Integración

Los Adaptadores permiten conectar JARVIS con sistemas externos.

Su función consiste en aislar las dependencias externas y evitar que estas contaminen la arquitectura interna.

---

## 6.7 Capa Externa

Comprende los servicios y tecnologías que se encuentran fuera del núcleo arquitectónico de JARVIS.

Pueden incluir:

* Proveedores de inteligencia artificial.
* Modelos locales.
* APIs.
* Servicios web.
* Herramientas externas.
* Plataformas de terceros.

La arquitectura deberá evitar depender innecesariamente de un proveedor específico.

---

# 7. Componentes Arquitectónicos Principales

## 7.1 Usuario

El usuario representa la razón de existencia del sistema.

JARVIS AI no opera como una entidad independiente cuyo objetivo sea sustituir al usuario.

Su propósito es colaborar con él.

El usuario conserva:

* Control.
* Criterio.
* Autorización.
* Responsabilidad final.

Esta relación constituye uno de los principios fundamentales del proyecto.

---

## 7.2 Interfaces y Canales

Las interfaces representan los medios mediante los cuales el usuario interactúa con JARVIS.

Su principal característica arquitectónica es la intercambiabilidad.

La incorporación o sustitución de un canal no deberá requerir modificar la arquitectura interna del sistema.

Conceptualmente:

```text
                 JARVIS AI
                     │
          ┌──────────┼──────────┐
          │          │          │
       Escritorio   Voz       Telegram
          │          │          │
       WhatsApp     Web       Móvil
```

Todos los canales conducen al mismo sistema.

---

## 7.3 Gateway

El Gateway constituye el punto único de entrada arquitectónico.

Su función es recibir solicitudes provenientes de los diferentes canales y entregarlas al Core.

Conceptualmente:

```text
Canal A ─┐
Canal B ─┤
Canal C ─┼──► GATEWAY ───► CORE
Canal D ─┤
Canal E ─┘
```

El Gateway:

* Recibe.
* Valida.
* Normaliza.
* Canaliza.

El Gateway no:

* Decide qué agente utilizar.
* Gestiona la memoria.
* Ejecuta tareas especializadas.
* Contiene lógica principal del sistema.

---

## 7.4 Core

El Core constituye el centro de coordinación de JARVIS AI.

Su responsabilidad principal es mantener la coherencia del funcionamiento general.

Conceptualmente:

```text
                    CORE
                      │
        ┌─────────────┼─────────────┐
        │             │             │
        ▼             ▼             ▼
 Analizador        Router       Eventos
 de intención     de tareas    del sistema
```

El Core puede:

* Recibir solicitudes desde el Gateway.
* Analizar la intención.
* Consultar información necesaria.
* Determinar qué capacidades deben intervenir.
* Coordinar agentes.
* Coordinar memoria.
* Coordinar Workspaces.
* Solicitar servicios mediante Adaptadores.
* Supervisar la coherencia del flujo.
* Preparar la respuesta final.

El Core no debe convertirse en un contenedor de todas las funcionalidades.

Su función principal es coordinar.

---

## 7.5 Memoria

La Memoria representa el sistema de conocimiento de JARVIS AI.

Su objetivo es conservar información útil y permitir recuperar contexto cuando sea necesario.

La memoria conceptual comprende diferentes tipos de información:

```text
                 MEMORIA
                    │
     ┌──────────────┼──────────────┐
     │              │              │
     ▼              ▼              ▼
 Conversación    Preferencias    Conocimiento
     │              │              │
     ├──────────────┼──────────────┤
     │              │              │
     ▼              ▼              ▼
 Historial     Workspaces      Biblioteca
```

La información deberá tener un ciclo de vida:

```text
Información
    │
    ▼
¿Es útil?
   │
 ┌─┴─┐
NO   SÍ
│     │
▼     ▼
Eliminar Clasificar
          │
     ┌────┼────┐
     ▼    ▼    ▼
   Activa Archivada Eliminada
```

La memoria deberá respetar el principio de control del usuario.

Cuando una acción implique aprendizaje permanente o una modificación importante de la memoria, JARVIS deberá solicitar confirmación al usuario.

---

## 7.6 Agentes

Los Agentes representan capacidades especializadas.

Un agente no constituye el centro del sistema.

Es un componente especializado coordinado por el Core.

Conceptualmente:

```text
                      CORE
                        │
          ┌─────────────┼─────────────┐
          │             │             │
          ▼             ▼             ▼
      Agente A       Agente B       Agente C
          │             │             │
       Tarea 1        Tarea 2        Tarea 3
```

Entre los agentes iniciales contemplados se encuentran:

* Programación.
* Investigación.
* Escritura.
* Organización.
* Automatización.

La arquitectura permite incorporar agentes futuros sin modificar la identidad general del sistema.

---

## 7.7 Workspaces

Los Workspaces representan espacios de trabajo independientes.

Cada Workspace mantiene su propio contexto.

Conceptualmente:

```text
                    JARVIS
                       │
       ┌───────────────┼───────────────┐
       │               │               │
       ▼               ▼               ▼
  Workspace A     Workspace B     Workspace C
    Proyecto       Proyecto        Proyecto
       │               │               │
   Contexto        Contexto        Contexto
   Documentos      Documentos      Documentos
   Tareas          Tareas          Tareas
   Decisiones      Decisiones      Decisiones
   Memoria         Memoria         Memoria
```

El objetivo es evitar que el conocimiento de diferentes proyectos se mezcle innecesariamente.

Cada Workspace deberá mantener la mayor independencia posible.

---

## 7.8 Adaptadores

Los Adaptadores constituyen la frontera entre JARVIS y los servicios externos.

Conceptualmente:

```text
JARVIS
  │
  ▼
ADAPTADOR
  │
  ├──► Proveedor IA A
  │
  ├──► Proveedor IA B
  │
  ├──► Modelo local
  │
  └──► Servicio externo
```

El Core no deberá comunicarse directamente con proveedores específicos.

Los Adaptadores permiten sustituir un proveedor sin reconstruir la arquitectura interna.

---

# 8. Relaciones entre Componentes

Las relaciones principales de la arquitectura son:

```text
USUARIO
   │
   ▼
INTERFACES
   │
   ▼
GATEWAY
   │
   ▼
CORE
   │
   ├──────────► MEMORIA
   │
   ├──────────► AGENTES
   │
   └──────────► WORKSPACES
                    │
                    ▼
               ADAPTADORES
                    │
                    ▼
             SERVICIOS EXTERNOS
```

La relación principal se basa en la coordinación.

Los componentes no deberán invadir las responsabilidades de otros.

El Core coordina.

La Memoria conserva y recupera conocimiento.

Los Agentes resuelven tareas especializadas.

Los Workspaces organizan contextos.

Los Adaptadores conectan servicios externos.

El Gateway comunica con el exterior.

Las Interfaces permiten la interacción.

---

# 9. Flujo Arquitectónico General

El flujo conceptual completo puede representarse así:

```text
┌──────────┐
│ Usuario  │
└────┬─────┘
     │
     ▼
┌───────────────┐
│  Interfaz     │
└──────┬────────┘
       │
       ▼
┌───────────────┐
│   Gateway     │
└──────┬────────┘
       │
       ▼
┌───────────────┐
│     Core      │
└──────┬────────┘
       │
       ▼
┌───────────────────────┐
│ Análisis de intención │
└───────────┬───────────┘
            │
            ▼
┌───────────────────────┐
│ Consulta de contexto  │
│ y memoria             │
└───────────┬───────────┘
            │
            ▼
┌───────────────────────┐
│ Router de tareas      │
└───────────┬───────────┘
            │
            ▼
┌───────────────────────┐
│ Agente / Workspace    │
└───────────┬───────────┘
            │
            ▼
┌───────────────────────┐
│ Herramientas / IA     │
│ mediante Adaptadores  │
└───────────┬───────────┘
            │
            ▼
┌───────────────────────┐
│ Revisión del resultado│
└───────────┬───────────┘
            │
            ▼
      ¿Requiere
      confirmación?
        │      │
       NO      SÍ
        │      │
        │      ▼
        │  ┌───────────────┐
        │  │ Conversar con │
        │  │ el usuario    │
        │  └───────┬───────┘
        │          │
        └────┬─────┘
             ▼
      Respuesta al usuario
             │
             ▼
      ¿Debe aprender?
             │
       ┌─────┴─────┐
      NO           SÍ
       │            │
       │            ▼
       │      Confirmación
       │      del usuario
       │            │
       │            ▼
       │       Guardar en
       │         Memoria
       │
       └──────────────► Fin
```

Este flujo representa el comportamiento conceptual del sistema.

La implementación concreta podrá evolucionar.

La responsabilidad general deberá permanecer coherente con este plano.

---

# 10. Flujo de una Solicitud

Una solicitud estándar seguirá conceptualmente las siguientes etapas:

## 1. Interacción

El usuario realiza una petición mediante un canal disponible.

## 2. Entrada

La interfaz transmite la solicitud al Gateway.

## 3. Recepción

El Gateway recibe y prepara la solicitud para el sistema interno.

## 4. Coordinación

El Core recibe la solicitud.

## 5. Interpretación

El sistema analiza qué necesita el usuario.

## 6. Contexto

Se consulta la información relevante disponible en Memoria y Workspace.

## 7. Enrutamiento

El Core determina qué agente o capacidad debe participar.

## 8. Ejecución

El agente utiliza las capacidades disponibles.

Cuando requiere servicios externos, utiliza Adaptadores.

## 9. Revisión

El resultado es revisado antes de ser entregado.

## 10. Confirmación

Si la acción requiere autorización del usuario, JARVIS conversa con él antes de continuar.

## 11. Respuesta

El resultado vuelve al usuario mediante el canal correspondiente.

## 12. Aprendizaje

Si existe información que deba conservarse permanentemente, JARVIS solicitará la autorización correspondiente antes de almacenarla.

---

# 11. Flujo del Conocimiento

El conocimiento dentro de JARVIS no deberá considerarse información estática.

Deberá tener un ciclo de vida.

```text
             INFORMACIÓN
                  │
                  ▼
             EVALUACIÓN
                  │
                  ▼
             ¿ES ÚTIL?
             │       │
            NO       SÍ
             │       │
             ▼       ▼
          ELIMINAR CLASIFICAR
                     │
             ┌───────┼───────┐
             │       │       │
             ▼       ▼       ▼
           ACTIVA ARCHIVADA ELIMINADA
             │       │
             │       │
             └───┬───┘
                 │
                 ▼
              MEMORIA
                 │
                 ▼
             RECUPERACIÓN
                 │
                 ▼
              CONTEXTO
```

El sistema deberá evitar acumular información sin propósito.

La memoria deberá conservar aquello que aporte valor.

La información importante deberá permanecer bajo control del usuario.

---

# 12. Fronteras del Sistema

La arquitectura establece una frontera clara entre JARVIS AI y el exterior.

```text
                 EXTERIOR
                     │
       ┌─────────────┼─────────────┐
       │             │             │
    Telegram       Web          Servicios
       │             │             │
       └─────────────┼─────────────┘
                     │
                     ▼
                  GATEWAY
                     │
═════════════════════╪════════════════════
          FRONTERA DE JARVIS AI
═════════════════════╪════════════════════
                     │
                     ▼
                   CORE
                     │
          ┌──────────┼──────────┐
          ▼          ▼          ▼
       Memoria    Agentes   Workspaces
                     │
                     ▼
                Adaptadores
                     │
═════════════════════╪════════════════════
             SERVICIOS EXTERNOS
═════════════════════╪════════════════════
                     │
       Claude │ Gemini │ Local │ APIs
```

La frontera arquitectónica permite mantener una separación clara entre:

* El sistema interno.
* Los canales externos.
* Los proveedores externos.
* Las herramientas externas.

La arquitectura no debe depender innecesariamente de elementos externos específicos.

---

# 13. Independencia y Sustitución

JARVIS AI deberá mantener la capacidad de sustituir componentes externos siempre que sea razonablemente posible.

Por ejemplo:

```text
             CORE
               │
               ▼
          ADAPTADOR IA
               │
       ┌───────┼────────┐
       │       │        │
       ▼       ▼        ▼
    Claude   Gemini   Modelo Local
```

Si un proveedor deja de estar disponible, cambia sus condiciones o deja de ser adecuado para el proyecto, deberá ser posible sustituirlo sin reconstruir el Core.

El mismo principio aplica a:

* Interfaces.
* Canales.
* Herramientas.
* Servicios externos.
* Proveedores de IA.

La arquitectura deberá favorecer la independencia tecnológica.

---

# 14. Evolución Arquitectónica

JARVIS AI será construido de forma incremental.

La arquitectura general deberá permitir que el sistema crezca progresivamente.

El crecimiento seguirá el principio:

```text
                 ARQUITECTURA
                      │
                      ▼
                  Cimientos
                      │
                      ▼
                   Core
                      │
                      ▼
             Primera capacidad
                      │
                      ▼
              Nueva habitación
                      │
                      ▼
             Nueva capacidad
                      │
                      ▼
                  Evolución
```

No se deberán construir múltiples capacidades importantes simultáneamente sin que exista una razón justificada.

Cada funcionalidad importante deberá:

1. Ser comprendida.
2. Ser diseñada.
3. Ser documentada.
4. Ser implementada.
5. Ser probada.
6. Ser revisada.
7. Ser integrada.

La arquitectura general permanecerá como referencia mientras los componentes individuales evolucionan.

---

# 15. Límites Arquitectónicos

Los siguientes límites deberán respetarse:

### El Core no debe convertirse en un monolito funcional.

Debe coordinar, no realizar todas las tareas.

### El Gateway no debe contener lógica de negocio.

Debe comunicar, no gobernar.

### La Memoria no debe convertirse en un almacén desordenado.

Debe organizar conocimiento y contexto.

### Los Agentes no deben controlar la arquitectura.

Son capacidades especializadas.

### Los Workspaces no deben mezclarse innecesariamente.

Cada uno debe conservar su contexto.

### Los Adaptadores no deben contener la lógica principal.

Deben aislar dependencias externas.

### Las Interfaces no deben definir la arquitectura interna.

Son puntos de interacción.

Estos límites protegen la separación de responsabilidades.

---

# 16. Trazabilidad con las Decisiones Arquitectónicas

La arquitectura representada en este plano se fundamenta principalmente en las siguientes decisiones:

| ADR     | Decisión reflejada                                                                    |
| ------- | ------------------------------------------------------------------------------------- |
| ADR-001 | El Core como centro de coordinación del sistema.                                      |
| ADR-002 | Confirmación del usuario antes del aprendizaje permanente o decisiones importantes.   |
| ADR-003 | Organización del conocimiento mediante Workspaces y ciclo de vida de la información.  |
| ADR-004 | Uso de Adaptadores para desacoplar proveedores de IA.                                 |
| ADR-005 | Antigravity como herramienta del equipo de desarrollo, no como dependencia de JARVIS. |
| ADR-006 | Arquitectura preparada para múltiples canales de comunicación.                        |
| ADR-007 | Gateway como punto único de entrada.                                                  |
| ADR-008 | Plano Maestro como referencia arquitectónica general.                                 |
| ADR-009 | Construcción incremental mediante la analogía de la casa.                             |

Este plano no sustituye los ADR.

Los ADR conservan la justificación de las decisiones.

PLANO-001 representa cómo esas decisiones se integran en una arquitectura coherente.

---

# 17. Conclusión

PLANO-001 representa la primera visión arquitectónica detallada de JARVIS AI.

La arquitectura se organiza alrededor de una idea central:

> **JARVIS AI debe ser un sistema modular donde cada componente tenga una responsabilidad clara y donde el Core coordine la colaboración entre ellos.**

El usuario interactúa mediante diferentes canales.

El Gateway protege y centraliza la entrada.

El Core coordina.

La Memoria conserva conocimiento.

Los Agentes ejecutan capacidades especializadas.

Los Workspaces organizan contextos.

Los Adaptadores aíslan dependencias externas.

Las herramientas y servicios externos proporcionan capacidades adicionales sin convertirse en el fundamento del sistema.

Esta organización permite que JARVIS AI evolucione progresivamente sin perder su identidad.

La arquitectura no busca definir desde este momento todos los detalles del sistema.

Busca establecer una estructura suficientemente clara para que cada nuevo componente pueda construirse sobre una base coherente.

Este plano constituye el punto de partida arquitectónico para el desarrollo de los planos especializados que seguirán.

---

# Historial de Revisiones

| Versión | Fecha      | Autor                 | Descripción                                                                |
| ------- | ---------- | --------------------- | -------------------------------------------------------------------------- |
| 1.0.0   | Julio 2026 | Héctor Gómez Carranza | Primera versión oficial de la Arquitectura General detallada de JARVIS AI. |

---

**Fin del documento**

**PLANO-001 — Arquitectura General de JARVIS AI**
