# THREAT-012 — Modelo de Amenazas STRIDE y Controles (Fase 12)

**Código:** THREAT-012  
**Nombre:** Modelo de Amenazas STRIDE y Controles (Fase 12)  
**Versión:** 1.0.0  
**Estado:** Aprobado  
**Clasificación:** Documento de Seguridad Arquitectónica  
**Ubicación:** `documentacion/08_FASE_12/`  
**Última actualización:** Diciembre 2026

---

> *"La seguridad local-first no se asume por estar detrás de un router: se diseña por superficie, se verifica en cada frontera y se prueba contra regresión."*

---

# 1. Superficies Cubiertas

1. **Memoria 2.0 / SQLite WAL / FTS5** (`ADR-015`, `ADR-016`, `ADR-023`)
2. **Sincronización E2EE** (`ADR-017`, `KEY-012`)
3. **Inyección de Prompt Indirecta** (documentos, canales externos, MCP)
4. **Swarm 2.0 y Director** (`ADR-020`)
5. **Autonomy Engine** (`ADR-021`)
6. **Pipeline CI/CD** (`.github/workflows/ci.yml`)

---

# 2. Matriz STRIDE y Controles Obligatorios

| Superficie | Amenaza STRIDE | Riesgo | Control Técnico Obligatorio |
| :--- | :--- | :--- | :--- |
| **Memoria / WAL / FTS5** | Information Disclosure (residuos tras `DELETE`, restore de backups viejos) | Alto | Rotación/destrucción de `DEK`, `PRAGMA secure_delete = ON`, purga en `FTS5`, `PRAGMA wal_checkpoint(TRUNCATE)` (`ADR-016`) y `replay_tombstones_post_restore()` (`ADR-023`). |
| **Memoria / Contexto** | Elevation / Cross-Tenant Leak | Crítico | Partición obligatoria `(workspace_id, user_id)` (`ADR-018`), clasificación `local_only` bloqueada en salida por guardia fail-closed (`ADR-022`). |
| **Sync E2EE** | Spoofing / Tampering / MitM | Crítico | Identidad `Ed25519`, acuerdo `X25519`, inscripción SAS, sobre delta con `AES-256-GCM` + AAD canónico, verificación CRL y anti-replay por `epoch` + `seq` (`KEY-012`). |
| **Prompt Injection Indirecto** | Tampering / Elevation (datos no confiables en MCP, Web, WhatsApp) | Alto | Delimitación estricta dato vs instrucción, separación `FACT`/`INFERENCE`/`PROPOSAL`, prohibición de auto-aprobación sin `ADR-002`. |
| **Swarm 2.0** | Denial of Service / Confused Deputy | Alto | `SharedMissionBudget` thread-safe (tokens, USD, pasos, tiempo), arbitraje exclusivo del Director (`ADR-020`) y RBAC por capacidad. |
| **Autonomy Engine** | Repudiation / DoS / Loop | Medio | Cadencias conservadoras (`>= 5m` N2, `15–30m` N3), clave de idempotencia persistida en SQLite y confirmación `ADR-002` en mutaciones (`ADR-021`). |
| **CI/CD (`ci.yml`)** | Tampering / Token Abuse | Alto | `permissions: { contents: read }`, `concurrency` con `cancel-in-progress: true`, sin secretos persistentes en `.env` de smoke y `ConstitutionValidator` bloqueante. |

---

# Historial de Revisiones

| Versión | Fecha | Autor | Descripción |
| :--- | :--- | :--- | :--- |
| 1.0.0 | Diciembre 2026 | Héctor Gómez Carranza | Modelo STRIDE inicial y matriz de controles obligatorios para Fase 12. |

---

**Fin del documento**

**THREAT-012 — Modelo de Amenazas STRIDE y Controles (Fase 12)**
