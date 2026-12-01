import json
import logging
import time
import uuid
from types import MappingProxyType, SimpleNamespace

from fastapi.testclient import TestClient

from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.events.contracts import SystemEvent
from jarvis.events.persistent_event_store import PersistentEventStore, _normalize_payload
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.gateway.api import app, get_container, serialize_event


def test_normalize_payload_recursive_structures():
    """Verifica conversion recursiva de MappingProxyType, tuple, frozenset y primitivos."""
    frozen = MappingProxyType(
        {
            "nested": MappingProxyType(
                {
                    "items": (1, MappingProxyType({"k": "v"}), [2, 3]),
                    "flags": (True, False, None, 3.14),
                }
            ),
            "tags": frozenset({"alpha"}),
        }
    )

    normalized = _normalize_payload(frozen)

    assert type(normalized) is dict
    assert type(normalized["nested"]) is dict
    assert type(normalized["nested"]["items"]) is list
    assert type(normalized["nested"]["items"][1]) is dict
    assert normalized["nested"]["items"] == [1, {"k": "v"}, [2, 3]]
    assert normalized["nested"]["flags"] == [True, False, None, 3.14]
    assert normalized["tags"] == ["alpha"]


def test_persistent_event_store_roundtrip_nested_mappingproxy(tmp_path):
    """Persiste y recupera un MissionReceived con estructuras profundamente anidadas."""
    ws_id = f"ws_mp_roundtrip_{uuid.uuid4().hex[:8]}"
    corr_id = f"MISSION_{uuid.uuid4().hex[:8]}"
    db_path = tmp_path / "events_roundtrip.db"

    WorkspaceRegistry.register(ws_id)
    store = PersistentEventStore(db_path=str(db_path))
    try:
        event = SystemEvent(
            event_id=f"evt_{uuid.uuid4().hex[:8]}",
            timestamp=time.time(),
            correlation_id=corr_id,
            causation_id=corr_id,
            aggregate_id="gateway",
            aggregate_type="GatewayAPI",
            event_type="MissionReceived",
            payload={
                "intent": "Analizar estado de sistema",
                "metadata": {
                    "nested": {
                        "items": [1, {"k": "v"}],
                        "tuple_vals": ("x", "y"),
                    },
                    "enabled": True,
                    "ratio": 0.75,
                    "empty_note": None,
                },
            },
            metadata={
                "client": {
                    "tags": ("a", "b"),
                    "labels": ["cli", "v1"],
                },
                "unique_flags": {"strict"},
            },
            workspace_id=ws_id,
        )

        # SystemEvent.__post_init__ debe haber congelado internamente con MappingProxyType/tuple/frozenset
        assert isinstance(event.payload["metadata"], MappingProxyType)
        assert isinstance(event.metadata["client"], MappingProxyType)

        store.append(event)

        by_get = store.get(event.event_id, workspace_id=ws_id)
        assert by_get is not None
        assert by_get.event_type == "MissionReceived"
        assert by_get.payload["intent"] == "Analizar estado de sistema"
        assert by_get.payload["metadata"]["nested"]["items"][0] == 1
        assert by_get.payload["metadata"]["nested"]["items"][1]["k"] == "v"
        assert by_get.payload["metadata"]["nested"]["tuple_vals"] == ("x", "y")
        assert by_get.payload["metadata"]["enabled"] is True
        assert by_get.payload["metadata"]["ratio"] == 0.75
        assert by_get.payload["metadata"]["empty_note"] is None
        assert by_get.metadata["client"]["tags"] == ("a", "b")
        assert by_get.metadata["client"]["labels"] == ("cli", "v1")
        assert by_get.metadata["unique_flags"] == ("strict",)

        listed = store.list(workspace_id=ws_id)
        assert len(listed) == 1
        assert listed[0].event_id == event.event_id

        by_corr = store.get_events_by_correlation(corr_id, workspace_id=ws_id)
        assert len(by_corr) == 1
        assert by_corr[0].payload["metadata"]["nested"]["items"][1]["k"] == "v"
    finally:
        store.close()
        WorkspaceRegistry.unregister(ws_id)


def test_persist_security_alert_nested_mappingproxy_and_none_fallback(tmp_path):
    """Persiste SecurityAlert con MappingProxyType anidado y valida fallback cuando payload/metadata son None."""
    ws_id = "system_security"
    db_path = tmp_path / "events_security.db"
    was_registered = WorkspaceRegistry.is_authorized(ws_id)

    WorkspaceRegistry.register(ws_id)
    store = PersistentEventStore(db_path=str(db_path))
    try:
        alert = SystemEvent(
            event_id=f"sec_{uuid.uuid4().hex[:8]}",
            timestamp=time.time(),
            correlation_id=f"CORR_{uuid.uuid4().hex[:8]}",
            causation_id=None,
            aggregate_id="security",
            aggregate_type="SecurityPolicy",
            event_type="SecurityAlert",
            payload={
                "reason": "unauthorized_probe",
                "details": {"nested": {"attempts": [1, {"source": "edge"}]}},
            },
            metadata={"audit": {"tags": ("high", "blocked")}},
            workspace_id=ws_id,
        )
        store.persist_security_alert(alert)

        persisted = store.get(alert.event_id, workspace_id=ws_id)
        assert persisted is not None
        assert persisted.event_type == "SecurityAlert"
        assert persisted.payload["details"]["nested"]["attempts"][1]["source"] == "edge"
        assert persisted.metadata["audit"]["tags"] == ("high", "blocked")

        # Fallback defensivo si payload/metadata vinieran None en un objeto compatible
        none_alert = SimpleNamespace(
            event_id=f"sec_none_{uuid.uuid4().hex[:8]}",
            workspace_id=ws_id,
            causation_id=None,
            correlation_id=f"CORR_{uuid.uuid4().hex[:8]}",
            aggregate_id="security",
            aggregate_type="SecurityPolicy",
            event_type="SecurityAlert",
            timestamp=time.time(),
            payload=None,
            metadata=None,
            version="1.0.0",
        )
        store.persist_security_alert(none_alert)
        persisted_none = store.get(none_alert.event_id, workspace_id=ws_id)
        assert persisted_none is not None
        assert dict(persisted_none.payload) == {}
        assert dict(persisted_none.metadata) == {}
    finally:
        store.close()
        if not was_registered:
            WorkspaceRegistry.unregister(ws_id)


def test_gateway_post_mission_real_persistent_store_nested_metadata(tmp_path, caplog, monkeypatch):
    """E2E: POST /api/v1/missions con metadata anidada persiste MissionReceived en PersistentEventStore real."""
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "false")
    ws_id = f"ws_mp_e2e_{uuid.uuid4().hex[:8]}"
    config = SystemConfiguration(
        environment="test",
        infrastructure_mode="real",
        llm_provider="mock",
        db_path=str(tmp_path / "gateway_events.db"),
        vector_db_path=str(tmp_path / "gateway_vectors.db"),
        telemetry_db_path=str(tmp_path / "gateway_telemetry.db"),
    )

    WorkspaceRegistry.register(ws_id)
    container = DependencyContainer.build_default(config)
    store = container.resolve("EventStore")
    assert isinstance(store, PersistentEventStore)

    app.dependency_overrides[get_container] = lambda: container
    verify_store = None
    try:
        with caplog.at_level(logging.WARNING):
            with TestClient(app) as client:
                response = client.post(
                    "/api/v1/missions",
                    json={
                        "intent": "Validar persistencia E2E con metadata anidada",
                        "metadata": {
                            "nested": {
                                "items": [1, {"k": "v"}],
                                "flags": ["e2e", "real_store"],
                            }
                        },
                    },
                    headers={"X-Workspace-ID": ws_id},
                )

        assert response.status_code == 202
        correlation_id = response.json()["correlation_id"]

        # Tras salir de lifespan(), RuntimeEngine cierra el store; reabrir verifica durabilidad en disco.
        verify_store = PersistentEventStore(db_path=config.db_path)
        events = verify_store.get_events_by_correlation(correlation_id, workspace_id=ws_id)
        mission_received = [e for e in events if e.event_type == "MissionReceived"]
        assert len(mission_received) == 1
        assert mission_received[0].payload["metadata"]["nested"]["items"][1]["k"] == "v"
        assert mission_received[0].payload["metadata"]["nested"]["flags"] == ("e2e", "real_store")
        assert "mappingproxy" not in caplog.text.lower()
    finally:
        app.dependency_overrides.clear()
        if verify_store is not None:
            verify_store.close()
        store.close()
        WorkspaceRegistry.unregister(ws_id)


def test_gateway_serialize_event_deeply_nested_mappingproxy():
    """Verifica que serialize_event normalice MappingProxyType, tuple y frozenset anidados para JSON."""
    event = SystemEvent(
        event_id=f"evt_ws_{uuid.uuid4().hex[:8]}",
        timestamp=time.time(),
        correlation_id=f"MISSION_{uuid.uuid4().hex[:8]}",
        causation_id="api_gateway",
        aggregate_id="gateway",
        aggregate_type="GatewayAPI",
        event_type="MissionReceived",
        payload={
            "intent": "Verificar WebSocket JSON",
            "metadata": {
                "nested": {
                    "items": (1, {"k": "v"}),
                    "roles": {"admin"},
                },
                "deep_map": {"inner": {"ok": True}},
            },
        },
        metadata={},
        workspace_id="ws_ws_serialize",
    )

    assert isinstance(event.payload["metadata"], MappingProxyType)
    serialized = serialize_event(event)
    dumped = json.dumps(serialized)
    loaded = json.loads(dumped)

    assert loaded["event_type"] == "MissionReceived"
    assert loaded["payload"]["metadata"]["nested"]["items"] == [1, {"k": "v"}]
    assert loaded["payload"]["metadata"]["nested"]["roles"] == ["admin"]
    assert loaded["payload"]["metadata"]["deep_map"]["inner"]["ok"] is True
