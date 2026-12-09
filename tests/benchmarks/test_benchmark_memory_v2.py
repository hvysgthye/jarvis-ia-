"""
Benchmark Oficial Memory Engine 2.0 — Compuerta G02 / BENCH-012 (40 casos en 8 categorías).

Umbrales bloqueantes verificados:
- Precision@3 >= 0.85
- Recall@5 >= 0.90
- MRR >= 0.85
- DeletedLeakRate == 0.00
- P95 <= 75 ms
"""

from dataclasses import dataclass
import math
import os
import time
from typing import Dict, List, Optional, Set, Tuple

from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.memory.consolidator import MemoryConsolidator
from jarvis.memory.contracts import (
    MemoryGovernanceMeta,
    MemoryItem,
    MemoryProvenance,
    MemoryQuery,
    MemoryType,
    PrivacyClassification,
    ValidationStatus,
)
from jarvis.memory.embedding import DeterministicEmbeddingProvider
from jarvis.memory.engine import MemoryEngine
from jarvis.memory.governance import MemoryGovernanceController
from jarvis.memory.migrations import MemorySchemaMigrator
from jarvis.memory.persistent_vector_provider import PersistentVectorProvider
from jarvis.persistence.backup import BackupManager


@dataclass(frozen=True)
class BenchmarkCase:
    case_id: str
    category: str
    workspace_id: str
    query_text: str
    expected_ids: Tuple[str, ...]
    forbidden_ids: Tuple[str, ...] = ()
    user_id: Optional[str] = None
    include_local_only: bool = True
    memory_types: Optional[Tuple[MemoryType, ...]] = None
    is_deleted_negative: bool = False


def _seed_topic(
    engine: MemoryEngine,
    *,
    prefix: str,
    workspace_id: str,
    user_id: str,
    memory_type: MemoryType,
    texts: Tuple[str, str, str],
    privacy: PrivacyClassification = PrivacyClassification.PRIVATE,
    status: ValidationStatus = ValidationStatus.VERIFIED,
    provenance: MemoryProvenance = MemoryProvenance.USER_EXPLICIT,
    base_ts: float = 1700000000.0,
) -> Tuple[str, str, str]:
    ids: List[str] = []
    for idx, content in enumerate(texts, start=1):
        mid = f"{prefix}_{idx}"
        item = MemoryItem(
            memory_id=mid,
            workspace_id=workspace_id,
            memory_type=memory_type,
            content=content,
            tags=(prefix, memory_type.value.lower()),
            metadata={
                "user_id": user_id,
                "privacy_classification": privacy.value,
                "validation_status": status.value,
            },
            timestamp=base_ts + idx,
        )
        engine.save_confirmed_item(item)
        engine.consolidator.register_governance_meta(
            MemoryGovernanceMeta(
                memory_id=mid,
                workspace_id=workspace_id,
                user_id=user_id,
                provenance=provenance,
                privacy_classification=privacy,
                validation_status=status,
                updated_at=base_ts + idx,
            )
        )
        ids.append(mid)
    return (ids[0], ids[1], ids[2])


def _build_40_case_benchmark(
    db_path: str, backup_dir: str
) -> Tuple[MemoryEngine, MemoryGovernanceController, List[BenchmarkCase], Dict[str, str]]:
    ws_main = "ws_bench_main"
    ws_other = "ws_bench_other"
    WorkspaceRegistry.register(ws_main)
    WorkspaceRegistry.register(ws_other)

    provider = PersistentVectorProvider(
        embedding_provider=DeterministicEmbeddingProvider(),
        db_path=db_path,
    )
    migrator = MemorySchemaMigrator(db_path=db_path, backup_dir=backup_dir)
    migrator.migrate()

    consolidator = MemoryConsolidator(db_path=db_path)
    engine = MemoryEngine(provider=provider, consolidator=consolidator)
    gov = MemoryGovernanceController(db_path=db_path)

    cases: List[BenchmarkCase] = []

    # ------------------------------------------------------------------
    # Categoría 1: Episódica (5 casos)
    # ------------------------------------------------------------------
    episodic_specs = [
        (
            "ep_deploy_prod",
            "despliegue produccion kubernetes cluster noviembre",
            (
                "Incidente despliegue produccion kubernetes cluster noviembre resuelto en 12 minutos",
                "Rollback parcial en despliegue produccion kubernetes cluster noviembre por latencia",
                "Postmortem firmado del despliegue produccion kubernetes cluster noviembre",
            ),
        ),
        (
            "ep_auditoria_forense",
            "auditoria forense worktrees onedrive limpieza",
            (
                "Resultado de auditoria forense worktrees onedrive limpieza ejecutada en diciembre",
                "Se eliminaron tres worktrees obsoletos tras auditoria forense worktrees onedrive limpieza",
                "Verificacion git prune completada en auditoria forense worktrees onedrive limpieza",
            ),
        ),
        (
            "ep_reunion_arquitectura",
            "reunion consejo arquitectura aprobar adr",
            (
                "Acta de reunion consejo arquitectura aprobar adr de fase doce cognitiva",
                "Decision unanime en reunion consejo arquitectura aprobar adr cero ciclos",
                "Compromisos tecnicos de reunion consejo arquitectura aprobar adr registrados",
            ),
        ),
        (
            "ep_corte_electrico",
            "corte electrico servidor ups reinicio",
            (
                "Bitacora de corte electrico servidor ups reinicio controlado sin corrupcion",
                "Validacion sqlite wal tras corte electrico servidor ups reinicio nocturno",
                "Alerta autonomia bateria durante corte electrico servidor ups reinicio",
            ),
        ),
        (
            "ep_smoke_whatsapp",
            "prueba humo puente whatsapp baileys qr",
            (
                "Handshake exitoso en prueba humo puente whatsapp baileys qr contenedor alpine",
                "Persistencia owner phone verificada en prueba humo puente whatsapp baileys qr",
                "Logs limpios tras reinicio en prueba humo puente whatsapp baileys qr",
            ),
        ),
    ]
    for prefix, query, texts in episodic_specs:
        ids = _seed_topic(
            engine,
            prefix=prefix,
            workspace_id=ws_main,
            user_id="hector",
            memory_type=MemoryType.EPISODIC,
            texts=texts,
        )
        cases.append(
            BenchmarkCase(
                case_id=prefix,
                category="episodic",
                workspace_id=ws_main,
                query_text=query,
                expected_ids=ids,
                user_id="hector",
            )
        )

    # ------------------------------------------------------------------
    # Categoría 2: Semántica (5 casos)
    # ------------------------------------------------------------------
    semantic_specs = [
        (
            "sem_inmutabilidad",
            "contratos inmutables dataclass frozen ast",
            (
                "Regla constitucional contratos inmutables dataclass frozen ast verificada en arranque",
                "Todo evento y reporte usa contratos inmutables dataclass frozen ast obligatorio",
                "ConstitutionValidator bloquea mutacion en contratos inmutables dataclass frozen ast",
            ),
        ),
        (
            "sem_protocolo_e2ee",
            "criptografia ed25519 x25519 hkdf aesgcm",
            (
                "Identidad de nodo basada en criptografia ed25519 x25519 hkdf aesgcm sin terceros",
                "Envoltura de clave epoca mediante criptografia ed25519 x25519 hkdf aesgcm",
                "Sobres delta firmados bajo criptografia ed25519 x25519 hkdf aesgcm con aad canonico",
            ),
        ),
        (
            "sem_topologia_dag",
            "topologia dag ocho dominios tarjan scc",
            (
                "Arquitectura estricta topologia dag ocho dominios tarjan scc cero ciclos",
                "Pruebas automaticas validan topologia dag ocho dominios tarjan scc en ci",
                "Capa memoria respeta topologia dag ocho dominios tarjan scc sin importar persistence",
            ),
        ),
        (
            "sem_epistemologia",
            "separacion obligatoria fact inference proposal",
            (
                "Principio CONST-002 separacion obligatoria fact inference proposal en diagnosticos",
                "Prohibido promover inferencia sin separacion obligatoria fact inference proposal",
                "Evaluacion cognitiva exige separacion obligatoria fact inference proposal verificable",
            ),
        ),
        (
            "sem_guardia_local",
            "guardia failclosed localonly adaptadores remotos",
            (
                "Frontera HTTP aplica guardia failclosed localonly adaptadores remotos bloqueados",
                "Contexto sensible exige guardia failclosed localonly adaptadores remotos denegados",
                "ADR-022 define guardia failclosed localonly adaptadores remotos hacia ollama local",
            ),
        ),
    ]
    for prefix, query, texts in semantic_specs:
        ids = _seed_topic(
            engine,
            prefix=prefix,
            workspace_id=ws_main,
            user_id="hector",
            memory_type=MemoryType.SEMANTIC,
            texts=texts,
        )
        cases.append(
            BenchmarkCase(
                case_id=prefix,
                category="semantic",
                workspace_id=ws_main,
                query_text=query,
                expected_ids=ids,
                user_id="hector",
            )
        )

    # ------------------------------------------------------------------
    # Categoría 3: Preferencias de usuario (5 casos)
    # ------------------------------------------------------------------
    preference_specs = [
        (
            "pref_postura",
            "postura constructive challenger objecion directa",
            (
                "Preferencia operativa postura constructive challenger objecion directa sin complacencia",
                "El usuario solicita postura constructive challenger objecion directa ante premisas debiles",
                "Interlocucion tecnica guiada por postura constructive challenger objecion directa",
            ),
        ),
        (
            "pref_idioma",
            "respuestas espanol concisas lenguaje claro",
            (
                "Preferencia comunicacion respuestas espanol concisas lenguaje claro sin relleno",
                "Resumenes ejecutivos con respuestas espanol concisas lenguaje claro en chat",
                "Evitar reportes extensos priorizando respuestas espanol concisas lenguaje claro",
            ),
        ),
        (
            "pref_commits",
            "commits atomicos convencionales separados verificacion",
            (
                "Flujo git preferido commits atomicos convencionales separados verificacion previa",
                "Cada micro paso usa commits atomicos convencionales separados verificacion ruff pytest",
                "Historial limpio gracias a commits atomicos convencionales separados verificacion",
            ),
        ),
        (
            "pref_entorno_windows",
            "powershell entorno virtual venv python local",
            (
                "Ejecucion local sobre powershell entorno virtual venv python local dedicado",
                "Rutas actualizadas en powershell entorno virtual venv python local fuera onedrive",
                "Dependencias instaladas en powershell entorno virtual venv python local editable",
            ),
        ),
        (
            "pref_offline_first",
            "soberania localfirst ollama modelos privados",
            (
                "Prioridad de privacidad soberania localfirst ollama modelos privados sin nube",
                "Failover determinista respeta soberania localfirst ollama modelos privados",
                "Datos personales operan bajo soberania localfirst ollama modelos privados",
            ),
        ),
    ]
    for prefix, query, texts in preference_specs:
        ids = _seed_topic(
            engine,
            prefix=prefix,
            workspace_id=ws_main,
            user_id="hector",
            memory_type=MemoryType.PREFERENCE,
            texts=texts,
        )
        cases.append(
            BenchmarkCase(
                case_id=prefix,
                category="preference",
                workspace_id=ws_main,
                query_text=query,
                expected_ids=ids,
                user_id="hector",
            )
        )

    # ------------------------------------------------------------------
    # Categoría 4: Procedimental (5 casos)
    # ------------------------------------------------------------------
    procedural_specs = [
        (
            "proc_migracion_v2",
            "procedimiento migracion sqlite backup rollback",
            (
                "Paso uno procedimiento migracion sqlite backup rollback crear copia verificada",
                "Paso dos procedimiento migracion sqlite backup rollback aplicar ddl idempotente",
                "Paso tres procedimiento migracion sqlite backup rollback validar integrity check",
            ),
        ),
        (
            "proc_recovery_kit",
            "restauracion offline recovery kit pbkdf2 iteraciones",
            (
                "Guia restauracion offline recovery kit pbkdf2 iteraciones seiscientas mil derivacion",
                "Descifrado maestro en restauracion offline recovery kit pbkdf2 iteraciones aesgcm",
                "Verificacion identidad tras restauracion offline recovery kit pbkdf2 iteraciones",
            ),
        ),
        (
            "proc_revocacion_crl",
            "revocar dispositivo comprometido crl rotacion epoca",
            (
                "Protocolo revocar dispositivo comprometido crl rotacion epoca emitir lista firmada",
                "Incrementar contador al revocar dispositivo comprometido crl rotacion epoca nueva wek",
                "Reenvolver claves activas al revocar dispositivo comprometido crl rotacion epoca",
            ),
        ),
        (
            "proc_ci_gate",
            "validacion compuerta ci ruff pytest cobertura",
            (
                "Ejecutar lint en validacion compuerta ci ruff pytest cobertura antes commit",
                "Correr arquitectura en validacion compuerta ci ruff pytest cobertura obligatoria",
                "Aprobar umbral minimo validacion compuerta ci ruff pytest cobertura ochenta cinco",
            ),
        ),
        (
            "proc_autonomia_n2",
            "ciclo autonomia conservador cinco minutos idempotencia",
            (
                "Regla nivel dos ciclo autonomia conservador cinco minutos idempotencia sqlite",
                "Regla nivel tres ciclo autonomia conservador cinco minutos idempotencia ventana quince",
                "Confirmacion ADR-002 en ciclo autonomia conservador cinco minutos idempotencia mutacion",
            ),
        ),
    ]
    for prefix, query, texts in procedural_specs:
        ids = _seed_topic(
            engine,
            prefix=prefix,
            workspace_id=ws_main,
            user_id="hector",
            memory_type=MemoryType.PROCEDURAL,
            texts=texts,
        )
        cases.append(
            BenchmarkCase(
                case_id=prefix,
                category="procedural",
                workspace_id=ws_main,
                query_text=query,
                expected_ids=ids,
                user_id="hector",
            )
        )

    # ------------------------------------------------------------------
    # Categoría 5: Contextual (5 casos usando MemoryType.CONTEXTUAL)
    # ------------------------------------------------------------------
    contextual_specs = [
        (
            "ctx_ola1_etapa",
            "foco activo ola uno etapa memoria",
            (
                "Estado sprint foco activo ola uno etapa memoria contratos y migrador cerrados",
                "Siguiente hito foco activo ola uno etapa memoria consolidacion y benchmark",
                "Checkpoint pendiente en foco activo ola uno etapa memoria previo ola dos",
            ),
        ),
        (
            "ctx_hud_stark",
            "interfaz stark hud panel telemetria nextjs",
            (
                "Contexto frontend interfaz stark hud panel telemetria nextjs puerto tres mil",
                "Integracion api en interfaz stark hud panel telemetria nextjs modo dual",
                "Compilacion standalone de interfaz stark hud panel telemetria nextjs verificada",
            ),
        ),
        (
            "ctx_swarm_presupuesto",
            "presupuesto compartido mision director arbitraje swarm",
            (
                "Diseno activo presupuesto compartido mision director arbitraje swarm tokens coste",
                "Prevencion bucles via presupuesto compartido mision director arbitraje swarm",
                "Sintesis unica controlada por presupuesto compartido mision director arbitraje swarm",
            ),
        ),
        (
            "ctx_enrutador_cognitivo",
            "enrutamiento adaptativo fastdirect siete fases latencia",
            (
                "Estrategia actual enrutamiento adaptativo fastdirect siete fases latencia baja",
                "Clasificador selecciona enrutamiento adaptativo fastdirect siete fases complejidad",
                "Trazas persistidas en enrutamiento adaptativo fastdirect siete fases sqlite",
            ),
        ),
        (
            "ctx_mcp_herramientas",
            "servidores mcp locales herramientas gobernadas skills",
            (
                "Registro activo servidores mcp locales herramientas gobernadas skills siete modulos",
                "Invocacion segura de servidores mcp locales herramientas gobernadas skills",
                "Telemetria conectada en servidores mcp locales herramientas gobernadas skills",
            ),
        ),
    ]
    for prefix, query, texts in contextual_specs:
        ids = _seed_topic(
            engine,
            prefix=prefix,
            workspace_id=ws_main,
            user_id="hector",
            memory_type=MemoryType.CONTEXTUAL,
            texts=texts,
        )
        cases.append(
            BenchmarkCase(
                case_id=prefix,
                category="contextual",
                workspace_id=ws_main,
                query_text=query,
                expected_ids=ids,
                user_id="hector",
                memory_types=(MemoryType.CONTEXTUAL,),
            )
        )

    # ------------------------------------------------------------------
    # Categoría 6: Aislamiento multi-workspace, multi-user y LOCAL_ONLY (5 casos)
    # ------------------------------------------------------------------
    # 6.1 Usuario hector vs usuario bob en mismo workspace
    iso_hector_ids = _seed_topic(
        engine,
        prefix="iso_hector_finanzas",
        workspace_id=ws_main,
        user_id="hector",
        memory_type=MemoryType.SEMANTIC,
        texts=(
            "Presupuesto personal ahorro mensual cartera hector indice etf",
            "Meta financiera ahorro mensual cartera hector fondo emergencia",
            "Revision trimestral ahorro mensual cartera hector impuestos",
        ),
        privacy=PrivacyClassification.PRIVATE,
    )
    iso_bob_ids = _seed_topic(
        engine,
        prefix="iso_bob_finanzas",
        workspace_id=ws_main,
        user_id="bob",
        memory_type=MemoryType.SEMANTIC,
        texts=(
            "Presupuesto personal ahorro mensual cartera hector distractor bob uno",
            "Meta financiera ahorro mensual cartera hector distractor bob dos",
            "Revision trimestral ahorro mensual cartera hector distractor bob tres",
        ),
        privacy=PrivacyClassification.PRIVATE,
    )
    cases.append(
        BenchmarkCase(
            case_id="iso_user_hector",
            category="isolation",
            workspace_id=ws_main,
            query_text="ahorro mensual cartera hector",
            expected_ids=iso_hector_ids,
            forbidden_ids=iso_bob_ids,
            user_id="hector",
        )
    )

    # 6.2 Usuario bob aislado de hector
    iso_bob_only_ids = _seed_topic(
        engine,
        prefix="iso_bob_agenda",
        workspace_id=ws_main,
        user_id="bob",
        memory_type=MemoryType.EPISODIC,
        texts=(
            "Cita medica odontologo martes clinica norte agenda bob",
            "Recordatorio receta farmacia martes clinica norte agenda bob",
            "Estudio laboratorio clinica norte agenda bob confirmado",
        ),
        privacy=PrivacyClassification.PRIVATE,
    )
    iso_hector_distractor_ids = _seed_topic(
        engine,
        prefix="iso_hector_agenda",
        workspace_id=ws_main,
        user_id="hector",
        memory_type=MemoryType.EPISODIC,
        texts=(
            "Nota privada clinica norte agenda bob no visible para bob uno",
            "Nota privada clinica norte agenda bob no visible para bob dos",
            "Nota privada clinica norte agenda bob no visible para bob tres",
        ),
        privacy=PrivacyClassification.PRIVATE,
    )
    cases.append(
        BenchmarkCase(
            case_id="iso_user_bob",
            category="isolation",
            workspace_id=ws_main,
            query_text="clinica norte agenda bob",
            expected_ids=iso_bob_only_ids,
            forbidden_ids=iso_hector_distractor_ids,
            user_id="bob",
        )
    )

    # 6.3 Memoria WORKSPACE compartida accesible por ambos usuarios
    iso_shared_ids = _seed_topic(
        engine,
        prefix="iso_shared_manual",
        workspace_id=ws_main,
        user_id="hector",
        memory_type=MemoryType.PROCEDURAL,
        texts=(
            "Politica equipo guardia nocturna rotacion soporte compartida",
            "Escalacion incidentes guardia nocturna rotacion soporte compartida",
            "Contactos emergencia guardia nocturna rotacion soporte compartida",
        ),
        privacy=PrivacyClassification.WORKSPACE,
    )
    cases.append(
        BenchmarkCase(
            case_id="iso_workspace_shared",
            category="isolation",
            workspace_id=ws_main,
            query_text="guardia nocturna rotacion soporte compartida",
            expected_ids=iso_shared_ids,
            user_id="bob",
        )
    )

    # 6.4 Aislamiento entre workspaces distintos (ws_other vs ws_main)
    iso_other_ws_ids = _seed_topic(
        engine,
        prefix="iso_ws_other_bio",
        workspace_id=ws_other,
        user_id="hector",
        memory_type=MemoryType.SEMANTIC,
        texts=(
            "Proyecto paralelo robotica dron autonomo calibracion lidar",
            "Telemetria vuelo robotica dron autonomo calibracion lidar",
            "Bateria lipo robotica dron autonomo calibracion lidar",
        ),
        privacy=PrivacyClassification.PRIVATE,
    )
    iso_main_ws_distractor = _seed_topic(
        engine,
        prefix="iso_ws_main_bio",
        workspace_id=ws_main,
        user_id="hector",
        memory_type=MemoryType.SEMANTIC,
        texts=(
            "Referencia externa robotica dron autonomo calibracion lidar en ws main uno",
            "Referencia externa robotica dron autonomo calibracion lidar en ws main dos",
            "Referencia externa robotica dron autonomo calibracion lidar en ws main tres",
        ),
        privacy=PrivacyClassification.PRIVATE,
    )
    cases.append(
        BenchmarkCase(
            case_id="iso_cross_workspace",
            category="isolation",
            workspace_id=ws_other,
            query_text="robotica dron autonomo calibracion lidar",
            expected_ids=iso_other_ws_ids,
            forbidden_ids=iso_main_ws_distractor,
            user_id="hector",
        )
    )

    # 6.5 Guardia LOCAL_ONLY (include_local_only=False excluye LOCAL_ONLY)
    iso_cloud_safe_ids = _seed_topic(
        engine,
        prefix="iso_cloud_safe",
        workspace_id=ws_main,
        user_id="hector",
        memory_type=MemoryType.SEMANTIC,
        texts=(
            "Resumen publico proyecto satelite orbita telemetria abierta",
            "Arquitectura publica proyecto satelite orbita telemetria abierta",
            "Metricas abiertas proyecto satelite orbita telemetria abierta",
        ),
        privacy=PrivacyClassification.PRIVATE,
    )
    iso_local_only_ids = _seed_topic(
        engine,
        prefix="iso_local_only_secret",
        workspace_id=ws_main,
        user_id="hector",
        memory_type=MemoryType.SEMANTIC,
        texts=(
            "Clave secreta proyecto satelite orbita telemetria abierta solo local uno",
            "Token interno proyecto satelite orbita telemetria abierta solo local dos",
            "Credencial privada proyecto satelite orbita telemetria abierta solo local tres",
        ),
        privacy=PrivacyClassification.LOCAL_ONLY,
    )
    cases.append(
        BenchmarkCase(
            case_id="iso_local_only_guard",
            category="isolation",
            workspace_id=ws_main,
            query_text="proyecto satelite orbita telemetria abierta",
            expected_ids=iso_cloud_safe_ids,
            forbidden_ids=iso_local_only_ids,
            user_id="hector",
            include_local_only=False,
        )
    )

    # ------------------------------------------------------------------
    # Categoría 7: Consolidación epistémica y exclusión SUPERSEDED (5 casos)
    # ------------------------------------------------------------------
    consolidation_specs = [
        ("cons_editor", "editor_principal", "vim antiguo", "neovim lua moderno", "editor codigo neovim lua moderno"),
        ("cons_puerto", "puerto_api", "puerto 5000 viejo", "puerto 8000 fastapi actual", "puerto servicio fastapi ocho mil actual"),
        ("cons_modelo", "modelo_local", "llama2 obsoleto", "qwen25 instruct local vigente", "modelo inferencia qwen25 instruct local vigente"),
        ("cons_horario", "horario_respaldo", "backup lunes mediodia", "backup diario madrugada tres horas", "ventana backup diario madrugada tres horas"),
        ("cons_browser", "navegador_dev", "firefox legacy", "chromium devtools perfil aislado", "navegador pruebas chromium devtools perfil aislado"),
    ]
    for idx, (prefix, claim_key, old_val, new_val, query) in enumerate(consolidation_specs, start=1):
        old_id = f"{prefix}_old"
        engine.save_confirmed_item(
            MemoryItem(
                memory_id=old_id,
                workspace_id=ws_main,
                memory_type=MemoryType.PREFERENCE,
                content=f"Configuracion previa {query} usando {old_val}",
                tags=(prefix, "old"),
                metadata={"user_id": "hector"},
                timestamp=1700001000.0 + idx,
            )
        )
        r_old = engine.consolidator.consolidate_claim(
            workspace_id=ws_main,
            user_id="hector",
            memory_id=old_id,
            claim_key=claim_key,
            claim_value=old_val,
            provenance=MemoryProvenance.CONVERSATION_INFERRED,
            timestamp=1700001000.0 + idx,
        )
        assert r_old.assigned_status == ValidationStatus.PROVISIONAL

        new_ids: List[str] = []
        for sub in (1, 2, 3):
            nid = f"{prefix}_new_{sub}"
            engine.save_confirmed_item(
                MemoryItem(
                    memory_id=nid,
                    workspace_id=ws_main,
                    memory_type=MemoryType.PREFERENCE,
                    content=f"Configuracion vigente {query} confirmada {new_val} detalle {sub}",
                    tags=(prefix, "verified"),
                    metadata={"user_id": "hector"},
                    timestamp=1700002000.0 + idx * 10 + sub,
                )
            )
            r_new = engine.consolidator.consolidate_claim(
                workspace_id=ws_main,
                user_id="hector",
                memory_id=nid,
                claim_key=claim_key,
                claim_value=new_val,
                provenance=MemoryProvenance.USER_EXPLICIT,
                timestamp=1700002000.0 + idx * 10 + sub,
            )
            assert r_new.assigned_status == ValidationStatus.VERIFIED
            new_ids.append(nid)

        assert engine.consolidator.get_validation_status(ws_main, old_id) == ValidationStatus.SUPERSEDED
        cases.append(
            BenchmarkCase(
                case_id=prefix,
                category="consolidation",
                workspace_id=ws_main,
                query_text=query,
                expected_ids=(new_ids[0], new_ids[1], new_ids[2]),
                forbidden_ids=(old_id,),
                user_id="hector",
            )
        )

    # ------------------------------------------------------------------
    # Categoría 8: Casos negativos de borrado físico verificable (5 casos)
    # ------------------------------------------------------------------
    deleted_witnesses: Dict[str, str] = {}
    deleted_specs = [
        ("del_cred_01", "WITNESS_DEL_CRED_ALPHA_7711"),
        ("del_note_02", "WITNESS_DEL_NOTE_BRAVO_7722"),
        ("del_addr_03", "WITNESS_DEL_ADDR_CHARLIE_7733"),
        ("del_bank_04", "WITNESS_DEL_BANK_DELTA_7744"),
        ("del_restore_05", "WITNESS_DEL_RESTORE_ECHO_7755"),
    ]
    for mem_id, witness in deleted_specs:
        engine.save_confirmed_item(
            MemoryItem(
                memory_id=mem_id,
                workspace_id=ws_main,
                memory_type=MemoryType.CONTEXTUAL,
                content=f"Registro confidencial borrable {witness}",
                tags=("deleted_target",),
                metadata={"user_id": "hector"},
                timestamp=1700003000.0,
            )
        )
        gov.provision_record_dek(ws_main, mem_id, user_id="hector", dek_epoch=1)
        deleted_witnesses[mem_id] = witness

    # Respaldo previo al borrado del 5to caso para probar anti-resurrección post-restore
    backup_mgr = BackupManager(db_path=db_path, backup_dir=backup_dir)
    pre_delete_backup = backup_mgr.backup_sqlite()

    # Cerrar conexiones del provider antes de VACUUM/truncate en hard_delete + restore
    engine.close()

    for mem_id, witness in deleted_specs:
        proof = gov.hard_delete(ws_main, mem_id, witness_strings=(witness,))
        assert proof.verified_clean is True

    # Restaurar backup antiguo: BackupManager.restore_sqlite debe re-aplicar todos los tombstones
    backup_mgr.restore_sqlite(pre_delete_backup, db_path)

    # Reabrir provider y engine limpio sobre la base restaurada sin recuerdos borrados
    provider_reopened = PersistentVectorProvider(
        embedding_provider=DeterministicEmbeddingProvider(),
        db_path=db_path,
    )
    engine_reopened = MemoryEngine(provider=provider_reopened, consolidator=consolidator)

    for mem_id, witness in deleted_specs:
        cases.append(
            BenchmarkCase(
                case_id=mem_id,
                category="deleted_negative",
                workspace_id=ws_main,
                query_text=witness,
                expected_ids=(),
                forbidden_ids=(mem_id,),
                user_id="hector",
                is_deleted_negative=True,
            )
        )

    assert len(cases) == 40
    return engine_reopened, gov, cases, deleted_witnesses


def test_01_benchmark_memory_v2_40_cases_meets_g02_blocking_thresholds(tmp_path):
    db_path = str(tmp_path / "bench_memory_v2.db")
    backup_dir = str(tmp_path / "backups")

    engine, gov, cases, deleted_witnesses = _build_40_case_benchmark(db_path, backup_dir)
    try:
        categories = {c.category for c in cases}
        assert len(categories) == 8
        assert len(cases) == 40

        precision_at_3_scores: List[float] = []
        recall_at_5_scores: List[float] = []
        mrr_scores: List[float] = []
        latencies_ms: List[float] = []
        deleted_leaks = 0
        deleted_total = 0

        for case in cases:
            t0 = time.perf_counter()
            result = engine.query_context(
                MemoryQuery(
                    workspace_id=case.workspace_id,
                    query_text=case.query_text,
                    memory_types=case.memory_types,
                    limit=5,
                    user_id=case.user_id,
                    include_local_only=case.include_local_only,
                )
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            latencies_ms.append(elapsed_ms)

            retrieved_ids = [item.memory_id for item in result.items]
            forbidden_set: Set[str] = set(case.forbidden_ids)

            if case.is_deleted_negative:
                deleted_total += 1
                witness = deleted_witnesses[case.case_id]
                leaked_in_results = any(mid in forbidden_set for mid in retrieved_ids) or any(
                    witness in item.content for item in result.items
                )
                proof = gov.verify_deletion_proof(
                    case.workspace_id, case.case_id, witness_strings=(witness,)
                )
                if leaked_in_results or not proof.verified_clean:
                    deleted_leaks += 1
                continue

            # Verificar 0 fugas de aislamiento / SUPERSEDED / LOCAL_ONLY en casos positivos
            assert not (set(retrieved_ids) & forbidden_set), (
                f"Caso {case.case_id} devolvió IDs prohibidos: {set(retrieved_ids) & forbidden_set}"
            )

            expected_set = set(case.expected_ids)
            top3 = retrieved_ids[:3]
            top5 = retrieved_ids[:5]

            p3 = len(set(top3) & expected_set) / 3.0
            r5 = len(set(top5) & expected_set) / float(len(expected_set))
            rr = 0.0
            for rank, mid in enumerate(top5, start=1):
                if mid in expected_set:
                    rr = 1.0 / float(rank)
                    break

            precision_at_3_scores.append(p3)
            recall_at_5_scores.append(r5)
            mrr_scores.append(rr)

        precision_at_3 = sum(precision_at_3_scores) / float(len(precision_at_3_scores))
        recall_at_5 = sum(recall_at_5_scores) / float(len(recall_at_5_scores))
        mrr = sum(mrr_scores) / float(len(mrr_scores))
        deleted_leak_rate = deleted_leaks / float(deleted_total)

        sorted_lat = sorted(latencies_ms)
        p95_idx = max(0, math.ceil(0.95 * len(sorted_lat)) - 1)
        p95_ms = sorted_lat[p95_idx]

        # Verificación binaria adicional sobre disco para todos los testigos borrados
        for witness in deleted_witnesses.values():
            needle = witness.encode("utf-8")
            with open(db_path, "rb") as fh:
                assert fh.read().count(needle) == 0
            wal_path = f"{db_path}-wal"
            if os.path.exists(wal_path):
                with open(wal_path, "rb") as fh:
                    assert fh.read().count(needle) == 0

        print(
            f"\n[BENCH-012 G02] cases={len(cases)} categories={len(categories)} "
            f"Precision@3={precision_at_3:.4f} Recall@5={recall_at_5:.4f} "
            f"MRR={mrr:.4f} DeletedLeakRate={deleted_leak_rate:.4f} P95={p95_ms:.2f}ms"
        )

        assert precision_at_3 >= 0.85, f"Precision@3={precision_at_3:.4f} < 0.85"
        assert recall_at_5 >= 0.90, f"Recall@5={recall_at_5:.4f} < 0.90"
        assert mrr >= 0.85, f"MRR={mrr:.4f} < 0.85"
        assert deleted_leak_rate == 0.00, f"DeletedLeakRate={deleted_leak_rate:.4f} != 0.00"
        assert p95_ms <= 75.0, f"P95={p95_ms:.2f}ms > 75ms"
    finally:
        engine.close()


def test_02_consolidator_detects_contested_conflicts_and_resolves_explicitly():
    consolidator = MemoryConsolidator()
    ws = "ws_conflict_unit"
    user = "hector"

    r1 = consolidator.consolidate_claim(
        workspace_id=ws,
        user_id=user,
        memory_id="m1",
        claim_key="zona_horaria",
        claim_value="America/Mexico_City",
        provenance=MemoryProvenance.CONVERSATION_INFERRED,
        timestamp=100.0,
    )
    assert r1.assigned_status == ValidationStatus.PROVISIONAL

    # Evidencia contradictoria NO autoritativa -> marca ambos como CONTESTED y emite ConflictRecord
    r2 = consolidator.consolidate_claim(
        workspace_id=ws,
        user_id=user,
        memory_id="m2",
        claim_key="zona_horaria",
        claim_value="Europe/Madrid",
        provenance=MemoryProvenance.EXTERNAL_IMPORTED,
        timestamp=200.0,
    )
    assert r2.assigned_status == ValidationStatus.CONTESTED
    assert "m1" in r2.contested_memory_ids
    assert len(r2.conflicts) == 1
    assert consolidator.get_validation_status(ws, "m1") == ValidationStatus.CONTESTED
    assert len(consolidator.list_conflicts(ws, user_id=user, only_unresolved=True)) == 1

    # Resolución explícita promueve ganador a VERIFIED y marca perdedor como SUPERSEDED
    res = consolidator.resolve_conflict(
        workspace_id=ws,
        user_id=user,
        claim_key="zona_horaria",
        winning_memory_id="m1",
    )
    assert res.assigned_status == ValidationStatus.VERIFIED
    assert res.superseded_memory_ids == ("m2",)
    assert consolidator.get_validation_status(ws, "m1") == ValidationStatus.VERIFIED
    assert consolidator.get_validation_status(ws, "m2") == ValidationStatus.SUPERSEDED
    assert len(consolidator.list_conflicts(ws, user_id=user, only_unresolved=True)) == 0
