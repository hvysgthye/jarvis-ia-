import pytest
import sqlite3
import os
import uuid
import time
from typing import Mapping, Any

from jarvis.events.contracts import SystemEvent
from jarvis.memory.models import CognitiveMemory, MemoryType, Lifecycle
from jarvis.memory.store import CognitiveMemoryStore
from jarvis.memory.engine import CognitiveMemoryEngine

DB_PATH = "test_cognitive_memory.db"

@pytest.fixture
def store():
    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)
    store = CognitiveMemoryStore(db_path=DB_PATH)
    yield store
    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)

def create_event(event_type: str, seq: int, memory_id: str, content: str = "", proposal_event_id: str = "") -> tuple[int, SystemEvent]:
    if not proposal_event_id:
        proposal_event_id = f"evt_{uuid.uuid4().hex[:8]}"

    payload = {
        "memory_id": memory_id,
        "content": content,
        "type": "FACT",
        "proposal_event_id": proposal_event_id
    }

    evt = SystemEvent(
        event_id=proposal_event_id if event_type == "CognitiveMemoryProposed" else f"evt_{uuid.uuid4().hex[:8]}",
        timestamp=time.time(),
        correlation_id="mission_1",
        causation_id="cause_1",
        aggregate_id="memory",
        aggregate_type="MemoryEngine",
        event_type=event_type,
        payload=payload,
        metadata={},
        workspace_id="ws_1"
    )
    return (seq, evt)


def test_t5_idempotency(store):
    engine = CognitiveMemoryEngine(store)
    mem_id = "mem_1"
    prop_id = "prop_1"

    seq, evt = create_event("CognitiveMemoryProposed", 1, mem_id, "Test content", proposal_event_id=prop_id)
    engine.process_event(evt, seq)

    # Process identical event again
    engine.process_event(evt, seq)

    # Verify only one row exists
    state = store.get_canonical_state()
    assert len(state["memories"]) == 1
    assert state["memories"][0]["memory_id"] == mem_id


def test_t5b_idempotency_conflict(store):
    engine = CognitiveMemoryEngine(store)
    mem_id = "mem_1"
    prop_id = "prop_1"

    seq1, evt1 = create_event("CognitiveMemoryProposed", 1, mem_id, "Content X", proposal_event_id=prop_id)
    engine.process_event(evt1, seq1)

    # Process incompatible payload with same proposal_event_id
    seq2, evt2 = create_event("CognitiveMemoryProposed", 2, "mem_999", "Content Y", proposal_event_id=prop_id)

    with pytest.raises(ValueError, match="Idempotency conflict"):
        engine.process_event(evt2, seq2)

    # Verify original state remains intact
    state = store.get_canonical_state()
    assert len(state["memories"]) == 1
    assert state["memories"][0]["memory_id"] == mem_id
    assert state["memories"][0]["content"] == "Content X"


class DummyEventStore:
    def __init__(self, events):
        self.events = events
    def get_events_after(self, seq, event_types):
        return [e for e in self.events if e[0] > seq and e[1].event_type in event_types]

def test_t6_full_read_model_recovery(store):
    events = [
        create_event("CognitiveMemoryProposed", 1, "m1", "Content 1"),
        create_event("CognitiveMemoryProposed", 2, "m2", "Content 2"),
        create_event("CognitiveMemoryActivated", 3, "m1", proposal_event_id="act_1"),
    ]

    engine = CognitiveMemoryEngine(store)
    engine.replay_from_store(DummyEventStore(events))

    state_before = store.get_canonical_state()

    # Delete DB and recreate
    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)

    store2 = CognitiveMemoryStore(db_path=DB_PATH)
    engine2 = CognitiveMemoryEngine(store2)
    engine2.replay_from_store(DummyEventStore(events))

    state_after = store2.get_canonical_state()
    assert state_before == state_after

    # FTS consistency check
    assert len(state_after["fts"]) == 2
    assert state_after["checkpoint"] == 3


def test_t6b_forgotten_survives_replay(store):
    prop_id = "p1"
    events = [
        create_event("CognitiveMemoryProposed", 1, "m1", "Forget me", proposal_event_id=prop_id),
        create_event("CognitiveMemoryForgotten", 2, "m1", proposal_event_id="forget_evt_1"),
    ]

    engine = CognitiveMemoryEngine(store)
    engine.replay_from_store(DummyEventStore(events))

    # Delete DB and recreate
    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)

    store2 = CognitiveMemoryStore(db_path=DB_PATH)
    engine2 = CognitiveMemoryEngine(store2)
    engine2.replay_from_store(DummyEventStore(events))

    state = store2.get_canonical_state()

    # The memory row is retained in FORGOTTEN state
    assert len(state["memories"]) == 1
    assert state["memories"][0]["lifecycle"] == "FORGOTTEN"

    # The FTS index must be purged
    assert len(state["fts"]) == 0
    assert state["checkpoint"] == 2


def test_t9_atomic_projection_checkpoint(store):
    engine = CognitiveMemoryEngine(store)
    seq, evt = create_event("CognitiveMemoryProposed", 1, "m1", "Atomic test")

    # Enable test seam for fault injection
    store._simulate_checkpoint_failure_for_test = True

    with pytest.raises(sqlite3.DatabaseError, match="Simulated checkpoint failure"):
        engine.process_event(evt, seq)

    # Verify DB state: Memory was NOT written, and checkpoint was NOT advanced
    state = store.get_canonical_state()
    assert len(state["memories"]) == 0
    assert state["checkpoint"] == 0


def test_t10_exact_replay_identity(store):
    events = [
        create_event("CognitiveMemoryProposed", 1, "m1", "C1"),
        create_event("CognitiveMemoryProposed", 2, "m2", "C2"),
        create_event("CognitiveMemoryActivated", 3, "m1", proposal_event_id="dummy1"),
        create_event("CognitiveMemoryArchived", 4, "m2", proposal_event_id="dummy2")
    ]

    engine1 = CognitiveMemoryEngine(store)
    engine1.replay_from_store(DummyEventStore(events))
    state1 = store.get_canonical_state()

    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)

    store2 = CognitiveMemoryStore(db_path=DB_PATH)
    engine2 = CognitiveMemoryEngine(store2)
    engine2.replay_from_store(DummyEventStore(events))
    state2 = store2.get_canonical_state()

    assert state1 == state2

def test_t11_semantic_collision(store):
    engine = CognitiveMemoryEngine(store)

    # Two identical payloads with different identities (two distinct agents found the same thing)
    seq1, evt1 = create_event("CognitiveMemoryProposed", 1, "m1", "Identical knowledge", proposal_event_id="prop1")
    seq2, evt2 = create_event("CognitiveMemoryProposed", 2, "m2", "Identical knowledge", proposal_event_id="prop2")

    # Both have same content and causation_id
    engine.process_event(evt1, seq1)
    engine.process_event(evt2, seq2)

    state = store.get_canonical_state()
    assert len(state["memories"]) == 2
    assert state["memories"][0]["memory_id"] == "m1"
    assert state["memories"][1]["memory_id"] == "m2"
def test_t6c_lifecycle_transitions(store):
    engine = CognitiveMemoryEngine(store)

    # PROPOSED
    seq1, evt1 = create_event("CognitiveMemoryProposed", 1, "mem_trans", "Test content")
    engine.process_event(evt1, seq1)

    def assert_integrity(state, expected_lifecycle, expect_fts):
        mem = state["memories"][0]
        assert mem["memory_id"] == "mem_trans"
        assert mem["proposal_event_id"] == evt1.proposal_event_id if hasattr(evt1, "proposal_event_id") else evt1.event_id
        assert mem["workspace_id"] == evt1.workspace_id
        assert mem["correlation_id"] == evt1.correlation_id
        assert mem["causation_id"] == evt1.causation_id
        assert mem["type"] == "FACT"
        assert mem["content"] == "Test content"
        assert mem["lifecycle"] == expected_lifecycle
        if expect_fts:
            assert len(state["fts"]) == 1
            assert state["fts"][0]["content"] == "Test content"
            assert state["fts"][0]["memory_id"] == "mem_trans"
        else:
            assert len(state["fts"]) == 0

    # Validate PROPOSED
    state = store.get_canonical_state()
    assert_integrity(state, "PROPOSED", True)
    assert state["checkpoint"] == 1

    # ACTIVE
    seq2, evt2 = create_event("CognitiveMemoryActivated", 2, "mem_trans")
    engine.process_event(evt2, seq2)
    state = store.get_canonical_state()
    assert_integrity(state, "ACTIVE", True)
    assert state["checkpoint"] == 2

    # ARCHIVED
    seq3, evt3 = create_event("CognitiveMemoryArchived", 3, "mem_trans")
    engine.process_event(evt3, seq3)
    state = store.get_canonical_state()
    assert_integrity(state, "ARCHIVED", True)
    assert state["checkpoint"] == 3

    # FORGOTTEN
    seq4, evt4 = create_event("CognitiveMemoryForgotten", 4, "mem_trans")
    engine.process_event(evt4, seq4)
    state = store.get_canonical_state()
    assert_integrity(state, "FORGOTTEN", False)
    assert state["checkpoint"] == 4

def test_t6d_invalid_transitions(store):
    engine = CognitiveMemoryEngine(store)

    # Put in FORGOTTEN state
    seq1, evt1 = create_event("CognitiveMemoryProposed", 1, "mem_inv", "Inv content")
    engine.process_event(evt1, seq1)
    seq2, evt2 = create_event("CognitiveMemoryForgotten", 2, "mem_inv")
    engine.process_event(evt2, seq2)

    state_before = store.get_canonical_state()
    assert state_before["checkpoint"] == 2

    # Try to ACTIVATE from FORGOTTEN
    seq3, evt3 = create_event("CognitiveMemoryActivated", 3, "mem_inv")
    with pytest.raises(ValueError, match="Invalid transition"):
        engine.process_event(evt3, seq3)

    state_after = store.get_canonical_state()
    assert state_after == state_before # Must be perfectly uncorrupted
    assert state_after["checkpoint"] == 2 # Checkpoint not advanced
