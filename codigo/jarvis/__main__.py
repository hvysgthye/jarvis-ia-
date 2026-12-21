"""Interfaz CLI oficial de JARVIS IA (`python -m jarvis` / `jarvis`)."""

import argparse
import json
import os
import sys
import time
import uuid
from typing import Any, Dict, List, Optional

import uvicorn

from jarvis.bootstrap import DependencyContainer, SystemConfiguration
from jarvis.core.contracts import CoreRequest, CoreStatus
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.persistence.backup import BackupManager
from jarvis.runtime import create_runtime_api_app
from jarvis.runtime.engine import RuntimeEngine
from jarvis.security.contracts import Role, UserIdentity
from jarvis.security.identity import SessionManager
from jarvis.security.rbac import RBACManager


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
            personal_local_mode=cfg.personal_local_mode,
            default_workspace_id=cfg.default_workspace_id,
            max_agent_steps=cfg.max_agent_steps,
            execution_timeout_seconds=cfg.execution_timeout_seconds,
            memory_enabled=cfg.memory_enabled,
            event_bus_enabled=cfg.event_bus_enabled,
            db_path=args.db_path,
            vector_db_path=os.path.join(db_dir, "jarvis_vectors.db") if db_dir else cfg.vector_db_path,
            telemetry_db_path=os.path.join(db_dir, "jarvis_telemetry.db") if db_dir else cfg.telemetry_db_path,
            rag_db_path=os.path.join(db_dir, "rag_local.db") if db_dir else cfg.rag_db_path,
            autonomy_db_path=os.path.join(db_dir, "autonomy.db") if db_dir else cfg.autonomy_db_path,
            sync_outbox_db_path=os.path.join(db_dir, "sync_outbox.db") if db_dir else cfg.sync_outbox_db_path,
            approvals_db_path=os.path.join(db_dir, "jarvis_approvals.db") if db_dir else cfg.approvals_db_path,
            allowed_folders=cfg.allowed_folders,
            obsidian_vault_path=cfg.obsidian_vault_path,
            chrome_cdp_url=cfg.chrome_cdp_url,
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
    target: Optional[str] = None,
) -> Dict[str, Any]:
    ws_id = workspace.strip()
    WorkspaceRegistry.register(ws_id)
    core = runtime.container.resolve("CoreEngine")
    metadata: Dict[str, Any] = {"source": "cli"}
    if session_id:
        metadata["session_id"] = session_id
    if target and str(target).strip():
        metadata["target"] = str(target).strip()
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
    api_app = create_runtime_api_app()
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
            target=getattr(args, "target", None),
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
    session_id = args.session_id or f"cli_sess_{uuid.uuid4().hex}"
    target = getattr(args, "target", None)
    try:
        if args.once:
            res = _run_mission_once(runtime, args.workspace, args.once, session_id=session_id, target=target)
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
            res = _run_mission_once(runtime, args.workspace, user_line, session_id=session_id, target=target)
            print(f"jarvis[{res['status']}]> {res['text_output']}")
        return 0
    finally:
        runtime.shutdown()


def _cmd_mcp_serve(args: argparse.Namespace) -> int:
    from jarvis.mcp import JarvisMCPServer

    server = JarvisMCPServer(
        workspace_id=args.workspace,
        workspace_root=args.workspace_root,
        skills_dir=args.skills_dir,
        vector_db_path=args.vector_db_path or os.environ.get("JARVIS_VECTOR_DB_PATH", "data/jarvis_vectors.db"),
    )
    server.serve_stdio()
    return 0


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

    restore_src = getattr(args, "restore", None)
    if restore_src:
        target_db = args.db_path or os.environ.get("JARVIS_DB_PATH", "data/jarvis_events.db")
        manager.restore_sqlite(restore_src, target_db)
        ok = manager.verify_sqlite_integrity(target_db)
        print(json.dumps({"restored_from": restore_src, "target_db": target_db, "integrity_ok": ok}))
        return 0 if ok else 1

    backup_file = manager.backup_sqlite(
        source_db_path=args.db_path,
        backup_dir=args.out_dir,
        max_backups=args.max_backups,
    )
    ok = manager.verify_sqlite_integrity(backup_file)
    print(json.dumps({"backup_file": backup_file, "integrity_ok": ok}))
    return 0 if ok else 1


def _cmd_token(args: argparse.Namespace) -> int:
    db_path = args.db_path or os.environ.get("JARVIS_DB_PATH", "data/jarvis_events.db")
    if args.token_action == "revoke":
        sess_mgr = SessionManager(db_path=db_path)
        sess_mgr.revoke_session(args.token)
        payload = {"status": "revoked", "db_path": db_path}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print("revoked")
        return 0
    if args.token_action != "create":
        print("Acción de token no soportada", file=sys.stderr)
        return 1
    role_enum = Role[args.role.strip().upper()]
    workspaces = [w.strip() for w in (args.workspaces or "").split(",") if w.strip()]
    perms = list(RBACManager.DEFAULT_ROLE_PERMISSIONS.get(role_enum, ["read"]))
    sess_mgr = SessionManager(db_path=db_path)
    identity = UserIdentity(
        user_id=args.user_id or f"usr_{args.user.strip()}",
        username=args.user.strip(),
        role=role_enum,
        permissions=perms,
        metadata={"workspaces": workspaces, "source": "cli_token_create"},
    )
    token = sess_mgr.create_session(identity, ttl_seconds=float(args.ttl))
    payload = {
        "token": token,
        "username": identity.username,
        "role": role_enum.value,
        "workspaces": workspaces,
        "ttl_seconds": float(args.ttl),
        "db_path": db_path,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(token)
    return 0


def _cmd_workspace(args: argparse.Namespace) -> int:
    db_path = args.db_path or os.environ.get("JARVIS_DB_PATH", "data/jarvis_events.db")
    WorkspaceRegistry.configure_persistence(db_path)
    if args.ws_action == "add":
        ws_id = args.workspace_id.strip()
        if ws_id in ("system", "system_security"):
            print("No se puede registrar un workspace reservado del sistema", file=sys.stderr)
            return 1
        WorkspaceRegistry.register(ws_id)
        payload = {"workspace_id": ws_id, "status": "authorized", "db_path": db_path}
        print(json.dumps(payload, ensure_ascii=False, indent=2) if args.json else ws_id)
        return 0
    if args.ws_action == "list":
        workspaces = WorkspaceRegistry.list_authorized(include_reserved=False)
        payload = {"workspaces": workspaces, "db_path": db_path}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            for ws in workspaces:
                print(ws)
        return 0
    return 1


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
    p_mission.add_argument("--target", default=None, help="Capacidad, skill:<nombre> o mcp:<srv>:<tool> explícita")
    p_mission.add_argument("--db-path", default=None)
    p_mission.add_argument("--json", action="store_true")
    p_mission.set_defaults(func=_cmd_mission)

    p_chat = sub.add_parser("chat", help="Inicia sesión de chat multi-turno")
    p_chat.add_argument("--workspace", default="default_workspace")
    p_chat.add_argument("--session-id", default=None)
    p_chat.add_argument("--target", default=None)
    p_chat.add_argument("--db-path", default=None)
    p_chat.add_argument("--once", default=None)
    p_chat.set_defaults(func=_cmd_chat)

    p_mcp = sub.add_parser("mcp-serve", help="Inicia JARVIS como servidor MCP JSON-RPC 2.0 sobre stdio")
    p_mcp.add_argument("--workspace", default="default_workspace")
    p_mcp.add_argument("--workspace-root", default=".")
    p_mcp.add_argument("--skills-dir", default="skills")
    p_mcp.add_argument("--vector-db-path", default=None)
    p_mcp.set_defaults(func=_cmd_mcp_serve)

    p_health = sub.add_parser("health", help="Inspecciona salud de subsistemas del runtime")
    p_health.add_argument("--db-path", default=None)
    p_health.add_argument("--json", action="store_true")
    p_health.set_defaults(func=_cmd_health)

    p_backup = sub.add_parser("backup", help="Crea o verifica respaldos online SQLite")
    p_backup.add_argument("--db-path", default="data/jarvis_events.db")
    p_backup.add_argument("--out-dir", default="data/backups")
    p_backup.add_argument("--max-backups", type=int, default=7)
    p_backup.add_argument("--verify", default=None)
    p_backup.add_argument("--restore", default=None, help="Ruta de archivo .db respaldo a restaurar sobre --db-path")
    p_backup.set_defaults(func=_cmd_backup)

    p_token = sub.add_parser("token", help="Gestiona tokens Bearer persistidos en SQLite")
    token_sub = p_token.add_subparsers(dest="token_action", required=True)
    p_tok_create = token_sub.add_parser("create", help="Emite un token Bearer persistido")
    p_tok_create.add_argument("--user", required=True)
    p_tok_create.add_argument("--user-id", default=None)
    p_tok_create.add_argument("--role", default="OPERATOR", choices=["ADMIN", "DEVELOPER", "OPERATOR", "GUEST"])
    p_tok_create.add_argument("--workspaces", default="default_workspace")
    p_tok_create.add_argument("--ttl", type=float, default=86400.0)
    p_tok_create.add_argument("--db-path", default=None)
    p_tok_create.add_argument("--json", action="store_true")
    p_tok_create.set_defaults(func=_cmd_token)

    p_tok_revoke = token_sub.add_parser("revoke", help="Revoca un token Bearer persistido")
    p_tok_revoke.add_argument("--token", required=True)
    p_tok_revoke.add_argument("--db-path", default=None)
    p_tok_revoke.add_argument("--json", action="store_true")
    p_tok_revoke.set_defaults(func=_cmd_token)

    p_ws = sub.add_parser("workspace", help="Administra workspaces autorizados")
    ws_sub = p_ws.add_subparsers(dest="ws_action", required=True)
    p_ws_add = ws_sub.add_parser("add", help="Registra un workspace autorizado")
    p_ws_add.add_argument("workspace_id")
    p_ws_add.add_argument("--db-path", default=None)
    p_ws_add.add_argument("--json", action="store_true")
    p_ws_add.set_defaults(func=_cmd_workspace)

    p_ws_list = ws_sub.add_parser("list", help="Lista workspaces autorizados")
    p_ws_list.add_argument("--db-path", default=None)
    p_ws_list.add_argument("--json", action="store_true")
    p_ws_list.set_defaults(func=_cmd_workspace)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    if "PYTEST_CURRENT_TEST" not in os.environ and os.environ.get("JARVIS_SKIP_DOTENV", "").strip().lower() not in ("1", "true", "yes"):
        from jarvis.bootstrap.configuration import load_dotenv_file
        load_dotenv_file()
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
