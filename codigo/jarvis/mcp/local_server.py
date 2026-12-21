"""Entrypoint ejecutable (`python -m jarvis.mcp.local_server`) para el servidor MCP stdio local."""

import os
from pathlib import Path

from jarvis.persistence.database_registry import DatabaseRegistry
from .server import JarvisMCPServer


def resolve_local_mcp_vector_db(repo_root: Path) -> str:
    """Resuelve la ruta canónica de la base vectorial para el servidor MCP local."""
    registry = DatabaseRegistry.from_env(default_data_dir=str(repo_root / "data"))
    return registry.vector


def main() -> int:
    repo_root = Path(__file__).resolve().parents[3]
    workspace_id = os.environ.get("JARVIS_WORKSPACE_ID", "default_workspace").strip() or "default_workspace"
    workspace_root = os.environ.get("JARVIS_WORKSPACE_ROOT", "").strip() or str(repo_root)
    skills_dir = os.environ.get("JARVIS_SKILLS_DIR", "").strip() or str(repo_root / "skills")
    vector_db = resolve_local_mcp_vector_db(repo_root)

    server = JarvisMCPServer(
        workspace_id=workspace_id,
        workspace_root=workspace_root,
        skills_dir=skills_dir,
        vector_db_path=vector_db,
    )
    server.serve_stdio()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
