"""
Re-exportación compatible de utilidades SQLite centralizadas (`jarvis.memory.sqlite_utils`)
manteniendo el grafo de importaciones entre subpaquetes como DAG estricto (`persistence -> memory`).
"""

from jarvis.memory.sqlite_utils import open_sqlite, try_vacuum_and_checkpoint

__all__ = ["open_sqlite", "try_vacuum_and_checkpoint"]
