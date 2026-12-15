"""
Registro de Herramientas Locales Gobernadas (`GovernedToolRegistry`) (Fase 14.4 — ADR-031).

Garantías:
- Clasificación fail-closed `read_only` vs `is_mutating`: cualquier herramienta no registrada
  o ambigua se clasifica como `ToolEffectClass.IS_MUTATING` y se rechaza si no está registrada.
- Vinculación criptográfica de `HumanApprovalReceipt` / `ToolApprovalReceipt` sobre:
  `(workspace_id, user_id, action_id, step_idempotency_key, args_digest)` con control de expiración
  y consumo de un solo uso (anti-replay).
- Contabilización atómica de cuota `tool_calls` en `SharedMissionBudget`.
- Catálogo inicial con 3 familias:
  1. Filesystem acotado al workspace (`list_files`, `read_file`, `write_file`).
  2. Comandos locales en lista blanca (`run_whitelisted_command`).
  3. Búsqueda documental verificable (`search_verified_rag`, acoplada a `LocalRAGStore` ADR-029 con `source_id`).
"""

import hashlib
import json
import os
import threading
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple
import uuid

from jarvis.rag import LocalRAGStore

from .budget import SharedMissionBudget
from .contracts import (
    GovernedToolDescriptor,
    SandboxExecutionRequest,
    SwarmAgentRole,
    ToolCallProposal,
    ToolEffectClass,
    ToolExecutionTrace,
)
from .exceptions import AgentException
from .tool_sandbox import LocalToolSandbox, SandboxViolationError, sanitize_tool_text, sanitize_tool_value


class ToolGovernanceError(AgentException):
    """Error fail-closed por herramienta no registrada, rol no autorizado o política infringida."""

    def __init__(self, message: str, *, verdict: str = "POLICY_DENIED", details: Optional[Dict[str, Any]] = None) -> None:
        merged = dict(details or {})
        merged["verdict"] = verdict
        super().__init__(message, code="TOOL_GOVERNANCE_ERROR", details=merged)
        self.verdict = verdict


class ApprovalRequiredError(AgentException):
    """Error fail-closed lanzado cuando una herramienta `is_mutating` carece de recibo ADR-002 válido."""

    def __init__(
        self,
        message: str,
        *,
        tool_name: str,
        workspace_id: str,
        user_id: str,
        step_idempotency_key: str,
        args_digest: str,
        reason: str = "MISSING_OR_INVALID_APPROVAL_RECEIPT",
    ) -> None:
        super().__init__(
            message,
            code="ADR002_APPROVAL_REQUIRED",
            details={
                "tool_name": tool_name,
                "workspace_id": workspace_id,
                "user_id": user_id,
                "step_idempotency_key": step_idempotency_key,
                "args_digest": args_digest,
                "reason": reason,
            },
        )
        self.tool_name = tool_name
        self.workspace_id = workspace_id
        self.user_id = user_id
        self.step_idempotency_key = step_idempotency_key
        self.args_digest = args_digest
        self.reason = reason


ToolHandler = Callable[[ToolCallProposal], Tuple[Dict[str, Any], Tuple[str, ...], str, int]]


def compute_args_digest(tool_name: str, arguments: Mapping[str, Any]) -> str:
    """Calcula un digest SHA-256 canónico determinista para vincular aprobaciones ADR-002."""
    canonical = json.dumps(
        {"tool_name": str(tool_name).strip(), "arguments": dict(arguments or {})},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class GovernedToolRegistry:
    """Registro declarativo fail-closed de herramientas locales gobernadas para Swarm 2.0."""

    def __init__(self, sandbox: LocalToolSandbox) -> None:
        self.sandbox = sandbox
        self._lock = threading.RLock()
        self._descriptors: Dict[str, GovernedToolDescriptor] = {}
        self._handlers: Dict[str, ToolHandler] = {}
        self._consumed_receipts: set[str] = set()
        self._traces: List[ToolExecutionTrace] = []

    def register_tool(self, descriptor: GovernedToolDescriptor, handler: ToolHandler) -> None:
        if not descriptor.tool_name or not descriptor.tool_name.strip():
            raise ValueError("tool_name es obligatorio.")
        if not isinstance(descriptor.effect_class, ToolEffectClass):
            raise ValueError("effect_class debe ser ToolEffectClass.READ_ONLY o ToolEffectClass.IS_MUTATING.")
        if not callable(handler):
            raise ValueError("handler debe ser callable.")
        with self._lock:
            self._descriptors[descriptor.tool_name] = descriptor
            self._handlers[descriptor.tool_name] = handler

    def get_descriptor(self, tool_name: str) -> Optional[GovernedToolDescriptor]:
        with self._lock:
            return self._descriptors.get(tool_name)

    def list_descriptors(self) -> Tuple[GovernedToolDescriptor, ...]:
        with self._lock:
            return tuple(self._descriptors[k] for k in sorted(self._descriptors.keys()))

    def list_traces(
        self,
        *,
        workspace_id: Optional[str] = None,
        mission_id: Optional[str] = None,
    ) -> Tuple[ToolExecutionTrace, ...]:
        with self._lock:
            out = [
                t
                for t in self._traces
                if (workspace_id is None or t.workspace_id == workspace_id)
                and (mission_id is None or t.mission_id == mission_id)
            ]
        return tuple(out)

    def classify_effect(self, tool_name: str) -> ToolEffectClass:
        """
        Clasificación estrictamente fail-closed (ADR-031):
        solo una herramienta registrada explícitamente como `READ_ONLY` se trata como `READ_ONLY`;
        cualquier herramienta desconocida o ambigua degrada a `IS_MUTATING`.
        """
        with self._lock:
            desc = self._descriptors.get(tool_name)
        if desc is None or desc.effect_class != ToolEffectClass.READ_ONLY:
            return ToolEffectClass.IS_MUTATING
        return ToolEffectClass.READ_ONLY

    def validate_approval_receipt(
        self,
        *,
        receipt: Any,
        workspace_id: str,
        user_id: str,
        action_id: Optional[str],
        step_idempotency_key: str,
        args_digest: str,
        now: Optional[float] = None,
    ) -> Tuple[bool, str]:
        """Valida vigencia, unicidad y vinculación exacta del recibo ADR-002."""
        if receipt is None:
            return False, "MISSING_RECEIPT"

        ts = time.time() if now is None else float(now)
        rec_id = str(getattr(receipt, "receipt_id", "") or "").strip()
        rec_ws = str(getattr(receipt, "workspace_id", "") or "").strip()
        rec_uid = str(getattr(receipt, "user_id", "") or "").strip()
        rec_action = str(getattr(receipt, "action_id", "") or "").strip()
        rec_skey = str(getattr(receipt, "step_idempotency_key", "") or "").strip()
        rec_digest = str(getattr(receipt, "args_digest", "") or "").strip()
        rec_approved_by = str(getattr(receipt, "approved_by", "") or "").strip()
        rec_expires = float(getattr(receipt, "expires_at", 0.0) or 0.0)

        if not rec_id or not rec_approved_by:
            return False, "INCOMPLETE_RECEIPT"
        if rec_ws != workspace_id or rec_uid != user_id:
            return False, "SCOPE_MISMATCH"
        if action_id and rec_action != action_id:
            return False, "ACTION_ID_MISMATCH"
        if not step_idempotency_key or rec_skey != step_idempotency_key:
            return False, "IDEMPOTENCY_KEY_MISMATCH"
        if rec_digest != args_digest:
            return False, "ARGS_DIGEST_MISMATCH"
        if ts >= rec_expires:
            return False, "RECEIPT_EXPIRED"

        with self._lock:
            if rec_id in self._consumed_receipts:
                return False, "RECEIPT_ALREADY_CONSUMED"

        return True, "VALID"

    def _record_trace(self, trace: ToolExecutionTrace) -> ToolExecutionTrace:
        with self._lock:
            self._traces.append(trace)
        return trace

    def execute_proposal(
        self,
        proposal: ToolCallProposal,
        *,
        budget: Optional[SharedMissionBudget] = None,
        now: Optional[float] = None,
    ) -> Tuple[Dict[str, Any], ToolExecutionTrace]:
        """
        Ejecuta una `ToolCallProposal` verificando registro, rol, efecto `read_only`/`is_mutating`,
        recibo ADR-002 (si aplica), cuota `tool_calls` en `SharedMissionBudget` y trazabilidad sanitizada.
        """
        t0 = time.perf_counter()
        call_id = proposal.proposal_id or f"tc_{uuid.uuid4().hex[:12]}"
        args_digest = compute_args_digest(proposal.tool_name, proposal.arguments)
        sanitized_args = sanitize_tool_value(dict(proposal.arguments))
        effect_class = self.classify_effect(proposal.tool_name)

        with self._lock:
            descriptor = self._descriptors.get(proposal.tool_name)
            handler = self._handlers.get(proposal.tool_name)

        if descriptor is None or handler is None:
            self._record_trace(
                ToolExecutionTrace(
                    tool_call_id=call_id,
                    mission_id=proposal.mission_id,
                    worker_id=proposal.worker_id,
                    tool_name=proposal.tool_name,
                    effect_class=ToolEffectClass.IS_MUTATING,
                    workspace_id=proposal.workspace_id,
                    user_id=proposal.user_id,
                    sanitized_args=sanitized_args,
                    args_digest=args_digest,
                    sandbox_verdict="UNREGISTERED_TOOL",
                    approval_request_id=None,
                    exit_status=127,
                    duration_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                    budget_delta_tool_calls=0,
                    recorded_at=time.time(),
                )
            )
            raise ToolGovernanceError(
                f"Herramienta no registrada rechazada fail-closed: '{proposal.tool_name}'.",
                verdict="UNREGISTERED_TOOL",
            )

        if proposal.agent_role not in descriptor.allowed_roles:
            self._record_trace(
                ToolExecutionTrace(
                    tool_call_id=call_id,
                    mission_id=proposal.mission_id,
                    worker_id=proposal.worker_id,
                    tool_name=proposal.tool_name,
                    effect_class=effect_class,
                    workspace_id=proposal.workspace_id,
                    user_id=proposal.user_id,
                    sanitized_args=sanitized_args,
                    args_digest=args_digest,
                    sandbox_verdict="ROLE_NOT_AUTHORIZED",
                    approval_request_id=None,
                    exit_status=126,
                    duration_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                    budget_delta_tool_calls=0,
                    recorded_at=time.time(),
                )
            )
            raise ToolGovernanceError(
                f"Rol {proposal.agent_role.value} no autorizado para herramienta '{proposal.tool_name}'.",
                verdict="ROLE_NOT_AUTHORIZED",
            )

        if descriptor.requires_network and (proposal.privacy_scope or "").strip().upper() == "LOCAL_ONLY":
            self._record_trace(
                ToolExecutionTrace(
                    tool_call_id=call_id,
                    mission_id=proposal.mission_id,
                    worker_id=proposal.worker_id,
                    tool_name=proposal.tool_name,
                    effect_class=effect_class,
                    workspace_id=proposal.workspace_id,
                    user_id=proposal.user_id,
                    sanitized_args=sanitized_args,
                    args_digest=args_digest,
                    sandbox_verdict="NETWORK_EGRESS_BLOCKED",
                    approval_request_id=None,
                    exit_status=126,
                    duration_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                    budget_delta_tool_calls=0,
                    recorded_at=time.time(),
                )
            )
            raise SandboxViolationError(
                f"Herramienta '{proposal.tool_name}' requiere red y está bloqueada en LOCAL_ONLY.",
                verdict="NETWORK_EGRESS_BLOCKED",
            )

        approval_id: Optional[str] = None
        if effect_class == ToolEffectClass.IS_MUTATING:
            ok, reason = self.validate_approval_receipt(
                receipt=proposal.approval_receipt,
                workspace_id=proposal.workspace_id,
                user_id=proposal.user_id,
                action_id=proposal.action_id,
                step_idempotency_key=proposal.step_idempotency_key,
                args_digest=args_digest,
                now=now,
            )
            if not ok:
                self._record_trace(
                    ToolExecutionTrace(
                        tool_call_id=call_id,
                        mission_id=proposal.mission_id,
                        worker_id=proposal.worker_id,
                        tool_name=proposal.tool_name,
                        effect_class=effect_class,
                        workspace_id=proposal.workspace_id,
                        user_id=proposal.user_id,
                        sanitized_args=sanitized_args,
                        args_digest=args_digest,
                        sandbox_verdict=f"BLOCKED_ADR002:{reason}",
                        approval_request_id=proposal.action_id,
                        exit_status=403,
                        duration_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                        budget_delta_tool_calls=0,
                        recorded_at=time.time(),
                    )
                )
                raise ApprovalRequiredError(
                    f"Ejecución mutante '{proposal.tool_name}' bloqueada por ADR-002 ({reason}).",
                    tool_name=proposal.tool_name,
                    workspace_id=proposal.workspace_id,
                    user_id=proposal.user_id,
                    step_idempotency_key=proposal.step_idempotency_key,
                    args_digest=args_digest,
                    reason=reason,
                )
            approval_id = str(getattr(proposal.approval_receipt, "receipt_id", ""))

        reservation = None
        if budget is not None:
            reservation = budget.reserve(
                agent_role=proposal.agent_role,
                tokens=0,
                cost_usd=0.0,
                steps=1,
                tool_calls=1,
            )

        try:
            payload, source_ids, verdict, exit_status = handler(proposal)
        except SandboxViolationError as exc:
            if reservation is not None and budget is not None:
                budget.release(reservation.reservation_id)
            self._record_trace(
                ToolExecutionTrace(
                    tool_call_id=call_id,
                    mission_id=proposal.mission_id,
                    worker_id=proposal.worker_id,
                    tool_name=proposal.tool_name,
                    effect_class=effect_class,
                    workspace_id=proposal.workspace_id,
                    user_id=proposal.user_id,
                    sanitized_args=sanitized_args,
                    args_digest=args_digest,
                    sandbox_verdict=exc.verdict,
                    approval_request_id=approval_id,
                    exit_status=126,
                    duration_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                    budget_delta_tool_calls=0,
                    recorded_at=time.time(),
                )
            )
            raise
        except Exception:
            if reservation is not None and budget is not None:
                budget.release(reservation.reservation_id)
            self._record_trace(
                ToolExecutionTrace(
                    tool_call_id=call_id,
                    mission_id=proposal.mission_id,
                    worker_id=proposal.worker_id,
                    tool_name=proposal.tool_name,
                    effect_class=effect_class,
                    workspace_id=proposal.workspace_id,
                    user_id=proposal.user_id,
                    sanitized_args=sanitized_args,
                    args_digest=args_digest,
                    sandbox_verdict="EXECUTION_ERROR",
                    approval_request_id=approval_id,
                    exit_status=1,
                    duration_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                    budget_delta_tool_calls=0,
                    recorded_at=time.time(),
                )
            )
            raise

        if approval_id:
            with self._lock:
                self._consumed_receipts.add(approval_id)

        if reservation is not None and budget is not None:
            budget.commit(
                reservation.reservation_id,
                actual_tokens=0,
                actual_cost_usd=0.0,
                actual_steps=1,
                actual_tool_calls=1,
            )

        trace = self._record_trace(
            ToolExecutionTrace(
                tool_call_id=call_id,
                mission_id=proposal.mission_id,
                worker_id=proposal.worker_id,
                tool_name=proposal.tool_name,
                effect_class=effect_class,
                workspace_id=proposal.workspace_id,
                user_id=proposal.user_id,
                sanitized_args=sanitized_args,
                args_digest=args_digest,
                sandbox_verdict=verdict,
                approval_request_id=approval_id,
                exit_status=exit_status,
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                budget_delta_tool_calls=1 if budget is not None else 0,
                source_ids=tuple(source_ids),
                recorded_at=time.time(),
            )
        )
        return payload, trace


def create_default_governed_registry(
    sandbox: LocalToolSandbox,
    *,
    rag_store: Optional[LocalRAGStore] = None,
) -> GovernedToolRegistry:
    """Construye el catálogo inicial ADR-031 con las 3 familias: filesystem, comandos y RAG verificable."""
    registry = GovernedToolRegistry(sandbox)
    all_workers: Tuple[SwarmAgentRole, ...] = (
        SwarmAgentRole.DIRECTOR,
        SwarmAgentRole.RESEARCHER,
        SwarmAgentRole.CODER,
        SwarmAgentRole.CRITIC,
        SwarmAgentRole.EXECUTOR,
    )

    # 1A. Filesystem read_only: list_files
    def _handle_list_files(proposal: ToolCallProposal) -> Tuple[Dict[str, Any], Tuple[str, ...], str, int]:
        rel = str(proposal.arguments.get("path", ".") or ".")
        safe_dir = sandbox.resolve_safe_path(proposal.workspace_id, proposal.user_id, rel, must_exist=True)
        if not os.path.isdir(safe_dir):
            raise NotADirectoryError(f"La ruta no es un directorio: {rel}")
        entries = sorted(os.listdir(safe_dir))
        return {"path": rel, "entries": entries}, (), "ALLOWED_OK", 0

    registry.register_tool(
        GovernedToolDescriptor(
            tool_name="list_files",
            family="filesystem",
            effect_class=ToolEffectClass.READ_ONLY,
            description="Lista archivos y carpetas dentro de la raíz autorizada del workspace.",
            allowed_roles=all_workers,
            parameter_keys=("path",),
        ),
        _handle_list_files,
    )

    # 1B. Filesystem read_only: read_file
    _MAX_READ_FILE_BYTES = 1_048_576  # 1 MiB hard cap

    def _handle_read_file(proposal: ToolCallProposal) -> Tuple[Dict[str, Any], Tuple[str, ...], str, int]:
        rel = str(proposal.arguments.get("path", "") or "")
        raw_max_bytes = proposal.arguments.get("max_bytes", 32_768)
        if isinstance(raw_max_bytes, bool):
            raise ValueError("max_bytes debe ser un entero positivo.")
        max_bytes = int(raw_max_bytes)
        if max_bytes <= 0:
            raise ValueError("max_bytes debe ser > 0.")
        max_bytes = min(max_bytes, _MAX_READ_FILE_BYTES)
        safe_file = sandbox.resolve_safe_path(proposal.workspace_id, proposal.user_id, rel, must_exist=True)
        with open(safe_file, "rb") as fh:
            raw = fh.read(max_bytes + 1)
        truncated = len(raw) > max_bytes
        text = sanitize_tool_text(raw[:max_bytes].decode("utf-8", errors="replace"))
        return {"path": rel, "content": text, "truncated": truncated}, (), "ALLOWED_OK", 0

    registry.register_tool(
        GovernedToolDescriptor(
            tool_name="read_file",
            family="filesystem",
            effect_class=ToolEffectClass.READ_ONLY,
            description="Lee un archivo acotado dentro de la raíz autorizada del workspace.",
            allowed_roles=all_workers,
            parameter_keys=("path", "max_bytes"),
        ),
        _handle_read_file,
    )

    # 1C. Filesystem is_mutating: write_file (subordinado a ADR-002)
    def _handle_write_file(proposal: ToolCallProposal) -> Tuple[Dict[str, Any], Tuple[str, ...], str, int]:
        rel = str(proposal.arguments.get("path", "") or "")
        content = str(proposal.arguments.get("content", ""))
        safe_file = sandbox.resolve_safe_path(proposal.workspace_id, proposal.user_id, rel, must_exist=False)
        parent = os.path.dirname(safe_file)
        sandbox.resolve_safe_path(proposal.workspace_id, proposal.user_id, parent, must_exist=False)
        os.makedirs(parent, exist_ok=True)
        with open(safe_file, "w", encoding="utf-8") as fh:
            fh.write(content)
        return {"path": rel, "bytes_written": len(content.encode("utf-8"))}, (), "ALLOWED_OK", 0

    registry.register_tool(
        GovernedToolDescriptor(
            tool_name="write_file",
            family="filesystem",
            effect_class=ToolEffectClass.IS_MUTATING,
            description="Crea o sobrescribe un archivo dentro del workspace (requiere aprobación humana ADR-002).",
            allowed_roles=(SwarmAgentRole.DIRECTOR, SwarmAgentRole.CODER, SwarmAgentRole.EXECUTOR),
            parameter_keys=("path", "content"),
        ),
        _handle_write_file,
    )

    # 2. Comandos locales en lista blanca (read_only)
    _MAX_COMMAND_TIMEOUT_S = 30.0
    _MAX_COMMAND_OUTPUT_BYTES = 1_048_576  # 1 MiB hard cap

    def _handle_command(proposal: ToolCallProposal) -> Tuple[Dict[str, Any], Tuple[str, ...], str, int]:
        argv_raw = proposal.arguments.get("argv", ())
        if not isinstance(argv_raw, Sequence) or isinstance(argv_raw, (str, bytes)):
            raise SandboxViolationError("argv debe ser una lista de argumentos.", verdict="SHELL_INJECTION_BLOCKED")
        raw_timeout = proposal.arguments.get("timeout_s", 5.0)
        if isinstance(raw_timeout, bool):
            raise ValueError("timeout_s debe ser un número positivo.")
        timeout_s = float(raw_timeout)
        if not (timeout_s > 0.0 and timeout_s < float("inf")):
            raise ValueError("timeout_s debe ser un número finito > 0.")
        timeout_s = min(timeout_s, _MAX_COMMAND_TIMEOUT_S)

        raw_max_output = proposal.arguments.get("max_output_bytes", 32_768)
        if isinstance(raw_max_output, bool):
            raise ValueError("max_output_bytes debe ser un entero positivo.")
        max_output_bytes = int(raw_max_output)
        if max_output_bytes <= 0:
            raise ValueError("max_output_bytes debe ser > 0.")
        max_output_bytes = min(max_output_bytes, _MAX_COMMAND_OUTPUT_BYTES)

        offline_mode = bool(proposal.arguments.get("offline_mode", False))
        res = sandbox.run_whitelisted_command(
            SandboxExecutionRequest(
                request_id=proposal.proposal_id or f"sbx_{uuid.uuid4().hex[:10]}",
                workspace_id=proposal.workspace_id,
                user_id=proposal.user_id,
                tool_name=proposal.tool_name,
                argv=tuple(str(a) for a in argv_raw),
                privacy_scope=proposal.privacy_scope,
                offline_mode=offline_mode,
                timeout_s=timeout_s,
                max_output_bytes=max_output_bytes,
            )
        )
        return (
            {
                "allowed": res.allowed,
                "verdict": res.verdict,
                "exit_code": res.exit_code,
                "stdout": res.stdout,
                "stderr": res.stderr,
                "truncated": res.truncated,
                "timed_out": res.timed_out,
                "duration_ms": res.duration_ms,
            },
            (),
            res.verdict,
            res.exit_code,
        )

    registry.register_tool(
        GovernedToolDescriptor(
            tool_name="run_whitelisted_command",
            family="command",
            effect_class=ToolEffectClass.READ_ONLY,
            description="Ejecuta un comando local en lista blanca sin shell arbitrario dentro del sandbox.",
            allowed_roles=(SwarmAgentRole.DIRECTOR, SwarmAgentRole.CODER, SwarmAgentRole.CRITIC, SwarmAgentRole.EXECUTOR),
            parameter_keys=("argv", "timeout_s", "max_output_bytes", "offline_mode"),
        ),
        _handle_command,
    )

    # 3. Búsqueda documental verificable (ADR-029)
    def _handle_search_rag(proposal: ToolCallProposal) -> Tuple[Dict[str, Any], Tuple[str, ...], str, int]:
        if rag_store is None:
            raise ToolGovernanceError(
                "LocalRAGStore no configurado para search_verified_rag.",
                verdict="RAG_UNAVAILABLE",
            )
        query = str(proposal.arguments.get("query", "") or "").strip()
        limit = max(1, min(20, int(proposal.arguments.get("limit", 5))))
        include_local = bool(proposal.arguments.get("include_local_only", True))
        hits = rag_store.query_hybrid(
            workspace_id=proposal.workspace_id,
            user_id=proposal.user_id,
            query_text=query,
            limit=limit,
            include_local_only=include_local,
        )
        verified_chunks: List[Dict[str, Any]] = []
        verified_sids: List[str] = []
        for ch in hits:
            ver = rag_store.verify_source_citation(ch.source_id, proposal.workspace_id, proposal.user_id)
            if not ver.valid:
                continue
            verified_sids.append(ch.source_id)
            verified_chunks.append(
                {
                    "source_id": ch.source_id,
                    "document_id": ch.document_id,
                    "relative_path": ch.relative_path,
                    "line_start": ch.line_start,
                    "line_end": ch.line_end,
                    "rrf_score": ch.rrf_score,
                    "framed_untrusted_context": ch.framed_untrusted_context,
                    "injection_flagged": ch.injection_flagged,
                }
            )
        return (
            {"query": query, "results": verified_chunks, "count": len(verified_chunks)},
            tuple(verified_sids),
            "ALLOWED_OK",
            0,
        )

    registry.register_tool(
        GovernedToolDescriptor(
            tool_name="search_verified_rag",
            family="rag",
            effect_class=ToolEffectClass.READ_ONLY,
            description="Consulta el índice RAG local aislado por (workspace_id, user_id) devolviendo source_id verificados.",
            allowed_roles=all_workers,
            parameter_keys=("query", "limit", "include_local_only"),
        ),
        _handle_search_rag,
    )

    return registry
