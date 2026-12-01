"""
Cargador declarativo de Skills basadas en SKILL.md (sin eval/exec).
"""

import os
import re
import uuid
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .contracts import DeclarativeSkillSpec


_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", re.DOTALL)


def _parse_frontmatter(raw_meta: str) -> Dict[str, str]:
    meta: Dict[str, str] = {}
    for raw_line in raw_meta.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        key, _, val = line.partition(":")
        cleaned_key = key.strip().lower().replace("-", "_")
        cleaned_val = val.strip().strip('"').strip("'")
        meta[cleaned_key] = cleaned_val
    return meta


def _parse_list_value(raw: str) -> Tuple[str, ...]:
    if not raw:
        return ()
    cleaned = raw.strip().strip("[]")
    items = [part.strip().strip('"').strip("'") for part in cleaned.split(",")]
    return tuple(i for i in items if i)


def _parse_bool_value(raw: str) -> bool:
    return raw.strip().lower() in ("true", "1", "yes", "on")


class SkillLoader:
    """Descubre, valida y carga especificaciones DeclarativeSkillSpec desde archivos SKILL.md."""

    def __init__(self) -> None:
        self._skills: Dict[str, DeclarativeSkillSpec] = {}

    def load_file(self, skill_md_path: str) -> DeclarativeSkillSpec:
        path = Path(skill_md_path).resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Archivo SKILL.md no encontrado: {skill_md_path}")

        raw_text = path.read_text(encoding="utf-8")
        match = _FRONTMATTER_RE.match(raw_text)
        if match:
            meta = _parse_frontmatter(match.group(1))
            instructions = match.group(2).strip()
        else:
            meta = {}
            instructions = raw_text.strip()

        name = meta.get("name") or path.parent.name
        if not name:
            raise ValueError(f"El archivo SKILL.md en '{path}' debe definir 'name'.")

        description = meta.get("description") or f"Skill declarativa '{name}'"
        allowed_tools = _parse_list_value(meta.get("allowed_tools", ""))
        requires_conf = _parse_bool_value(meta.get("requires_confirmation", "false"))

        spec = DeclarativeSkillSpec(
            skill_id=f"sk_decl_{uuid.uuid4().hex[:8]}",
            name=name,
            description=description,
            instructions=instructions,
            allowed_tools=allowed_tools,
            requires_confirmation=requires_conf,
            source_path=str(path),
        )
        self._skills[spec.name] = spec
        return spec

    def load_directory(self, root_dir: str) -> List[DeclarativeSkillSpec]:
        if not root_dir or not os.path.isdir(root_dir):
            return []
        loaded: List[DeclarativeSkillSpec] = []
        for dirpath, _, filenames in os.walk(root_dir):
            for fname in filenames:
                if fname.upper() == "SKILL.MD":
                    loaded.append(self.load_file(os.path.join(dirpath, fname)))
        return loaded

    def get_skill(self, name: str) -> Optional[DeclarativeSkillSpec]:
        return self._skills.get(name)

    def list_skills(self) -> List[DeclarativeSkillSpec]:
        return list(self._skills.values())
