# PLANO-005 — Arquitectura de Agentes de JARVIS AI

**Código:** PLANO-005
**Nombre:** Arquitectura de Agentes de JARVIS AI
**Versión:** 1.0.0
**Estado:** En revisión por el Consejo de Arquitectura
**Clasificación:** Plano Arquitectónico
**Ubicación:** `Documentación/05_Planos/`
**Última actualización:** Julio 2026

---

> *"Un gran equipo no necesita que todos sepan hacer lo mismo. Necesita que cada integrante sepa qué hacer, cuándo hacerlo y cómo colaborar con los demás."*

---

# Índice

1. Propósito del plano
2. Concepto de Agente
3. Principios de la arquitectura de agentes
4. Relación entre Core y Agentes
5. Clasificación de Agentes
6. Agentes especializados
7. Router de tareas
8. Comunicación entre Agentes
9. Uso de herramientas
10. Uso de memoria y conocimiento
11. Ciclo de ejecución de un Agente
12. Creación de nuevos Agentes
13. Independencia y reemplazo
14. Límites de los Agentes
15. Evolución futura
16. Relación con la arquitectura general
17. Conclusión
18. Historial de revisiones

---

# 1. Propósito del Plano

PLANO-005 define la arquitectura conceptual de los Agentes de JARVIS AI.

Su propósito es establecer cómo deberán organizarse las capacidades especializadas que colaborarán dentro del sistema.

Este documento no define implementaciones concretas.

No establece lenguajes de programación.

No define modelos de inteligencia artificial específicos.

No determina tecnologías particulares.

Su función consiste en establecer las responsabilidades, relaciones y límites conceptuales que deberán respetarse durante la construcción de los Agentes.

Los Agentes representan las capacidades especializadas de JARVIS.

Mientras el **Core coordina**, los **Agentes ejecutan responsabilidades especializadas**.

---

# 2. Concepto de Agente

Un Agente es un componente especializado capaz de resolver un tipo determinado de problema dentro de JARVIS AI.

Un Agente no representa el sistema completo.

No representa la arquitectura.

No sustituye al Core.

Es un trabajador especializado dentro de la arquitectura.

La relación conceptual puede entenderse mediante la siguiente analogía:

```text
                    JARVIS AI
                        │
                       CORE
                        │
                 "¿Quién puede hacerlo?"
                        │
                        ▼
                      ROUTER
                        │
          ┌─────────────┼─────────────┐
          ▼             ▼             ▼
     Programador    Investigador    Escritor
          │             │             │
          ▼             ▼             ▼
       Programa      Investiga       Redacta
```

Cada Agente recibe una responsabilidad concreta y utiliza las capacidades disponibles para cumplirla.

---

# 3. Principios de la Arquitectura de Agentes

La arquitectura de Agentes deberá respetar los siguientes principios.

## 3.1 Especialización

Cada Agente deberá tener una responsabilidad principal claramente definida.

Un Agente especializado deberá resolver mejor un tipo de problema que un componente generalista que intente realizar todas las tareas.

---

## 3.2 Responsabilidad clara

Todo Agente deberá poder responder claramente:

* ¿Qué problema resuelve?
* ¿Qué tipo de tareas realiza?
* ¿Qué información necesita?
* ¿Qué resultado entrega?

Si su responsabilidad no puede definirse claramente, deberá reconsiderarse su existencia como Agente independiente.

---

## 3.3 Coordinación central

Los Agentes no deberán convertirse en el centro de la arquitectura.

El Core continuará siendo responsable de coordinar el funcionamiento general.

Los Agentes recibirán las tareas que les correspondan y devolverán sus resultados al sistema.

---

## 3.4 Independencia

Los Agentes deberán diseñarse de manera que puedan evolucionar independientemente siempre que sea razonablemente posible.

Agregar, modificar o reemplazar un Agente no debería obligar a reconstruir toda la arquitectura.

---

## 3.5 Colaboración

Los Agentes podrán colaborar cuando una tarea requiera diferentes capacidades.

Sin embargo, esta colaboración deberá realizarse de manera coordinada y respetando las responsabilidades definidas.

---

## 3.6 No duplicación innecesaria

Dos Agentes no deberán asumir exactamente la misma responsabilidad sin una razón arquitectónica claramente justificada.

Cuando existan capacidades similares, deberán definirse sus límites.

---

# 4. Relación entre Core y Agentes

El Core representa el centro de coordinación.

Los Agentes representan capacidades especializadas.

La relación conceptual es:

```text
                    USUARIO
                       │
                       ▼
                     CORE
                       │
                       ▼
                    ROUTER
                       │
              ¿Quién puede hacerlo?
                       │
          ┌────────────┼────────────┐
          ▼            ▼            ▼
       AGENTE A     AGENTE B     AGENTE C
          │            │            │
          └────────────┼────────────┘
                       │
                       ▼
                     CORE
                       │
                       ▼
                    USUARIO
```

El Core deberá determinar qué capacidades son necesarias.

El Router deberá ayudar a dirigir la tarea hacia el Agente correspondiente.

El Agente deberá concentrarse en realizar la responsabilidad asignada.

El resultado deberá regresar al sistema para continuar el flujo correspondiente.

---

# 5. Clasificación de Agentes

La arquitectura contempla inicialmente una familia de Agentes especializados.

Entre ellos se encuentran:

* Agente Programador.
* Agente Investigador.
* Agente Escritor.
* Agente Organizador.
* Agente de Automatización.

Esta lista no representa necesariamente el conjunto definitivo de Agentes.

Podrán aparecer nuevos Agentes conforme evolucionen las necesidades del proyecto.

Conceptualmente:

```text
                         JARVIS
                            │
                           CORE
                            │
                          ROUTER
                            │
        ┌───────────┬───────┼───────┬───────────┐
        │           │       │       │           │
        ▼           ▼       ▼       ▼           ▼
   Programador  Investigador Escritor Organizador Automatización
```

---

# 6. Agentes Especializados

## 6.1 Agente Programador

### Propósito

Resolver tareas relacionadas con el desarrollo y mantenimiento de software.

### Responsabilidades

* Analizar problemas técnicos.
* Generar soluciones de programación.
* Modificar código cuando corresponda.
* Revisar código.
* Ayudar a identificar errores.
* Apoyar procesos de desarrollo.

### Límite

No deberá tomar decisiones arquitectónicas importantes por cuenta propia.

Las decisiones que modifiquen la arquitectura deberán respetar los procesos establecidos por el proyecto.

---

## 6.2 Agente Investigador

### Propósito

Investigar información necesaria para resolver problemas o apoyar decisiones.

### Responsabilidades

* Buscar información.
* Analizar fuentes.
* Comparar información.
* Sintetizar resultados.
* Entregar conocimiento relevante.

### Límite

No deberá presentar como hechos información que no haya podido verificar adecuadamente.

---

## 6.3 Agente Escritor

### Propósito

Apoyar la creación y transformación de contenido escrito.

### Responsabilidades

* Redactar documentos.
* Mejorar textos.
* Organizar información.
* Adaptar contenido.
* Apoyar la documentación del proyecto.

### Límite

La documentación oficial deberá respetar las estructuras y reglas establecidas por el proyecto.

---

## 6.4 Agente Organizador

### Propósito

Ayudar a organizar información, tareas y actividades.

### Responsabilidades

* Organizar tareas.
* Clasificar información.
* Ayudar a estructurar proyectos.
* Gestionar prioridades.
* Apoyar la organización de Workspaces.

### Límite

No deberá modificar información importante de manera permanente sin respetar las reglas de autorización correspondientes.

---

## 6.5 Agente de Automatización

### Propósito

Ejecutar o coordinar procesos automatizables.

### Responsabilidades

* Ejecutar tareas repetitivas.
* Coordinar procesos automatizados.
* Interactuar con herramientas autorizadas.
* Apoyar flujos de trabajo.

### Límite

Las acciones que puedan producir consecuencias importantes deberán respetar los mecanismos de control y confirmación establecidos por el sistema.

---

# 7. Router de Tareas

El Router representa el mecanismo conceptual encargado de determinar qué Agente o conjunto de Agentes deberá participar en una tarea.

Su función principal consiste en dirigir.

No constituye un Agente especializado.

No sustituye al Core.

Conceptualmente:

```text
                  SOLICITUD
                      │
                      ▼
                    CORE
                      │
                      ▼
                   ROUTER
                      │
          ┌───────────┼───────────┐
          │           │           │
          ▼           ▼           ▼
      Programar   Investigar   Organizar
```

El Router deberá considerar la naturaleza de la tarea antes de seleccionar una capacidad especializada.

Una tarea podrá requerir:

* Un solo Agente.
* Varios Agentes.
* Una secuencia de Agentes.

---

# 8. Comunicación entre Agentes

Los Agentes podrán colaborar cuando una tarea requiera múltiples capacidades.

Sin embargo, la colaboración deberá mantener una estructura clara.

Ejemplo:

```text
                    CORE
                      │
                      ▼
                   ROUTER
                      │
                      ▼
              AGENTE INVESTIGADOR
                      │
                      ▼
                 Resultado
                      │
                      ▼
                 AGENTE ESCRITOR
                      │
                      ▼
                 Resultado final
                      │
                      ▼
                    CORE
```

En este caso:

1. El Core recibe la solicitud.
2. El Router identifica la necesidad de investigación.
3. El Investigador obtiene y analiza información.
4. El resultado pasa al Escritor.
5. El Escritor transforma la información en el resultado solicitado.
6. El resultado vuelve al Core.

La colaboración deberá utilizarse cuando aporte valor real.

No deberá introducirse únicamente por aumentar la cantidad de Agentes involucrados.

---

# 9. Uso de Herramientas

Los Agentes podrán utilizar herramientas para cumplir sus responsabilidades.

Las herramientas podrán incluir:

* Sistemas de búsqueda.
* Editores.
* Servicios externos.
* Modelos de inteligencia artificial.
* Sistemas de archivos.
* Automatizaciones.
* Otras capacidades autorizadas.

La relación conceptual será:

```text
                    CORE
                      │
                      ▼
                    AGENTE
                      │
                      ▼
                  HERRAMIENTA
                      │
                      ▼
                   RESULTADO
                      │
                      ▼
                    AGENTE
                      │
                      ▼
                    CORE
```

Los Agentes no deberán depender directamente de tecnologías externas cuando la arquitectura establezca que dicha dependencia debe estar aislada mediante Adaptadores.

La herramienta es un recurso.

El Agente es la capacidad especializada.

El Core mantiene la coordinación.

---

# 10. Uso de Memoria y Conocimiento

Los Agentes podrán necesitar información almacenada en la Memoria para cumplir sus responsabilidades.

El conocimiento deberá recuperarse de acuerdo con el contexto correspondiente.

La relación conceptual será:

```text
                  AGENTE
                     │
                     │ necesita contexto
                     ▼
                  MEMORIA
                     │
                     ▼
              CONOCIMIENTO
                 RELEVANTE
                     │
                     ▼
                  AGENTE
                     │
                     ▼
                  RESULTADO
```

Los Agentes no deberán crear automáticamente conocimiento permanente sin respetar las reglas establecidas para la Memoria.

Cuando una tarea implique aprendizaje permanente o modificación importante de la memoria, deberá respetarse el mecanismo de confirmación definido por **ADR-002**.

---

# 11. Ciclo de Ejecución de un Agente

El ciclo conceptual de un Agente será:

```text
                 TAREA
                   │
                   ▼
              Recibir contexto
                   │
                   ▼
             Comprender objetivo
                   │
                   ▼
             Consultar conocimiento
                   │
                   ▼
              Ejecutar trabajo
                   │
                   ▼
             Utilizar herramientas
                   │
                   ▼
              Revisar resultado
                   │
                   ▼
             Entregar resultado
                   │
                   ▼
                  CORE
```

El Agente deberá concentrarse en la tarea que le fue asignada.

No deberá asumir responsabilidades que pertenecen al Core, Gateway, Memoria u otros componentes.

---

# 12. Creación de Nuevos Agentes

La creación de un nuevo Agente deberá responder a una necesidad real.

No se deberán crear Agentes únicamente para aumentar la cantidad de componentes del sistema.

Antes de crear uno nuevo deberá poder responderse:

* ¿Qué problema específico resolverá?
* ¿Por qué no puede ser responsabilidad de un Agente existente?
* ¿Qué tareas realizará?
* ¿Qué información necesitará?
* ¿Qué resultado entregará?
* ¿Qué relación tendrá con el resto de la arquitectura?

Si su creación implica una modificación arquitectónica significativa, deberá evaluarse mediante el proceso correspondiente y documentarse mediante un ADR cuando sea necesario.

---

# 13. Independencia y Reemplazo

Los Agentes deberán diseñarse considerando que podrán evolucionar o ser reemplazados.

Por ejemplo:

```text
       Agente Programador v1
                │
                ▼
       Agente Programador v2
                │
                ▼
       Agente Programador v3
```

El sistema deberá poder mejorar las capacidades de un Agente sin modificar innecesariamente el resto de la arquitectura.

La sustitución de un Agente no deberá cambiar la identidad de JARVIS.

El sistema seguirá siendo JARVIS.

Únicamente habrá evolucionado una de sus capacidades.

---

# 14. Límites de los Agentes

Los Agentes deberán respetar límites claros.

Un Agente:

* No es el Core.
* No es el Gateway.
* No es la Memoria.
* No es la arquitectura completa.
* No representa al usuario.
* No decide por sí mismo los principios del proyecto.
* No debe asumir responsabilidades ajenas sin justificación.

Su función consiste en aportar una capacidad especializada dentro del sistema.

La arquitectura deberá evitar que un Agente se convierta progresivamente en un componente monolítico que concentre demasiadas responsabilidades.

---

# 15. Evolución Futura

La arquitectura de Agentes está diseñada para crecer junto con JARVIS AI.

En el futuro podrán existir Agentes especializados en nuevas áreas.

Por ejemplo:

* Educación.
* Análisis de datos.
* Seguridad.
* Gestión personal.
* Finanzas.
* Investigación científica.
* Control de dispositivos.
* Robótica.
* Otros dominios.

Estos ejemplos representan posibilidades futuras y no constituyen decisiones de implementación.

La incorporación de nuevos Agentes deberá realizarse de forma incremental.

La arquitectura deberá permitir que cada nueva capacidad se integre sin comprometer la estabilidad del sistema existente.

---

# 16. Relación con la Arquitectura General

PLANO-005 desarrolla el componente **Agentes** definido en **PROY-002 — Arquitectura General de JARVIS AI**.

La arquitectura conceptual completa puede representarse de la siguiente manera:

```text
                         USUARIO
                            │
                            ▼
                         GATEWAY
                            │
                            ▼
                           CORE
                            │
                            ▼
                         ROUTER
                            │
             ┌──────────────┼──────────────┐
             │              │              │
             ▼              ▼              ▼
         AGENTE A        AGENTE B       AGENTE C
             │              │              │
             └──────────────┼──────────────┘
                            │
                 ┌──────────┴──────────┐
                 ▼                     ▼
              MEMORIA             ADAPTADORES
                                       │
                                       ▼
                              SERVICIOS EXTERNOS
```

La relación fundamental es:

> **El Gateway recibe. El Core coordina. El Router dirige. Los Agentes trabajan. La Memoria proporciona conocimiento. Los Adaptadores conectan.**

Cada componente conserva su responsabilidad.

---

# 17. Conclusión

Los Agentes representan la fuerza de trabajo especializada de JARVIS AI.

No todos deberán saber hacer todo.

Cada uno deberá conocer su responsabilidad y trabajar dentro de los límites establecidos por la arquitectura.

El Core continuará siendo el coordinador.

El Router dirigirá las tareas.

Los Agentes resolverán problemas especializados.

La Memoria proporcionará contexto.

Los Adaptadores permitirán utilizar capacidades externas.

Esta organización permitirá que JARVIS crezca mediante la incorporación progresiva de nuevas capacidades sin convertirse en un sistema monolítico y difícil de mantener.

La verdadera fortaleza de los Agentes no estará en tener muchos.

Estará en tener los correctos, con responsabilidades claras y capaces de colaborar cuando sea necesario.

---

# 18. Historial de Revisiones

| Versión | Fecha      | Autor                 | Descripción                                                       |
| ------- | ---------- | --------------------- | ----------------------------------------------------------------- |
| 1.0.0   | Julio 2026 | Héctor Gómez Carranza | Primera versión del Plano Arquitectónico de Agentes de JARVIS AI. |

---

**Fin del documento**

**PLANO-005 — Arquitectura de Agentes de JARVIS AI**
