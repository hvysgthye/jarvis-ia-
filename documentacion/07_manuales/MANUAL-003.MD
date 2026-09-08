# MANUAL-003 — Manual de Gobernanza y Toma de Decisiones de JARVIS AI

**Código:** MANUAL-003
**Nombre:** Manual de Gobernanza y Toma de Decisiones
**Versión:** 1.0.0
**Estado:** Oficial
**Clasificación:** Manual Operativo
**Ubicación:** `Documentación/07_Manuales/`
**Última actualización:** Julio 2026
**Relacionado con:** `CONST-001`, `PROY-002`, `ADR-001` a `ADR-020`

---

> *"Un proyecto que sabe construir puede crecer. Un proyecto que sabe decidir puede perdurar."*

---

# 1. Propósito

Este manual establece cómo se toman, revisan, documentan y aprueban las decisiones importantes dentro de JARVIS AI.

Su objetivo es garantizar que el proyecto pueda evolucionar de manera ordenada sin perder:

* su identidad;
* sus principios;
* su arquitectura;
* su trazabilidad;
* su calidad;
* su coherencia a largo plazo.

Este documento define el proceso operativo de gobernanza.

No sustituye a `CONST-001 — Constitución del Proyecto`.

La Constitución establece los principios permanentes.

Este manual establece cómo se aplican esos principios en la práctica.

---

# 2. Principios de Gobernanza

Toda decisión deberá respetar los siguientes principios:

1. **La Constitución prevalece sobre las decisiones técnicas.**
2. **La documentación oficial representa la fuente única de verdad.**
3. **Las decisiones importantes deben quedar registradas.**
4. **Los cambios arquitectónicos requieren revisión.**
5. **El proyecto debe mantener trazabilidad.**
6. **La calidad tiene prioridad sobre la velocidad.**
7. **Las decisiones deben considerar el largo plazo.**
8. **Las modificaciones deben realizarse de manera controlada.**

La gobernanza existe para proteger la evolución del proyecto, no para dificultarla innecesariamente.

---

# 3. Jerarquía de la Documentación

La documentación oficial de JARVIS AI se interpreta siguiendo el siguiente orden de autoridad:

```text
                 CONST-001
          Constitución del Proyecto
                       │
                       ▼
                     ADR
       Decisiones Arquitectónicas Registradas
                       │
                       ▼
                   PROY-XXX
          Documentos de Proyecto
                       │
                       ▼
                  PLANOS
         Arquitectura y organización
                       │
                       ▼
                 DIAGRAMAS
       Representaciones visuales
                       │
                       ▼
                  MANUALES
       Procedimientos operativos
                       │
                       ▼
          ESPECIFICACIONES TÉCNICAS
                       │
                       ▼
                     CÓDIGO
```

Esta jerarquía establece que los niveles inferiores deberán respetar las decisiones establecidas por los niveles superiores.

El código nunca podrá contradecir una decisión arquitectónica aprobada.

Si el código necesita cambiar para adaptarse a una decisión superior, deberá modificarse el código.

Si una decisión superior necesita cambiar, deberá seguirse el proceso correspondiente de revisión y aprobación.

---

# 4. Tipos de Decisiones

No todas las decisiones requieren el mismo nivel de formalidad.

## 4.1 Decisiones menores

Son decisiones que no afectan significativamente la arquitectura ni la identidad del proyecto.

Ejemplos:

* organización interna de un archivo;
* nombres secundarios;
* ajustes de formato;
* pequeñas mejoras de documentación.

Estas decisiones pueden tomarse directamente por el responsable de la tarea.

---

## 4.2 Decisiones técnicas

Son decisiones relacionadas con la implementación del sistema.

Ejemplos:

* elección de una biblioteca;
* estructura interna de un módulo;
* configuración de una herramienta;
* estrategia de pruebas.

Deberán documentarse cuando tengan consecuencias relevantes o permanentes.

---

## 4.3 Decisiones arquitectónicas

Son decisiones que afectan la estructura general del sistema.

Ejemplos:

* modificar el Core;
* cambiar la relación entre módulos;
* incorporar una nueva capa arquitectónica;
* modificar el Gateway;
* cambiar el sistema de memoria;
* alterar la estrategia de integración de IA.

Estas decisiones deberán registrarse mediante un ADR.

---

## 4.4 Decisiones constitucionales

Son aquellas que afectan directamente los principios fundamentales del proyecto.

Estas decisiones requieren un proceso excepcional de reforma constitucional de acuerdo con `CONST-001`.

---

# 5. Cuándo Crear un ADR

Deberá crearse un ADR cuando una decisión:

* tenga impacto arquitectónico;
* afecte a varios módulos;
* sea difícil de revertir;
* pueda influir en el futuro del proyecto;
* establezca una regla permanente;
* modifique una decisión anterior;
* introduzca una dependencia importante;
* cambie la forma en que los componentes se relacionan;
* tenga consecuencias significativas para la evolución del sistema.

La pregunta principal será:

> **¿Si dentro de cinco años alguien pregunta por qué construimos JARVIS de esta manera, necesitará una explicación?**

Si la respuesta es sí, probablemente la decisión deberá registrarse.

---

# 6. Estructura de un ADR

Todo ADR oficial deberá contener como mínimo:

```text
ADR-XXX

Título

Estado

Fecha

Problema

Contexto

Decisión

Motivo de la decisión

Alternativas consideradas

Consecuencias

Relaciones con otros documentos

Historial de revisiones
```

Los ADR deberán ser claros y comprensibles incluso para alguien que no haya participado en las conversaciones originales.

---

# 7. Estados de una Decisión

Un ADR podrá encontrarse en los siguientes estados:

### Propuesta

La decisión está siendo analizada.

Todavía no forma parte oficial del proyecto.

### En revisión

La propuesta está siendo evaluada por el Consejo de Arquitectura.

### Aprobado

La decisión ha sido aceptada y forma parte de la arquitectura oficial.

### Rechazado

La propuesta no ha sido aceptada.

### Reemplazado

La decisión fue válida anteriormente, pero ha sido sustituida por otra.

### Obsoleto

La decisión dejó de ser aplicable debido a cambios en el proyecto.

---

# 8. Consejo de Arquitectura y Revisión Técnica

El **Consejo de Arquitectura y Revisión Técnica de JARVIS AI** constituye la instancia encargada de proteger la coherencia arquitectónica del proyecto.

Su función consiste en revisar decisiones importantes antes de que se integren oficialmente.

El Consejo podrá:

* revisar ADR;
* aprobar decisiones arquitectónicas;
* rechazar propuestas;
* detectar contradicciones;
* revisar documentos;
* analizar cambios arquitectónicos;
* validar planos;
* revisar diagramas;
* evaluar modificaciones importantes;
* proteger la filosofía del proyecto.

El Consejo no sustituye al creador del proyecto.

Su función es actuar como mecanismo de revisión y protección de la arquitectura.

---

# 9. Flujo Oficial de una Decisión Arquitectónica

El proceso será:

```text
Necesidad o problema
        │
        ▼
Análisis
        │
        ▼
Propuesta de solución
        │
        ▼
Evaluación de alternativas
        │
        ▼
Creación del ADR
        │
        ▼
Revisión por el Consejo
        │
        ├───────────────┐
        │               │
        ▼               ▼
    Rechazado       Aprobado
                        │
                        ▼
              Registro oficial
                        │
                        ▼
              Actualización de
              documentación
                        │
                        ▼
                Implementación
                        │
                        ▼
                 Verificación
```

Una decisión arquitectónica no se considerará oficialmente adoptada hasta que haya sido aprobada y registrada.

---

# 10. Modificación de una Decisión Existente

Cuando una nueva decisión contradiga o modifique un ADR anterior, no deberá eliminarse el ADR original.

Se deberá crear un nuevo ADR.

El nuevo documento deberá indicar claramente:

* qué decisión anterior modifica;
* por qué debe modificarse;
* qué cambia;
* qué consecuencias produce.

El ADR anterior conservará su historial y cambiará su estado a:

**Reemplazado**

De esta forma, la historia arquitectónica permanecerá completa.

---

# 11. Resolución de Conflictos Documentales

Cuando dos documentos presenten información contradictoria, deberá aplicarse la jerarquía documental definida en este manual.

El documento de mayor autoridad prevalecerá temporalmente.

Sin embargo, la contradicción deberá corregirse.

El proceso será:

```text
Detectar contradicción
        │
        ▼
Identificar documentos involucrados
        │
        ▼
Determinar jerarquía
        │
        ▼
Identificar fuente válida
        │
        ▼
Corregir documento inferior
        │
        ▼
Registrar cambio si es necesario
        │
        ▼
Verificar coherencia
```

Si el conflicto no puede resolverse mediante la jerarquía documental, deberá ser revisado por el Consejo de Arquitectura.

---

# 12. Revisión de Cambios

Antes de integrar un cambio importante deberán analizarse:

* impacto arquitectónico;
* impacto sobre otros módulos;
* impacto sobre documentación;
* compatibilidad con ADR existentes;
* compatibilidad con la Constitución;
* posibles consecuencias futuras;
* posibilidad de revertir el cambio.

Un cambio no deberá evaluarse únicamente por si funciona.

También deberá evaluarse por cómo afecta al sistema completo.

---

# 13. Trazabilidad

Toda decisión importante deberá poder rastrearse.

La trazabilidad ideal seguirá este recorrido:

```text
Problema
   ↓
Decisión
   ↓
ADR
   ↓
Plano
   ↓
Diagrama
   ↓
Manual
   ↓
Especificación
   ↓
Código
   ↓
Pruebas
```

No todos los cambios requerirán recorrer todos los niveles.

Sin embargo, cuando exista una relación directa, deberá mantenerse documentada.

---

# 14. Gobernanza entre Humanos e Inteligencias Artificiales

JARVIS AI podrá ser desarrollado mediante colaboración entre:

* Héctor;
* ChatGPT;
* Claude;
* Gemini;
* Antigravity;
* Antigravity IDE;
* futuras inteligencias artificiales o herramientas autorizadas.

Estas herramientas podrán participar en:

* análisis;
* investigación;
* generación de documentación;
* revisión;
* programación;
* pruebas;
* propuestas arquitectónicas.

Sin embargo, la participación de una inteligencia artificial no convierte automáticamente una propuesta en una decisión oficial.

Toda decisión deberá pasar por el proceso de gobernanza correspondiente.

Las inteligencias artificiales podrán proponer.

El proyecto deberá revisar.

El Consejo deberá validar cuando corresponda.

La documentación oficial deberá registrar.

---

# 15. Regla de No Dependencia de Conversaciones

Las conversaciones utilizadas durante el desarrollo son herramientas temporales de trabajo.

No constituyen la fuente oficial de autoridad del proyecto.

Una decisión que únicamente exista dentro de una conversación no deberá considerarse plenamente integrada al conocimiento oficial de JARVIS AI.

Cuando una decisión sea importante, deberá trasladarse a su documento correspondiente.

Esta regla garantiza que el proyecto pueda continuar aunque:

* cambie de conversación;
* cambie de inteligencia artificial;
* cambie de herramienta;
* se pierda el historial de un chat;
* se incorpore un nuevo colaborador.

El conocimiento debe pertenecer al proyecto.

No a una conversación.

---

# 16. Regla de Integración

Ninguna decisión importante deberá considerarse completamente integrada hasta que:

1. haya sido tomada;
2. haya sido revisada cuando corresponda;
3. haya sido documentada;
4. haya sido aprobada cuando sea necesario;
5. los documentos afectados hayan sido actualizados;
6. el código o arquitectura correspondiente haya sido alineado;
7. se haya verificado la coherencia final.

---

# 17. Regla de Construcción

JARVIS AI seguirá construyéndose de manera incremental.

La gobernanza deberá respetar la filosofía establecida en los ADR correspondientes:

> **No se comenzará una nueva construcción importante hasta que la anterior haya sido suficientemente terminada, documentada y validada.**

El objetivo no será avanzar rápidamente.

El objetivo será avanzar correctamente.

---

# 18. Registro de Decisiones

Los ADR oficiales deberán conservarse en:

```text
Documentación/
└── 02_ADR/
```

El índice de ADR deberá proporcionar una visión general de las decisiones registradas.

Cada ADR deberá conservarse como un documento independiente.

La numeración deberá mantenerse consecutiva.

Los ADR reemplazados u obsoletos no deberán eliminarse.

Su historial forma parte de la memoria arquitectónica del proyecto.

---

# 19. Auditoría de Gobernanza

Periódicamente deberá revisarse que:

* los ADR sigan siendo coherentes;
* la documentación refleje las decisiones vigentes;
* no existan contradicciones;
* los documentos importantes tengan versión;
* los cambios relevantes estén registrados;
* los planos correspondan con la arquitectura actual;
* los diagramas representen correctamente el sistema;
* los manuales coincidan con los procesos reales.

La auditoría no tiene como objetivo buscar culpables.

Su objetivo es detectar desviaciones antes de que se conviertan en problemas mayores.

---

# 20. Regla Fundamental de Gobernanza

La gobernanza de JARVIS AI puede resumirse en una única regla:

> **Toda decisión importante debe poder ser comprendida, justificada, rastreada y revisada.**

Si una decisión no puede explicarse, deberá analizarse.

Si no puede justificarse, deberá reconsiderarse.

Si no puede rastrearse, deberá documentarse.

Si contradice la identidad del proyecto, deberá rechazarse o iniciar el proceso formal correspondiente.

---

# 21. Relación con Otros Documentos

Este manual deberá interpretarse conjuntamente con:

* `CONST-001 — Constitución del Proyecto`
* `PROY-001 — Contexto del Proyecto`
* `PROY-002 — Arquitectura General de JARVIS AI`
* `02_ADR/ — Architecture Decision Records`
* `05_Planos/ — Planos Arquitectónicos`
* `06_Diagramas/ — Diagramas del Sistema`

La Constitución define **los principios**.

Los ADR registran **las decisiones**.

Los Planos representan **la estructura**.

Los Diagramas representan **las relaciones y comportamientos visuales**.

Los Manuales explican **cómo operar y mantener el proyecto**.

---

# 22. Declaración Final

JARVIS AI no será construido únicamente mediante código.

Será construido mediante decisiones.

Cada decisión importante representa una pieza de la historia del proyecto.

La gobernanza existe para garantizar que esas piezas formen una construcción coherente.

El objetivo no consiste en crear burocracia.

Consiste en evitar que el proyecto pierda el rumbo.

Mientras JARVIS AI continúe creciendo, deberán existir mecanismos capaces de responder tres preguntas fundamentales:

> **¿Qué decidimos?**

> **¿Por qué lo decidimos?**

> **¿Quién verificó que la decisión sigue siendo correcta?**

Si el proyecto puede responder esas preguntas, podrá evolucionar sin depender de la memoria de una sola persona, de una sola conversación o de una sola inteligencia artificial.

La arquitectura podrá cambiar.

La tecnología podrá cambiar.

Las herramientas podrán cambiar.

Pero la capacidad de tomar decisiones conscientes, documentadas y trazables permitirá que JARVIS AI continúe creciendo con dirección.

---

# Historial de Revisiones

| Versión | Fecha      | Autor                 | Descripción                                                                         |
| ------- | ---------- | --------------------- | ----------------------------------------------------------------------------------- |
| 1.0.0   | Julio 2026 | Héctor Gómez Carranza | Primera versión oficial del Manual de Gobernanza y Toma de Decisiones de JARVIS AI. |

---

**Fin del documento**

**MANUAL-003 — Manual de Gobernanza y Toma de Decisiones de JARVIS AI**
