# MANUAL-002 — Manual de Trabajo con la Documentación

**Código:** MANUAL-002
**Nombre:** Manual de Trabajo con la Documentación
**Versión:** 1.0.0
**Estado:** Oficial
**Clasificación:** Manual Operativo
**Ubicación:** `Documentación/07_Manuales/`
**Última actualización:** Julio 2026

---

> *"La documentación es la memoria de la casa. Si la casa cambia y sus planos no, tarde o temprano alguien construirá sobre una realidad que ya no existe."*

---

# 1. Propósito

Este manual establece cómo debe consultarse, crearse, actualizarse, revisar y mantener la Documentación Oficial de JARVIS AI.

Su objetivo es garantizar que el conocimiento del proyecto permanezca:

* organizado;
* actualizado;
* trazable;
* comprensible;
* coherente;
* accesible para futuras personas e inteligencias artificiales.

La documentación constituye una parte fundamental del sistema.

No representa únicamente información adicional sobre el proyecto.

Representa la memoria permanente de las decisiones, principios, arquitectura y evolución de JARVIS AI.

Por esta razón, trabajar correctamente con la documentación forma parte del proceso de ingeniería.

---

# 2. Principio Fundamental

La documentación deberá mantenerse coherente con la realidad del proyecto.

Cuando el sistema cambie de manera significativa, la documentación correspondiente deberá reflejar dicho cambio.

La regla fundamental es:

> **Si el proyecto cambia, la documentación que describe ese cambio debe cambiar con él.**

De igual manera:

> **Si una decisión importante no está documentada, el conocimiento de esa decisión no pertenece todavía de forma permanente al proyecto.**

Las conversaciones pueden ayudar a tomar decisiones.

La documentación es la encargada de conservarlas.

---

# 3. La Documentación como Fuente Oficial

La Documentación Oficial constituye la fuente principal de conocimiento permanente de JARVIS AI.

Las conversaciones, mensajes y sesiones de trabajo pueden contener información temporal, ideas, propuestas o decisiones pendientes.

Una información discutida en una conversación no deberá considerarse automáticamente parte oficial del proyecto.

Para convertirse en conocimiento permanente deberá incorporarse al documento correspondiente y, cuando resulte necesario, ser revisada y aprobada.

La regla es:

```text
Conversación
     ↓
Propuesta
     ↓
Revisión
     ↓
Decisión
     ↓
Documentación
     ↓
Conocimiento oficial
```

---

# 4. Estructura General de la Documentación

La documentación deberá mantenerse organizada de acuerdo con la estructura oficial del proyecto.

Las principales áreas documentales son:

```text
Documentación/
│
├── 00_Proyecto/
├── 01_Constitución/
├── 02_ADR/
├── 03_Bitácora/
├── 04_Diario_del_Arquitecto/
├── 05_Planos/
├── 06_Diagramas/
├── 07_Manuales/
└── README.md
```

Cada sección posee una responsabilidad específica.

---

## 4.1 `00_Proyecto/`

Contiene los documentos que explican el contexto, identidad y arquitectura general del proyecto.

Aquí se encuentran documentos como:

* `PROY-001`
* `PROY-002`

Estos documentos explican el propósito y la organización conceptual de JARVIS AI.

---

## 4.2 `01_Constitución/`

Contiene la Constitución del Proyecto.

La Constitución establece los principios permanentes que protegen la identidad de JARVIS AI.

No deberá utilizarse como un espacio para almacenar procedimientos operativos o decisiones temporales.

---

## 4.3 `02_ADR/`

Contiene los Architecture Decision Records.

Los ADR documentan decisiones arquitectónicas importantes y sus razones.

Cada ADR deberá representar una decisión concreta y trazable.

---

## 4.4 `03_Bitácora/`

Contiene el registro cronológico del avance del proyecto.

La Bitácora permite conocer qué ocurrió durante la construcción y cómo evolucionó el proyecto a lo largo del tiempo.

---

## 4.5 `04_Diario_del_Arquitecto/`

Contiene reflexiones, observaciones y aprendizajes relacionados con la construcción de JARVIS AI.

A diferencia de la Bitácora, que registra principalmente hechos y avances, el Diario del Arquitecto conserva el pensamiento y aprendizaje surgido durante el proceso.

---

## 4.6 `05_Planos/`

Contiene la representación estructural de la arquitectura.

Los Planos permiten comprender cómo está organizada la construcción.

---

## 4.7 `06_Diagramas/`

Contiene las representaciones visuales de relaciones, comunicaciones y flujos del sistema.

Los Diagramas complementan los Planos y facilitan la comprensión de la arquitectura.

---

## 4.8 `07_Manuales/`

Contiene las instrucciones operativas para trabajar correctamente dentro del proyecto.

Los Manuales explican cómo realizar actividades específicas relacionadas con la construcción, documentación, arquitectura, operación y mantenimiento.

---

# 5. Principio de Responsabilidad Documental

Cada documento deberá tener un propósito claramente definido.

No deberá utilizarse un documento para almacenar información que pertenece naturalmente a otro.

Por ejemplo:

* Una decisión arquitectónica importante pertenece a un **ADR**.
* Una estructura arquitectónica pertenece a un **Plano**.
* Un flujo pertenece a un **Diagrama**.
* Un procedimiento operativo pertenece a un **Manual**.
* Un avance histórico pertenece a la **Bitácora**.
* Una reflexión personal pertenece al **Diario del Arquitecto**.
* Un principio permanente pertenece a la **Constitución**.

La información deberá colocarse en su ubicación correspondiente.

---

# 6. Crear un Nuevo Documento

Antes de crear un nuevo documento deberá determinarse si realmente es necesario.

El colaborador deberá comprobar:

1. Si el conocimiento ya existe.
2. En qué documento se encuentra.
3. Si debe actualizarse un documento existente.
4. Si la información pertenece a una nueva categoría.
5. Si existe riesgo de duplicar información.

La creación de un nuevo documento deberá realizarse únicamente cuando aporte valor real al proyecto.

---

# 7. Estructura Oficial de los Documentos

Todo documento oficial deberá utilizar una estructura coherente con su categoría.

Cuando corresponda, deberá incluir:

* Código.
* Nombre.
* Versión.
* Estado.
* Clasificación.
* Ubicación.
* Fecha de actualización.
* Propósito.
* Contenido principal.
* Historial de revisiones.

La estructura podrá adaptarse según la naturaleza del documento, pero deberá conservar la claridad y trazabilidad necesarias.

---

# 8. Versionado

Los documentos oficiales deberán mantener un sistema de versiones.

El formato utilizado será:

```text
MAJOR.MINOR.PATCH
```

Por ejemplo:

```text
1.0.0
```

Las versiones deberán utilizarse de forma coherente.

### Versión MAJOR

Se utilizará cuando exista un cambio importante que altere significativamente el propósito o contenido fundamental del documento.

Ejemplo:

```text
1.0.0 → 2.0.0
```

### Versión MINOR

Se utilizará cuando se agregue contenido importante sin alterar la naturaleza principal del documento.

Ejemplo:

```text
1.0.0 → 1.1.0
```

### Versión PATCH

Se utilizará para correcciones menores, ortográficas, de formato o ajustes que no cambien el significado del documento.

Ejemplo:

```text
1.0.0 → 1.0.1
```

---

# 9. Estados de los Documentos

Los documentos deberán indicar claramente su estado.

Los estados principales podrán ser:

### En desarrollo

El documento está siendo construido y todavía no representa una versión oficial.

### En revisión

El documento está terminado en contenido y se encuentra pendiente de revisión.

### Aprobado

El contenido ha sido revisado y autorizado.

### Oficial

El documento forma parte de la Documentación Oficial vigente.

### Obsoleto

El documento ha sido reemplazado por una versión posterior o ha dejado de representar la realidad actual del proyecto.

### Archivado

El documento se conserva como referencia histórica, pero ya no forma parte del trabajo operativo actual.

---

# 10. Actualización de Documentos

Cuando un cambio afecte el contenido de un documento existente, deberá evaluarse si es necesario actualizarlo.

La actualización deberá incluir, cuando corresponda:

* modificación del contenido;
* incremento de versión;
* actualización de fecha;
* actualización del estado;
* registro en el historial de revisiones.

No deberá modificarse silenciosamente un documento oficial cuando el cambio tenga importancia significativa.

La trazabilidad deberá mantenerse.

---

# 11. Cambios que Requieren Mayor Revisión

Algunos cambios deberán recibir especial atención.

Entre ellos:

* cambios en la arquitectura;
* cambios en principios fundamentales;
* modificaciones de decisiones arquitectónicas;
* cambios en responsabilidades de módulos;
* incorporación de nuevos componentes estructurales;
* eliminación de componentes importantes;
* modificaciones que afecten múltiples documentos.

Cuando un cambio afecte la arquitectura, deberá revisarse si requiere un nuevo ADR o la actualización de uno existente.

---

# 12. Consistencia entre Documentos

La documentación deberá mantenerse coherente internamente.

Por ejemplo, si un nuevo documento modifica la estructura de un componente, deberá revisarse si esa estructura también aparece representada en:

* PROY-002;
* ADR relacionados;
* Planos;
* Diagramas;
* Manuales.

La existencia de información contradictoria deberá considerarse una inconsistencia documental.

Cuando se detecte una inconsistencia, deberá corregirse la documentación correspondiente.

---

# 13. Evitar la Duplicación

La misma información no deberá mantenerse repetida innecesariamente en varios documentos.

Cuando un concepto tenga una fuente principal, los demás documentos deberán referenciarlo o explicarlo desde su propio contexto sin duplicar completamente su contenido.

Por ejemplo:

Un ADR puede explicar por qué se decidió utilizar una arquitectura determinada.

Un Plano puede representar cómo esa decisión afecta la estructura.

Un Manual puede explicar cómo trabajar siguiendo esa decisión.

Cada documento deberá aportar su propia perspectiva.

---

# 14. Documentación y Código

La documentación y el código deberán permanecer alineados.

Cuando una modificación de código cambie significativamente el comportamiento, estructura o funcionamiento documentado, deberá revisarse la documentación relacionada.

De igual forma, una modificación arquitectónica documentada deberá reflejarse posteriormente en la implementación correspondiente cuando llegue la etapa de desarrollo.

La relación deberá mantenerse:

```text
Arquitectura
     ↓
Documentación
     ↓
Implementación
     ↓
Pruebas
     ↓
Actualización documental
```

La documentación no deberá describir una realidad que el sistema ya abandonó.

El código tampoco deberá implementar una arquitectura que la documentación oficial contradiga.

---

# 15. Revisión Documental

Antes de considerar terminado un documento importante, deberá revisarse:

* Claridad.
* Coherencia.
* Ortografía.
* Organización.
* Consistencia con la Constitución.
* Consistencia con la Arquitectura.
* Consistencia con los ADR.
* Consistencia con Planos y Diagramas relacionados.
* Ausencia de contradicciones.
* Correcta ubicación dentro de la documentación.

Los documentos que afecten decisiones importantes deberán pasar por el proceso de revisión correspondiente.

---

# 16. Documentación Generada con Inteligencia Artificial

Las inteligencias artificiales podrán participar en la creación y revisión de documentación.

Sin embargo, ningún contenido generado automáticamente deberá considerarse oficial únicamente por haber sido generado por una IA.

La documentación deberá:

1. Ser generada o propuesta.
2. Ser revisada.
3. Ser contrastada con la documentación existente.
4. Ser corregida cuando sea necesario.
5. Ser aprobada cuando corresponda.
6. Ser incorporada a la Documentación Oficial.

La IA podrá ayudar a construir la documentación.

La responsabilidad sobre su integración al proyecto deberá mantenerse dentro del proceso establecido.

---

# 17. Relación entre Conversaciones y Documentación

Las conversaciones de trabajo cumplen una función temporal.

Sirven para:

* explorar ideas;
* analizar problemas;
* discutir alternativas;
* redactar documentos;
* revisar propuestas;
* tomar decisiones.

Sin embargo, una conversación no sustituye la Documentación Oficial.

Cuando una decisión importante haya sido tomada, deberá trasladarse al documento correspondiente.

La conversación puede terminar.

El conocimiento documentado permanece.

---

# 18. Finalización de un Documento

Un documento se considerará terminado cuando:

* Su contenido esté completo.
* Su propósito sea claro.
* Su estructura sea correcta.
* Haya sido revisado.
* Sea coherente con el resto de la documentación.
* Tenga versión y estado definidos.
* Se encuentre colocado en su ubicación correspondiente.

Cuando corresponda, deberá registrarse su aprobación.

---

# 19. Regla de Oro

Toda persona o inteligencia artificial que trabaje con la documentación de JARVIS AI deberá recordar:

> **La documentación no existe para llenar carpetas. Existe para conservar conocimiento.**

Un documento innecesario añade ruido.

Un documento incompleto genera incertidumbre.

Un documento desactualizado puede generar decisiones incorrectas.

Un documento claro permite que el proyecto continúe avanzando incluso cuando cambien las personas, las herramientas o las inteligencias artificiales que participan en su construcción.

---

# 20. Principio Final

JARVIS AI deberá permanecer comprensible para su propio futuro.

Cada documento deberá contribuir a que una persona o inteligencia artificial que llegue al proyecto años después pueda comprender:

* qué es JARVIS AI;
* por qué fue construido;
* cómo está organizado;
* qué decisiones se tomaron;
* cómo ha evolucionado;
* cómo debe continuar construyéndose.

La documentación es la memoria permanente del proyecto.

Por ello:

> **Construir JARVIS AI también significa documentar JARVIS AI.**

---

# Historial de Revisiones

| Versión | Fecha      | Autor                 | Descripción                                                         |
| ------- | ---------- | --------------------- | ------------------------------------------------------------------- |
| 1.0.0   | Julio 2026 | Héctor Gómez Carranza | Primera versión oficial del Manual de Trabajo con la Documentación. |

---

**Fin del documento**

**MANUAL-002 — Manual de Trabajo con la Documentación**
