import time
import json
import logging
from types import MappingProxyType

from jarvis.events.contracts import SystemEvent
from jarvis.events.subscribers import EventSubscriber
from jarvis.events.event_bus import SystemEventBus
from jarvis.memory.contracts import MemoryType, MemoryItem, MemoryQuery
from jarvis.memory.engine import MemoryEngine
from jarvis.cognition.engine import CognitiveEngine

from .contracts import Experience, Pattern, Skill

logger = logging.getLogger("LearningEngine")

class LearningEngine(EventSubscriber):
    """
    Motor de aprendizaje que consume eventos pasivamente, extrae experiencias
    y consolida patrones y skills en la memoria vectorial.
    """
    @property
    def pool_type(self):
        from jarvis.events.subscribers import SubscriberPool
        return SubscriberPool.IO_BOUND

    def __init__(self, event_bus: SystemEventBus, memory_engine: MemoryEngine, cognitive_engine: CognitiveEngine):
        self._event_bus = event_bus
        self._memory = memory_engine
        self._cognition = cognitive_engine
        
        # Suscribirse a eventos reales de AgentExecutor, Swarm y Reflection
        self._event_bus.subscribe("AgentCompleted", self)
        self._event_bus.subscribe("AgentFailed", self)
        self._event_bus.subscribe("AgentTaskCompleted", self)
        self._event_bus.subscribe("AgentTaskFailed", self)
        self._event_bus.subscribe("ReflectionReport", self)

    def handle_event(self, event: SystemEvent) -> None:
        """Procesa eventos de forma asincrona y fail-closed."""
        try:
            self._process_event(event)
        except Exception as e:
            # Fail-Closed: Si el aprendizaje falla, no corrompemos el evento ni crasheamos el Swarm.
            logger.error(f"Learning failure on event {event.event_id}: {e}")

    def _process_event(self, event: SystemEvent) -> None:
        # 1. Collector: Construir Experience
        if event.event_type in ("AgentCompleted", "AgentFailed", "AgentTaskCompleted", "AgentTaskFailed"):
            default_success = event.event_type in ("AgentCompleted", "AgentTaskCompleted")
            success = bool(event.payload.get("success", default_success))
            action_taken = str(
                event.payload.get("task_id")
                or event.payload.get("capability")
                or event.payload.get("agent_type")
                or "unknown_task"
            )
            raw_metrics = event.payload.get("data", {})
            metrics = raw_metrics if isinstance(raw_metrics, dict) else {}
        elif event.event_type == "ReflectionReport":
            success = True
            action_taken = "reflection"
            metrics = {"patterns": len(event.payload.get("patterns_identified", []))}
        else:
            return

        # Deterministic IDs
        exp_id = f"exp_{event.correlation_id}_{event.causation_id}_{event.event_id[-4:]}"
        
        experience = Experience(
            experience_id=exp_id,
            workspace_id=event.workspace_id,
            causation_id=event.causation_id,
            correlation_id=event.correlation_id,
            action_taken=action_taken,
            success=success,
            performance_metrics=MappingProxyType(metrics),
            timestamp=event.timestamp
        )

        # Persistir Experience en MemoryEngine (EPISODIC)
        exp_content = json.dumps({
            "action": experience.action_taken,
            "success": experience.success,
            "metrics": dict(experience.performance_metrics)
        })
        
        exp_item = MemoryItem(
            memory_id=experience.experience_id,
            workspace_id=experience.workspace_id,
            memory_type=MemoryType.EPISODIC,
            content=exp_content,
            tags=("learning", "experience"),
            metadata=MappingProxyType({
                "causation_id": experience.causation_id,
                "correlation_id": experience.correlation_id,
                "timestamp": experience.timestamp
            }),
            timestamp=experience.timestamp
        )
        self._memory.save_confirmed_item(exp_item)

        # 2. Pattern Detector
        self._detect_and_consolidate_patterns(experience)

    def _detect_and_consolidate_patterns(self, new_exp: Experience) -> None:
        # Recuperar experiencias semanticas similares en el MISMO workspace
        query = MemoryQuery(
            workspace_id=new_exp.workspace_id,
            query_text=new_exp.action_taken,
            memory_types=(MemoryType.EPISODIC,),
            limit=5
        )
        query_result = self._memory.query_context(query)
        
        items = list(query_result.items)
        if len(items) < 3:
            return # Evidencia insuficiente para patron
            
        # Ordenamiento determinista para que el resultado cognitivo no dependa del orden de llegada (race conditions)
        items.sort(key=lambda x: (x.timestamp, x.memory_id))
        
        experiences_data = []
        source_ids = []
        for it in items:
            source_ids.append(it.memory_id)
            experiences_data.append({
                "exp_id": it.memory_id,
                "content": it.content,
                "causation_id": it.metadata.get("causation_id")
            })

        # Utilizar Cognitive Translation Layer para detectar el patron
        req = self._cognition.reasoning._prompt_builder.build_pattern_detection_request(experiences_data)
        res = self._cognition.reasoning._adapter.generate(req)
        
        try:
            parsed = self._cognition.reasoning._output_parser.parse_pattern_detection_response(res.text_output)
        except Exception as e:
            # Si el adapter falla o hay un json invalido, fail-closed
            raise RuntimeError(f"Cognitive adapter parsing failed: {e}")
            
        # Identificador determinista basado en la evidencia ordenada
        import hashlib
        hash_str = "_".join(source_ids).encode('utf-8')
        pat_hash = hashlib.sha256(hash_str).hexdigest()[:8]
        pat_id = f"pat_{pat_hash}"
        
        pattern = Pattern(
            pattern_id=pat_id,
            workspace_id=new_exp.workspace_id,
            causation_id=new_exp.causation_id,
            correlation_id=new_exp.correlation_id,
            pattern_type=parsed["pattern_type"],
            description=parsed["description"],
            confidence=parsed["confidence"],
            source_experience_ids=tuple(source_ids)
        )
        
        pat_item = MemoryItem(
            memory_id=pattern.pattern_id,
            workspace_id=pattern.workspace_id,
            memory_type=MemoryType.SEMANTIC,
            content=json.dumps({
                "pattern_type": pattern.pattern_type,
                "description": pattern.description,
                "confidence": pattern.confidence,
                "sources": list(pattern.source_experience_ids)
            }),
            tags=("learning", "pattern"),
            metadata=MappingProxyType({
                "causation_id": pattern.causation_id,
                "correlation_id": pattern.correlation_id
            }),
            timestamp=time.time()
        )
        self._memory.save_confirmed_item(pat_item)
        
        # 3. Skill Evaluator
        self._evaluate_skill(pattern)

    def _evaluate_skill(self, pattern: Pattern) -> None:
        # Politica estricta: solo crear Skill si la confianza > 0.85 y evidencia >= 3
        if pattern.confidence < 0.85 or len(pattern.source_experience_ids) < 3:
            return
            
        skill_id = f"sk_{pattern.pattern_id.split('_')[1]}"
        skill = Skill(
            skill_id=skill_id,
            workspace_id=pattern.workspace_id,
            causation_id=pattern.causation_id,
            correlation_id=pattern.correlation_id,
            name=f"Skill_{pattern.pattern_type}",
            description=pattern.description,
            steps=("Step 1: Analyze context", "Step 2: Apply pattern", "Step 3: Verify success"),
            source_pattern_id=pattern.pattern_id
        )
        
        skill_item = MemoryItem(
            memory_id=skill.skill_id,
            workspace_id=skill.workspace_id,
            memory_type=MemoryType.PROCEDURAL,
            content=json.dumps({
                "name": skill.name,
                "description": skill.description,
                "steps": list(skill.steps),
                "source_pattern": skill.source_pattern_id
            }),
            tags=("learning", "skill"),
            metadata=MappingProxyType({
                "causation_id": skill.causation_id,
                "correlation_id": skill.correlation_id
            }),
            timestamp=time.time()
        )
        self._memory.save_confirmed_item(skill_item)