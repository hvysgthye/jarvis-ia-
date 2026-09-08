# MANUAL-004 — Manual de Gestión de Cambios y Versionado de JARVIS AI

**Código:** MANUAL-004
**Nombre:** Manual de Gestión de Cambios y Versionado
**Versión:** 1.0.0
**Estado:** Oficial
**Clasificación:** Manual Operativo
**Ubicación:** `Documentación/07_Manuales/`
**Última actualización:** Julio 2026
**Autor:** Héctor Gómez Carranza

---

> *"Un proyecto que evoluciona sin control termina perdiendo su identidad. Un proyecto que registra sus cambios puede crecer sin olvidar cómo llegó hasta aquí."*

---

# 1. Propósito

El presente manual establece la forma en que JARVIS AI deberá gestionar, registrar, revisar y documentar los cambios realizados durante su evolución.

Su objetivo es evitar que las modificaciones importantes se realicen de manera improvisada o sin dejar evidencia de sus razones.

JARVIS AI es un proyecto de largo plazo. Por esta razón, sus cambios deberán poder comprenderse incluso años después de haber sido realizados.

Este manual establece un proceso general para:

* Identificar cambios.
* Analizar su impacto.
* Determinar qué documentación debe actualizarse.
* Registrar decisiones importantes.
* Mantener la coherencia entre documentación y sistema.
* Controlar versiones.
* Revisar cambios antes de incorporarlos oficialmente.
* Preservar el historial de evolución del proyecto.

---

# 2. Alcance

Este manual aplica a cualquier cambio relevante realizado en JARVIS AI.

Incluye cambios relacionados con:

* Documentación.
* Arquitectura.
* Diagramas.
* Planos.
* Manuales.
* Código.
* Herramientas.
* Estructura del proyecto.
* Módulos.
* Integraciones.
* Procesos.
* Decisiones arquitectónicas.
* Organización general del sistema.

No todos los cambios requieren el mismo nivel de control.

Una corrección menor de redacción no deberá recibir el mismo tratamiento que una modificación de la arquitectura central.

Por ello, los cambios deberán clasificarse según su impacto.

---

# 3. Principio Fundamental

Todo cambio deberá cumplir una regla fundamental:

> **Antes de modificar algo importante, debe comprenderse qué se está modificando y qué consecuencias puede tener.**

JARVIS AI no utilizará el cambio como una actividad aislada.

Cada modificación deberá considerarse dentro del contexto general del proyecto.

Un cambio puede afectar:

* La arquitectura.
* La documentación.
* Otros módulos.
* Las decisiones previamente aprobadas.
* Los diagramas.
* Los manuales.
* El código existente.
* El conocimiento almacenado.

Por ello, ningún cambio importante deberá realizarse sin analizar previamente sus posibles efectos.

---

# 4. Clasificación de Cambios

Los cambios se clasificarán en cuatro niveles.

---

## 4.1 Cambio Menor

Es una modificación que no altera el comportamiento ni la estructura fundamental del proyecto.

Ejemplos:

* Corrección ortográfica.
* Corrección de formato.
* Mejora de redacción.
* Ajuste visual.
* Corrección de un enlace interno.
* Actualización de una fecha.

Estos cambios podrán realizarse directamente.

No requieren un nuevo ADR.

---

## 4.2 Cambio Documental

Es una modificación que actualiza el conocimiento oficial del proyecto sin cambiar necesariamente su arquitectura.

Ejemplos:

* Actualizar un manual.
* Modificar un diagrama para reflejar una decisión ya aprobada.
* Actualizar un plano existente.
* Corregir una explicación técnica.
* Registrar una nueva versión de un documento.

Estos cambios deberán mantener la coherencia con las decisiones existentes.

---

## 4.3 Cambio Técnico

Es una modificación que afecta la implementación o el funcionamiento del sistema, pero que no modifica una decisión arquitectónica fundamental.

Ejemplos:

* Refactorización interna.
* Sustitución de una librería.
* Mejora de rendimiento.
* Corrección de errores.
* Reorganización interna de código.

Estos cambios deberán documentarse cuando su impacto sea significativo.

---

## 4.4 Cambio Arquitectónico

Es una modificación que afecta la organización fundamental del sistema.

Ejemplos:

* Cambiar el papel del Core.
* Crear o eliminar un módulo arquitectónico principal.
* Modificar la relación entre módulos.
* Cambiar el flujo principal del sistema.
* Alterar la estrategia de memoria.
* Cambiar la forma en que JARVIS interactúa con proveedores externos.
* Modificar una decisión arquitectónica previamente aprobada.

Los cambios de este nivel deberán pasar por una revisión formal.

Cuando corresponda, deberán generar un nuevo ADR.

---

# 5. Flujo Oficial de Gestión de Cambios

Todo cambio importante seguirá el siguiente proceso:

```text
                    IDENTIFICAR CAMBIO
                           │
                           ▼
                    COMPRENDER MOTIVO
                           │
                           ▼
                   ANALIZAR IMPACTO
                           │
                           ▼
                  CLASIFICAR EL CAMBIO
                           │
              ┌────────────┼────────────┐
              │            │            │
           MENOR      DOCUMENTAL     TÉCNICO
              │            │            │
              └────────────┴────────────┘
                           │
                           ▼
                    ¿ARQUITECTÓNICO?
                     │           │
                    NO           SÍ
                     │           │
                     │           ▼
                     │      CREAR / ACTUALIZAR
                     │           ADR
                     │           │
                     └─────┬─────┘
                           ▼
                  REVISIÓN DEL CAMBIO
                           │
                           ▼
                  ACTUALIZAR DOCUMENTACIÓN
                           │
                           ▼
                    IMPLEMENTAR CAMBIO
                           │
                           ▼
                       PROBAR
                           │
                           ▼
                  ACTUALIZAR VERSIONES
                           │
                           ▼
                      REGISTRAR
                           │
                           ▼
                         FIN
```

Este flujo representa el proceso general.

Los cambios pequeños podrán recorrer únicamente las etapas necesarias.

Los cambios arquitectónicos deberán recorrer el proceso completo.

---

# 6. Identificación del Cambio

Todo cambio importante deberá comenzar con una descripción clara del problema o necesidad.

Antes de modificar el sistema deberá poder responderse:

* ¿Qué se quiere cambiar?
* ¿Por qué es necesario?
* ¿Qué problema existe actualmente?
* ¿Qué beneficio se espera obtener?
* ¿Qué partes podrían verse afectadas?

No deberá modificarse una parte del sistema únicamente porque una solución parezca técnicamente interesante.

El cambio deberá responder a una necesidad real o a una mejora claramente justificada.

---

# 7. Análisis de Impacto

Antes de aprobar un cambio importante deberá analizarse su posible impacto.

Se deberá revisar, cuando corresponda:

* `PROY-001`
* `PROY-002`
* `CONST-001`
* ADR relacionados.
* Planos.
* Diagramas.
* Manuales.
* Código existente.
* Herramientas involucradas.

El análisis deberá determinar si el cambio:

* Mantiene la Constitución.
* Respeta la arquitectura.
* Contradice algún ADR.
* Requiere actualizar documentación.
* Requiere crear un nuevo ADR.
* Afecta componentes existentes.
* Requiere pruebas adicionales.

---

# 8. Cambios que Requieren ADR

Un nuevo ADR deberá considerarse cuando una decisión:

* Modifique la arquitectura.
* Cree una nueva regla arquitectónica.
* Cambie una decisión previamente aprobada.
* Introduzca una dependencia estructural importante.
* Modifique una responsabilidad fundamental de un módulo.
* Cambie una estrategia de integración.
* Cambie una decisión relacionada con memoria, Core, Gateway, agentes o adaptadores.
* Afecte significativamente la evolución futura del proyecto.

El ADR deberá explicar claramente:

* El problema.
* El contexto.
* La decisión.
* Las alternativas consideradas.
* Las consecuencias.

Los ADR no deberán utilizarse para registrar cada modificación menor.

Su propósito consiste en preservar las decisiones arquitectónicas importantes.

---

# 9. Revisión por el Consejo de Arquitectura

Los cambios arquitectónicos importantes deberán ser revisados por el:

**Consejo de Arquitectura y Revisión Técnica de JARVIS AI.**

El Consejo deberá verificar que el cambio:

* Respete `CONST-001`.
* Mantenga coherencia con `PROY-002`.
* No contradiga ADR existentes.
* Mantenga la identidad del proyecto.
* Sea técnicamente razonable.
* Esté correctamente documentado.

El Consejo podrá:

* Aprobar.
* Rechazar.
* Solicitar modificaciones.
* Solicitar mayor análisis.
* Solicitar un nuevo ADR.
* Solicitar actualización de documentación relacionada.

Ningún cambio arquitectónico importante deberá considerarse oficial antes de su revisión correspondiente.

---

# 10. Actualización de Documentación

Cuando un cambio sea aprobado e implementado, deberá revisarse la documentación relacionada.

La documentación deberá reflejar el estado real del proyecto.

Podrán requerir actualización:

* README.
* PROY.
* ADR.
* Planos.
* Diagramas.
* Flujos.
* Manuales.
* Bitácora.
* Diario del Arquitecto.

La documentación deberá mantenerse coherente con el sistema.

Si el código y la documentación representan estados diferentes, deberá corregirse dicha inconsistencia.

---

# 11. Versionado de Documentos

Los documentos oficiales utilizarán versiones que permitan identificar su evolución.

La versión deberá actualizarse cuando el contenido cambie de manera significativa.

Se utilizará el siguiente criterio general:

### Versión mayor

Se utilizará cuando exista un cambio estructural importante.

Ejemplo:

`1.0.0 → 2.0.0`

---

### Versión menor

Se utilizará cuando se agreguen contenidos importantes sin romper la estructura general.

Ejemplo:

`1.0.0 → 1.1.0`

---

### Corrección

Se utilizará para modificaciones menores.

Ejemplo:

`1.0.0 → 1.0.1`

---

# 12. Historial de Revisiones

Todo documento oficial deberá conservar un historial de revisiones cuando corresponda.

El registro deberá permitir identificar:

* Versión.
* Fecha.
* Autor.
* Descripción del cambio.

Ejemplo:

| Versión | Fecha      | Autor                 | Descripción                       |
| ------- | ---------- | --------------------- | --------------------------------- |
| 1.0.0   | Julio 2026 | Héctor Gómez Carranza | Primera versión oficial.          |
| 1.1.0   | Fecha      | Autor                 | Incorporación de nuevo contenido. |
| 1.1.1   | Fecha      | Autor                 | Correcciones menores.             |

El historial deberá permitir comprender la evolución del documento.

---

# 13. Cambios Rechazados

Los cambios importantes que sean rechazados no deberán incorporarse al sistema.

Cuando la decisión sea relevante, podrá registrarse la razón del rechazo en la documentación correspondiente.

Esto permitirá conservar el conocimiento de por qué una alternativa no fue seleccionada.

Un cambio rechazado no representa necesariamente una idea inútil.

Puede representar una alternativa analizada que simplemente no era adecuada para el contexto actual del proyecto.

---

# 14. Cambios Revertidos

Si un cambio aprobado provoca consecuencias negativas inesperadas, podrá ser revertido.

La reversión deberá realizarse de manera controlada.

Cuando el cambio haya sido arquitectónico o significativo, deberá registrarse:

* Qué cambio fue revertido.
* Por qué fue revertido.
* Qué consecuencias produjo.
* Qué alternativa se utilizará posteriormente.

La reversión no deberá considerarse un fracaso.

Representa una herramienta de protección de la estabilidad del proyecto.

---

# 15. Cambios Experimentales

JARVIS AI podrá realizar experimentos técnicos.

Sin embargo, un experimento no deberá confundirse con una decisión oficial.

Los experimentos deberán permanecer claramente identificados como tales.

Mientras una decisión no haya sido aprobada, no deberá considerarse parte definitiva de la arquitectura.

Esto permitirá probar ideas sin comprometer prematuramente la estructura del proyecto.

---

# 16. Regla de Construcción Incremental

La gestión de cambios deberá respetar la filosofía establecida por JARVIS AI:

> **Una funcionalidad importante a la vez.**

No deberán realizarse múltiples modificaciones arquitectónicas simultáneas cuando esto dificulte determinar cuál de ellas produjo un resultado determinado.

Siempre que sea posible:

1. Se realizará un cambio.
2. Se documentará.
3. Se implementará.
4. Se probará.
5. Se revisará.
6. Se validará.
7. Se continuará con el siguiente.

Esta metodología facilita el aprendizaje y reduce el riesgo de errores acumulativos.

---

# 17. Regla de Coherencia

Después de un cambio importante deberá realizarse una revisión de coherencia.

La pregunta principal será:

> **¿El proyecto sigue contando la misma historia en todos sus documentos y componentes?**

Deberá existir coherencia entre:

```text
Constitución
      │
      ▼
Arquitectura
      │
      ▼
ADR
      │
      ▼
Planos
      │
      ▼
Diagramas
      │
      ▼
Manuales
      │
      ▼
Código
```

Cada nivel deberá representar correctamente el nivel superior correspondiente.

La documentación no deberá contradecir la arquitectura.

La arquitectura no deberá contradecir las decisiones aprobadas.

El código no deberá contradecir la arquitectura oficial sin que exista una actualización formal.

---

# 18. Responsabilidad del Cambio

La persona o inteligencia artificial que proponga o realice un cambio deberá proporcionar la información necesaria para comprenderlo.

Esto incluye, cuando corresponda:

* Descripción.
* Justificación.
* Impacto.
* Documentos afectados.
* Pruebas realizadas.
* Resultado esperado.
* Resultado obtenido.

Las inteligencias artificiales podrán colaborar en el análisis y desarrollo de cambios.

Sin embargo, la aprobación final de decisiones importantes permanecerá bajo responsabilidad humana y del proceso de gobernanza establecido por JARVIS AI.

---

# 19. Regla de Oro

Todo cambio importante deberá poder responder tres preguntas:

### ¿Qué cambió?

Debe existir una descripción clara.

### ¿Por qué cambió?

Debe existir una razón comprensible.

### ¿Qué consecuencias tiene?

Debe conocerse su impacto.

Si estas tres preguntas no pueden responderse, el cambio no está suficientemente documentado.

---

# 20. Relación con Otros Documentos

Este manual se relaciona directamente con:

* `CONST-001` — Constitución del Proyecto.
* `PROY-001` — Contexto del Proyecto.
* `PROY-002` — Arquitectura General de JARVIS AI.
* `02_ADR` — Architecture Decision Records.
* `03_Bitácora`.
* `04_Diario del Arquitecto`.
* `05_Planos`.
* `06_Diagramas`.
* `07_Manuales`.

Cada documento cumple una función diferente dentro del sistema documental.

Este manual establece **cómo gestionar los cambios**.

Los ADR registran **por qué se tomaron decisiones importantes**.

Los planos representan **la organización arquitectónica**.

Los diagramas permiten **visualizar el sistema y sus relaciones**.

Los manuales explican **cómo trabajar con el proyecto y sus procesos**.

La Bitácora registra **la evolución del proyecto**.

El Diario del Arquitecto conserva **el razonamiento y la experiencia del proceso de construcción**.

---

# 21. Criterio Final

JARVIS AI no deberá cambiar por cambiar.

Deberá evolucionar porque existe una razón.

Cada cambio deberá contribuir a uno o más de los siguientes objetivos:

* Mejorar la calidad.
* Mejorar la comprensión.
* Mejorar la estabilidad.
* Mejorar la mantenibilidad.
* Mejorar la seguridad.
* Mejorar la capacidad de evolución.
* Mejorar el aprendizaje del proyecto.

La evolución deberá ser intencional.

La documentación deberá acompañarla.

La arquitectura deberá protegerla.

Y el Consejo de Arquitectura deberá vigilar que el proyecto nunca pierda su identidad mientras continúa creciendo.

---

# Historial de Revisiones

| Versión | Fecha      | Autor                 | Descripción                                                                         |
| ------- | ---------- | --------------------- | ----------------------------------------------------------------------------------- |
| 1.0.0   | Julio 2026 | Héctor Gómez Carranza | Primera versión oficial del Manual de Gestión de Cambios y Versionado de JARVIS AI. |

---

**Fin del documento**

**MANUAL-004 — Manual de Gestión de Cambios y Versionado de JARVIS AI**
