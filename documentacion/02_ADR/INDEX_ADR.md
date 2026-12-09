📑 ÍNDICE OFICIAL DE ADR

Código: ADR-INDEX
Nombre: Índice de Decisiones Arquitectónicas
Versión: 1.0.0
Estado: ✅ Aprobado
Clasificación: Documento de Referencia
Ubicación: Documentación/02_ADR/
Última actualización: Julio 2026

"Una decisión que no se documenta puede perderse. Una decisión documentada puede comprenderse, revisarse y evolucionar."

1. Propósito

Este documento constituye el índice oficial de los Architecture Decision Records (ADR) de JARVIS AI.

Su función es proporcionar una visión general de las decisiones arquitectónicas formalmente registradas y facilitar la localización de cada documento individual.

El índice no sustituye el contenido de los ADR.

Cada ADR individual constituye la fuente oficial de información sobre la decisión que documenta.

2. ¿Qué es un ADR?

Un Architecture Decision Record (ADR) es un documento que registra una decisión relevante para la arquitectura o evolución del proyecto.

Cada ADR permite conservar:

El contexto de una decisión.
El problema que motivó su análisis.
La decisión adoptada.
Sus consecuencias.
La relación con otras decisiones.

Los ADR permiten que las decisiones importantes no dependan únicamente de la memoria de los participantes o del historial de conversaciones.

3. Estado de las decisiones

Los ADR pueden encontrarse en diferentes estados:

Propuesto: decisión pendiente de revisión.
En revisión: decisión actualmente evaluada.
Aprobado: decisión oficialmente vigente.
Rechazado: decisión evaluada y descartada.
Reemplazado: decisión que dejó de estar vigente debido a una nueva decisión.
Retirado: decisión que dejó de aplicarse.
4. ADR oficiales actuales
Código	Título	Estado	Clasificación
ADR-001	El Core como Centro del Sistema	✅ Aprobado	Arquitectura Fundamental
ADR-002	Confirmación del Usuario para Aprendizaje y Decisiones Importantes	✅ Aprobado	Arquitectura Fundamental
ADR-003	Arquitectura del Conocimiento mediante Workspaces	✅ Aprobado	Arquitectura Fundamental
ADR-004	Desacoplamiento de Proveedores de IA mediante Adaptadores	✅ Aprobado	Arquitectura Fundamental
ADR-005	Antigravity como Herramienta de Desarrollo	✅ Aprobado	Desarrollo
ADR-006	Arquitectura Preparada para Múltiples Canales de Comunicación	✅ Aprobado	Arquitectura
ADR-007	Gateway como Punto Único de Entrada	✅ Aprobado	Arquitectura Fundamental
ADR-008	Construcción Incremental del Sistema	✅ Aprobado	Desarrollo y Evolución
ADR-009	Consejo de Arquitectura y Revisión Técnica	✅ Aprobado	Gobernanza Arquitectónica
ADR-010	Persistencia de Eventos mediante SQLite y Vectores	✅ Aprobado	Infraestructura y Persistencia
ADR-011	Arquitectura de Empaquetado y Namespace	✅ Aprobado	Foundation y Packaging
ADR-012	Autenticación Bearer en capa de transporte HTTP/WS	✅ Aprobado	Seguridad y Gobernanza
ADR-013	Persistencia Relacional Duradera (SQLite Embebido)	✅ Aprobado	Infraestructura y Persistencia
ADR-014	Durable Task Checkpointing	✅ Aprobado	Infraestructura y Persistencia
ADR-015	Memoria 2.0 y Privacidad Local-First	✅ Aprobado	Memoria y Privacidad (Fase 12)
ADR-016	Borrado Físico Verificable (DEK, secure_delete, FTS5, WAL y Tombstones)	✅ Aprobado	Seguridad y Privacidad (Fase 12)
ADR-017	Sincronización E2EE (Ed25519/X25519/HKDF/AES-GCM) y Offline Recovery Kit	✅ Aprobado	Seguridad y Sincronización (Fase 12)
ADR-018	Identity & Context Aislado por Workspace y Usuario	✅ Aprobado	Identidad y Gobernanza (Fase 12)
ADR-019	Enrutamiento Cognitivo Adaptativo (FAST_DIRECT vs 7 Fases bajo ADR-010)	✅ Aprobado	Cognición y Rendimiento (Fase 12)
ADR-020	Swarm 2.0 con SharedMissionBudget y Arbitraje Exclusivo del Director	✅ Aprobado	Orquestación y Agentes (Fase 12)
ADR-021	Autonomy Engine Conservador (5m N2 / 15-30m N3 e Idempotencia)	✅ Aprobado	Autonomía y Gobernanza (Fase 12)
ADR-022	Intelligence Gateway HTTP Puro y Guardia LOCAL_ONLY	✅ Aprobado	Gateway y Privacidad (Fase 12)
ADR-023	Migraciones SQLite v1->v2 con Rollback y Replay Post-Restore de Tombstones	✅ Aprobado	Infraestructura y Persistencia (Fase 12)
ADR-024	Runtime Local-First con Modelos Reales (Ollama y llama.cpp)	✅ Implementado y Certificado (Fase 13)	Runtime e Inferencia Local (Fase 13)
ADR-025	Transporte Sync E2EE Multi-Dispositivo	✅ Implementado y Certificado (Fase 13)	Seguridad y Sincronización (Fase 13)
ADR-026	Cockpit Visual Oscuro y Trazabilidad	✅ Implementado y Certificado (Fase 13)	Interfaz y Gobernanza (Fase 13)
ADR-027	Daemon Persistente de Autonomía	✅ Implementado y Certificado (Fase 13)	Autonomía y Resiliencia (Fase 13)
ADR-028	Pipeline Local de Voz Continua Offline (Wake-Word, STT y TTS Local)	✅ Implementado y Certificado (Fase 14)	Voz Local y Multimodalidad (Fase 14)
ADR-029	Ingestión Documental Local y RAG Verificable (FACT con source_id Criptográfico)	✅ Implementado y Certificado (Fase 14)	Memoria Documental y RAG (Fase 14)
ADR-030	Cliente Desacoplado JARVIS Desktop	✅ Implementado y Certificado (Fase 14)	Cliente de Escritorio y Frontera API (Fase 14)
ADR-031	Orquestación Multi-Agente con Herramientas Locales Gobernadas (ADR-002)	✅ Implementado y Certificado (Fase 14)	Orquestación y Herramientas Locales (Fase 14)
5. Relación entre los ADR

Las decisiones actuales pueden agruparse conceptualmente de la siguiente manera:

Núcleo arquitectónico
ADR-001 — Core.
ADR-007 — Gateway.
ADR-004 — Adaptadores.
Conocimiento y colaboración
ADR-002 — Control del usuario.
ADR-003 — Workspaces.
Evolución e interacción
ADR-006 — Múltiples canales.
ADR-008 — Construcción incremental.
Desarrollo y gobernanza
ADR-005 — Herramientas de desarrollo.
ADR-009 — Consejo de Arquitectura.
6. Relación con la Arquitectura General

Los ADR complementan a PROY-002 — Arquitectura General de JARVIS AI.

PROY-002 describe la organización arquitectónica general del sistema.

Los ADR registran las decisiones que explican por qué determinadas decisiones arquitectónicas fueron adoptadas.

Por lo tanto:

CONST-001
     │
     ▼
PROY-001
     │
     ▼
PROY-002
     │
     ├───────────────┐
     ▼               ▼
  ADR-001...       Documentación
  ADR-009          Arquitectónica

Los ADR no sustituyen a los documentos arquitectónicos generales.

Los complementan proporcionando trazabilidad y contexto histórico.

7. Creación de nuevos ADR

Se deberá considerar la creación de un nuevo ADR cuando una decisión:

Modifique significativamente la arquitectura.
Introduzca una nueva dependencia estructural.
Cambie una decisión arquitectónica existente.
Establezca una nueva frontera entre componentes.
Introduzca una tecnología con impacto arquitectónico importante.
Modifique principios de integración o comunicación.
Requiera conservar su justificación para futuras etapas del proyecto.

No será necesario crear un ADR para cada decisión cotidiana de implementación.

Las decisiones menores podrán documentarse mediante los mecanismos correspondientes.

8. Reemplazo de decisiones

Cuando una nueva decisión sustituya una decisión anterior, el nuevo ADR deberá indicar claramente qué ADR reemplaza.

El ADR anterior no deberá eliminarse.

Deberá conservarse como parte del historial arquitectónico del proyecto y marcarse como Reemplazado.

Esto permite mantener la trazabilidad de la evolución de JARVIS AI.

9. Autoridad de los ADR

Los ADR aprobados forman parte de la Documentación Oficial de JARVIS AI.

Las decisiones registradas deberán respetarse mientras permanezcan vigentes.

Cuando una decisión necesite cambiarse, deberá evaluarse formalmente y, cuando corresponda, registrarse una nueva decisión.

Ningún ADR podrá contradecir deliberadamente los principios establecidos en CONST-001.

10. Mantenimiento del índice

Este índice deberá actualizarse cuando:

Se apruebe un nuevo ADR.
Un ADR sea reemplazado.
Un ADR sea retirado.
Cambie el estado de una decisión.
Se modifique oficialmente la clasificación de un ADR.

El índice deberá mantenerse sincronizado con los documentos existentes en la carpeta:

Documentación/02_ADR/

11. Estado actual

A fecha de Septiembre de 2026, JARVIS AI cuenta con 11 decisiones arquitectónicas oficiales aprobadas y 1 propuesta en estado pendiente de resolución (ADR-012).

Estas decisiones constituyen el conjunto de decisiones formalizadas durante la etapa fundacional y arquitectónica actual del proyecto.

A medida que el sistema evolucione, podrán registrarse nuevas decisiones cuando la arquitectura lo requiera.

12. Documentos relacionados
PROY-001 — Contexto del Proyecto
PROY-002 — Arquitectura General de JARVIS AI
CONST-001 — Constitución del Proyecto
README.md

**Fin del documento**

ADR-INDEX — Índice de Decisiones Arquitectónicas