"""Interfaz CLI oficial de JARVIS IA (`python -m jarvis` / `jarvis`)."""

import argparse
import json
import os
import sys
import time
import uuid
from typing import Any, Dict, List, Optional

import uvicorn

from jarvis.bootstrap import DependencyContainer, SystemConfiguration, create_api_app
from jarvis.core.contracts import CoreRequest, CoreStatus
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.persistence.backup import BackupManager
from jarvis.runtime.engine import RuntimeEngine


def _build_runtime_from_args(args: argparse.Namespace) -> RuntimeEngine:
    cfg = SystemConfiguration.from_env()
    if getattr(args, "db_path", None):
        db_dir = os.path.dirname(os.path.abspath(args.db_path))
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)
        cfg = SystemConfiguration(
            environment=cfg.environment,
            infrastructure_mode="real",
            llm_provider=cfg.llm_provider,
            llm_model=cfg.llm_model,
            llm_fallback_provider=cfg.llm_fallback_provider,
            gemini_model=cfg.gemini_model,
            ollama_model=cfg.ollama_model,
            ollama_host=cfg.ollama_host,
            max_context_tokens=cfg.max_context_tokens,
            llm_fallback_providers=cfg.llm_fallback_providers,
            debug_mode=cfg.debug_mode,
            default_workspace_id=cfg.default_workspace_id,
            max_agent_steps=cfg.max_agent_steps,
            execution_timeout_seconds=cfg.execution_timeout_seconds,
            memory_enabled=cfg.memory_enabled,
            event_bus_enabled=cfg.event_bus_enabled,
            db_path=args.db_path,
            vector_db_path=os.path.join(db_dir, "vector.db") if db_dir else cfg.vector_db_path,
            telemetry_db_path=os.path.join(db_dir, "telemetry.db") if db_dir else cfg.telemetry_db_path,
            custom_settings=cfg.custom_settings,
        )
    container = DependencyContainer.build_default(config=cfg)
    runtime = RuntimeEngine(container=container)
    runtime.bootstrap_and_start()
    return runtime


def _run_mission_once(
    runtime: RuntimeEngine,
    workspace: str,
    intent: str,
    session_id: Optional[str] = None,
    user_id: str = "cli_user",
) -> Dict[str, Any]:
    ws_id = workspace.strip()
    WorkspaceRegistry.register(ws_id)
    core = runtime.container.resolve("CoreEngine")
    metadata: Dict[str, Any] = {"source": "cli"}
    if session_id:
        metadata["session_id"] = session_id
    req = CoreRequest(
        message=intent,
        workspace_id=ws_id,
        request_id=f"cli_{uuid.uuid4().hex[:10]}",
        channel_id="cli",
        user_id=user_id,
        metadata=metadata,
        timestamp=time.time(),
    )
    resp = core.process(req)
    return {
        "status": resp.status.name,
        "request_id": resp.request_id,
        "execution_id": resp.execution_id,
        "text_output": resp.text_output,
        "confirmation_reason": resp.confirmation_reason,
        "error": resp.error.message if resp.error else None,
    }


def _cmd_serve(args: argparse.Namespace) -> int:
    if args.host:
        os.environ.setdefault("JARVIS_HOST", args.host)
    if args.port:
        os.environ.setdefault("JARVIS_PORT", str(args.port))
    api_app = create_api_app()
    uvicorn.run(
        api_app,
        host=args.host,
        port=args.port,
        log_level="info",
    )
    return 0


def _cmd_mission(args: argparse.Namespace) -> int:
    runtime = _build_runtime_from_args(args)
    try:
        result = _run_mission_once(
            runtime=runtime,
            workspace=args.workspace,
            intent=args.intent,
            session_id=args.session_id,
        )
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(f"[{result['status']}] {result['text_output']}")
            if result["error"]:
                print(f"Error: {result['error']}", file=sys.stderr)
        return 0 if result["status"] in (CoreStatus.SUCCESS.name, CoreStatus.REQUIRES_USER_CONFIRMATION.name) else 1
    finally:
        runtime.shutdown()


def _cmd_chat(args: argparse.Namespace) -> int:
    runtime = _build_runtime_from_args(args)
    session_id = args.session_id or f"cli_sess_{uuid.uuid4().hex[:8]}"
    try:
        if args.once:
            res = _run_mission_once(runtime, args.workspace, args.once, session_id=session_id)
            print(f"[{res['status']}] {res['text_output']}")
            return 0 if res["status"] != CoreStatus.ERROR.name else 1

        print(f"JARVIS Chat (workspace={args.workspace}, session={session_id}). Escribe 'exit' para salir.")
        while True:
            try:
                user_line = input("tu> ").strip()
            except EOFError:
                break
            if not user_line:
                continue
            if user_line.lower() in ("exit", "quit", "/exit", "/quit"):
                break
            res = _run_mission_once(runtime, args.workspace, user_line, session_id=session_id)
            print(f"jarvis[{res['status']}]> {res['text_output']}")
        return 0
    finally:
        runtime.shutdown()


def _cmd_health(args: argparse.Namespace) -> int:
    runtime = _build_runtime_from_args(args)
    try:
        report = runtime.generate_report()
        payload = {
            "runtime_id": report.runtime_id,
            "global_status": report.global_status,
            "active_components_count": report.active_components_count,
            "degraded_components": list(report.degraded_components),
            "critical_errors_count": report.critical_errors_count,
            "components": {
                cid: {"status": ch.status.name, "details": dict(ch.details)}
                for cid, ch in report.health_map.items()
            },
        }
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(
                f"status={payload['global_status']} components={payload['active_components_count']} degraded={len(payload['degraded_components'])}"
            )
        return 0 if not payload["degraded_components"] else 1
    finally:
        runtime.shutdown()


def _cmd_backup(args: argparse.Namespace) -> int:
    manager = BackupManager(max_backups=args.max_backups)
    if args.verify:
        ok = manager.verify_sqlite_integrity(args.verify)
        print(json.dumps({"file": args.verify, "integrity_ok": ok}))
        return 0 if ok else 1

    backup_file = manager.backup_sqlite(
        source_db_path=args.db_path,
        backup_dir=args.out_dir,
        max_backups=args.max_backups,
    )
    ok = manager.verify_sqlite_integrity(backup_file)
    print(json.dumps({"backup_file": backup_file, "integrity_ok": ok}))
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="jarvis", description="JARVIS IA Cognitive Autonomous CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_serve = sub.add_parser("serve", help="Inicia el servidor FastAPI + WebSockets 24/7")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8000)
    p_serve.set_defaults(func=_cmd_serve)

    p_mission = sub.add_parser("mission", help="Ejecuta una misión única")
    p_mission.add_argument("--workspace", default="default_workspace")
    p_mission.add_argument("--intent", required=True)
    p_mission.add_argument("--session-id", default=None)
    p_mission.add_argument("--db-path", default=None)
    p_mission.add_argument("--json", action="store_true")
    p_mission.set_defaults(func=_cmd_mission)

    p_chat = sub.add_parser("chat", help="Inicia sesión de chat multi-turno")
    p_chat.add_argument("--workspace", default="default_workspace")
    p_chat.add_argument("--session-id", default=None)
    p_chat.add_argument("--db-path", default=None)
    p_chat.add_argument("--once", default=None)
    p_chat.set_defaults(func=_cmd_chat)

    p_health = sub.add_parser("health", help="Inspecciona salud de subsistemas del runtime")
    p_health.add_argument("--db-path", default=None)
    p_health.add_argument("--json", action="store_true")
    p_health.set_defaults(func=_cmd_health)

    p_backup = sub.add_parser("backup", help="Crea o verifica respaldos online SQLite")
    p_backup.add_argument("--db-path", default="data/jarvis.db")
    p_backup.add_argument("--out-dir", default="data/backups")
    p_backup.add_argument("--max-backups", type=int, default=7)
    p_backup.add_argument("--verify", default=None)
    p_backup.set_defaults(func=_cmd_backup)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
