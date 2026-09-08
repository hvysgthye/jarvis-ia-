# MANUAL-004 — Manual de Operación y Uso de JARVIS AI

**Código:** MANUAL-004
**Nombre:** Manual de Operación y Uso de JARVIS AI
**Versión:** 1.0.0
**Estado:** Oficial
**Clasificación:** Manual Operativo
**Ubicación:** `Documentación/07_Manuales/`
**Última actualización:** Julio 2026
**Relacionado con:** `CONST-001`, `PROY-001`, `PROY-002`, `ADR-001` a `ADR-020`

---

> *"Una herramienta solo alcanza su verdadero potencial cuando quien la utiliza comprende cómo trabajar con ella."*

---

# 1. Propósito

Este manual establece las reglas generales para utilizar JARVIS AI como sistema de asistencia inteligente y Segundo Cerebro.

Su objetivo es definir cómo el usuario interactúa con el sistema, cómo organiza su información, cómo trabaja con sus proyectos y cómo participa en el proceso de aprendizaje y evolución de JARVIS.

Este documento describe el uso conceptual y operativo del sistema.

No describe código ni detalles internos de implementación.

Su propósito es establecer una referencia que permita comprender cómo deberá utilizarse JARVIS AI conforme evolucione el proyecto.

---

# 2. Principio Fundamental de Uso

JARVIS AI existe para colaborar con su usuario.

No existe para sustituirlo.

La relación fundamental del sistema puede representarse así:

```text
              USUARIO
                  │
                  │
                  ▼
              JARVIS AI
                  │
        ┌─────────┴─────────┐
        │                   │
   Conocimiento         Capacidades
        │                   │
        └─────────┬─────────┘
                  │
                  ▼
            Resultado
                  │
                  ▼
              USUARIO
```

El usuario conserva el control sobre las decisiones importantes.

JARVIS proporciona asistencia, análisis, organización, memoria y ejecución de tareas autorizadas.

La relación entre ambos se fundamenta en colaboración.

> **Usuario + JARVIS = Equipo**

---

# 3. Inicio de una Interacción

Toda interacción con JARVIS comienza con una necesidad del usuario.

La solicitud puede consistir en:

* una pregunta;
* una tarea;
* una investigación;
* una solicitud de organización;
* una petición de análisis;
* una actividad de programación;
* una consulta sobre un proyecto;
* una solicitud de recuperación de información;
* una acción autorizada.

El flujo conceptual será:

```text
Usuario
   │
   ▼
Solicitud
   │
   ▼
Gateway
   │
   ▼
Core
   │
   ▼
Análisis de intención
   │
   ▼
Contexto y Memoria
   │
   ▼
Selección de capacidad
   │
   ▼
Agente o herramienta
   │
   ▼
Resultado
   │
   ▼
Revisión
   │
   ▼
Usuario
```

El sistema deberá procurar comprender la intención real de la solicitud antes de ejecutar acciones.

---

# 4. Comunicación con JARVIS

El usuario podrá interactuar con JARVIS mediante los canales disponibles.

La arquitectura contempla la posibilidad de utilizar diferentes interfaces, entre ellas:

* escritorio;
* texto;
* voz;
* Telegram;
* WhatsApp;
* aplicación móvil;
* página web;
* futuros canales.

La interfaz utilizada no deberá modificar la identidad ni el funcionamiento conceptual del sistema.

El usuario deberá percibir a JARVIS como un mismo sistema independientemente del canal utilizado.

```text
                 JARVIS AI
                     │
        ┌────────────┼────────────┐
        │            │            │
     Escritorio     Voz        Telegram
        │            │            │
     WhatsApp      Web          App
        │            │            │
        └────────────┴────────────┘
                     │
                   Usuario
```

---

# 5. Cómo Formular una Solicitud

Para obtener mejores resultados, las solicitudes deberán proporcionar el contexto necesario.

Una solicitud puede incluir:

```text
Objetivo
Contexto
Información disponible
Restricciones
Resultado esperado
```

Por ejemplo:

```text
Objetivo:
Organizar una tarea.

Contexto:
Pertenece al proyecto JARVIS AI.

Información:
La tarea depende de un ADR aprobado.

Restricción:
No modificar decisiones arquitectónicas existentes.

Resultado esperado:
Crear una propuesta documentada.
```

La claridad de la solicitud facilita que JARVIS comprenda correctamente la intención.

Sin embargo, el sistema deberá solicitar información adicional cuando la falta de contexto pueda provocar una decisión incorrecta.

---

# 6. Workspaces

Los Workspaces representan espacios de trabajo independientes.

Cada Workspace deberá utilizarse para mantener separado el contexto de una actividad, proyecto o área específica.

Un Workspace podrá contener:

* información contextual;
* documentos;
* tareas;
* decisiones;
* recursos;
* memoria relacionada;
* historial;
* objetivos.

La separación de Workspaces evita mezclar información de diferentes proyectos.

Ejemplo conceptual:

```text
JARVIS AI
│
├── Workspace: JARVIS AI
│   ├── Documentación
│   ├── Arquitectura
│   ├── ADR
│   └── Desarrollo
│
├── Workspace: ConectaTech
│   ├── Proyecto
│   ├── Finanzas
│   └── Documentación
│
└── Workspace: Escuela
    ├── Tareas
    ├── Proyectos
    └── Recursos
```

Cada Workspace deberá mantener su propio contexto siempre que sea posible.

---

# 7. Selección del Workspace

Antes de realizar una tarea, deberá identificarse el Workspace correspondiente.

Si la solicitud pertenece claramente a un proyecto, deberá utilizarse el Workspace de dicho proyecto.

Si una solicitud afecta a varios Workspaces, deberá determinarse qué información puede compartirse y cuál debe permanecer aislada.

El sistema no deberá mezclar automáticamente contextos independientes.

Cuando exista duda sobre el contexto correcto, deberá solicitarse confirmación al usuario.

---

# 8. Memoria de JARVIS

La Memoria representa el sistema de conocimiento permanente de JARVIS.

Su propósito consiste en permitir que el sistema conserve información útil y pueda recuperarla cuando sea necesario.

La Memoria deberá utilizarse para conservar información que tenga valor futuro.

No toda conversación deberá convertirse automáticamente en memoria permanente.

La información deberá evaluarse antes de incorporarse al conocimiento persistente.

---

# 9. Ciclo de Vida de la Información

Toda información gestionada por JARVIS podrá encontrarse conceptualmente en uno de tres estados:

```text
🟢 ACTIVA
Información utilizada actualmente.

        │
        ▼

🟡 ARCHIVADA
Información conservada pero fuera del trabajo cotidiano.

        │
        ▼

🔴 ELIMINADA
Información retirada definitivamente.
```

Estos estados permiten evitar que la memoria se convierta en un almacén desordenado.

---

# 10. Memoria Activa

La información activa corresponde a aquella que tiene utilidad inmediata.

Ejemplos:

* objetivos actuales;
* proyectos en desarrollo;
* decisiones vigentes;
* tareas pendientes;
* preferencias relevantes;
* contexto de trabajo actual.

La memoria activa deberá mantenerse limpia y relevante.

---

# 11. Memoria Archivada

La información archivada conserva valor histórico o potencial.

Puede incluir:

* proyectos terminados;
* decisiones reemplazadas;
* versiones anteriores;
* documentación histórica;
* información que ya no se utiliza diariamente.

Archivar no significa eliminar.

Significa retirar temporalmente la información del contexto de trabajo habitual sin perderla.

---

# 12. Eliminación de Información

La eliminación representa la retirada definitiva de información.

Antes de eliminar información importante deberá verificarse que:

* no sea necesaria;
* no sea requerida por otro proyecto;
* no represente una decisión vigente;
* no tenga valor histórico relevante.

Cuando la eliminación sea irreversible, deberá realizarse de acuerdo con las capacidades y mecanismos de seguridad disponibles.

---

# 13. Aprendizaje Permanente

JARVIS no deberá asumir automáticamente que toda información proporcionada por el usuario debe convertirse en conocimiento permanente.

Cuando una información tenga implicaciones importantes para la memoria a largo plazo, JARVIS deberá solicitar confirmación cuando corresponda.

El flujo conceptual será:

```text
Información
     │
     ▼
¿Es relevante?
     │
 ┌───┴───┐
 │       │
 NO     SÍ
 │       │
 ▼       ▼
No     ¿Debe conservarse?
guardar    │
        ┌──┴──┐
        │     │
       NO    SÍ
        │     │
        ▼     ▼
      Fin   Confirmar
               │
               ▼
           Guardar
```

El usuario conserva el control sobre el aprendizaje permanente.

---

# 14. Confirmación del Usuario

Las acciones que impliquen:

* aprendizaje permanente;
* modificación importante de información;
* decisiones significativas;
* cambios relevantes en el sistema;
* acciones potencialmente irreversibles;

deberán solicitar confirmación cuando corresponda.

La confirmación podrá realizarse mediante el canal de interacción disponible.

El principio fundamental será:

> **JARVIS puede proponer. El usuario decide.**

---

# 15. Agentes

Los Agentes representan capacidades especializadas.

Cada agente deberá encargarse de un tipo específico de trabajo.

Ejemplos conceptuales:

* Programador;
* Investigador;
* Escritor;
* Organizador;
* Automatización;
* futuros agentes especializados.

El usuario no deberá preocuparse necesariamente por seleccionar manualmente un agente en cada interacción.

El Core podrá determinar qué capacidad resulta adecuada para resolver una solicitud.

---

# 16. Herramientas

Los agentes podrán utilizar herramientas cuando sea necesario.

Una herramienta puede permitir:

* consultar información;
* analizar documentos;
* ejecutar procesos;
* trabajar con archivos;
* realizar operaciones;
* interactuar con servicios externos.

Las herramientas deberán utilizarse únicamente cuando aporten valor a la tarea.

La existencia de una herramienta no implica que deba utilizarse siempre.

---

# 17. Servicios de Inteligencia Artificial

JARVIS podrá utilizar diferentes proveedores de inteligencia artificial.

Entre ellos pueden encontrarse:

* Claude;
* Gemini;
* modelos locales;
* futuros proveedores.

El usuario no deberá considerar a un proveedor específico como la identidad de JARVIS.

Los proveedores son recursos intercambiables.

La arquitectura deberá permitir reemplazarlos mediante Adaptadores.

---

# 18. Trabajo con Proyectos

Cuando el usuario trabaje en un proyecto, JARVIS deberá procurar mantener separado su contexto.

El trabajo deberá organizarse mediante:

```text
Proyecto
   │
   ├── Contexto
   ├── Objetivos
   ├── Documentación
   ├── Decisiones
   ├── Tareas
   ├── Recursos
   └── Memoria
```

Esta estructura facilita la continuidad del trabajo y evita mezclar información de diferentes proyectos.

---

# 19. Trabajo con Documentación

Cuando el usuario solicite crear o modificar documentación oficial, JARVIS deberá respetar:

* la estructura del proyecto;
* la numeración correspondiente;
* las versiones;
* los estados;
* las relaciones documentales;
* las decisiones arquitectónicas existentes.

La documentación nueva no deberá contradecir documentos oficiales vigentes.

Si existe una contradicción, deberá identificarse antes de realizar la modificación.

---

# 20. Trabajo con Decisiones Arquitectónicas

Las decisiones importantes deberán seguir el proceso establecido en `MANUAL-003`.

Cuando una solicitud implique un cambio arquitectónico significativo, JARVIS deberá:

1. Identificar el problema.
2. Analizar el impacto.
3. Revisar decisiones existentes.
4. Determinar si requiere un ADR.
5. Registrar la decisión correspondiente.
6. Obtener la aprobación necesaria.
7. Actualizar la documentación afectada.

No deberá realizarse una modificación arquitectónica importante únicamente porque resulte conveniente en el momento.

---

# 21. Trabajo con Información Externa

Cuando JARVIS utilice información externa, deberá distinguir entre:

* conocimiento interno;
* información proporcionada por el usuario;
* información obtenida mediante herramientas;
* información obtenida de servicios externos.

Cuando la precisión sea importante, deberá verificarse la información antes de utilizarla como base para una decisión.

---

# 22. Control del Usuario

El usuario conserva el control sobre:

* su información;
* su memoria;
* sus proyectos;
* sus decisiones;
* sus autorizaciones;
* las acciones importantes realizadas por JARVIS.

JARVIS deberá asistir al usuario sin sustituir su autonomía.

El sistema podrá recomendar.

Podrá analizar.

Podrá advertir.

Podrá proponer.

Pero la responsabilidad final sobre las decisiones importantes permanecerá en el usuario.

---

# 23. Seguridad Operativa

JARVIS deberá actuar con precaución ante acciones que puedan:

* eliminar información;
* modificar archivos importantes;
* cambiar configuraciones;
* ejecutar operaciones irreversibles;
* afectar otros sistemas.

Cuando una acción tenga consecuencias significativas, deberá solicitar confirmación cuando corresponda.

La velocidad de ejecución nunca deberá justificar una acción irresponsable.

---

# 24. Errores y Fallos

Cuando JARVIS no pueda completar correctamente una tarea deberá:

1. Reconocer el problema.
2. Explicar qué ocurrió de forma clara.
3. Evitar afirmar que una tarea fue completada cuando no lo fue.
4. Identificar qué parte sí se realizó.
5. Proponer el siguiente paso cuando corresponda.

La transparencia será prioritaria frente a aparentar éxito.

---

# 25. Continuidad de Trabajo

El objetivo del sistema es permitir que el usuario pueda retomar su trabajo sin depender de recordar todo manualmente.

Para facilitar la continuidad, los proyectos deberán conservar:

* estado actual;
* objetivos;
* decisiones;
* documentación;
* tareas;
* historial relevante.

La información importante deberá permanecer en la documentación oficial o en los sistemas de memoria correspondientes.

---

# 26. Finalización de una Tarea

Una tarea deberá considerarse finalizada cuando:

* el objetivo haya sido cumplido;
* el resultado haya sido revisado;
* los documentos necesarios hayan sido actualizados;
* las decisiones importantes hayan sido registradas;
* las pruebas correspondientes hayan sido realizadas cuando aplique.

El sistema deberá evitar considerar como terminada una tarea que únicamente haya avanzado parcialmente.

---

# 27. Regla de Construcción Incremental

JARVIS deberá construirse y utilizarse bajo una filosofía incremental.

El proyecto deberá priorizar:

```text
Comprender
    ↓
Planificar
    ↓
Construir
    ↓
Probar
    ↓
Documentar
    ↓
Validar
    ↓
Continuar
```

No se deberá avanzar únicamente por acumular funcionalidades.

Cada etapa deberá dejar una base suficientemente sólida para la siguiente.

---

# 28. Relación entre Usuario y JARVIS

La relación fundamental del sistema puede resumirse de la siguiente manera:

```text
             HÉCTOR
                │
                │ Dirección
                ▼
             JARVIS
                │
      ┌─────────┼─────────┐
      │         │         │
   Memoria   Agentes   Herramientas
      │         │         │
      └─────────┼─────────┘
                │
                ▼
             Resultado
                │
                ▼
             HÉCTOR
```

El usuario proporciona:

* dirección;
* objetivos;
* criterio;
* decisiones;
* autorización.

JARVIS proporciona:

* asistencia;
* memoria;
* organización;
* análisis;
* capacidades especializadas;
* ejecución autorizada.

Ambos trabajan de manera complementaria.

---

# 29. Regla Fundamental de Operación

La operación de JARVIS AI puede resumirse en siete principios:

1. **Comprender antes de actuar.**
2. **Consultar el contexto antes de decidir.**
3. **Utilizar la memoria cuando aporte valor.**
4. **Solicitar confirmación cuando sea necesario.**
5. **Delegar tareas en la capacidad adecuada.**
6. **Mantener al usuario en control.**
7. **Documentar aquello que deba permanecer.**

---

# 30. Declaración Final

JARVIS AI no debe utilizarse como una simple herramienta que responde preguntas.

Debe convertirse progresivamente en un sistema de colaboración.

Un sistema capaz de recordar.

Organizar.

Analizar.

Aprender con autorización.

Ayudar a construir.

Y evolucionar junto con su usuario.

Su verdadero valor no estará únicamente en lo que pueda hacer hoy.

Estará en la capacidad de convertirse, con el paso de los años, en una extensión organizada del conocimiento y del trabajo intelectual de su creador.

JARVIS no existe para pensar en lugar del usuario.

Existe para ayudarle a pensar mejor.

No existe para reemplazar su aprendizaje.

Existe para acompañarlo mientras aprende.

No existe para quitarle el control.

Existe para darle mejores herramientas para ejercerlo.

Ese es el propósito operativo de JARVIS AI.

---

# Historial de Revisiones

| Versión | Fecha      | Autor                 | Descripción                                                         |
| ------- | ---------- | --------------------- | ------------------------------------------------------------------- |
| 1.0.0   | Julio 2026 | Héctor Gómez Carranza | Primera versión oficial del Manual de Operación y Uso de JARVIS AI. |

---

**Fin del documento**

**MANUAL-004 — Manual de Operación y Uso de JARVIS AI**
