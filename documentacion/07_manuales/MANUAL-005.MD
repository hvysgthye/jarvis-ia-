# MANUAL-005 — Manual de Desarrollo Incremental de JARVIS AI

**Código:** MANUAL-005
**Nombre:** Manual de Desarrollo Incremental de JARVIS AI
**Versión:** 1.0.0
**Estado:** Oficial
**Clasificación:** Manual de Desarrollo
**Ubicación:** `Documentación/07_Manuales/`
**Última actualización:** Julio 2026
**Autor:** Héctor Gómez Carranza

---

> *"No se construye una casa levantando todas las habitaciones al mismo tiempo. Se construye una parte, se asegura su estabilidad y después se continúa."*

---

# 1. Propósito

Este manual establece la metodología oficial para desarrollar JARVIS AI de manera incremental, ordenada y controlada.

Su propósito es definir cómo deberá avanzar el proyecto desde la arquitectura documentada hasta la implementación de funcionalidades reales.

JARVIS AI no será desarrollado como un sistema completo desde el primer día.

Será construido progresivamente.

Cada etapa deberá comprenderse, diseñarse, implementarse, probarse y documentarse antes de avanzar hacia la siguiente parte importante del sistema.

Esta metodología busca reducir errores, evitar retrabajo y convertir cada etapa de desarrollo en una oportunidad de aprendizaje.

---

# 2. La Filosofía de Construcción

El desarrollo de JARVIS AI utiliza la analogía oficial de la construcción de una casa.

La casa no se construye comenzando por los muebles.

Primero se prepara el terreno.

Después se realizan los planos.

Luego se construyen los cimientos.

Después se levanta la estructura.

Posteriormente se instalan los servicios.

Finalmente se incorporan las habitaciones, herramientas y acabados.

El desarrollo de JARVIS seguirá el mismo principio.

```text
TERRENO
   │
   ▼
PLANOS
   │
   ▼
CIMIENTOS
   │
   ▼
ESTRUCTURA
   │
   ▼
SERVICIOS
   │
   ▼
HABITACIONES
   │
   ▼
EQUIPAMIENTO
   │
   ▼
ACABADOS
```

Cada etapa deberá construirse sobre una base estable.

---

# 3. Regla Fundamental

La regla principal del desarrollo incremental es:

> **No comenzar una nueva funcionalidad importante hasta que la anterior esté terminada, documentada y probada.**

Esto no significa que el proyecto no pueda tener múltiples tareas abiertas.

Significa que el trabajo principal deberá mantener un foco claro.

La metodología deberá evitar comenzar simultáneamente múltiples módulos sin haber establecido primero una base funcional.

---

# 4. Orden Oficial de Construcción

El desarrollo general de JARVIS AI seguirá conceptualmente este orden:

```text
1. Preparar
2. Diseñar
3. Construir
4. Probar
5. Documentar
6. Validar
7. Continuar
```

Cada funcionalidad importante deberá atravesar este ciclo.

```text
                 ┌───────────────┐
                 │   PLANIFICAR  │
                 └───────┬───────┘
                         │
                         ▼
                 ┌───────────────┐
                 │    DISEÑAR    │
                 └───────┬───────┘
                         │
                         ▼
                 ┌───────────────┐
                 │   CONSTRUIR   │
                 └───────┬───────┘
                         │
                         ▼
                 ┌───────────────┐
                 │    PROBAR     │
                 └───────┬───────┘
                         │
                         ▼
                 ┌───────────────┐
                 │  DOCUMENTAR   │
                 └───────┬───────┘
                         │
                         ▼
                 ┌───────────────┐
                 │    VALIDAR    │
                 └───────┬───────┘
                         │
                         ▼
                  SIGUIENTE ETAPA
```

---

# 5. Etapa de Comprensión

Antes de comenzar a desarrollar una funcionalidad deberá comprenderse qué se pretende construir.

Deberá responderse:

* ¿Qué problema resuelve?
* ¿Por qué es necesaria?
* ¿Qué responsabilidad tendrá?
* ¿Qué componentes estarán involucrados?
* ¿Qué información necesita?
* ¿Qué resultado deberá producir?
* ¿Cómo se comprobará que funciona?

La implementación no deberá comenzar mientras el objetivo principal permanezca ambiguo.

---

# 6. Etapa de Diseño

Una vez comprendido el problema, deberá definirse la solución conceptual.

Dependiendo del alcance, podrán utilizarse:

* Planos.
* Diagramas.
* Flujos.
* Especificaciones.
* ADR.
* Documentación técnica.

El diseño deberá ser proporcional a la complejidad de la funcionalidad.

Una función pequeña no requiere el mismo nivel de documentación que un nuevo módulo arquitectónico.

Sin embargo, toda funcionalidad importante deberá contar con una definición suficientemente clara antes de comenzar su implementación.

---

# 7. Etapa de Construcción

La implementación deberá realizarse respetando:

* La Constitución.
* La arquitectura.
* Los ADR vigentes.
* Los planos.
* Los diagramas.
* Las especificaciones correspondientes.

El código deberá reflejar las responsabilidades definidas durante el diseño.

No deberá utilizarse el código para resolver problemas que pertenecen a otros componentes.

Cuando durante la implementación aparezca una necesidad arquitectónica no contemplada, deberá detenerse el avance correspondiente y analizarse la decisión antes de continuar.

---

# 8. Regla de No Improvisación Arquitectónica

Durante la construcción pueden aparecer problemas inesperados.

Sin embargo, no deberá modificarse la arquitectura fundamental de manera improvisada para solucionar rápidamente un problema local.

Cuando una solución requiera cambiar una decisión arquitectónica importante, deberá:

1. Identificarse el problema.
2. Analizarse la situación.
3. Revisarse la documentación existente.
4. Evaluarse el impacto.
5. Proponerse una solución.
6. Crear o actualizar el ADR correspondiente cuando aplique.
7. Obtener la aprobación necesaria.
8. Actualizar la documentación.
9. Continuar la implementación.

La velocidad nunca deberá justificar romper la arquitectura.

---

# 9. Construcción de una Funcionalidad

Cada funcionalidad importante deberá tratarse como una unidad independiente de trabajo.

El proceso será:

```text
Necesidad
   │
   ▼
Definición
   │
   ▼
Diseño
   │
   ▼
Implementación
   │
   ▼
Pruebas
   │
   ▼
Documentación
   │
   ▼
Validación
   │
   ▼
Funcionalidad terminada
```

Una funcionalidad no deberá considerarse terminada únicamente porque el código compile.

Deberá verificarse que cumple su propósito.

---

# 10. Definición de Terminado

Una funcionalidad importante podrá considerarse terminada cuando:

* Su propósito esté definido.
* Su arquitectura sea coherente.
* Su implementación esté realizada.
* Las pruebas correspondientes hayan sido ejecutadas.
* Los errores relevantes hayan sido corregidos.
* La documentación necesaria esté actualizada.
* Los diagramas o planos afectados estén actualizados.
* El resultado haya sido revisado.
* No existan contradicciones conocidas con la arquitectura oficial.

La definición de terminado deberá priorizar la calidad sobre la velocidad.

---

# 11. Pruebas

Las pruebas deberán formar parte del proceso de construcción.

No deberán considerarse una actividad opcional que se realiza únicamente al final del proyecto.

El ciclo será:

```text
Construir
   │
   ▼
Probar
   │
   ▼
Encontrar problema
   │
   ▼
Corregir
   │
   ▼
Volver a probar
   │
   ▼
Validar
```

Las pruebas deberán ser proporcionales al riesgo y a la importancia de la funcionalidad.

---

# 12. Tipos de Pruebas

Dependiendo de la etapa del proyecto, podrán realizarse diferentes tipos de pruebas.

### Pruebas Unitarias

Verifican componentes individuales.

### Pruebas de Integración

Verifican la colaboración entre componentes.

### Pruebas Funcionales

Verifican que una funcionalidad cumpla su propósito.

### Pruebas de Sistema

Verifican el comportamiento del sistema completo.

### Pruebas de Usuario

Verifican que el resultado sea realmente útil para quien utiliza JARVIS.

No todas las funcionalidades requerirán todos los tipos de pruebas.

La estrategia deberá adaptarse al alcance de cada componente.

---

# 13. Documentación Durante el Desarrollo

La documentación deberá evolucionar junto con el sistema.

No deberá esperarse hasta el final del desarrollo para documentar todo.

Cuando una funcionalidad importante cambie el comportamiento del sistema, deberá actualizarse la documentación correspondiente.

La documentación deberá reflejar el estado real del proyecto.

```text
Diseño
  │
  ▼
Construcción
  │
  ├──► Documentación
  │
  ▼
Pruebas
  │
  ├──► Documentación
  │
  ▼
Validación
  │
  └──► Documentación Final
```

---

# 14. Regla de Documentación Viva

La documentación oficial deberá mantenerse actualizada.

Cuando una modificación cambie la realidad del sistema, deberá evaluarse qué documentos deben actualizarse.

Podrán verse afectados:

* README.
* Bitácora.
* Diario del Arquitecto.
* Planos.
* Diagramas.
* Flujos.
* Manuales.
* ADR.
* Documentos de proyecto.

No deberá permitirse que el código avance durante largos periodos mientras la documentación permanece desactualizada.

---

# 15. Construcción de los Cimientos

Los primeros componentes funcionales deberán priorizar las capacidades fundamentales del sistema.

El objetivo inicial no será construir muchas funcionalidades.

Será construir una base sólida.

La metodología seguirá el principio:

> **Cimientos antes que habitaciones.**

Los componentes fundamentales deberán construirse y validarse antes de desarrollar funcionalidades avanzadas que dependan de ellos.

---

# 16. Construcción del Core

El Core constituye el centro de la arquitectura.

Por esta razón, su desarrollo deberá realizarse con especial cuidado.

El Core deberá mantener sus responsabilidades claramente definidas.

No deberá convertirse progresivamente en un lugar donde se acumule toda la lógica del sistema.

Durante su construcción deberá verificarse que:

* Coordina correctamente.
* No absorbe responsabilidades ajenas.
* Mantiene límites claros.
* Puede comunicarse con otros componentes.
* Puede evolucionar sin convertirse en un componente monolítico.

---

# 17. Construcción de Módulos Posteriores

Una vez establecida una base funcional, los módulos deberán construirse de manera incremental.

Cada módulo deberá seguir su propio ciclo:

```text
Definir
   ↓
Diseñar
   ↓
Construir
   ↓
Probar
   ↓
Documentar
   ↓
Validar
```

Los módulos no deberán crearse únicamente porque estén contemplados en la arquitectura.

Deberán construirse cuando el proyecto llegue al momento adecuado para utilizarlos.

La arquitectura puede prever el futuro sin necesidad de implementar todo el futuro desde el principio.

---

# 18. Evitar Carpetas y Componentes Prematuros

La estructura inicial del proyecto deberá mantenerse limpia.

No deberán crearse módulos funcionales únicamente para llenar la estructura del proyecto.

Una carpeta deberá existir porque tiene un propósito.

Un componente deberá existir porque resuelve un problema real.

Una arquitectura preparada para crecer no necesita tener todo construido desde el primer día.

---

# 19. Trabajo con Herramientas de Desarrollo

Las herramientas utilizadas para construir JARVIS forman parte del entorno de desarrollo.

Entre ellas pueden encontrarse:

* Editores de código.
* IDE.
* Sistemas de control de versiones.
* Herramientas de IA.
* Herramientas de pruebas.
* Herramientas de análisis.

Estas herramientas ayudan a construir el sistema.

Sin embargo, no deberán confundirse con componentes obligatorios de JARVIS.

Una herramienta de desarrollo puede cambiar sin modificar necesariamente la arquitectura del producto final.

---

# 20. Uso de Inteligencias Artificiales Durante el Desarrollo

Las inteligencias artificiales podrán participar en:

* Análisis.
* Investigación.
* Programación.
* Revisión de código.
* Generación de documentación.
* Detección de errores.
* Propuestas de mejora.

Sin embargo, cualquier resultado generado por una inteligencia artificial deberá ser revisado antes de incorporarse oficialmente al proyecto cuando su impacto sea significativo.

La IA puede ayudar a construir.

No reemplaza el proceso de revisión.

---

# 21. Consejo de Arquitectura

El Consejo de Arquitectura y Revisión Técnica actuará como mecanismo de control de coherencia.

Deberá revisar los cambios importantes que puedan afectar:

* Arquitectura.
* Principios.
* Decisiones.
* Estructura general.
* Integraciones fundamentales.

El objetivo no consiste en detener el desarrollo.

Consiste en evitar que el proyecto evolucione en direcciones incompatibles entre sí.

---

# 22. Progreso Incremental

El progreso deberá medirse por la calidad de lo construido.

Un proyecto puede avanzar aunque no haya agregado muchas funcionalidades.

También representa progreso:

* Una arquitectura más clara.
* Un error corregido.
* Una documentación mejorada.
* Una prueba incorporada.
* Una dependencia eliminada.
* Una decisión correctamente documentada.
* Una funcionalidad terminada.

La ausencia de nuevas funcionalidades no significa necesariamente ausencia de progreso.

---

# 23. Regla de Una Habitación a la Vez

La metodología oficial puede resumirse mediante la analogía de la casa:

> **No se comienza una nueva habitación hasta que la anterior esté suficientemente terminada para sostener la construcción siguiente.**

Esto significa que cada funcionalidad importante deberá alcanzar un estado estable antes de convertirse en dependencia de nuevas funcionalidades.

El objetivo es evitar una arquitectura construida sobre componentes incompletos.

---

# 24. Gestión de Bloqueos

Si una funcionalidad queda bloqueada, no deberá improvisarse una solución que comprometa la arquitectura.

El bloqueo deberá registrarse y analizarse.

Las posibles acciones podrán ser:

* Resolver el problema.
* Dividir la funcionalidad.
* Revisar el diseño.
* Crear un experimento.
* Consultar documentación.
* Revisar un ADR.
* Solicitar una decisión arquitectónica.

Un bloqueo identificado correctamente es preferible a avanzar construyendo sobre una base incorrecta.

---

# 25. Cierre de una Etapa

Antes de avanzar a una nueva etapa importante deberá realizarse una revisión.

La revisión deberá comprobar:

```text
¿Funciona?
    │
    ▼
¿Fue probado?
    │
    ▼
¿Está documentado?
    │
    ▼
¿La arquitectura sigue coherente?
    │
    ▼
¿Las decisiones están registradas?
    │
    ▼
¿Puede continuar la construcción?
```

Solo después de completar esta revisión deberá iniciarse la siguiente etapa principal.

---

# 26. Principio de Aprendizaje

El desarrollo de JARVIS AI tiene un doble propósito:

1. Construir el sistema.
2. Formar al ingeniero capaz de comprenderlo y evolucionarlo.

Por esta razón, una solución que funciona pero no se comprende completamente no representa el resultado ideal.

Durante el desarrollo deberá buscarse comprender:

* Qué se construyó.
* Cómo funciona.
* Por qué funciona.
* Por qué fue diseñado de esa manera.
* Qué alternativas existían.
* Qué consecuencias puede tener.

El conocimiento adquirido durante la construcción forma parte del valor del proyecto.

---

# 27. Calidad sobre Velocidad

El desarrollo incremental prioriza la calidad.

No se deberá avanzar únicamente para aumentar el número de funcionalidades.

Una funcionalidad correctamente construida, probada y comprendida representa más valor que varias funcionalidades incompletas.

El proyecto deberá avanzar a un ritmo sostenible.

La velocidad será importante.

Pero nunca deberá superar a la calidad necesaria para mantener el proyecto sano.

---

# 28. El Ciclo Oficial de Construcción

El desarrollo de JARVIS AI puede resumirse en el siguiente ciclo:

```text
             ┌─────────────────┐
             │   COMPRENDER    │
             └────────┬────────┘
                      │
                      ▼
             ┌─────────────────┐
             │    DISEÑAR      │
             └────────┬────────┘
                      │
                      ▼
             ┌─────────────────┐
             │   CONSTRUIR     │
             └────────┬────────┘
                      │
                      ▼
             ┌─────────────────┐
             │     PROBAR      │
             └────────┬────────┘
                      │
                      ▼
             ┌─────────────────┐
             │  DOCUMENTAR     │
             └────────┬────────┘
                      │
                      ▼
             ┌─────────────────┐
             │    VALIDAR      │
             └────────┬────────┘
                      │
                      ▼
             ┌─────────────────┐
             │   APRENDER      │
             └────────┬────────┘
                      │
                      ▼
             ┌─────────────────┐
             │ SIGUIENTE ETAPA │
             └─────────────────┘
```

Este ciclo representa la metodología de construcción incremental de JARVIS AI.

---

# 29. Declaración Final

JARVIS AI será construido de manera progresiva.

No se intentará construir todo al mismo tiempo.

Cada componente deberá tener un propósito.

Cada funcionalidad deberá tener una razón.

Cada decisión importante deberá quedar registrada.

Cada etapa deberá ser probada.

Cada avance importante deberá quedar documentado.

Y cada nueva parte deberá construirse sobre una base suficientemente estable.

La meta no consiste únicamente en llegar rápido al final.

La meta consiste en construir un sistema que pueda mantenerse, comprenderse y evolucionar durante muchos años.

La casa de JARVIS AI se construirá habitación por habitación.

Pero cada habitación deberá formar parte de una misma casa.

---

# Historial de Revisiones

| Versión | Fecha      | Autor                 | Descripción                                                                |
| ------- | ---------- | --------------------- | -------------------------------------------------------------------------- |
| 1.0.0   | Julio 2026 | Héctor Gómez Carranza | Primera versión oficial del Manual de Desarrollo Incremental de JARVIS AI. |

---

**Fin del documento**

**MANUAL-005 — Manual de Desarrollo Incremental de JARVIS AI**