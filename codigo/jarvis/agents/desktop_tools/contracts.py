"""
Contratos inmutables y política de rutas seguras para herramientas de escritorio Windows (Fase 3).
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
import os
from pathlib import Path
from types import MappingProxyType
from typing import Any, Optional, Sequence, Tuple


class RiskLevel(Enum):
    """Semáforo de autonomía inteligente para herramientas de escritorio."""

    SAFE = "SAFE"
    CONFIRM = "CONFIRM"
    BLOCKED = "BLOCKED"


def _freeze_mapping(raw: Optional[Mapping[str, Any]]) -> Mapping[str, Any]:
    if not raw:
        return MappingProxyType({})
    return MappingProxyType({str(k): v for k, v in raw.items()})


def _normalize_windows_path(raw: str) -> Path:
    expanded = os.path.expandvars(os.path.expanduser(str(raw or "").strip()))
    return Path(expanded).resolve(strict=False)


@dataclass(frozen=True)
class AllowedRootsPolicy:
    """Política fail-closed de carpetas permitidas y bloqueo de rutas sensibles/sistema."""

    allowed_roots: Tuple[str, ...]
    blocked_prefixes: Tuple[str, ...] = (
        r"C:\Windows",
        r"C:\Program Files",
        r"C:\Program Files (x86)",
        r"C:\ProgramData",
    )
    blocked_segments: Tuple[str, ...] = (".ssh", ".gnupg", ".aws", ".kube")
    excluded_walk_dirs: Tuple[str, ...] = (
        ".venv",
        "venv",
        ".git",
        "node_modules",
        "__pycache__",
        ".next",
        ".pytest_cache",
    )

    def __post_init__(self) -> None:
        normalized: list[str] = []
        seen: set[str] = set()
        for r in self.allowed_roots or ():
            if not str(r).strip():
                continue
            resolved = str(_normalize_windows_path(str(r)))
            key = os.path.normcase(resolved)
            if key not in seen:
                seen.add(key)
                normalized.append(resolved)
        object.__setattr__(self, "allowed_roots", tuple(normalized))
        object.__setattr__(self, "blocked_prefixes", tuple(self.blocked_prefixes or ()))
        object.__setattr__(self, "blocked_segments", tuple(s.lower() for s in (self.blocked_segments or ())))
        object.__setattr__(self, "excluded_walk_dirs", tuple(self.excluded_walk_dirs or ()))

    @classmethod
    def default_windows_policy(cls, extra_roots: Sequence[str] = ()) -> "AllowedRootsPolicy":
        roots: list[str] = []
        raw_env = os.environ.get("JARVIS_ALLOWED_FOLDERS", "").strip()
        if raw_env:
            sep = ";" if ";" in raw_env else ("|" if "|" in raw_env else ",")
            roots.extend(p.strip() for p in raw_env.split(sep) if p.strip())
        else:
            home = os.path.expanduser("~")
            roots.extend(
                [
                    os.path.join(home, "Desktop"),
                    os.path.join(home, "Documents"),
                    os.path.join(home, "Downloads"),
                    r"C:\JARVIS",
                ]
            )
        for item in extra_roots or ():
            if str(item).strip():
                roots.append(str(item).strip())
        return cls(allowed_roots=tuple(roots))

    def resolve_safe_path(self, raw_path: str) -> Path:
        cleaned = str(raw_path or "").strip()
        if not cleaned:
            raise ValueError("La ruta no puede estar vacía.")
        if "\x00" in cleaned:
            raise PermissionError("BLOCKED: ruta con carácter nulo inválido.")
        if cleaned.startswith("\\\\") or cleaned.startswith("//"):
            raise PermissionError("BLOCKED: rutas UNC de red no permitidas.")

        resolved = _normalize_windows_path(cleaned)
        norm_resolved = os.path.normcase(str(resolved))

        for seg in resolved.parts:
            if seg.lower() in self.blocked_segments:
                raise PermissionError(f"BLOCKED: segmento protegido '{seg}' no accesible.")

        for prefix in self.blocked_prefixes:
            norm_prefix = os.path.normcase(str(_normalize_windows_path(prefix)))
            if norm_resolved == norm_prefix or norm_resolved.startswith(norm_prefix + os.sep):
                raise PermissionError(f"BLOCKED: ruta de sistema protegida ({prefix}).")

        if not self.allowed_roots:
            raise PermissionError("BLOCKED: no hay carpetas permitidas configuradas.")

        for root in self.allowed_roots:
            root_path = Path(root)
            try:
                if resolved.is_relative_to(root_path):
                    return resolved
            except ValueError:
                continue

        raise PermissionError(
            f"Ruta fuera de carpetas permitidas: '{resolved}'. Permitidas: {', '.join(self.allowed_roots)}"
        )

    def is_allowed(self, raw_path: str) -> bool:
        try:
            self.resolve_safe_path(raw_path)
            return True
        except Exception:  # noqa: BLE001
            return False


@dataclass(frozen=True)
class DesktopToolSpec:
    """Definición inmutable de una herramienta real de escritorio."""

    name: str
    description: str
    parameters_schema: Mapping[str, Any] = field(default_factory=dict)
    risk_level: RiskLevel = RiskLevel.SAFE
    summary_template: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "parameters_schema", _freeze_mapping(self.parameters_schema))


@dataclass(frozen=True)
class DesktopToolInvocationResult:
    """Resultado inmutable de ejecutar una herramienta de escritorio (incluye captura visual opcional)."""

    ok: bool
    output_text: str
    data: Mapping[str, Any] = field(default_factory=dict)
    error: Optional[str] = None
    image_base64: Optional[str] = None
    image_mime_type: Optional[str] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "data", _freeze_mapping(self.data))
