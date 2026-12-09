# MIGRATION-012 — Plan de Migración SQLite v1 -> v2 y Replay de Tombstones

**Código:** MIGRATION-012  
**Nombre:** Plan de Migración SQLite v1 -> v2 y Replay de Tombstones  
**Versión:** 1.0.0  
**Estado:** Aprobado  
**Clasificación:** Especificación de Persistencia y Operación  
**Ubicación:** `documentacion/08_FASE_12/`  
**Última actualización:** Diciembre 2026

---

> *"Migrar datos sin backup previo ni rollback probado es apostar la memoria del sistema."*

---

# 1. Alcance de Esquema (`v1 -> v2`)

La migración `v1 -> v2` amplía el esquema SQLite WAL (`ADR-013` / `ADR-023`) manteniendo compatibilidad con los datos existentes en `v1` y añadiendo soporte nativo para Fase 12.

## Tablas Nuevas en `v2`
- **`schema_migrations`**: registro versionado (`version`, `applied_at`, `checksum`, `status`).
- **`memory_privacy_meta`**: nivel de sensibilidad (`public`, `internal`, `confidential`, `local_only`), `user_id`, `dek_epoch`, `expires_at`.
- **`deletion_tombstones`**: registro compacto sin contenido (`record_id`, `table_name`, `workspace_id`, `deleted_at`, `epoch`) para `ADR-016`.
- **`sync_devices_crl`**: dispositivos inscritos (`Ed25519`/`X25519`), `epoch` actual y revocaciones (`CRL`).
- **`autonomy_idempotency`**: claves deterministas de ejecución idempotente (`ADR-021`).

---

# 2. Secuencia Segura de Migración y Rollback

1. **Backup Previo Obligatorio:** Antes de aplicar DDL, se genera una copia consistente mediante `sqlite3.Connection.backup()` verificada con `PRAGMA integrity_check = ok`.
2. **Transacción Atómica:** Ejecución de `DDL v2` + actualización de `PRAGMA user_version = 2` dentro de una transacción controlada (`PRAGMA foreign_keys = ON`, `PRAGMA secure_delete = ON`).
3. **Rollback Determinista:** Ante cualquier excepción o fallo de `PRAGMA integrity_check`, se revierte la transacción activa y, si hubo alteración parcial de archivos auxiliares, se restaura automáticamente el backup pre-migración verificando el hash SHA-256.

---

# 3. `replay_tombstones_post_restore()`

Tras restaurar cualquier snapshot o backup histórico (`ADR-023`), el motor debe invocar **`replay_tombstones_post_restore()`** antes de habilitar tráfico:
1. Lee los *tombstones* autoritativos vigentes (`deletion_tombstones` / bitácora externa de tombstones).
2. Ejecuta borrado físico verificable (`ADR-016`: tablas principales + `FTS5` + `PRAGMA secure_delete = ON`) para cada `record_id` marcado como eliminado.
3. Ejecuta `PRAGMA wal_checkpoint(TRUNCATE)` y valida `DeletedLeakRate == 0.00` antes de abrir el gateway.

---

# Historial de Revisiones

| Versión | Fecha | Autor | Descripción |
| :--- | :--- | :--- | :--- |
| 1.0.0 | Diciembre 2026 | Héctor Gómez Carranza | Especificación de migración SQLite `v1 -> v2`, tablas nuevas, backup previo, rollback y `replay_tombstones_post_restore()`. |

---

**Fin del documento**

**MIGRATION-012 — Plan de Migración SQLite v1 -> v2 y Replay de Tombstones**
