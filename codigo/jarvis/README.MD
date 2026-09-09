# codigo/README.md

# Área de Implementación de JARVIS AI

## Propósito

La carpeta `codigo/` constituye el área oficial de implementación de **JARVIS AI**.

Su finalidad es transformar la arquitectura aprobada del proyecto en un sistema funcional, manteniendo una correspondencia directa entre la documentación oficial y el código fuente.

La arquitectura define **qué debe construirse**.

El área de implementación define **cómo se materializa técnicamente** esa arquitectura.

Este directorio no es una copia de la documentación ni un espacio para experimentar con ideas no aprobadas.

Todo el contenido desarrollado dentro de `codigo/` deberá respetar las decisiones adoptadas por el Consejo de Arquitectura.

---

# Fuente de verdad

La implementación de JARVIS AI se rige exclusivamente por la documentación oficial del proyecto.

Antes de desarrollar cualquier componente deberán revisarse los documentos correspondientes.

La jerarquía documental es:

```text
Constitución
      ↓
PROY
      ↓
ADR
      ↓
Planos
      ↓
Diagramas
      ↓
Manuales
      ↓
Implementación
```

Si existe alguna discrepancia entre el código y la documentación oficial, la documentación prevalece hasta que el Consejo de Arquitectura apruebe una modificación.

---

# Objetivo del área de implementación

El objetivo principal de `codigo/` es construir JARVIS AI de forma incremental, manteniendo la coherencia arquitectónica, la calidad del software y la trazabilidad entre diseño e implementación.

Cada componente implementado deberá poder relacionarse con la documentación que justificó su construcción.

---

# Principios de implementación

Toda implementación deberá respetar los siguientes principios.

## Fidelidad arquitectónica

El código deberá representar la arquitectura aprobada.

No se implementarán soluciones que contradigan la organización establecida en los planos, diagramas o manuales.

---

## Responsabilidad única

Cada componente deberá tener una responsabilidad claramente definida.

No deberán concentrarse múltiples responsabilidades dentro de un mismo módulo.

---

## Modularidad

La implementación deberá favorecer módulos independientes, cohesivos y fácilmente mantenibles.

Cada componente deberá poder evolucionar sin afectar innecesariamente al resto del sistema.

---

## Evolución incremental

El sistema crecerá mediante misiones de construcción.

Cada misión agregará capacidades reales previamente diseñadas y aprobadas.

No se crearán estructuras vacías por anticipación.

---

## Independencia tecnológica

La arquitectura no dependerá de una herramienta, proveedor o modelo de inteligencia artificial específico.

Los servicios externos deberán permanecer desacoplados mediante los mecanismos definidos por la arquitectura.

---

## Calidad antes que velocidad

La prioridad será construir componentes correctos, comprensibles y mantenibles.

Se evitarán soluciones rápidas que comprometan la estabilidad futura del proyecto.

---

# Flujo oficial de construcción

Todo componente seguirá el siguiente ciclo de vida:

```text
Necesidad identificada
        ↓
Arquitectura
        ↓
Diseño
        ↓
Documentación
        ↓
Implementación
        ↓
Pruebas
        ↓
Revisión
        ↓
Aprobación
        ↓
Integración
```

No se omitirá ninguna etapa sin autorización expresa del Consejo de Arquitectura.

---

# Organización del código

La estructura del área de implementación crecerá conforme se desarrollen componentes reales.

No deberán crearse carpetas, módulos o servicios únicamente por previsión.

Cada nueva estructura deberá responder a una necesidad documentada y aprobada.

---

# Desarrollo de componentes

Antes de implementar cualquier componente deberá verificarse:

* que exista documentación que lo respalde;
* que su alcance esté definido;
* que sus responsabilidades sean claras;
* que existan criterios de aceptación;
* que puedan diseñarse pruebas objetivas.

La implementación comenzará únicamente cuando estos requisitos se encuentren satisfechos.

---

# Pruebas

Todo componente deberá contar con pruebas acordes a sus responsabilidades.

Las pruebas deberán demostrar que:

* el comportamiento esperado se cumple;
* los casos inválidos son gestionados correctamente;
* las responsabilidades permanecen aisladas;
* las interfaces entre componentes funcionan según lo definido.

Las pruebas forman parte del componente y no constituyen una tarea opcional.

---

# Manejo de cambios

Las modificaciones menores podrán realizarse durante el desarrollo normal.

Cualquier cambio que afecte la arquitectura, responsabilidades de los componentes o decisiones previamente aprobadas deberá detener la implementación y regresar al Consejo de Arquitectura para su revisión.

No se modificará la arquitectura directamente desde el código.

---

# Trazabilidad

Cada componente implementado deberá poder responder las siguientes preguntas:

* ¿Qué documento autorizó su construcción?
* ¿Qué misión dio origen a su implementación?
* ¿Qué responsabilidad cumple?
* ¿Qué pruebas verifican su funcionamiento?

Esta trazabilidad permitirá mantener la coherencia del proyecto durante toda su evolución.

---

# Equipo de desarrollo

La construcción de JARVIS AI se organiza de la siguiente manera:

## Consejo de Arquitectura

Responsable de:

* visión del proyecto;
* arquitectura;
* documentación oficial;
* decisiones técnicas de alto nivel;
* revisión y aprobación de cambios.

## Antigravity

Responsable de:

* implementación;
* desarrollo del código;
* integración;
* pruebas;
* depuración;
* mantenimiento técnico.

## Google AI Studio

Responsable de:

* investigación;
* análisis técnico;
* prototipos;
* algoritmos especializados;
* apoyo en tareas relacionadas con inteligencia artificial.

Cada herramienta actúa dentro de su ámbito de responsabilidad.

La arquitectura nunca se adapta a una herramienta; las herramientas se seleccionan según las necesidades de cada misión.

---

# Filosofía de construcción

JARVIS AI no se desarrolla mediante prototipos desechables.

Cada componente implementado deberá estar preparado para evolucionar y permanecer como parte del sistema.

La calidad del diseño tiene prioridad sobre la rapidez de implementación.

---

# Compromiso del área de implementación

El propósito final de `codigo/` es convertir la arquitectura de JARVIS AI en un sistema real, manteniendo la coherencia entre documentación, implementación y evolución.

Cada línea de código deberá representar fielmente una decisión arquitectónica previamente aprobada.

La documentación define el sistema.

La implementación lo hace realidad.
