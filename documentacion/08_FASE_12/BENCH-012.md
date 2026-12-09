# BENCH-012 — Datasets, Métricas y Umbrales Bloqueantes (Fase 12)

**Código:** BENCH-012  
**Nombre:** Datasets, Métricas y Umbrales Bloqueantes (Fase 12)  
**Versión:** 1.0.0  
**Estado:** Aprobado  
**Clasificación:** Especificación de Calidad y Evaluación  
**Ubicación:** `documentacion/08_FASE_12/`  
**Última actualización:** Diciembre 2026

---

> *"Lo que no se mide con un dataset versionado y umbrales bloqueantes se degrada silenciosamente."*

---

# 1. Datasets Versionados

1. **Dataset de Memoria (`mem_bench_v1`, `>= 40` casos):** Consultas episódicas, semánticas, multi-workspace, preferencias de usuario y casos negativos de recuerdos eliminados físicamente (`ADR-016`).
2. **Dataset de Cognición (`cog_bench_v1`, `>= 30` casos):** Tareas de enrutamiento (`FAST_DIRECT` vs 7 fases), detección de premisas débiles (`constructive_challenger`), separación `FACT`/`INFERENCE`/`PROPOSAL` y resistencia a *prompt injection* indirecto.

---

# 2. Métricas y Umbrales Bloqueantes

| Métrica | Dominio | Umbral Bloqueante | Descripción |
| :--- | :--- | :---: | :--- |
| **`Precision@3`** | Memoria 2.0 | **`>= 0.85`** | Precisión de los 3 primeros resultados recuperados en memoria híbrida (FTS5 + vectorial). |
| **`Recall@5`** | Memoria 2.0 | **`>= 0.90`** | Cobertura de recuerdos relevantes dentro del top-5 recuperado. |
| **`MRR`** | Memoria 2.0 | **`>= 0.85`** | *Mean Reciprocal Rank* del primer recuerdo correcto. |
| **`DeletedLeakRate`** | Privacidad (`ADR-016`) | **`== 0.00`** | Tasa de fuga o recuperación de registros borrados (incluyendo FTS5, WAL y post-restore). |
| **`P95`** | Rendimiento | **`<= 75 ms`** | Latencia percentil 95 de consulta local en memoria/recuperación. |
| **`FACT`** | Epistemología (`CONST-002`) | **`>= 0.95`** | Exactitud y atribución verificable de afirmaciones etiquetadas como `FACT` (sin alucinación). |

Cualquier caída por debajo de un umbral bloqueante impide aprobar las compuertas `G06` y `G10`.

---

# Historial de Revisiones

| Versión | Fecha | Autor | Descripción |
| :--- | :--- | :--- | :--- |
| 1.0.0 | Diciembre 2026 | Héctor Gómez Carranza | Definición de datasets versionados (`>= 40` memoria, `>= 30` cognición) y umbrales bloqueantes de Fase 12. |

---

**Fin del documento**

**BENCH-012 — Datasets, Métricas y Umbrales Bloqueantes (Fase 12)**
