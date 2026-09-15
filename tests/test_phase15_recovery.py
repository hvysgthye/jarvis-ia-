import os
import time
import uuid
import tempfile
import pytest

from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.events.contracts import SystemEvent
from jarvis.events.workspace_registry import WorkspaceRegistry
try:
    from jarvis.events.workspace_registry import WorkspaceRegistry as CodigoWorkspaceRegistry
except ImportError:
    CodigoWorkspaceRegistry = WorkspaceRegistry

from jarvis.events.persistent_event_store import PersistentEventStore
from jarvis.persistence.sqlite_snapshot_engine import SQLiteSnapshotEngine
from jarvis.core.contracts import CoreRequest

def test_e2e_destruction_and_restart():
    """
    Test Anti-Tautologia Obligatorio de ARB-15.
    Verifica que la persistencia sobrevive a la destruccion total de memoria.
    """
    ws = "ws_recovery_e2e"
    WorkspaceRegistry.register(ws)
    CodigoWorkspaceRegistry.register(ws)

    # 1. Crear almacenamiento fisico real en dir temporal
    temp_dir = tempfile.TemporaryDirectory()
    db_path = os.path.join(temp_dir.name, "jarvis_prod.db")

    # 2. Iniciar instancia A
    os.environ["JARVIS_INFRA_MODE"] = "real"
    os.environ["JARVIS_DB_PATH"] = db_path
    
    cfg = SystemConfiguration.from_env()
    container_A = DependencyContainer.build_default(config=cfg)
    
    store_A = container_A.resolve("EventStore")
    bus_A = container_A.resolve("SystemEventBus")
    core_A = container_A.resolve("CoreEngine")
    
    # Inyectar SQLiteSnapshotEngine manual (por ahora)
    snap_engine_A = SQLiteSnapshotEngine(db_path=db_path)

    # 3. Crear mision
    mission_id = f"m_{uuid.uuid4().hex[:6]}"
    req = CoreRequest(
        request_id=mission_id,
        user_id="u1",
        workspace_id=ws,
        message="Mision E2E que se interrumpira"
    )

    # 4. Ejecutar parte de la mision (simulada)
    # Aceptamos la mision
    evt_acc = SystemEvent(
        event_id=f"MA_{mission_id}",
        timestamp=time.time(),
        correlation_id=mission_id,
        causation_id=mission_id,
        aggregate_id="core",
        aggregate_type="CoreEngine",
        event_type="MissionAccepted",
        payload={"intent": "Mision E2E que se interrumpira"},
        metadata={},
        workspace_id=ws,
        version="1.0"
    )
    store_A.append(evt_acc)

    # 5. Persistir checkpoint
    snap_A = snap_engine_A.create_snapshot(
        runtime_id=mission_id,
        state_name="RUNNING",
        payload={"agent_step": 1, "status": "partial"}
    )
    
    # 6. Destruir completamente instancia A
    store_A.close()
    del snap_engine_A
    del core_A
    del bus_A
    del store_A
    del container_A
    
    # Asegurar flush a disco
    time.sleep(0.1)

    # 7. Crear instancia B
    container_B = DependencyContainer.build_default(config=cfg)
    store_B = container_B.resolve("EventStore")
    core_B = container_B.resolve("CoreEngine")
    snap_engine_B = SQLiteSnapshotEngine(db_path=db_path)

    # 8. Reconstruir el estado
    # Primero vemos si los eventos sobrevivieron
    events_B = store_B.get_events_by_correlation(mission_id, ws)
    assert len(events_B) == 1
    assert events_B[0].event_type == "MissionAccepted"

    # Verificar checkpoint
    latest_snap = snap_engine_B.get_latest_snapshot_by_runtime(mission_id)
    assert latest_snap is not None
    assert latest_snap.state_name == "RUNNING"
    assert latest_snap.payload["agent_step"] == 1

    # Ejecutar recovery del CoreEngine (actualmente no usa el snap, usa el EventStore)
    rec_report = core_B.recover_state(workspace_id=ws)
    
    assert rec_report["workspace_id"] == ws
    assert len(rec_report["recovered"]) == 1
    assert rec_report["recovered"][0]["mission_id"] == mission_id

    # 9. Limpiar
    store_B.close()
    snap_engine_B._get_conn().close()
    import gc
    gc.collect()
    temp_dir.cleanup()
