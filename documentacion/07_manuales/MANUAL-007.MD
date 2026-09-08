# MANUAL-007 — Manual de Desarrollo Incremental de JARVIS AI

**Código:** MANUAL-007
**Nombre:** Manual de Desarrollo Incremental de JARVIS AI
**Versión:** 1.0.0
**Estado:** Oficial
**Clasificación:** Manual de Desarrollo
**Ubicación:** `Documentación/07_Manuales/`
**Última actualización:** Julio 2026
**Autor:** Héctor Gómez Carranza

---

> *"Una gran construcción no se levanta de una sola vez. Se construye una parte, se comprueba que sea sólida y entonces se continúa."*

---

# 1. Propósito

Este manual establece el proceso oficial mediante el cual JARVIS AI será construido progresivamente.

Su objetivo es definir cómo una idea se transforma en una funcionalidad terminada mediante un ciclo ordenado de:

* comprensión;
* planificación;
* diseño;
* construcción;
* pruebas;
* validación;
* documentación;
* integración.

El desarrollo de JARVIS AI seguirá una filosofía incremental.

No se intentará construir todo el sistema simultáneamente.

Cada parte importante será construida y validada antes de utilizarla como fundamento para la siguiente.

---

# 2. Principio Fundamental

El desarrollo de JARVIS AI seguirá la siguiente regla:

> **Una funcionalidad importante a la vez.**

No se comenzará una nueva habitación de la casa hasta que la anterior haya sido:

* construida;
* probada;
* comprendida;
* documentada;
* validada.

El objetivo no es avanzar rápidamente.

El objetivo es avanzar con bases sólidas.

---

# 3. La Analogía de la Construcción

El desarrollo de JARVIS AI continuará utilizando la analogía oficial de la casa.

```text
🏡 PROYECTO
     │
     ▼
📐 PLANOS
     │
     ▼
🏗️ CIMIENTOS
     │
     ▼
🧱 ESTRUCTURA
     │
     ▼
⚡ INSTALACIONES
     │
     ▼
🚪 ENTRADAS
     │
     ▼
🛋️ HABITACIONES
     │
     ▼
🎨 ACABADOS
```

Cada etapa depende de las anteriores.

No tiene sentido decorar una habitación si todavía no existen los cimientos que la sostienen.

De la misma manera, no deberá implementarse una funcionalidad compleja cuando las bases arquitectónicas necesarias todavía no están preparadas.

---

# 4. Regla de Construcción Incremental

Cada funcionalidad importante deberá seguir un ciclo independiente.

```text
IDEA
 │
 ▼
COMPRENDER
 │
 ▼
DEFINIR
 │
 ▼
DISEÑAR
 │
 ▼
DOCUMENTAR
 │
 ▼
IMPLEMENTAR
 │
 ▼
PROBAR
 │
 ▼
CORREGIR
 │
 ▼
VALIDAR
 │
 ▼
INTEGRAR
 │
 ▼
CONTINUAR
```

Este ciclo podrá repetirse tantas veces como sea necesario.

Una funcionalidad no avanzará automáticamente a la siguiente etapa solo porque exista código.

---

# 5. Etapa 1 — Comprender

Antes de comenzar cualquier construcción deberá comprenderse el problema.

Deberá responderse:

* ¿Qué se quiere construir?
* ¿Por qué existe?
* ¿Qué problema resuelve?
* ¿Quién utilizará esta funcionalidad?
* ¿Cómo encaja dentro de JARVIS AI?
* ¿Qué componentes existentes estarán relacionados?

La comprensión deberá ocurrir antes de la implementación.

---

# 6. Etapa 2 — Definir

Una vez comprendido el problema, se deberá definir claramente el alcance.

Deberá establecerse:

* Qué hará la funcionalidad.
* Qué no hará.
* Qué componentes estarán involucrados.
* Qué resultado se espera.
* Qué condiciones deberán cumplirse.

El objetivo consiste en evitar que una funcionalidad crezca indefinidamente durante su desarrollo.

---

# 7. Etapa 3 — Diseñar

Antes de programar deberá existir un diseño suficientemente claro.

Dependiendo de la funcionalidad, esto podrá incluir:

* Planos.
* Diagramas.
* Flujos.
* Decisiones arquitectónicas.
* Estructuras conceptuales.
* Interfaces entre componentes.

No todo desarrollo requerirá la misma cantidad de documentación.

Sin embargo, ninguna funcionalidad importante deberá comenzar su implementación sin que su organización conceptual sea comprendida.

---

# 8. Etapa 4 — Documentar

La documentación deberá acompañar el desarrollo.

Dependiendo de la naturaleza del cambio, podrán actualizarse:

* ADR.
* Planos.
* Diagramas.
* Flujos.
* Manuales.
* Bitácora.
* Diario del Arquitecto.
* README.

La documentación deberá reflejar las decisiones reales tomadas durante la construcción.

---

# 9. Etapa 5 — Implementar

Una vez definido el diseño, podrá comenzar la construcción técnica.

Durante esta etapa deberá respetarse:

* La arquitectura aprobada.
* La Constitución.
* Los ADR vigentes.
* Los límites de responsabilidad.
* La modularidad.
* La documentación existente.

El código deberá resolver el problema definido.

No deberá introducir funcionalidades innecesarias únicamente porque sean técnicamente posibles.

---

# 10. Etapa 6 — Probar

Una vez implementada la funcionalidad deberán ejecutarse las pruebas correspondientes.

Estas podrán incluir:

* Pruebas unitarias.
* Pruebas de integración.
* Pruebas funcionales.
* Pruebas de sistema.
* Pruebas de usuario.
* Pruebas de regresión.

El nivel de prueba deberá ser proporcional a la importancia y complejidad del componente.

---

# 11. Etapa 7 — Corregir

Los errores encontrados deberán resolverse antes de declarar terminada la funcionalidad.

El proceso será:

```text
IMPLEMENTACIÓN
      │
      ▼
    PRUEBAS
      │
      ▼
¿ERROR?
  │       │
 SÍ      NO
  │       │
  ▼       ▼
CORREGIR VALIDAR
  │
  └──► VOLVER A PROBAR
```

No deberá considerarse un fracaso encontrar errores durante las pruebas.

Detectarlos antes de avanzar representa precisamente uno de los objetivos del proceso.

---

# 12. Etapa 8 — Validar

Una funcionalidad podrá considerarse validada cuando:

* Cumpla su propósito.
* Las pruebas relevantes hayan sido realizadas.
* Los errores importantes hayan sido corregidos.
* No existan regresiones conocidas.
* La arquitectura continúe siendo coherente.
* La documentación esté actualizada.
* El resultado haya sido revisado.

La validación representa el punto en el cual una funcionalidad puede convertirse en fundamento para continuar construyendo.

---

# 13. Etapa 9 — Integrar

Una vez validada, la funcionalidad podrá integrarse formalmente al sistema.

La integración deberá garantizar que:

* El nuevo componente esté correctamente conectado.
* La documentación represente el estado actual.
* Los diagramas relevantes estén actualizados.
* Las pruebas existentes continúen funcionando.
* Las decisiones arquitectónicas permanezcan vigentes.

Después de la integración, el proyecto podrá avanzar hacia la siguiente funcionalidad importante.

---

# 14. Regla de No Avance

JARVIS AI no deberá avanzar automáticamente cuando una etapa crítica se encuentre incompleta.

Por ejemplo:

```text
Diseño incompleto
      │
      X
No implementar
```

o:

```text
Pruebas fallidas
      │
      X
No declarar terminado
```

o:

```text
Arquitectura inconsistente
      │
      X
No continuar sin revisar
```

La prioridad será solucionar la base antes de construir encima de ella.

---

# 15. Una Habitación a la Vez

La metodología oficial seguirá el principio:

> **Una habitación a la vez.**

Una habitación representa una funcionalidad o conjunto coherente de capacidades.

El proceso será:

```text
┌──────────────────────┐
│ HABITACIÓN 1         │
│ Diseñar              │
│ Construir            │
│ Probar               │
│ Validar              │
└──────────┬───────────┘
           │
           ▼
┌──────────────────────┐
│ HABITACIÓN 2         │
│ Diseñar              │
│ Construir            │
│ Probar               │
│ Validar              │
└──────────┬───────────┘
           │
           ▼
┌──────────────────────┐
│ HABITACIÓN 3         │
│ Diseñar              │
│ Construir            │
│ Probar               │
│ Validar              │
└──────────────────────┘
```

El número de habitaciones podrá crecer.

La metodología permanecerá estable.

---

# 16. Desarrollo por Fases

El desarrollo general del proyecto podrá dividirse en fases.

Cada fase representará un objetivo mayor de construcción.

Una fase podrá contener múltiples funcionalidades.

Sin embargo, las funcionalidades importantes continuarán construyéndose incrementalmente.

```text
FASE
 │
 ├── Funcionalidad A
 │      └── Construir → Probar → Validar
 │
 ├── Funcionalidad B
 │      └── Construir → Probar → Validar
 │
 └── Funcionalidad C
        └── Construir → Probar → Validar
```

Una fase podrá considerarse completada cuando sus funcionalidades esenciales hayan sido construidas y validadas.

---

# 17. Dependencias entre Funcionalidades

Antes de comenzar una nueva funcionalidad deberá analizarse si depende de otra.

Cuando exista una dependencia:

```text
A ─────► B ─────► C
```

deberá construirse primero la base necesaria.

No deberá implementarse una funcionalidad sobre componentes inexistentes o inestables únicamente para avanzar más rápido.

---

# 18. Evitar el Desarrollo Paralelo Innecesario

El proyecto podrá utilizar diferentes herramientas o inteligencias artificiales para colaborar en el desarrollo.

Sin embargo, eso no significa que todas las partes deban construirse simultáneamente.

El trabajo podrá dividirse entre colaboradores cuando exista una razón clara.

Pero la integración final deberá respetar una única arquitectura.

```text
Chat A ──┐
Chat B ──┤
IA C ────┼──► REVISIÓN ──► INTEGRACIÓN
IA D ────┘
```

El Consejo de Arquitectura deberá mantener la coherencia global cuando corresponda.

---

# 19. Uso de Inteligencias Artificiales durante el Desarrollo

Las inteligencias artificiales podrán participar como herramientas de apoyo.

Podrán ayudar a:

* Analizar problemas.
* Explicar conceptos.
* Proponer diseños.
* Generar código.
* Revisar código.
* Detectar errores.
* Crear pruebas.
* Revisar documentación.

Sin embargo, ninguna inteligencia artificial deberá considerarse autoridad absoluta sobre el proyecto.

Las propuestas deberán evaluarse contra:

* La Constitución.
* La arquitectura.
* Los ADR.
* La documentación oficial.
* Los objetivos del proyecto.

---

# 20. El Código no es el Inicio

El código representa una etapa de construcción.

No representa el inicio del razonamiento.

El proceso correcto será:

```text
PROBLEMA
   ↓
COMPRENSIÓN
   ↓
ARQUITECTURA
   ↓
DISEÑO
   ↓
CÓDIGO
   ↓
PRUEBAS
   ↓
VALIDACIÓN
```

Programar antes de comprender podrá generar código funcional, pero también puede producir una arquitectura difícil de mantener.

Por esta razón, el código deberá ser consecuencia del diseño.

---

# 21. La Documentación como Compañera del Código

El código y la documentación deberán evolucionar juntos.

```text
Código cambia
     │
     ▼
¿La documentación cambia?
     │
     ▼
Actualizar si corresponde
```

Cuando una modificación cambie una decisión, arquitectura, flujo o comportamiento relevante, deberá evaluarse la actualización de la documentación correspondiente.

La documentación nunca deberá representar deliberadamente un sistema diferente al que existe.

---

# 22. Criterio de "Terminado"

Dentro de JARVIS AI, una funcionalidad no se considerará terminada simplemente porque:

* compila;
* ejecuta;
* funciona en una demostración;
* produce una respuesta.

La definición de terminado será:

> **Construida + Probada + Validada + Documentada + Comprendida.**

Esta definición deberá interpretarse de acuerdo con el tamaño y la importancia de la funcionalidad.

---

# 23. Revisión Antes de Continuar

Antes de comenzar una nueva funcionalidad importante deberá realizarse una revisión del estado actual.

Deberá comprobarse:

* ¿La funcionalidad anterior está estable?
* ¿Las pruebas fueron satisfactorias?
* ¿La documentación está actualizada?
* ¿Existen errores pendientes importantes?
* ¿La arquitectura continúa coherente?
* ¿Se aprendió algo que deba registrarse?

Si existe una desviación importante, deberá resolverse antes de continuar.

---

# 24. Registro del Progreso

El progreso del desarrollo deberá conservarse mediante la documentación correspondiente.

Podrá reflejarse en:

* README.
* Bitácora.
* Diario del Arquitecto.
* Documentación técnica.
* Historial de versiones.

El objetivo es que el proyecto pueda responder en cualquier momento:

> ¿Dónde estamos?

> ¿Qué acabamos de construir?

> ¿Qué fue validado?

> ¿Qué sigue?

---

# 25. Construir para Aprender

El desarrollo incremental también representa una metodología de aprendizaje.

Cada funcionalidad deberá permitir adquirir nuevos conocimientos sobre:

* Ingeniería de software.
* Arquitectura.
* Programación.
* Bases de datos.
* Inteligencia artificial.
* Integraciones.
* Seguridad.
* Pruebas.
* Sistemas distribuidos.

La velocidad de construcción nunca deberá ser el único indicador de progreso.

El conocimiento adquirido también forma parte del resultado.

---

# 26. El Proyecto Puede Retroceder

Si durante el desarrollo se descubre que una decisión anterior fue incorrecta, el proyecto podrá retroceder.

Retroceder para corregir una base no representa fracaso.

Representa ingeniería responsable.

```text
Construcción
     │
     ▼
Descubrimiento
     │
     ▼
¿La base es correcta?
   │          │
  NO         SÍ
   │          │
   ▼          ▼
Revisar     Continuar
   │
   ▼
Corregir
   │
   ▼
Volver a validar
```

El proyecto deberá preferir corregir una base antes que construir sobre un error conocido.

---

# 27. Relación con los ADR

Las decisiones arquitectónicas importantes deberán registrarse mediante ADR cuando corresponda.

Durante el desarrollo, si una nueva necesidad contradice una decisión arquitectónica existente, no deberá ignorarse el ADR.

Deberá revisarse formalmente la decisión correspondiente.

El desarrollo incremental no elimina la gobernanza arquitectónica.

La utiliza como protección.

---

# 28. Relación con el Consejo de Arquitectura

El desarrollo podrá ser realizado mediante diferentes herramientas y colaboradores.

El Consejo de Arquitectura mantendrá la función de revisión sobre cambios importantes cuando corresponda.

Su propósito será proteger:

* La coherencia arquitectónica.
* La identidad del proyecto.
* La continuidad de las decisiones.
* La calidad técnica.
* La evolución ordenada.

La construcción puede ser distribuida.

La arquitectura debe permanecer coherente.

---

# 29. Ciclo Oficial de Construcción

El ciclo completo de desarrollo de JARVIS AI será:

```text
┌───────────────────────────┐
│ 1. COMPRENDER             │
└─────────────┬─────────────┘
              ▼
┌───────────────────────────┐
│ 2. DEFINIR                │
└─────────────┬─────────────┘
              ▼
┌───────────────────────────┐
│ 3. DISEÑAR                │
└─────────────┬─────────────┘
              ▼
┌───────────────────────────┐
│ 4. DOCUMENTAR             │
└─────────────┬─────────────┘
              ▼
┌───────────────────────────┐
│ 5. IMPLEMENTAR            │
└─────────────┬─────────────┘
              ▼
┌───────────────────────────┐
│ 6. PROBAR                 │
└─────────────┬─────────────┘
              ▼
┌───────────────────────────┐
│ 7. CORREGIR               │
└─────────────┬─────────────┘
              ▼
┌───────────────────────────┐
│ 8. VALIDAR                │
└─────────────┬─────────────┘
              ▼
┌───────────────────────────┐
│ 9. INTEGRAR               │
└─────────────┬─────────────┘
              │
              ▼
       SIGUIENTE FUNCIÓN
```

Este ciclo representa la metodología oficial de construcción incremental.

---

# 30. Regla de Oro del Desarrollo

La regla fundamental de este manual será:

> **No construir la siguiente habitación sobre una habitación que todavía no ha demostrado ser sólida.**

El progreso de JARVIS AI deberá medirse por la solidez de lo construido y no únicamente por la cantidad de funcionalidades existentes.

---

# 31. Declaración Final

JARVIS AI será construido como una casa que deberá permanecer habitable durante muchos años.

Cada habitación tendrá un propósito.

Cada estructura tendrá una razón.

Cada decisión importante tendrá una historia.

Cada componente deberá poder ser comprendido.

Y cada nueva construcción deberá apoyarse sobre una base previamente validada.

El objetivo no consiste en llegar rápidamente al final.

El objetivo consiste en construir correctamente el camino que llevará hasta allí.

Porque JARVIS AI no será construido de una sola vez.

Será construido **una habitación a la vez**.

---

# Historial de Revisiones

| Versión | Fecha      | Autor                 | Descripción                                                                |
| ------- | ---------- | --------------------- | -------------------------------------------------------------------------- |
| 1.0.0   | Julio 2026 | Héctor Gómez Carranza | Primera versión oficial del Manual de Desarrollo Incremental de JARVIS AI. |

---

**Fin del documento**

**MANUAL-007 — Manual de Desarrollo Incremental de JARVIS AI**
