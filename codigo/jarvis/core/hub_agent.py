"""
Servicio unificado del asistente conversacional del Start Hub (HubAgentService).

Orquesta historial multi-turno, memoria semántica, RAG documental y un bucle agéntico
multi-paso con streaming SSE, ejecutando herramientas `SAFE` al instante y pausando
acciones `CONFIRM` en `UnifiedApprovalService`.

Respeta estricto desacoplamiento AST (ConstitutionValidator): no importa módulos de
`memory/`, `rag/` ni `agents/`, usando protocolos estructurales inyectados desde DI.
"""

import asyncio
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
import inspect
import json
import os
import re
import sqlite3
import threading
import time
from types import MappingProxyType
from typing import Any, AsyncIterator, Dict, Iterator, List, Optional, Protocol, Sequence, Tuple

from jarvis.adapters.contracts import (
    ChatMessage,
    ImageAttachment,
    LLMRequest,
    StreamChunkEvent,
    ToolCallRequest,
    ToolDefinition,
    unfreeze_value,
)
from .unified_approvals import UnifiedApprovalService


def _get_default_user_id() -> str:
    return os.environ.get("JARVIS_DEFAULT_USER", "").strip() or "default_user"


def _build_hub_system_prompt() -> str:
    owner_name = os.environ.get("JARVIS_OWNER_NAME", "").strip()
    owner_clause = f"de {owner_name}" if owner_name else "del usuario"
    return (
        f"Eres JARVIS, el asistente personal inteligente {owner_clause} en su computadora. "
        "Responde siempre en español de manera clara, natural, concisa y útil. "
        "Tienes acceso a herramientas reales cuando están disponibles en este turno; úsalas cuando el usuario pida "
        "acciones concretas o información de sus archivos, sistema o integraciones, y basa tu respuesta únicamente "
        "en los resultados observados y en el contexto recuperado. Nunca inventes resultados ni ejecuciones."
    )


_JARVIS_HUB_SYSTEM_PROMPT = (
    "Eres JARVIS, el asistente personal inteligente del usuario en su computadora. "
    "Responde siempre en español de manera clara, natural, concisa y útil. "
    "Tienes acceso a herramientas reales cuando están disponibles en este turno; úsalas cuando el usuario pida "
    "acciones concretas o información de sus archivos, sistema o integraciones, y basa tu respuesta únicamente "
    "en los resultados observados y en el contexto recuperado. Nunca inventes resultados ni ejecuciones."
)

_FACT_TRIGGER_RE = re.compile(
    r"\b(?:recuerda que|acuérdate de que|acuerdate de que|me llamo|soy |mi nombre es|prefiero |mi proyecto|trabajo en|vivo en)\b",
    re.IGNORECASE,
)


def _freeze_mapping(val: Optional[Mapping[str, Any]]) -> Mapping[str, Any]:
    if not val:
        return MappingProxyType({})
    return MappingProxyType({str(k): v for k, v in val.items()})


@dataclass(frozen=True)
class HubToolSpec:
    """Especificación inmutable de herramienta disponible para el HubAgentService."""

    name: str
    description: str
    parameters_schema: Mapping[str, Any] = field(default_factory=dict)
    risk_level: str = "SAFE"  # "SAFE", "CONFIRM", "BLOCKED"
    summary_template: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "parameters_schema", _freeze_mapping(self.parameters_schema))
        object.__setattr__(self, "risk_level", (self.risk_level or "SAFE").strip().upper())


@dataclass(frozen=True)
class HubToolExecutionResult:
    """Resultado inmutable de ejecutar una herramienta en el bucle del Hub."""

    success: bool
    output: str
    data: Mapping[str, Any] = field(default_factory=dict)
    error: Optional[str] = None
    image_base64: Optional[str] = None
    image_mime_type: Optional[str] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "data", _freeze_mapping(self.data))


@dataclass(frozen=True)
class HubStreamEvent:
    """Evento inmutable emitido por el flujo SSE del Hub (`/api/v1/hub/chat/stream`)."""

    event: str
    data: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "data", _freeze_mapping(self.data))


class HubHistoryStoreProtocol(Protocol):
    def get_history(self, workspace_id: str, session_id: str, limit: int = 20) -> List[Dict[str, str]]: ...
    def get_history_detailed(self, workspace_id: str, session_id: str, limit: int = 50) -> List[Dict[str, object]]: ...
    def append_turn(self, workspace_id: str, session_id: str, role: str, content: str) -> None: ...
    def list_sessions(self, workspace_id: str, limit: int = 30) -> List[Dict[str, object]]: ...
    def clear_session(self, workspace_id: str, session_id: str) -> None: ...


class HubMemoryBridgeProtocol(Protocol):
    def query_memories(self, workspace_id: str, query_text: str, limit: int = 5) -> List[str]: ...
    def remember_fact(self, workspace_id: str, content: str, tags: Tuple[str, ...] = ("hub", "fact")) -> None: ...


class HubRAGBridgeProtocol(Protocol):
    def query_documents(
        self, workspace_id: str, user_id: str, query_text: str, top_k: int = 4
    ) -> List[Dict[str, Any]]: ...


class HubToolCatalogProtocol(Protocol):
    def list_tool_specs(self) -> Sequence[HubToolSpec]: ...
    def get_tool_spec(self, name: str) -> Optional[HubToolSpec]: ...
    def execute_tool(
        self,
        name: str,
        arguments: Dict[str, Any],
        workspace_id: str,
        user_id: str,
        session_id: str,
    ) -> HubToolExecutionResult: ...


class HubLLMAdapterProtocol(Protocol):
    def generate(self, request: LLMRequest) -> Any: ...


class _SessionTitleStore:
    """Almacén ligero de títulos legibles por (workspace_id, session_id)."""

    def __init__(self, db_path: Optional[str] = None) -> None:
        self.db_path = db_path
        self._lock = threading.RLock()
        self._mem_titles: Dict[Tuple[str, str], str] = {}
        self._mem_conn: Optional[sqlite3.Connection] = None
        self._is_memory = bool(db_path and (db_path == ":memory:" or str(db_path).startswith("file::memory:")))
        self._closed = False
        if self.db_path:
            self._init_db()

    def _init_db(self) -> None:
        if self.db_path and not self._is_memory and not str(self.db_path).startswith("file:"):
            parent = os.path.dirname(os.path.abspath(self.db_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=15.0, check_same_thread=False)
        if self._is_memory:
            self._mem_conn = conn
            should_close = False
        else:
            should_close = True
        try:
            if not self._is_memory:
                conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS hub_session_titles (
                    workspace_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (workspace_id, session_id)
                )
                """
            )
            conn.commit()
        finally:
            if should_close:
                conn.close()

    @contextmanager
    def _op_conn(self) -> Iterator[sqlite3.Connection]:
        if self._closed:
            raise RuntimeError("SessionTitleStore is closed.")
        if self._is_memory:
            if self._mem_conn is None:
                conn = sqlite3.connect(self.db_path, isolation_level=None, timeout=15.0, check_same_thread=False)
                conn.execute("PRAGMA busy_timeout = 5000")
                self._mem_conn = conn
            yield self._mem_conn
            return
        conn = sqlite3.connect(self.db_path, isolation_level=None, timeout=15.0, check_same_thread=False)
        try:
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("PRAGMA synchronous = NORMAL")
            yield conn
        finally:
            conn.close()

    def get_title(self, workspace_id: str, session_id: str) -> Optional[str]:
        ws = (workspace_id or "").strip()
        sid = (session_id or "").strip()
        if not ws or not sid:
            return None
        with self._lock:
            if self.db_path:
                with self._op_conn() as conn:
                    row = conn.execute(
                        "SELECT title FROM hub_session_titles WHERE workspace_id = ? AND session_id = ?",
                        (ws, sid),
                    ).fetchone()
                    return str(row[0]) if row and row[0] else None
            return self._mem_titles.get((ws, sid))

    def set_title(self, workspace_id: str, session_id: str, title: str) -> None:
        ws = (workspace_id or "").strip()
        sid = (session_id or "").strip()
        clean_title = (title or "").strip()[:120]
        if not ws or not sid or not clean_title:
            return
        now = time.time()
        with self._lock:
            if self.db_path:
                with self._op_conn() as conn:
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO hub_session_titles (workspace_id, session_id, title, updated_at)
                        VALUES (?, ?, ?, ?)
                        """,
                        (ws, sid, clean_title, now),
                    )
            else:
                self._mem_titles[(ws, sid)] = clean_title

    def delete_title(self, workspace_id: str, session_id: str) -> None:
        ws = (workspace_id or "").strip()
        sid = (session_id or "").strip()
        if not ws or not sid:
            return
        with self._lock:
            if self.db_path:
                with self._op_conn() as conn:
                    conn.execute(
                        "DELETE FROM hub_session_titles WHERE workspace_id = ? AND session_id = ?",
                        (ws, sid),
                    )
            else:
                self._mem_titles.pop((ws, sid), None)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            if self._mem_conn is not None:
                try:
                    self._mem_conn.close()
                except sqlite3.Error:
                    pass
                self._mem_conn = None


class HubAgentService:
    """Cerebro unificado del Start Hub con bucle agéntico, memoria, RAG y aprobaciones."""

    def __init__(
        self,
        llm_adapter: HubLLMAdapterProtocol,
        history_store: HubHistoryStoreProtocol,
        approval_service: UnifiedApprovalService,
        *,
        memory_bridge: Optional[HubMemoryBridgeProtocol] = None,
        rag_bridge: Optional[HubRAGBridgeProtocol] = None,
        tool_catalog: Optional[HubToolCatalogProtocol] = None,
        titles_db_path: Optional[str] = None,
        default_max_steps: int = 8,
    ) -> None:
        self._llm = llm_adapter
        self._history = history_store
        self._approvals = approval_service
        self._memory = memory_bridge
        self._rag = rag_bridge
        self._tools = tool_catalog
        self._titles = _SessionTitleStore(db_path=titles_db_path)
        self._default_max_steps = max(1, min(int(default_max_steps), 8))

    @staticmethod
    def _generate_spanish_title(first_message: str) -> str:
        clean = " ".join((first_message or "").strip().split())
        if not clean:
            return "Nueva conversación"
        clean = re.sub(r"^(?:hola\s*,?\s*|jarvis\s*,?\s*)+", "", clean, flags=re.IGNORECASE).strip()
        if not clean:
            return "Conversación con JARVIS"
        words = clean.split(" ")
        snippet = " ".join(words[:7])
        if len(words) > 7 or len(snippet) > 48:
            snippet = snippet[:48].rstrip(" ,.;:") + "..."
        return snippet[:1].upper() + snippet[1:]

    @staticmethod
    def _summarize_args(arguments: Mapping[str, Any]) -> str:
        if not arguments:
            return "{}"
        try:
            text = json.dumps(unfreeze_value(arguments), ensure_ascii=False)
        except Exception:  # noqa: BLE001
            text = str(dict(arguments))
        return text if len(text) <= 240 else text[:237] + "..."

    @staticmethod
    def _humanize_tool_summary(spec: Optional[HubToolSpec], tool_name: str, arguments: Mapping[str, Any]) -> str:
        if spec and spec.summary_template:
            try:
                return spec.summary_template.format(**dict(arguments))
            except Exception:  # noqa: BLE001
                pass
        args_str = ", ".join(f"{k}={v}" for k, v in list(arguments.items())[:3])
        return f"Ejecutar {tool_name} ({args_str})" if args_str else f"Ejecutar {tool_name}"

    def _build_system_instruction(
        self,
        memory_snippets: Sequence[str],
        rag_hits: Sequence[Dict[str, Any]],
    ) -> str:
        sections: List[str] = [_build_hub_system_prompt()]
        if memory_snippets:
            mem_lines = "\n".join(f"- {m}" for m in memory_snippets[:5] if m)
            if mem_lines:
                owner_name = os.environ.get("JARVIS_OWNER_NAME", "").strip()
                subject = owner_name if owner_name else "el usuario"
                sections.append(f"Recuerdos relevantes sobre {subject} y su entorno:\n{mem_lines}")
        if rag_hits:
            rag_lines: List[str] = []
            for hit in rag_hits[:4]:
                sid = str(hit.get("source_id") or "")
                rel_path = str(hit.get("relative_path") or "documento")
                snippet = str(hit.get("content") or "").strip()[:500]
                if snippet:
                    rag_lines.append(f"[{rel_path} | {sid}]\n{snippet}")
            if rag_lines:
                sections.append(
                    "Fragmentos de documentos locales relevantes (cita el nombre de archivo si los usas):\n"
                    + "\n---\n".join(rag_lines)
                )
        return "\n\n".join(sections)

    async def _run_llm_turn_streaming(
        self,
        request: LLMRequest,
    ) -> AsyncIterator[StreamChunkEvent]:
        stream_fn = getattr(self._llm, "generate_stream_events", None)
        if not callable(stream_fn):
            resp = await asyncio.to_thread(self._llm.generate, request)
            if not getattr(resp, "success", True):
                raise RuntimeError(getattr(resp, "error_message", None) or "Error en el modelo LLM.")
            text = str(getattr(resp, "text_output", "") or "")
            tcs = tuple(getattr(resp, "tool_calls", ()) or ())
            if text:
                yield StreamChunkEvent(
                    kind="token",
                    text=text,
                    provider_name=str(getattr(resp, "provider_name", "")),
                    model_name=str(getattr(resp, "model_name", "")),
                )
            if tcs:
                yield StreamChunkEvent(
                    kind="tool_calls",
                    tool_calls=tcs,
                    provider_name=str(getattr(resp, "provider_name", "")),
                    model_name=str(getattr(resp, "model_name", "")),
                )
            yield StreamChunkEvent(
                kind="done",
                provider_name=str(getattr(resp, "provider_name", "")),
                model_name=str(getattr(resp, "model_name", "")),
            )
            return

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[Optional[Tuple[str, Any]]] = asyncio.Queue()

        def _producer() -> None:
            try:
                for ev in stream_fn(request):
                    loop.call_soon_threadsafe(queue.put_nowait, ("event", ev))
            except Exception as exc:  # noqa: BLE001
                loop.call_soon_threadsafe(queue.put_nowait, ("error", exc))
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, None)

        threading.Thread(target=_producer, daemon=True).start()

        while True:
            item = await queue.get()
            if item is None:
                break
            kind, payload = item
            if kind == "error":
                raise payload
            yield payload

    def _maybe_remember_fact(self, workspace_id: str, message: str) -> None:
        if self._memory is None:
            return
        clean = (message or "").strip()
        if len(clean) < 8 or len(clean) > 400:
            return
        if _FACT_TRIGGER_RE.search(clean):
            try:
                self._memory.remember_fact(workspace_id, clean, tags=("hub", "user_fact"))
            except Exception:  # noqa: BLE001
                pass

    def _ensure_session_title(self, workspace_id: str, session_id: str, message: str) -> str:
        existing = self._titles.get_title(workspace_id, session_id)
        if existing:
            return existing
        title = self._generate_spanish_title(message)
        self._titles.set_title(workspace_id, session_id, title)
        return title

    async def stream_chat(
        self,
        *,
        workspace_id: str,
        user_id: str,
        session_id: str,
        message: str,
        images: Sequence[ImageAttachment] = (),
        use_rag: bool = True,
        max_steps: Optional[int] = None,
    ) -> AsyncIterator[HubStreamEvent]:
        ws = (workspace_id or "default_workspace").strip() or "default_workspace"
        uid = (user_id or "").strip() or _get_default_user_id()
        sid = (session_id or "hub_session_1").strip() or "hub_session_1"
        clean_msg = (message or "").strip()
        if not clean_msg and not images:
            yield HubStreamEvent("error", {"error": "El mensaje no puede estar vacío."})
            return

        yield HubStreamEvent("status", {"stage": "thinking", "message": "Pensando..."})

        prior_history = await asyncio.to_thread(self._history.get_history, ws, sid, 20)

        memory_snippets: List[str] = []
        if self._memory is not None and clean_msg:
            try:
                memory_snippets = await asyncio.to_thread(self._memory.query_memories, ws, clean_msg, 5)
            except Exception:  # noqa: BLE001
                memory_snippets = []

        rag_hits: List[Dict[str, Any]] = []
        if use_rag and self._rag is not None and clean_msg:
            try:
                rag_hits = await asyncio.to_thread(self._rag.query_documents, ws, uid, clean_msg, 4)
            except Exception:  # noqa: BLE001
                rag_hits = []

        rag_sources = [
            {
                "source_id": str(h.get("source_id") or ""),
                "relative_path": str(h.get("relative_path") or ""),
            }
            for h in rag_hits
            if h.get("source_id")
        ]

        tool_specs: Sequence[HubToolSpec] = ()
        if self._tools is not None:
            tool_specs = tuple(self._tools.list_tool_specs())
        tool_defs = tuple(
            ToolDefinition(
                name=spec.name,
                description=spec.description,
                parameters_schema=unfreeze_value(spec.parameters_schema),
            )
            for spec in tool_specs
        )

        system_instruction = self._build_system_instruction(memory_snippets, rag_hits)
        messages: List[ChatMessage] = []
        for turn in prior_history:
            role = str(turn.get("role", "user")).strip().lower()
            content = str(turn.get("content", ""))
            if role in ("user", "assistant", "system") and content:
                messages.append(ChatMessage(role=role, content=content))
        messages.append(
            ChatMessage(
                role="user",
                content=clean_msg or "Analiza la imagen adjunta.",
                images=tuple(images or ()),
            )
        )

        step_limit = max(1, min(int(max_steps or self._default_max_steps), 8))
        final_text = ""
        steps_used = 0
        used_provider = ""
        used_model = ""

        for step_idx in range(1, step_limit + 1):
            steps_used = step_idx
            llm_req = LLMRequest(
                prompt=clean_msg or "Analiza la imagen adjunta.",
                system_instruction=system_instruction,
                messages=tuple(messages),
                tools=tool_defs,
                workspace_id=ws,
                stream=True,
                max_tokens=1500,
            )

            turn_tokens: List[str] = []
            turn_tool_calls: List[ToolCallRequest] = []

            async for ev in self._run_llm_turn_streaming(llm_req):
                if ev.provider_name:
                    used_provider = ev.provider_name
                if ev.model_name:
                    used_model = ev.model_name
                if ev.kind == "token" and ev.text:
                    turn_tokens.append(ev.text)
                    yield HubStreamEvent(
                        "token",
                        {
                            "text": ev.text,
                            "provider": used_provider,
                            "model": used_model,
                        },
                    )
                elif ev.kind == "tool_calls" and ev.tool_calls:
                    turn_tool_calls.extend(ev.tool_calls)
                elif ev.kind == "error":
                    yield HubStreamEvent("error", {"error": ev.error_message or "Error de streaming LLM."})
                    return

            turn_text = "".join(turn_tokens)
            if not turn_tool_calls:
                final_text = turn_text.strip()
                break

            messages.append(
                ChatMessage(
                    role="assistant",
                    content=turn_text,
                    tool_calls=tuple(turn_tool_calls),
                )
            )

            for tc in turn_tool_calls:
                spec = self._tools.get_tool_spec(tc.name) if self._tools is not None else None
                args_dict = dict(unfreeze_value(tc.arguments) or {})
                args_preview = self._summarize_args(args_dict)

                if spec is None or self._tools is None:
                    err_msg = f"Herramienta '{tc.name}' no disponible."
                    yield HubStreamEvent(
                        "tool_result",
                        {
                            "call_id": tc.call_id,
                            "tool_name": tc.name,
                            "success": False,
                            "summary": err_msg,
                            "error": err_msg,
                        },
                    )
                    messages.append(
                        ChatMessage(
                            role="tool",
                            content=json.dumps({"success": False, "error": err_msg}, ensure_ascii=False),
                            tool_call_id=tc.call_id,
                            name=tc.name,
                        )
                    )
                    continue

                effective_risk = spec.risk_level
                eval_risk_fn = getattr(self._tools, "evaluate_risk", None)
                if callable(eval_risk_fn):
                    eval_params = inspect.signature(eval_risk_fn).parameters
                    if "workspace_id" in eval_params or any(
                        p.kind == inspect.Parameter.VAR_KEYWORD for p in eval_params.values()
                    ):
                        dyn = eval_risk_fn(tc.name, args_dict, workspace_id=ws)
                    else:
                        dyn = eval_risk_fn(tc.name, args_dict)
                    if dyn is not None:
                        effective_risk = str(getattr(dyn, "value", dyn)).strip().upper()

                if effective_risk == "BLOCKED":
                    err_msg = f"La herramienta '{tc.name}' está bloqueada por política de seguridad."
                    yield HubStreamEvent(
                        "tool_result",
                        {
                            "call_id": tc.call_id,
                            "tool_name": tc.name,
                            "success": False,
                            "summary": err_msg,
                            "error": err_msg,
                        },
                    )
                    messages.append(
                        ChatMessage(
                            role="tool",
                            content=json.dumps({"success": False, "error": err_msg}, ensure_ascii=False),
                            tool_call_id=tc.call_id,
                            name=tc.name,
                        )
                    )
                    continue

                human_summary = self._humanize_tool_summary(spec, tc.name, args_dict)

                if effective_risk == "CONFIRM":
                    tool_catalog = self._tools
                    history_store = self._history
                    t_name = tc.name
                    t_args = dict(args_dict)

                    def _deferred_handler() -> HubToolExecutionResult:
                        exec_params = inspect.signature(tool_catalog.execute_tool).parameters
                        if "confirmed" in exec_params or any(
                            p.kind == inspect.Parameter.VAR_KEYWORD for p in exec_params.values()
                        ):
                            res = tool_catalog.execute_tool(t_name, t_args, ws, uid, sid, confirmed=True)
                        else:
                            res = tool_catalog.execute_tool(t_name, t_args, ws, uid, sid)
                        note_msg = (
                            f"[Acción aprobada: {t_name}] {res.output}"
                            if res.success
                            else f"[Error al ejecutar {t_name}] {res.error or res.output}"
                        )
                        try:
                            history_store.append_turn(ws, sid, "assistant", note_msg)
                        except Exception:  # noqa: BLE001
                            pass
                        return res

                    approval = self._approvals.create_approval(
                        workspace_id=ws,
                        session_id=sid,
                        source="hub_agent",
                        tool_name=tc.name,
                        summary_es=human_summary,
                        args_preview=args_preview,
                        risk_level="CONFIRM",
                        handler=_deferred_handler,
                    )
                    pause_msg = f"Necesito tu confirmación antes de: {human_summary}."
                    await asyncio.to_thread(
                        self._history.append_turn,
                        ws,
                        sid,
                        "user",
                        clean_msg or "[Imagen adjunta]",
                    )
                    await asyncio.to_thread(self._history.append_turn, ws, sid, "assistant", pause_msg)
                    title = await asyncio.to_thread(self._ensure_session_title, ws, sid, clean_msg)

                    approval_payload = {
                        "id": approval.id,
                        "workspace_id": approval.workspace_id,
                        "session_id": approval.session_id,
                        "source": approval.source,
                        "tool_name": approval.tool_name,
                        "summary_es": approval.summary_es,
                        "args_preview": approval.args_preview,
                        "risk_level": approval.risk_level,
                        "status": approval.status,
                        "created_at": approval.created_at,
                    }
                    yield HubStreamEvent("approval_required", approval_payload)
                    yield HubStreamEvent(
                        "done",
                        {
                            "session_id": sid,
                            "title": title,
                            "text": pause_msg,
                            "steps": steps_used,
                            "sources": rag_sources,
                            "provider": used_provider,
                            "model": used_model,
                            "paused_for_approval": True,
                            "approval_id": approval.id,
                        },
                    )
                    return

                yield HubStreamEvent(
                    "tool_start",
                    {
                        "call_id": tc.call_id,
                        "tool_name": tc.name,
                        "summary": human_summary,
                    },
                )
                tool_res = await asyncio.to_thread(
                    self._tools.execute_tool,
                    tc.name,
                    args_dict,
                    ws,
                    uid,
                    sid,
                )
                res_summary = (tool_res.output or tool_res.error or "").strip()
                yield HubStreamEvent(
                    "tool_result",
                    {
                        "call_id": tc.call_id,
                        "tool_name": tc.name,
                        "success": tool_res.success,
                        "summary": res_summary[:400],
                        "error": tool_res.error,
                    },
                )
                tool_payload = {
                    "success": tool_res.success,
                    "output": tool_res.output,
                    "data": dict(tool_res.data),
                    "error": tool_res.error,
                }
                messages.append(
                    ChatMessage(
                        role="tool",
                        content=json.dumps(tool_payload, ensure_ascii=False),
                        tool_call_id=tc.call_id,
                        name=tc.name,
                    )
                )
                if getattr(tool_res, "image_base64", None):
                    messages.append(
                        ChatMessage(
                            role="user",
                            content=f"[Captura visual devuelta por {tc.name}]",
                            images=(
                                ImageAttachment(
                                    mime_type=tool_res.image_mime_type or "image/png",
                                    data_base64=str(tool_res.image_base64),
                                ),
                            ),
                        )
                    )

            yield HubStreamEvent("status", {"stage": "synthesizing", "message": "Procesando resultados..."})

        if not final_text:
            final_text = "Completé las acciones solicitadas."

        await asyncio.to_thread(
            self._history.append_turn,
            ws,
            sid,
            "user",
            clean_msg or "[Imagen adjunta]",
        )
        await asyncio.to_thread(self._history.append_turn, ws, sid, "assistant", final_text)
        title = await asyncio.to_thread(self._ensure_session_title, ws, sid, clean_msg)
        await asyncio.to_thread(self._maybe_remember_fact, ws, clean_msg)

        yield HubStreamEvent(
            "done",
            {
                "session_id": sid,
                "title": title,
                "text": final_text,
                "steps": steps_used,
                "sources": rag_sources,
                "provider": used_provider,
                "model": used_model,
                "paused_for_approval": False,
                "approval_id": None,
            },
        )

    def list_sessions(self, workspace_id: str, limit: int = 30) -> List[Dict[str, object]]:
        ws = (workspace_id or "default_workspace").strip() or "default_workspace"
        sessions = self._history.list_sessions(ws, limit=limit)
        enriched: List[Dict[str, object]] = []
        for item in sessions:
            sid = str(item.get("session_id") or "")
            title = self._titles.get_title(ws, sid) or str(item.get("preview") or sid)
            enriched.append({**item, "title": title})
        return enriched

    def get_session(self, workspace_id: str, session_id: str, limit: int = 100) -> Dict[str, object]:
        ws = (workspace_id or "default_workspace").strip() or "default_workspace"
        sid = (session_id or "").strip()
        turns = self._history.get_history_detailed(ws, sid, limit=limit)
        title = self._titles.get_title(ws, sid)
        if not title and turns:
            for t in turns:
                if t.get("role") == "user" and t.get("content"):
                    title = self._generate_spanish_title(str(t["content"]))
                    break
        return {
            "workspace_id": ws,
            "session_id": sid,
            "title": title or sid,
            "messages": turns,
        }

    def delete_session(self, workspace_id: str, session_id: str) -> None:
        ws = (workspace_id or "default_workspace").strip() or "default_workspace"
        sid = (session_id or "").strip()
        self._history.clear_session(ws, sid)
        self._titles.delete_title(ws, sid)

    def close(self) -> None:
        self._titles.close()
