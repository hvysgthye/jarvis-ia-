# PLANO-002 — Arquitectura de Capas de JARVIS AI

**Código:** PLANO-002
**Nombre:** Arquitectura de Capas de JARVIS AI
**Versión:** 1.0.0
**Estado:** En revisión por el Consejo de Arquitectura
**Clasificación:** Plano Arquitectónico
**Ubicación:** `Documentación/03_Arquitectura/Planos/`
**Última actualización:** Julio 2026

---

> *"Una casa puede tener muchas habitaciones, pero su estabilidad depende de que cada una esté construida en el lugar correcto y respete la estructura que la sostiene."*

---

# Índice

1. Propósito del plano
2. Concepto de arquitectura por capas
3. Vista general de las capas
4. Capa de Interfaz
5. Capa Gateway
6. Capa de Orquestación
7. Capa de Capacidades
8. Capa de Conocimiento
9. Capa de Infraestructura y Adaptación
10. Servicios Externos
11. Flujo entre capas
12. Reglas de comunicación
13. Dependencias permitidas
14. Dependencias prohibidas
15. Independencia y sustitución
16. Evolución de las capas
17. Relación con PLANO-001
18. Conclusión
19. Historial de revisiones

---

# 1. Propósito del Plano

PLANO-002 define la organización conceptual de JARVIS AI mediante capas arquitectónicas.

Mientras **PLANO-001** establece la distribución general de los grandes componentes del sistema, este plano describe cómo dichos componentes se organizan en niveles de responsabilidad.

El propósito de esta separación consiste en evitar que todos los componentes dependan directamente entre sí.

Cada capa deberá tener una responsabilidad clara y deberá comunicarse con las demás respetando los límites definidos por la arquitectura.

Este plano no define código, lenguajes de programación ni tecnologías específicas.

Su propósito es establecer una estructura conceptual que posteriormente pueda convertirse en una implementación técnica.

---

# 2. Concepto de Arquitectura por Capas

La arquitectura por capas permite dividir el sistema en niveles de responsabilidad.

Cada capa representa una función diferente dentro de JARVIS AI.

La idea fundamental es:

> **Las capas superiores solicitan capacidades. Las capas inferiores proporcionan servicios.**

Una capa no deberá asumir responsabilidades pertenecientes a otra.

La separación permite:

* reducir el acoplamiento;
* facilitar el mantenimiento;
* sustituir componentes;
* aislar tecnologías externas;
* mejorar la comprensión del sistema;
* permitir una evolución progresiva.

La arquitectura de capas no reemplaza la arquitectura general definida en PROY-002.

La complementa.

---

# 3. Vista General de las Capas

La organización conceptual de JARVIS AI será la siguiente:

```text
┌──────────────────────────────────────────────┐
│              CAPA DE INTERFAZ                │
│                                              │
│  Escritorio • Voz • Web • Móvil • Telegram  │
│  WhatsApp • Otros canales futuros            │
└──────────────────────┬───────────────────────┘
                       │
                       ▼
┌──────────────────────────────────────────────┐
│                CAPA GATEWAY                  │
│                                              │
│ Entrada única de comunicación                │
│ Normalización • Validación • Entrega         │
└──────────────────────┬───────────────────────┘
                       │
                       ▼
┌──────────────────────────────────────────────┐
│            CAPA DE ORQUESTACIÓN              │
│                                              │
│                    CORE                      │
│                                              │
│ Intención • Contexto • Router • Coordinación │
└───────────────┬──────────────┬───────────────┘
                │              │
                ▼              ▼
┌──────────────────────┐ ┌──────────────────────┐
│ CAPA DE CAPACIDADES  │ │ CAPA DE CONOCIMIENTO │
│                      │ │                      │
│ Agentes              │ │ Memoria              │
│ Workspaces           │ │ Historial            │
│ Herramientas         │ │ Preferencias         │
│ Automatizaciones     │ │ Biblioteca           │
└──────────────┬───────┘ └──────────┬───────────┘
               │                    │
               └──────────┬─────────┘
                          ▼
┌──────────────────────────────────────────────┐
│       CAPA DE INFRAESTRUCTURA Y ADAPTACIÓN   │
│                                              │
│ Adaptadores • Persistencia • Servicios       │
│ Integraciones • Recursos del sistema         │
└──────────────────────┬───────────────────────┘
                       │
                       ▼
┌──────────────────────────────────────────────┐
│              SERVICIOS EXTERNOS              │
│                                              │
│ IA • APIs • Internet • Plataformas externas  │
│ Proveedores • Servicios futuros              │
└──────────────────────────────────────────────┘
```

Esta estructura representa la organización conceptual de responsabilidades.

No representa todavía una estructura de carpetas ni una implementación concreta.

---

# 4. Capa de Interfaz

## Propósito

La Capa de Interfaz representa el punto visible mediante el cual el usuario interactúa con JARVIS AI.

Puede existir más de una interfaz.

Todas deberán proporcionar una experiencia de comunicación con el mismo sistema central.

## Ejemplos

* Interfaz de escritorio.
* Interfaz de voz.
* Aplicación móvil.
* Página web.
* Telegram.
* WhatsApp.
* Otros canales futuros.

## Responsabilidad

La interfaz deberá:

* recibir la interacción del usuario;
* presentar información;
* permitir comunicación con JARVIS;
* transmitir las solicitudes al Gateway.

## No responsabilidad

La interfaz no deberá:

* coordinar agentes;
* administrar la memoria central;
* tomar decisiones arquitectónicas;
* contener lógica principal del sistema.

La interfaz puede cambiar sin modificar la identidad de JARVIS AI.

---

# 5. Capa Gateway

## Propósito

El Gateway representa la frontera de entrada y salida del sistema.

Su función consiste en recibir las solicitudes provenientes de cualquier interfaz y entregarlas al sistema interno mediante un punto común.

## Responsabilidades

El Gateway deberá:

* recibir solicitudes;
* validar entradas;
* normalizar solicitudes;
* controlar la comunicación;
* entregar solicitudes al Core;
* recibir respuestas;
* devolver respuestas a la interfaz correspondiente.

## Principio fundamental

Todo canal externo deberá comunicarse con JARVIS mediante el Gateway.

```text
Interfaz
   │
   ▼
Gateway
   │
   ▼
Core
```

Esto evita que cada interfaz tenga una conexión independiente con los componentes internos.

## No responsabilidad

El Gateway no deberá:

* decidir qué agente utilizar;
* administrar la memoria;
* ejecutar tareas especializadas;
* comunicarse directamente con proveedores de IA para resolver solicitudes.

Su responsabilidad principal es comunicar.

---

# 6. Capa de Orquestación

La Capa de Orquestación contiene el **Core**.

Esta capa representa el centro de coordinación del sistema.

```text
                    CORE
                     │
        ┌────────────┼────────────┐
        │            │            │
        ▼            ▼            ▼
   Intención      Contexto      Router
        │            │            │
        └────────────┼────────────┘
                     │
                     ▼
                Coordinación
```

## Responsabilidad

El Core deberá:

* recibir solicitudes del Gateway;
* comprender la intención general;
* consultar el contexto necesario;
* coordinar capacidades;
* decidir qué componentes deben intervenir;
* controlar el flujo general;
* integrar los resultados;
* devolver una respuesta.

## Principio fundamental

El Core coordina.

No realiza directamente todas las tareas.

Por ejemplo:

```text
Usuario solicita investigación
          │
          ▼
        Core
          │
          ▼
    Agente investigador
          │
          ▼
      Herramientas
          │
          ▼
        Resultado
          │
          ▼
        Core
          │
          ▼
      Respuesta
```

El Core mantiene el orden del sistema sin convertirse en el responsable directo de cada actividad.

---

# 7. Capa de Capacidades

La Capa de Capacidades contiene los elementos que realizan trabajos especializados.

Incluye conceptualmente:

* Agentes.
* Workspaces.
* Herramientas.
* Automatizaciones.
* Capacidades futuras.

## Agentes

Los agentes representan trabajadores especializados.

Ejemplos conceptuales:

* Agente Programador.
* Agente Investigador.
* Agente Escritor.
* Agente Organizador.
* Agente de Automatización.

Cada agente deberá tener una responsabilidad definida.

## Workspaces

Los Workspaces representan espacios organizados de trabajo.

Cada uno podrá contener:

* contexto;
* documentos;
* tareas;
* decisiones;
* información relacionada;
* memoria asociada.

## Herramientas

Las herramientas permiten ejecutar acciones específicas.

Podrán incluir capacidades relacionadas con:

* archivos;
* búsqueda;
* programación;
* automatización;
* procesamiento de información.

## Principio fundamental

La Capa de Capacidades realiza el trabajo especializado.

El Core coordina dicho trabajo.

---

# 8. Capa de Conocimiento

La Capa de Conocimiento representa la capacidad de JARVIS AI para conservar y recuperar información.

Su componente principal es la **Memoria**.

Esta capa representa uno de los pilares del concepto de Segundo Cerebro.

## Componentes conceptuales

```text
              CONOCIMIENTO
                    │
       ┌────────────┼────────────┐
       │            │            │
       ▼            ▼            ▼
    Memoria      Historial    Biblioteca
       │
       ├───────────────┐
       │               │
       ▼               ▼
 Preferencias      Workspaces
```

## Responsabilidades

La Capa de Conocimiento deberá:

* conservar información;
* organizar conocimiento;
* recuperar contexto;
* mantener relaciones;
* administrar el ciclo de vida de la información.

## Ciclo de vida

La información podrá encontrarse en estados conceptuales:

```text
Información
    │
    ▼
Evaluación
    │
 ┌──┴─────────────┐
 │                │
 ▼                ▼
Activa         Archivada
 │                │
 └──────┬─────────┘
        │
        ▼
    Eliminada
```

La eliminación representa una acción definitiva cuando así corresponda.

La memoria deberá respetar la decisión del usuario respecto a la conservación de información importante.

---

# 9. Capa de Infraestructura y Adaptación

Esta capa representa los mecanismos que permiten conectar las capacidades internas con recursos tecnológicos.

Su componente principal es el sistema de **Adaptadores**.

## Responsabilidades

La capa deberá:

* aislar tecnologías externas;
* conectar proveedores;
* traducir formatos;
* gestionar integraciones;
* proporcionar acceso a servicios técnicos;
* permitir sustitución de dependencias.

## Principio fundamental

El sistema interno no deberá depender directamente de los detalles específicos de cada proveedor.

Ejemplo conceptual:

```text
                 CORE
                   │
                   ▼
              Adaptador
                   │
        ┌──────────┼──────────┐
        ▼          ▼          ▼
      Claude     Gemini    Modelo Local
```

El Core trabaja con una capacidad común.

El Adaptador se encarga de traducir esa solicitud al proveedor correspondiente.

---

# 10. Servicios Externos

Los Servicios Externos representan recursos que se encuentran fuera del núcleo de JARVIS AI.

Pueden incluir:

* proveedores de inteligencia artificial;
* APIs;
* motores de búsqueda;
* servicios web;
* plataformas externas;
* servicios de terceros.

Estos servicios representan el equivalente al **jardín** de la analogía arquitectónica.

JARVIS puede utilizarlos.

Pero la arquitectura no deberá depender innecesariamente de uno solo.

La sustitución de un proveedor deberá ser posible mediante el sistema de Adaptadores.

---

# 11. Flujo entre Capas

El flujo general de una solicitud será conceptualmente:

```text
Usuario
   │
   ▼
Interfaz
   │
   ▼
Gateway
   │
   ▼
Core
   │
   ├──────────────► Memoria
   │
   ├──────────────► Workspace
   │
   ├──────────────► Agente
   │                    │
   │                    ▼
   │                Herramienta
   │                    │
   │                    ▼
   │                Adaptador
   │                    │
   │                    ▼
   │             Servicio Externo
   │                    │
   │                    ▼
   │                Resultado
   │                    │
   └────────────────────┘
             │
             ▼
           Core
             │
             ▼
          Gateway
             │
             ▼
          Interfaz
             │
             ▼
           Usuario
```

Este flujo representa la colaboración entre las capas.

No significa que todas las solicitudes deban atravesar todos los componentes.

Cada solicitud utilizará únicamente las capacidades necesarias.

---

# 12. Reglas de Comunicación

Las siguientes reglas deberán mantenerse:

### Regla 1

Las interfaces se comunican con el Gateway.

### Regla 2

El Gateway se comunica con el Core.

### Regla 3

El Core coordina las capacidades internas.

### Regla 4

Los Agentes ejecutan responsabilidades especializadas.

### Regla 5

La Memoria proporciona y conserva conocimiento.

### Regla 6

Los Adaptadores aíslan las dependencias externas.

### Regla 7

Los servicios externos nunca deberán convertirse en parte inseparable del núcleo conceptual de JARVIS.

---

# 13. Dependencias Permitidas

Conceptualmente, se permiten las siguientes relaciones:

```text
Interfaz
   ↓
Gateway
   ↓
Core
   ↓
Capacidades
   ↓
Adaptadores
   ↓
Servicios Externos
```

Además:

```text
Core ───────► Memoria
Core ───────► Workspaces
Agentes ────► Memoria
Agentes ────► Herramientas
Herramientas ► Adaptadores
```

Estas relaciones representan dependencias funcionales.

La implementación futura deberá definir los mecanismos técnicos concretos.

---

# 14. Dependencias Prohibidas

La arquitectura deberá evitar relaciones que rompan la separación de responsabilidades.

Ejemplos:

```text
Interfaz ─────────► Base de datos
```

```text
Interfaz ─────────► Proveedor de IA
```

```text
Proveedor externo ─► Core
```

```text
Agente ────────────► Modificación directa de la arquitectura
```

```text
Gateway ───────────► Lógica especializada
```

Estas relaciones generarían acoplamiento innecesario.

La arquitectura deberá mantener la comunicación mediante las capas correspondientes.

---

# 15. Independencia y Sustitución

Uno de los objetivos principales de esta arquitectura consiste en permitir la sustitución de componentes.

Por ejemplo:

```text
              JARVIS
                 │
          Adaptador de IA
                 │
       ┌─────────┼─────────┐
       ▼         ▼         ▼
    Claude     Gemini    Local
```

Si un proveedor deja de estar disponible, la arquitectura deberá permitir sustituirlo sin reconstruir el Core.

De la misma manera, una interfaz podrá ser reemplazada sin modificar la lógica central.

La arquitectura busca que:

> **Los componentes puedan cambiar sin que el sistema tenga que perder su identidad.**

---

# 16. Evolución de las Capas

La arquitectura de capas deberá evolucionar de manera progresiva.

No todas las capas deberán construirse simultáneamente.

La construcción seguirá el principio establecido en la metodología del proyecto:

> **Primero los cimientos. Después las habitaciones.**

La implementación futura podrá avanzar progresivamente desde:

```text
Cimientos
   │
   ▼
Core
   │
   ▼
Gateway
   │
   ▼
Memoria
   │
   ▼
Capacidades
   │
   ▼
Interfaces
   │
   ▼
Integraciones externas
```

La arquitectura conceptual puede definirse desde el principio aunque su implementación se realice por etapas.

Esto permite que cada nueva capacidad sea construida dentro de una estructura previamente comprendida.

---

# 17. Relación con PLANO-001

PLANO-001 define la visión general de la arquitectura de JARVIS AI.

PLANO-002 profundiza en la separación de responsabilidades mediante capas.

La relación entre ambos documentos es:

```text
PROY-002
Arquitectura General
       │
       ▼
PLANO-001
Plano Maestro
       │
       ▼
PLANO-002
Arquitectura de Capas
       │
       ▼
Planos específicos futuros
```

PLANO-001 responde:

> **¿Qué grandes componentes existen en JARVIS AI?**

PLANO-002 responde:

> **¿Cómo se organizan esos componentes dentro de una estructura de responsabilidades?**

Los futuros planos arquitectónicos podrán desarrollar con mayor profundidad componentes específicos sin contradecir la estructura establecida aquí.

---

# 18. Conclusión

La arquitectura por capas permite que JARVIS AI mantenga una separación clara entre comunicación, coordinación, capacidades, conocimiento e infraestructura.

Cada capa posee una responsabilidad definida.

La Capa de Interfaz comunica.

El Gateway protege la frontera.

El Core coordina.

Las Capacidades ejecutan.

La Memoria conserva conocimiento.

Los Adaptadores conectan.

Los Servicios Externos proporcionan recursos.

Esta organización permite que JARVIS AI evolucione progresivamente sin convertir cada cambio en una reconstrucción completa del sistema.

La arquitectura no busca impedir el cambio.

Busca hacer que el cambio sea controlable.

Porque JARVIS AI está diseñado para crecer durante muchos años.

Y para que una construcción pueda crecer sin perder estabilidad, cada pieza debe saber cuál es su lugar.

---

# 19. Historial de Revisiones

| Versión | Fecha      | Autor                 | Descripción                                                              |
| ------- | ---------- | --------------------- | ------------------------------------------------------------------------ |
| 1.0.0   | Julio 2026 | Héctor Gómez Carranza | Primera versión oficial del plano de Arquitectura de Capas de JARVIS AI. |

---

**Fin del documento**

**PLANO-002 — Arquitectura de Capas de JARVIS AI**
