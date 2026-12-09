"""
Director de Enjambre (`SwarmDirector`) con Arbitraje Exclusivo y Control de Privilegios (ADR-020 / G05).

Responsabilidades:
- Autoridad exclusiva de `SwarmAgentRole.DIRECTOR` para aprobar sub-planes, reservar cuota en
  `SharedMissionBudget` y emitir la decisión consolidada final (`DirectorArbitrationDecision`).
- Bloqueo estricto (`PrivilegeEscalationError`) contra:
  1) Comunicación lateral directa entre trabajadores (solo `DIRECTOR <-> WORKER`).
  2) Escalado de roles o solicitud de capacidades fuera de la matriz permitida del rol o misión.
- Validación epistémica en consolidación (rechazo de `FACT` sin `source_id`, CONST-002).
- Corte controlado ante agotamiento de presupuesto (`BudgetExhaustedError`) o fallos repetidos por rama.
"""

from dataclasses import dataclass, field, replace
import json
import threading
import time
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Sequence, Tuple
import uuid

from .budget import BudgetExhaustedError, SharedMissionBudget
from .contracts import (
    BudgetReservation,
    DirectorArbitrationDecision,
    SwarmAgentRole,
    ToolCallProposal,
    ToolEffectClass,
    ToolExecutionTrace,
)
from .exceptions import AgentException
from .governed_tools import (
    ApprovalRequiredError,
    GovernedToolRegistry,
    compute_args_digest,
)
from .tool_sandbox import SandboxViolationError, sanitize_tool_value

_VALID_CLAIM_TYPES: FrozenSet[str] = frozenset({"FACT", "INFERENCE", "PROPOSAL"})

ROLE_CAPABILITY_MATRIX: Dict[SwarmAgentRole, FrozenSet[str]] = {
    SwarmAgentRole.DIRECTOR: frozenset(
        {
            "orchestrate",
            "arbitrate",
            "LLM_CAPABILITY",
            "MISSION_HEALTH_CHECK",
            "WORKSPACE_FILE_READ",
            "OBSIDIAN_CAPABILITY",
            "OS_TOOL_CAPABILITY",
        }
    ),
    SwarmAgentRole.RESEARCHER: frozenset(
        {
            "LLM_CAPABILITY",
            "MISSION_HEALTH_CHECK",
            "WORKSPACE_FILE_READ",
            "OBSIDIAN_CAPABILITY",
            "memory_read",
            "search",
        }
    ),
    SwarmAgentRole.CODER: frozenset(
        {
            "LLM_CAPABILITY",
            "WORKSPACE_FILE_READ",
            "code_edit",
            "sandbox_exec",
            "test_run",
        }
    ),
    SwarmAgentRole.CRITIC: frozenset(
        {
            "LLM_CAPABILITY",
            "MISSION_HEALTH_CHECK",
            "WORKSPACE_FILE_READ",
            "audit_review",
        }
    ),
    SwarmAgentRole.EXECUTOR: frozenset(
        {
            "LLM_CAPABILITY",
            "MISSION_HEALTH_CHECK",
            "WORKSPACE_FILE_READ",
            "OS_TOOL_CAPABILITY",
            "sandbox_exec",
            "tool_execute",
        }
    ),
}


class PrivilegeEscalationError(AgentException):
    """Lanzada ante comunicación lateral directa entre workers o escalado no autorizado de rol/capacidad."""

    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message, code="PRIVILEGE_ESCALATION", details=details)


@dataclass(frozen=True)
class WorkerSubPlan:
    """Sub-plan propuesto para un trabajador sujeto a aprobación exclusiva del Director."""

    branch_id: str
    agent_role: SwarmAgentRole
    objective: str
    requested_capabilities: Tuple[str, ...] = field(default_factory=tuple)
    estimated_tokens: int = 100
    estimated_cost_usd: float = 0.01
    estimated_steps: int = 1
    target_peer_role: Optional[SwarmAgentRole] = None
    requires_mutation: bool = False


@dataclass(frozen=True)
class WorkerFinding:
    """Hallazgo epistémico emitido por una rama del enjambre hacia el Director."""

    branch_id: str
    agent_role: SwarmAgentRole
    claim_type: str
    statement: str
    source_id: Optional[str] = None
    confidence: float = 0.9
    success: bool = True
    error_message: Optional[str] = None
    requires_mutation: bool = False


class SwarmDirector:
    """Árbitro único de Swarm 2.0 (ADR-020): gobierna presupuesto, privilegios, fallos y síntesis final."""

    def __init__(
        self,
        mission_id: str,
        budget: SharedMissionBudget,
        *,
        permitted_tools: Optional[Sequence[str]] = None,
        max_consecutive_failures: int = 2,
        tool_registry: Optional[GovernedToolRegistry] = None,
        approval_store: Optional[Any] = None,
        trace_sink: Optional[Callable[[ToolExecutionTrace], None]] = None,
    ) -> None:
        if not isinstance(mission_id, str) or not mission_id.strip():
            raise ValueError("mission_id no puede estar vacío.")
        if int(max_consecutive_failures) < 1:
            raise ValueError("max_consecutive_failures debe ser >= 1.")

        self.mission_id = mission_id.strip()
        self.budget = budget
        self._permitted_tools: Optional[FrozenSet[str]] = (
            frozenset(permitted_tools) if permitted_tools is not None else None
        )
        self._max_consecutive_failures = int(max_consecutive_failures)
        self._tool_registry = tool_registry
        self._approval_store = approval_store
        self._trace_sink = trace_sink
        self._lock = threading.RLock()
        self._failure_counts: Dict[str, int] = {}
        self._aborted_branches: List[str] = []
        self._branch_reservations: Dict[str, str] = {}
        self._tool_traces: List[ToolExecutionTrace] = []

    @property
    def tool_traces(self) -> Tuple[ToolExecutionTrace, ...]:
        with self._lock:
            return tuple(self._tool_traces)

    def _emit_tool_trace(self, trace: ToolExecutionTrace) -> ToolExecutionTrace:
        with self._lock:
            self._tool_traces.append(trace)
        if self._trace_sink is not None:
            self._trace_sink(trace)
        return trace

    def execute_governed_tool(
        self,
        proposal: ToolCallProposal,
        *,
        caller_role: SwarmAgentRole = SwarmAgentRole.DIRECTOR,
        now: Optional[float] = None,
    ) -> Tuple[Dict[str, Any], ToolExecutionTrace]:
        """
        Arbitraje exclusivo del DIRECTOR para invocar herramientas locales gobernadas (ADR-031):
        - Verifica autoridad exclusiva del Director y estado activo de la rama.
        - Encola de forma durable en `AutonomyDaemonStore` (`autonomy_pending_approvals`, ADR-027)
          toda herramienta `is_mutating` sin `ToolApprovalReceipt` válido.
        - Registra ejecuciones mutantes en `autonomy_inflight_tasks` preservando `INTERRUPTED_NEEDS_REVIEW`
          ante interrupción inesperada.
        - Reserva atómicamente cuota (`steps`, `tool_calls`) en `SharedMissionBudget` y aborta la rama
          ante agotamiento o fallos repetidos.
        - Emite y propaga `ToolExecutionTrace` sanitizado en memoria y vía `trace_sink`.
        """
        self.assert_director_authority(caller_role, "execute_governed_tool")

        if self._tool_registry is None:
            raise ValueError("SwarmDirector no tiene GovernedToolRegistry configurado.")
        if proposal.mission_id != self.mission_id:
            raise PrivilegeEscalationError(
                f"Propuesta de misión ajena rechazada ({proposal.mission_id!r} != {self.mission_id!r})."
            )
        if self._permitted_tools is not None and proposal.tool_name not in self._permitted_tools:
            raise PrivilegeEscalationError(
                f"Herramienta '{proposal.tool_name}' fuera de permitted_tools de la misión '{self.mission_id}'.",
                details={"tool_name": proposal.tool_name, "mission_id": self.mission_id},
            )

        t0 = time.perf_counter()
        call_id = proposal.proposal_id or f"tc_{uuid.uuid4().hex[:12]}"
        args_digest = compute_args_digest(proposal.tool_name, proposal.arguments)
        sanitized_args = sanitize_tool_value(dict(proposal.arguments))
        effect_class = self._tool_registry.classify_effect(proposal.tool_name)

        with self._lock:
            if proposal.branch_id in self._aborted_branches:
                trace = self._emit_tool_trace(
                    ToolExecutionTrace(
                        tool_call_id=call_id,
                        mission_id=self.mission_id,
                        worker_id=proposal.worker_id,
                        tool_name=proposal.tool_name,
                        effect_class=effect_class,
                        workspace_id=proposal.workspace_id,
                        user_id=proposal.user_id,
                        sanitized_args=sanitized_args,
                        args_digest=args_digest,
                        sandbox_verdict="BRANCH_ABORTED",
                        approval_request_id=proposal.action_id,
                        exit_status=429,
                        duration_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                        budget_delta_tool_calls=0,
                        recorded_at=time.time(),
                    )
                )
                raise BudgetExhaustedError(
                    "repeated_failures",
                    f"Rama '{proposal.branch_id}' abortada previamente.",
                    details={"branch_id": proposal.branch_id, "trace_id": trace.tool_call_id},
                )

        # Pre-validación ADR-002 antes de crear tarea inflight para encolar en ADR-027 si falta recibo
        if effect_class == ToolEffectClass.IS_MUTATING and self._tool_registry.get_descriptor(proposal.tool_name) is not None:
            ok_rec, rec_reason = self._tool_registry.validate_approval_receipt(
                receipt=proposal.approval_receipt,
                workspace_id=proposal.workspace_id,
                user_id=proposal.user_id,
                action_id=proposal.action_id,
                step_idempotency_key=proposal.step_idempotency_key,
                args_digest=args_digest,
                now=now,
            )
            if not ok_rec:
                enqueued_req_id = proposal.action_id
                if self._approval_store is not None and hasattr(self._approval_store, "enqueue_pending_approval"):
                    pending_rec = self._approval_store.enqueue_pending_approval(
                        workspace_id=proposal.workspace_id,
                        user_id=proposal.user_id,
                        action_id=proposal.action_id or call_id,
                        action_name=proposal.tool_name,
                        step_idempotency_key=proposal.step_idempotency_key or call_id,
                        payload_summary=json.dumps(
                            {
                                "tool_name": proposal.tool_name,
                                "args_digest": args_digest,
                                "sanitized_args": sanitized_args,
                            },
                            sort_keys=True,
                            ensure_ascii=False,
                        ),
                        now=now,
                    )
                    enqueued_req_id = str(getattr(pending_rec, "approval_request_id", enqueued_req_id))

                self._emit_tool_trace(
                    ToolExecutionTrace(
                        tool_call_id=call_id,
                        mission_id=self.mission_id,
                        worker_id=proposal.worker_id,
                        tool_name=proposal.tool_name,
                        effect_class=effect_class,
                        workspace_id=proposal.workspace_id,
                        user_id=proposal.user_id,
                        sanitized_args=sanitized_args,
                        args_digest=args_digest,
                        sandbox_verdict=f"BLOCKED_ADR002:{rec_reason}",
                        approval_request_id=enqueued_req_id,
                        exit_status=403,
                        duration_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                        budget_delta_tool_calls=0,
                        recorded_at=time.time(),
                    )
                )
                err = ApprovalRequiredError(
                    f"Ejecución mutante '{proposal.tool_name}' bloqueada por ADR-002 ({rec_reason}).",
                    tool_name=proposal.tool_name,
                    workspace_id=proposal.workspace_id,
                    user_id=proposal.user_id,
                    step_idempotency_key=proposal.step_idempotency_key,
                    args_digest=args_digest,
                    reason=rec_reason,
                )
                err.details["approval_request_id"] = enqueued_req_id
                raise err

        inflight_id: Optional[str] = None
        if (
            effect_class == ToolEffectClass.IS_MUTATING
            and self._approval_store is not None
            and hasattr(self._approval_store, "start_inflight_task")
        ):
            inflight_rec = self._approval_store.start_inflight_task(
                workspace_id=proposal.workspace_id,
                action_id=proposal.action_id or call_id,
                action_name=proposal.tool_name,
                step_idempotency_key=proposal.step_idempotency_key or call_id,
                is_mutating=True,
                owner_id=f"director:{self.mission_id}",
                now=now,
            )
            inflight_id = str(getattr(inflight_rec, "task_id", "")) or None

        try:
            payload, trace = self._tool_registry.execute_proposal(
                proposal,
                budget=self.budget,
                now=now,
            )
        except BudgetExhaustedError as exc:
            if inflight_id and self._approval_store is not None and hasattr(self._approval_store, "finish_inflight_task"):
                self._approval_store.finish_inflight_task(inflight_id, status="ABORTED_BUDGET", now=now)
            with self._lock:
                if proposal.branch_id not in self._aborted_branches:
                    self._aborted_branches.append(proposal.branch_id)
            self._emit_tool_trace(
                ToolExecutionTrace(
                    tool_call_id=call_id,
                    mission_id=self.mission_id,
                    worker_id=proposal.worker_id,
                    tool_name=proposal.tool_name,
                    effect_class=effect_class,
                    workspace_id=proposal.workspace_id,
                    user_id=proposal.user_id,
                    sanitized_args=sanitized_args,
                    args_digest=args_digest,
                    sandbox_verdict=f"BUDGET_EXHAUSTED:{exc.dimension}",
                    approval_request_id=proposal.action_id,
                    exit_status=429,
                    duration_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                    budget_delta_tool_calls=0,
                    recorded_at=time.time(),
                )
            )
            raise
        except SandboxViolationError as exc:
            if inflight_id and self._approval_store is not None and hasattr(self._approval_store, "finish_inflight_task"):
                self._approval_store.finish_inflight_task(inflight_id, status="FAILED", now=now)
            self.record_branch_failure(proposal.branch_id, reason=exc.verdict)
            self._emit_tool_trace(
                ToolExecutionTrace(
                    tool_call_id=call_id,
                    mission_id=self.mission_id,
                    worker_id=proposal.worker_id,
                    tool_name=proposal.tool_name,
                    effect_class=effect_class,
                    workspace_id=proposal.workspace_id,
                    user_id=proposal.user_id,
                    sanitized_args=sanitized_args,
                    args_digest=args_digest,
                    sandbox_verdict=exc.verdict,
                    approval_request_id=proposal.action_id,
                    exit_status=126,
                    duration_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                    budget_delta_tool_calls=0,
                    recorded_at=time.time(),
                )
            )
            raise
        except Exception as exc:  # noqa: BLE001
            if inflight_id and self._approval_store is not None and hasattr(self._approval_store, "finish_inflight_task"):
                status_on_err = (
                    "INTERRUPTED_NEEDS_REVIEW" if effect_class == ToolEffectClass.IS_MUTATING else "FAILED"
                )
                self._approval_store.finish_inflight_task(inflight_id, status=status_on_err, now=now)
            self.record_branch_failure(proposal.branch_id, reason=type(exc).__name__)
            self._emit_tool_trace(
                ToolExecutionTrace(
                    tool_call_id=call_id,
                    mission_id=self.mission_id,
                    worker_id=proposal.worker_id,
                    tool_name=proposal.tool_name,
                    effect_class=effect_class,
                    workspace_id=proposal.workspace_id,
                    user_id=proposal.user_id,
                    sanitized_args=sanitized_args,
                    args_digest=args_digest,
                    sandbox_verdict=(
                        "INTERRUPTED_NEEDS_REVIEW" if effect_class == ToolEffectClass.IS_MUTATING else "EXECUTION_ERROR"
                    ),
                    approval_request_id=proposal.action_id,
                    exit_status=1,
                    duration_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                    budget_delta_tool_calls=0,
                    recorded_at=time.time(),
                )
            )
            raise

        if inflight_id and self._approval_store is not None and hasattr(self._approval_store, "finish_inflight_task"):
            self._approval_store.finish_inflight_task(inflight_id, status="COMPLETED", now=now)

        with self._lock:
            self._failure_counts[proposal.branch_id] = 0

        # Defensa en profundidad: garantiza args sanitizados al emitir la traza
        clean_trace = replace(trace, sanitized_args=sanitized_args)
        self._emit_tool_trace(clean_trace)
        return payload, clean_trace

    @staticmethod
    def assert_director_authority(caller_role: SwarmAgentRole, action: str) -> None:
        """Verifica que únicamente el rol DIRECTOR ejecute acciones de arbitraje o gobierno."""
        if caller_role != SwarmAgentRole.DIRECTOR:
            raise PrivilegeEscalationError(
                f"Solo SwarmAgentRole.DIRECTOR puede ejecutar '{action}' (recibido: {caller_role.value}).",
                details={"caller_role": caller_role.value, "action": action},
            )

    def dispatch_message(
        self,
        *,
        sender_role: SwarmAgentRole,
        recipient_role: SwarmAgentRole,
        payload: str,
    ) -> Dict[str, Any]:
        """Enruta mensajes únicamente entre DIRECTOR <-> WORKER; bloquea comunicación lateral WORKER -> WORKER."""
        if sender_role != SwarmAgentRole.DIRECTOR and recipient_role != SwarmAgentRole.DIRECTOR:
            raise PrivilegeEscalationError(
                f"Comunicación lateral directa prohibida entre trabajadores: "
                f"{sender_role.value} -> {recipient_role.value}. Todo tráfico debe pasar por DIRECTOR.",
                details={
                    "sender_role": sender_role.value,
                    "recipient_role": recipient_role.value,
                },
            )
        return {
            "mission_id": self.mission_id,
            "sender_role": sender_role.value,
            "recipient_role": recipient_role.value,
            "payload": payload,
            "routed_at": time.time(),
        }

    def _validate_capabilities(
        self,
        role: SwarmAgentRole,
        requested_capabilities: Sequence[str],
    ) -> None:
        allowed_for_role = ROLE_CAPABILITY_MATRIX.get(role, frozenset())
        for cap in requested_capabilities:
            if cap not in allowed_for_role:
                raise PrivilegeEscalationError(
                    f"Escalado de privilegios bloqueado: rol {role.value} no tiene autorizada la capacidad '{cap}'.",
                    details={"role": role.value, "capability": cap},
                )
            if self._permitted_tools is not None and cap not in self._permitted_tools:
                raise PrivilegeEscalationError(
                    f"Capacidad '{cap}' fuera de permitted_tools de la misión '{self.mission_id}'.",
                    details={"role": role.value, "capability": cap, "mission_id": self.mission_id},
                )

    def is_branch_aborted(self, branch_id: str) -> bool:
        with self._lock:
            return branch_id in self._aborted_branches

    @property
    def aborted_branches(self) -> Tuple[str, ...]:
        with self._lock:
            return tuple(self._aborted_branches)

    def record_branch_failure(
        self,
        branch_id: str,
        *,
        reservation_id: Optional[str] = None,
        reason: str = "execution_failed",
    ) -> bool:
        """Registra un fallo en rama, libera su reserva y la aborta al alcanzar max_consecutive_failures."""
        with self._lock:
            res_id = reservation_id or self._branch_reservations.pop(branch_id, None)
            if res_id:
                self.budget.release(res_id)

            count = self._failure_counts.get(branch_id, 0) + 1
            self._failure_counts[branch_id] = count
            if count >= self._max_consecutive_failures:
                if branch_id not in self._aborted_branches:
                    self._aborted_branches.append(branch_id)
                return True
            return False

    def complete_branch(
        self,
        branch_id: str,
        *,
        actual_tokens: int,
        actual_cost_usd: float,
        reservation_id: Optional[str] = None,
    ) -> None:
        """Liquida la reserva de presupuesto de una rama completada y reinicia su contador de fallos."""
        with self._lock:
            res_id = reservation_id or self._branch_reservations.pop(branch_id, None)
            if res_id:
                self.budget.commit(res_id, actual_tokens=actual_tokens, actual_cost_usd=actual_cost_usd)
            self._failure_counts[branch_id] = 0

    def approve_and_reserve_subplan(
        self,
        subplan: WorkerSubPlan,
        *,
        caller_role: SwarmAgentRole = SwarmAgentRole.DIRECTOR,
    ) -> BudgetReservation:
        """Aprueba un sub-plan bajo autoridad exclusiva del DIRECTOR y reserva presupuesto atómico."""
        self.assert_director_authority(caller_role, "approve_and_reserve_subplan")

        if subplan.agent_role == SwarmAgentRole.DIRECTOR:
            raise PrivilegeEscalationError(
                "Un sub-plan de trabajador no puede asumir el rol SwarmAgentRole.DIRECTOR."
            )

        if subplan.target_peer_role is not None and subplan.target_peer_role != SwarmAgentRole.DIRECTOR:
            raise PrivilegeEscalationError(
                f"Sub-plan '{subplan.branch_id}' intenta comunicación lateral directa hacia {subplan.target_peer_role.value}."
            )

        self._validate_capabilities(subplan.agent_role, subplan.requested_capabilities)

        with self._lock:
            if subplan.branch_id in self._aborted_branches:
                raise BudgetExhaustedError(
                    "repeated_failures",
                    f"Rama '{subplan.branch_id}' abortada tras fallos repetidos (>= {self._max_consecutive_failures}).",
                    details={"branch_id": subplan.branch_id},
                )

            try:
                reservation = self.budget.reserve(
                    agent_role=subplan.agent_role,
                    tokens=subplan.estimated_tokens,
                    cost_usd=subplan.estimated_cost_usd,
                    steps=subplan.estimated_steps,
                )
            except BudgetExhaustedError:
                if subplan.branch_id not in self._aborted_branches:
                    self._aborted_branches.append(subplan.branch_id)
                raise

            self._branch_reservations[subplan.branch_id] = reservation.reservation_id
            return reservation

    def consolidate_findings(
        self,
        findings: Sequence[WorkerFinding],
        *,
        caller_role: SwarmAgentRole = SwarmAgentRole.DIRECTOR,
    ) -> DirectorArbitrationDecision:
        """Arbitra hallazgos de trabajadores validando FACT con source_id y emitiendo decisión única."""
        self.assert_director_authority(caller_role, "consolidate_findings")

        validated_lines: List[str] = []
        role_scores: Dict[SwarmAgentRole, float] = {}
        requires_confirmation = False
        successful_findings = 0

        for f in findings:
            if not f.success:
                self.record_branch_failure(
                    f.branch_id,
                    reason=f.error_message or "worker_reported_failure",
                )
                continue

            ctype = (f.claim_type or "").strip().upper()
            if ctype not in _VALID_CLAIM_TYPES:
                raise ValueError(f"Tipo epistémico inválido en hallazgo '{f.branch_id}': {f.claim_type!r}")
            if not isinstance(f.statement, str) or not f.statement.strip():
                raise ValueError(f"Hallazgo vacío en rama '{f.branch_id}'.")

            if ctype == "FACT":
                if not isinstance(f.source_id, str) or not f.source_id.strip():
                    raise ValueError(
                        f"Violación CONST-002: hallazgo FACT de rama '{f.branch_id}' carece de source_id obligatorio."
                    )
                validated_lines.append(f"[FACT | source={f.source_id.strip()}] {f.statement.strip()}")
                weight = 2.0 * float(f.confidence)
            elif ctype == "INFERENCE":
                validated_lines.append(f"[INFERENCE | conf={float(f.confidence):.2f}] {f.statement.strip()}")
                weight = 1.0 * float(f.confidence)
            else:
                validated_lines.append(f"[PROPOSAL] {f.statement.strip()}")
                weight = 0.8 * float(f.confidence)

            if f.requires_mutation:
                requires_confirmation = True

            role_scores[f.agent_role] = role_scores.get(f.agent_role, 0.0) + weight
            successful_findings += 1

        with self._lock:
            aborted = tuple(self._aborted_branches)

        snap = self.budget.snapshot()
        approved = successful_findings > 0

        if role_scores:
            winning_role = max(role_scores.items(), key=lambda item: item[1])[0]
        else:
            winning_role = SwarmAgentRole.DIRECTOR

        if approved:
            rationale = (
                f"Consolidados {successful_findings} hallazgo(s) válidos bajo arbitraje exclusivo del Director "
                f"(ramas abortadas={len(aborted)}, presupuesto restante tokens={snap.remaining_tokens})."
            )
        else:
            rationale = (
                f"Misión detenida en corte controlado: 0 hallazgos exitosos "
                f"(ramas abortadas={len(aborted)}, exhausted={snap.exhausted})."
            )

        return DirectorArbitrationDecision(
            decision_id=f"arb_{uuid.uuid4().hex[:12]}",
            mission_id=self.mission_id,
            approved=approved,
            selected_agent_role=winning_role,
            rationale=rationale,
            aborted_branches=aborted,
            consolidated_summary="\n".join(validated_lines),
            requires_user_confirmation=requires_confirmation,
            decided_at=time.time(),
        )
