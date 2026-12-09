"""
Almacén de Identidad Cognitiva y Contexto de Proyecto aislado por `(workspace_id, user_id)` (ADR-018).

Garantías:
- Particionamiento estricto por la tupla `(workspace_id, user_id)` con bloqueo fail-closed
  ante identificadores vacíos o intentos de acceso/sobrescritura cruzada.
- Thread-safe mediante `threading.RLock`.
- Serialización segura y delimitada (`assemble_identity_envelope`) para prompt assembly.
"""

from dataclasses import replace
import threading
import time
from typing import Dict, List, Optional, Tuple

from .contracts import (
    AssembledIdentityEnvelope,
    EpistemicStance,
    ProjectContext,
    UserCognitiveProfile,
)


class IdentityScopeViolationError(PermissionError):
    """Error lanzado ante identificadores de alcance inválidos o acceso cruzado `(workspace_id, user_id)`."""


def _validate_scope(workspace_id: str, user_id: str) -> Tuple[str, str]:
    if not isinstance(workspace_id, str) or not workspace_id.strip():
        raise IdentityScopeViolationError("workspace_id es obligatorio y no puede estar vacío.")
    if not isinstance(user_id, str) or not user_id.strip():
        raise IdentityScopeViolationError("user_id es obligatorio y no puede estar vacío.")

    ws = workspace_id.strip()
    uid = user_id.strip()
    if any(ch in ws for ch in ("\n", "\r", "\x00")) or any(ch in uid for ch in ("\n", "\r", "\x00")):
        raise IdentityScopeViolationError("workspace_id y user_id no pueden contener caracteres de control.")
    return ws, uid


def _sanitize_field(value: str, *, max_len: int = 240) -> str:
    cleaned = " ".join((value or "").replace("\x00", "").split())
    cleaned = cleaned.replace("<identity_context>", "[identity_context]")
    cleaned = cleaned.replace("</identity_context>", "[/identity_context]")
    if len(cleaned) > max_len:
        return cleaned[: max_len - 3] + "..."
    return cleaned


class IdentityContextStore:
    """Registro thread-safe de perfiles cognitivos y ProjectContext particionado por `(workspace_id, user_id)`."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._profiles: Dict[Tuple[str, str], UserCognitiveProfile] = {}
        self._projects: Dict[Tuple[str, str], Dict[str, ProjectContext]] = {}
        self._active_project_ids: Dict[Tuple[str, str], str] = {}
        self._project_owners: Dict[str, Tuple[str, str]] = {}

    def upsert_profile(
        self,
        workspace_id: str,
        user_id: str,
        profile: UserCognitiveProfile,
    ) -> UserCognitiveProfile:
        """Registra o actualiza el perfil cognitivo validando coincidencia estricta de alcance."""
        ws, uid = _validate_scope(workspace_id, user_id)
        if profile is None:
            raise ValueError("profile no puede ser None.")
        if profile.workspace_id.strip() != ws or profile.user_id.strip() != uid:
            raise IdentityScopeViolationError(
                f"Alcance cruzado en UserCognitiveProfile: esperado ({ws}, {uid}), "
                f"recibido ({profile.workspace_id}, {profile.user_id})."
            )

        stored = replace(
            profile,
            workspace_id=ws,
            user_id=uid,
            updated_at=profile.updated_at or time.time(),
        )
        with self._lock:
            self._profiles[(ws, uid)] = stored
        return stored

    def get_profile(self, workspace_id: str, user_id: str) -> Optional[UserCognitiveProfile]:
        ws, uid = _validate_scope(workspace_id, user_id)
        with self._lock:
            return self._profiles.get((ws, uid))

    def register_project_context(
        self,
        workspace_id: str,
        user_id: str,
        project: ProjectContext,
        *,
        set_active: bool = False,
    ) -> ProjectContext:
        """Registra un ProjectContext bajo `(workspace_id, user_id)` bloqueando colisiones entre alcances."""
        ws, uid = _validate_scope(workspace_id, user_id)
        if project is None:
            raise ValueError("project no puede ser None.")
        if not project.project_id or not project.project_id.strip():
            raise ValueError("project_id es obligatorio y no puede estar vacío.")
        if project.workspace_id.strip() != ws or project.user_id.strip() != uid:
            raise IdentityScopeViolationError(
                f"Alcance cruzado en ProjectContext: esperado ({ws}, {uid}), "
                f"recibido ({project.workspace_id}, {project.user_id})."
            )

        pid = project.project_id.strip()
        scope = (ws, uid)
        activate = bool(set_active or project.is_active)

        with self._lock:
            existing_owner = self._project_owners.get(pid)
            if existing_owner is not None and existing_owner != scope:
                raise IdentityScopeViolationError(
                    f"Acceso cruzado denegado: project_id='{pid}' pertenece a otro alcance."
                )

            bucket = self._projects.setdefault(scope, {})
            if activate:
                prev_active_id = self._active_project_ids.get(scope)
                if prev_active_id and prev_active_id != pid and prev_active_id in bucket:
                    bucket[prev_active_id] = replace(bucket[prev_active_id], is_active=False)
                self._active_project_ids[scope] = pid

            stored = replace(
                project,
                project_id=pid,
                workspace_id=ws,
                user_id=uid,
                is_active=activate,
                updated_at=project.updated_at or time.time(),
            )
            bucket[pid] = stored
            self._project_owners[pid] = scope
            return stored

    def activate_project(
        self, workspace_id: str, user_id: str, project_id: str
    ) -> ProjectContext:
        """Activa un ProjectContext perteneciente al alcance `(workspace_id, user_id)`."""
        ws, uid = _validate_scope(workspace_id, user_id)
        pid = (project_id or "").strip()
        if not pid:
            raise ValueError("project_id es obligatorio.")
        scope = (ws, uid)

        with self._lock:
            owner = self._project_owners.get(pid)
            if owner is not None and owner != scope:
                raise IdentityScopeViolationError(
                    f"Activación cruzada denegada: project_id='{pid}' pertenece a otro alcance."
                )

            bucket = self._projects.get(scope, {})
            if pid not in bucket:
                raise KeyError(f"ProjectContext '{pid}' no registrado en ({ws}, {uid}).")

            prev_active_id = self._active_project_ids.get(scope)
            if prev_active_id and prev_active_id != pid and prev_active_id in bucket:
                bucket[prev_active_id] = replace(bucket[prev_active_id], is_active=False)

            activated = replace(bucket[pid], is_active=True, updated_at=time.time())
            bucket[pid] = activated
            self._active_project_ids[scope] = pid
            return activated

    def get_project_context(
        self, workspace_id: str, user_id: str, project_id: str
    ) -> Optional[ProjectContext]:
        """Recupera un ProjectContext verificando que no pertenezca a otro alcance."""
        ws, uid = _validate_scope(workspace_id, user_id)
        pid = (project_id or "").strip()
        if not pid:
            raise ValueError("project_id es obligatorio.")
        scope = (ws, uid)

        with self._lock:
            owner = self._project_owners.get(pid)
            if owner is not None and owner != scope:
                raise IdentityScopeViolationError(
                    f"Lectura cruzada denegada: project_id='{pid}' pertenece a otro alcance."
                )
            return self._projects.get(scope, {}).get(pid)

    def get_active_project(self, workspace_id: str, user_id: str) -> Optional[ProjectContext]:
        ws, uid = _validate_scope(workspace_id, user_id)
        scope = (ws, uid)
        with self._lock:
            active_id = self._active_project_ids.get(scope)
            if not active_id:
                return None
            return self._projects.get(scope, {}).get(active_id)

    def list_projects(self, workspace_id: str, user_id: str) -> Tuple[ProjectContext, ...]:
        ws, uid = _validate_scope(workspace_id, user_id)
        with self._lock:
            bucket = self._projects.get((ws, uid), {})
            return tuple(bucket.values())

    def assemble_identity_envelope(
        self,
        workspace_id: str,
        user_id: str,
    ) -> AssembledIdentityEnvelope:
        """Serializa de forma segura el perfil y proyecto activo para prompt assembly."""
        ws, uid = _validate_scope(workspace_id, user_id)
        with self._lock:
            profile = self._profiles.get((ws, uid))
            active_id = self._active_project_ids.get((ws, uid))
            active_project = self._projects.get((ws, uid), {}).get(active_id) if active_id else None

        stance = (
            profile.epistemic_stance
            if profile is not None
            else EpistemicStance.CONSTRUCTIVE_CHALLENGER
        )
        require_fip = (
            profile.require_fact_inference_proposal if profile is not None else True
        )

        lines: List[str] = [
            "<identity_context>",
            f"scope: workspace_id={ws} | user_id={uid}",
            f"epistemic_stance: {stance.value}",
            f"epistemic_separation_required: {'FACT/INFERENCE/PROPOSAL' if require_fip else 'DISABLED'}",
        ]

        if profile is not None:
            lines.append(f"user_name: {_sanitize_field(profile.display_name, max_len=80)}")
            lines.append(
                f"communication: lang={_sanitize_field(profile.preferred_language, max_len=16)} | "
                f"style={_sanitize_field(profile.communication_style, max_len=64)}"
            )
            if profile.core_values:
                vals = "; ".join(_sanitize_field(v, max_len=80) for v in profile.core_values[:8])
                lines.append(f"core_values: {vals}")
            if profile.active_constraints:
                cons = "; ".join(
                    _sanitize_field(c, max_len=100) for c in profile.active_constraints[:8]
                )
                lines.append(f"constraints: {cons}")

        if active_project is not None:
            lines.append(
                f"active_project: id={_sanitize_field(active_project.project_id, max_len=64)} | "
                f"name={_sanitize_field(active_project.name, max_len=80)}"
            )
            if active_project.current_phase:
                lines.append(
                    f"project_phase: {_sanitize_field(active_project.current_phase, max_len=80)}"
                )
            lines.append(
                f"project_mission: {_sanitize_field(active_project.mission_summary, max_len=240)}"
            )
            if active_project.key_invariants:
                invs = "; ".join(
                    _sanitize_field(inv, max_len=100) for inv in active_project.key_invariants[:8]
                )
                lines.append(f"project_invariants: {invs}")
            if active_project.active_goals:
                goals = "; ".join(
                    _sanitize_field(g, max_len=100) for g in active_project.active_goals[:8]
                )
                lines.append(f"project_goals: {goals}")

        lines.append("</identity_context>")

        return AssembledIdentityEnvelope(
            workspace_id=ws,
            user_id=uid,
            profile=profile,
            active_project=active_project,
            epistemic_stance=stance,
            require_fact_inference_proposal=require_fip,
            prompt_block="\n".join(lines),
            assembled_at=time.time(),
        )
