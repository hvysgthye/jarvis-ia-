from jarvis.events.contracts import SystemEvent
from jarvis.events.subscribers import EventSubscriber
from jarvis.memory.engine import MemoryEngine
from jarvis.memory.contracts import MemoryType

class MemorySubscriber(EventSubscriber):
    def __init__(self, engine: MemoryEngine):
        self._engine = engine

    def handle_event(self, event: SystemEvent) -> None:
        if event.event_type == "AgentCompleted":
            # Extraer resultados útiles
            output = event.payload.get("output", "")
            if output:
                self._engine.evaluate_and_store(
                    workspace_id=event.workspace_id,
                    content=output,
                    proposed_type=MemoryType.TEMPORAL,
                    metadata={"source_event": event.event_type, "causation_id": event.causation_id}
                )
        elif event.event_type == "MissionCompleted":
            # Consolidar algo relevante
            pass
