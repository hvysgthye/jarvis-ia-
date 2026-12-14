"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  createMemoryNote,
  createSystemBackup,
  DeepHealthResponse,
  deleteMemoryItem,
  fetchDeepHealth,
  fetchSkillsCatalog,
  fetchSystemBackups,
  JarvisConnectionConfig,
  MemoryEntry,
  searchMemory,
  SkillCatalogItem,
  SkillsCatalogResponse,
  SystemBackupsResponse,
  SystemStatusResponse,
} from "@/lib/jarvisApi";

function probeStatusPillClass(status?: string): string {
  const normalized = (status || "").toLowerCase();
  if (normalized === "healthy" || normalized === "ok") return "pill ok";
  if (normalized === "degraded" || normalized === "warn" || normalized === "warning") return "pill warn";
  return "pill err";
}

function formatUnixTimestamp(ts?: number | null): string {
  if (typeof ts !== "number" || !Number.isFinite(ts) || ts <= 0) return "";
  const ms = ts > 1e12 ? ts : ts * 1000;
  return new Date(ms).toLocaleString();
}

interface KnowledgeSreExplorerProps {
  config: JarvisConnectionConfig;
  systemStatus: SystemStatusResponse | null;
  onUseCapabilityInChat: (capabilityValue: string, suggestedPrompt?: string) => void;
}

export function KnowledgeSreExplorer({
  config,
  systemStatus,
  onUseCapabilityInChat,
}: KnowledgeSreExplorerProps) {
  const [memoryQuery, setMemoryQuery] = useState<string>("");
  const [memoryItems, setMemoryItems] = useState<MemoryEntry[]>([]);
  const [newMemoryContent, setNewMemoryContent] = useState<string>("");
  const [newMemoryType, setNewMemoryType] = useState<string>("SEMANTIC");
  const [memoryBusy, setMemoryBusy] = useState<boolean>(false);
  const [memoryNotice, setMemoryNotice] = useState<string | null>(null);

  const [catalog, setCatalog] = useState<SkillsCatalogResponse | null>(null);
  const [catalogBusy, setCatalogBusy] = useState<boolean>(false);
  const [catalogError, setCatalogError] = useState<string | null>(null);

  const [deepHealth, setDeepHealth] = useState<DeepHealthResponse | null>(null);
  const [healthBusy, setHealthBusy] = useState<boolean>(false);
  const [healthNotice, setHealthNotice] = useState<string | null>(null);

  const [backupsData, setBackupsData] = useState<SystemBackupsResponse | null>(null);
  const [backupsBusy, setBackupsBusy] = useState<boolean>(false);
  const [backupsNotice, setBackupsNotice] = useState<string | null>(null);

  const loadMemory = useCallback(
    async (queryText: string) => {
      setMemoryBusy(true);
      setMemoryNotice(null);
      try {
        const items = await searchMemory(config, queryText, 20);
        setMemoryItems(items);
      } catch (err) {
        setMemoryNotice(err instanceof Error ? err.message : "Error buscando en memoria cognitiva");
      } finally {
        setMemoryBusy(false);
      }
    },
    [config]
  );

  const loadCatalog = useCallback(async () => {
    setCatalogBusy(true);
    setCatalogError(null);
    try {
      const data = await fetchSkillsCatalog(config);
      setCatalog(data);
    } catch (err) {
      setCatalogError(err instanceof Error ? err.message : "Error cargando catálogo de Skills");
    } finally {
      setCatalogBusy(false);
    }
  }, [config]);

  const loadDeepHealth = useCallback(async () => {
    setHealthBusy(true);
    setHealthNotice(null);
    try {
      const data = await fetchDeepHealth(config);
      setDeepHealth(data);
    } catch (err) {
      setHealthNotice(err instanceof Error ? err.message : "Sondas I/O no disponibles (verifica sesión/API)");
    } finally {
      setHealthBusy(false);
    }
  }, [config]);

  const loadBackups = useCallback(async () => {
    setBackupsBusy(true);
    setBackupsNotice(null);
    try {
      const data = await fetchSystemBackups(config);
      setBackupsData(data);
    } catch (err) {
      setBackupsNotice(err instanceof Error ? err.message : "Respaldos no disponibles (verifica sesión/API)");
    } finally {
      setBackupsBusy(false);
    }
  }, [config]);

  useEffect(() => {
    const t = window.setTimeout(() => {
      void loadMemory("");
      void loadCatalog();
      void loadDeepHealth();
      void loadBackups();
    }, 0);
    return () => window.clearTimeout(t);
  }, [loadMemory, loadCatalog, loadDeepHealth, loadBackups]);

  async function handleSearchMemory(e: React.FormEvent) {
    e.preventDefault();
    await loadMemory(memoryQuery.trim());
  }

  async function handleAddMemory(e: React.FormEvent) {
    e.preventDefault();
    if (!newMemoryContent.trim()) return;
    setMemoryBusy(true);
    setMemoryNotice(null);
    try {
      const res = await createMemoryNote(config, newMemoryContent.trim(), newMemoryType);
      setNewMemoryContent("");
      setMemoryNotice(`Nota guardada (${res.verdict || res.status || "OK"}).`);
      await loadMemory(memoryQuery.trim());
    } catch (err) {
      setMemoryNotice(err instanceof Error ? err.message : "Error creando nota de memoria");
    } finally {
      setMemoryBusy(false);
    }
  }

  async function handleDeleteMemory(memoryId: string) {
    setMemoryBusy(true);
    setMemoryNotice(null);
    try {
      await deleteMemoryItem(config, memoryId);
      setMemoryItems((prev) => prev.filter((m) => m.memory_id !== memoryId));
      setMemoryNotice(`Memoria ${memoryId} eliminada.`);
    } catch (err) {
      setMemoryNotice(err instanceof Error ? err.message : "Error eliminando memoria");
    } finally {
      setMemoryBusy(false);
    }
  }

  async function handleCreateBackup() {
    setBackupsBusy(true);
    setBackupsNotice(null);
    try {
      const res = await createSystemBackup(config);
      setBackupsData({
        workspace_id: res.workspace_id,
        scheduler: res.scheduler,
        backups: res.backups,
      });
      setBackupsNotice(
        `Respaldo ${res.backup_file} creado · Integridad: ${res.integrity_ok ? "OK" : "ERROR"}.`
      );
    } catch (err) {
      setBackupsNotice(err instanceof Error ? err.message : "Error creando respaldo SQLite WAL");
    } finally {
      setBackupsBusy(false);
    }
  }

  const skillsList: SkillCatalogItem[] =
    catalog?.skills && catalog.skills.length > 0
      ? catalog.skills
      : (systemStatus?.skills ?? []).map((name) => ({
          skill_id: name,
          name,
          description: "Skill declarativa cargada en runtime",
          allowed_tools: [],
          requires_confirmation: false,
        }));

  const mcpTools = catalog?.mcp_tools?.length ? catalog.mcp_tools : systemStatus?.mcp_tools ?? [];
  const mcpServers = catalog?.mcp_servers?.length ? catalog.mcp_servers : systemStatus?.mcp_servers ?? [];
  const usage = systemStatus?.llm?.workspace_usage;

  return (
    <div className="explorer-stack">
      {/* Row 1: SRE & LLM Provider Metrics */}
      <section className="card" aria-label="Métricas SRE y Proveedores LLM">
        <div className="mission-meta">
          <h2>Telemetría SRE &amp; Proveedores LLM ({config.workspaceId})</h2>
          <div className="row">
            <span className={systemStatus?.bus_running ? "pill ok" : "pill warn"}>
              EventBus: {systemStatus?.bus_running ? "RUNNING" : "STOPPED"}
            </span>
            <span className={systemStatus?.core_state === "READY" ? "pill ok" : "pill warn"}>
              Core: {systemStatus?.core_state ?? "UNKNOWN"}
            </span>
          </div>
        </div>

        <div className="sre-metrics-grid">
          <div className="metric-box">
            <div className="label">Tokens Totales</div>
            <div className="value">{usage?.total_tokens ?? 0}</div>
          </div>
          <div className="metric-box">
            <div className="label">Prompt / Completion</div>
            <div className="value">
              {usage?.prompt_tokens ?? 0} / {usage?.completion_tokens ?? 0}
            </div>
          </div>
          <div className="metric-box">
            <div className="label">Llamadas / Failovers</div>
            <div className="value">
              {usage?.calls ?? 0} / {usage?.failovers ?? 0}
            </div>
          </div>
          <div className="metric-box">
            <div className="label">Coste Estimado (USD)</div>
            <div className="value">${(usage?.estimated_cost_usd ?? 0).toFixed(4)}</div>
          </div>
          <div className="metric-box">
            <div className="label">Skills Activas</div>
            <div className="value">{skillsList.length}</div>
          </div>
          <div className="metric-box">
            <div className="label">Servidores MCP</div>
            <div className="value">{mcpServers.length}</div>
          </div>
        </div>

        <div className="row" style={{ marginTop: "0.25rem" }}>
          <span className="mono">Proveedores LLM:</span>
          {(systemStatus?.llm?.providers ?? []).length === 0 ? (
            <span className="mono">Sin proveedores reportados</span>
          ) : (
            systemStatus?.llm?.providers?.map((p) => (
              <span key={`${p.role}-${p.name}`} className="pill ok">
                [{p.role}] {p.name} · {p.model || "default"}
              </span>
            ))
          )}
        </div>
      </section>

      <div className="explorer-grid">
        {/* Row 2 Left: Live Cognitive Memory */}
        <section className="card" aria-label="Memoria Cognitiva del Workspace">
          <div className="mission-meta">
            <h2>Memoria Cognitiva ({memoryItems.length})</h2>
            <button type="button" className="btn-secondary btn-sm" onClick={() => void loadMemory(memoryQuery.trim())}>
              Refrescar
            </button>
          </div>

          <form onSubmit={(e) => void handleSearchMemory(e)} className="row">
            <input
              placeholder="Buscar hechos, preferencias, contexto..."
              value={memoryQuery}
              onChange={(e) => setMemoryQuery(e.target.value)}
              style={{ flex: 1, minWidth: "180px" }}
            />
            <button type="submit" className="btn-primary" disabled={memoryBusy}>
              Buscar
            </button>
          </form>

          <form onSubmit={(e) => void handleAddMemory(e)} className="field">
            <label htmlFor="new-memory-content">Agregar Nota a Memoria Cognitiva</label>
            <textarea
              id="new-memory-content"
              rows={2}
              placeholder="Ej. El servidor de producción usa Python 3.12 y puerto 8000..."
              value={newMemoryContent}
              onChange={(e) => setNewMemoryContent(e.target.value)}
            />
            <div className="row">
              <select value={newMemoryType} onChange={(e) => setNewMemoryType(e.target.value)}>
                <option value="SEMANTIC">SEMANTIC</option>
                <option value="EPISODIC">EPISODIC</option>
                <option value="PROCEDURAL">PROCEDURAL</option>
                <option value="PREFERENCE">PREFERENCE</option>
                <option value="RESOURCE">RESOURCE</option>
              </select>
              <button type="submit" className="btn-primary" disabled={memoryBusy || !newMemoryContent.trim()}>
                Guardar en Memoria
              </button>
            </div>
          </form>

          {memoryNotice && <div className="mono">{memoryNotice}</div>}

          <div className="mission-list">
            {memoryItems.length === 0 ? (
              <p className="mono">Sin memorias encontradas para la consulta actual.</p>
            ) : (
              memoryItems.map((item) => (
                <div key={item.memory_id} className="event-card">
                  <div className="mission-meta">
                    <span className="pill ok">{item.memory_type || "MEMORY"}</span>
                    <div className="row">
                      {typeof item.score === "number" && (
                        <span className="mono">score: {item.score.toFixed(2)}</span>
                      )}
                      <button
                        type="button"
                        className="btn-ghost-sm"
                        disabled={memoryBusy}
                        onClick={() => void handleDeleteMemory(item.memory_id)}
                      >
                        Eliminar
                      </button>
                    </div>
                  </div>
                  <div style={{ marginTop: "0.35rem", whiteSpace: "pre-wrap" }}>{item.content}</div>
                  {item.tags && item.tags.length > 0 && (
                    <div className="row" style={{ marginTop: "0.35rem" }}>
                      {item.tags.map((t) => (
                        <span key={t} className="mono pill">
                          #{t}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              ))
            )}
          </div>
        </section>

        {/* Row 2 Right: Interactive Skills & MCP Catalog */}
        <section className="card" aria-label="Catálogo Interactivo de Skills y MCP">
          <div className="mission-meta">
            <h2>Catálogo Skills ({skillsList.length}) &amp; MCP ({mcpTools.length})</h2>
            <button type="button" className="btn-secondary btn-sm" disabled={catalogBusy} onClick={() => void loadCatalog()}>
              Actualizar Catálogo
            </button>
          </div>

          {catalogError && <div className="mono">{catalogError}</div>}

          <div className="skills-cards-grid">
            {skillsList.map((skill) => {
              const capVal = `skill:${skill.name}`;
              return (
                <article key={skill.skill_id || skill.name} className="skill-card">
                  <div className="mission-meta">
                    <strong>{skill.name}</strong>
                    <span className={skill.requires_confirmation ? "pill warn" : "pill ok"}>
                      {skill.requires_confirmation ? "ADR-002" : "Auto"}
                    </span>
                  </div>
                  <p className="skill-desc">{skill.description || "Skill declarativa JARVIS"}</p>
                  {skill.allowed_tools && skill.allowed_tools.length > 0 && (
                    <div className="mono" style={{ fontSize: "0.72rem", color: "var(--muted)" }}>
                      Tools: {skill.allowed_tools.join(", ")}
                    </div>
                  )}
                  <div className="row" style={{ marginTop: "auto", paddingTop: "0.4rem" }}>
                    <button
                      type="button"
                      className="btn-primary btn-sm"
                      onClick={() =>
                        onUseCapabilityInChat(capVal, `Ejecuta la skill ${skill.name} sobre el workspace actual.`)
                      }
                    >
                      Usar en Chat
                    </button>
                  </div>
                </article>
              );
            })}
          </div>

          {mcpTools.length > 0 && (
            <div style={{ marginTop: "0.5rem" }}>
              <h3 className="section-subtitle">Herramientas MCP Descubiertas</h3>
              <div className="row">
                {mcpTools.map((tool) => (
                  <button
                    key={tool}
                    type="button"
                    className="btn-secondary btn-sm"
                    onClick={() => onUseCapabilityInChat(`mcp:${tool}`)}
                    title="Seleccionar herramienta MCP en Chat"
                  >
                    mcp:{tool} → Usar en Chat
                  </button>
                ))}
              </div>
            </div>
          )}
        </section>
      </div>

      {/* Row 3: Respaldos SQLite WAL & Sondas I/O Profundas (24/7) */}
      <section className="card" aria-label="Respaldos SQLite WAL y Sondas I/O Profundas">
        <div className="mission-meta">
          <h2>Respaldos SQLite WAL &amp; Sondas I/O Profundas (24/7)</h2>
          <div className="row">
            {deepHealth && (
              <span className={probeStatusPillClass(deepHealth.status)}>
                Salud I/O: {deepHealth.status.toUpperCase()}
              </span>
            )}
            <span className={backupsData?.scheduler?.running ? "pill ok" : "pill warn"}>
              Auto-Backup: {backupsData?.scheduler?.running ? "ACTIVO" : "INACTIVO"}
            </span>
          </div>
        </div>

        <div className="explorer-grid">
          {/* Sondas I/O Profundas */}
          <div className="field">
            <div className="mission-meta">
              <h3 className="section-subtitle">Sondas I/O Profundas</h3>
              <button
                type="button"
                className="btn-primary btn-sm"
                disabled={healthBusy}
                onClick={() => void loadDeepHealth()}
              >
                {healthBusy ? "Sondeando..." : "Sondear Salud I/O"}
              </button>
            </div>

            {deepHealth?.checked_at ? (
              <div className="mono" style={{ fontSize: "0.74rem", color: "var(--muted)" }}>
                Último sondeo: {formatUnixTimestamp(deepHealth.checked_at)}
              </div>
            ) : null}

            {healthNotice && <div className="mono">{healthNotice}</div>}

            <div className="mission-list">
              {!deepHealth || deepHealth.probes.length === 0 ? (
                <p className="mono">Pulsa &ldquo;Sondear Salud I/O&rdquo; para inspeccionar subsistemas.</p>
              ) : (
                deepHealth.probes.map((probe) => (
                  <div key={probe.component} className="event-card">
                    <div className="mission-meta">
                      <strong>{probe.component}</strong>
                      <div className="row">
                        <span className="mono">{Number(probe.latency_ms).toFixed(1)} ms</span>
                        <span className={probeStatusPillClass(probe.status)}>{probe.status}</span>
                      </div>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>

          {/* Respaldos SQLite WAL */}
          <div className="field">
            <div className="mission-meta">
              <h3 className="section-subtitle">
                Respaldos SQLite WAL ({backupsData?.backups?.length ?? 0})
              </h3>
              <div className="row">
                <button
                  type="button"
                  className="btn-approve btn-sm"
                  disabled={backupsBusy}
                  onClick={() => void handleCreateBackup()}
                >
                  {backupsBusy ? "Respaldando..." : "Crear Respaldo Ahora"}
                </button>
                <button
                  type="button"
                  className="btn-secondary btn-sm"
                  disabled={backupsBusy}
                  onClick={() => void loadBackups()}
                >
                  Refrescar
                </button>
              </div>
            </div>

            {backupsData?.scheduler && (
              <div className="mono" style={{ fontSize: "0.74rem", color: "var(--muted)" }}>
                {typeof backupsData.scheduler.interval_seconds === "number"
                  ? `Intervalo: ${backupsData.scheduler.interval_seconds}s`
                  : "Scheduler SQLite"}
                {backupsData.scheduler.last_backup_at
                  ? ` · Último: ${formatUnixTimestamp(backupsData.scheduler.last_backup_at)}`
                  : ""}
                {backupsData.scheduler.last_error ? ` · Error: ${backupsData.scheduler.last_error}` : ""}
              </div>
            )}

            {backupsNotice && <div className="mono">{backupsNotice}</div>}

            <div className="mission-list">
              {!backupsData || backupsData.backups.length === 0 ? (
                <p className="mono">No hay respaldos registrados todavía.</p>
              ) : (
                backupsData.backups.map((b) => (
                  <div key={b.filename} className="event-card">
                    <div className="mission-meta">
                      <strong className="mono">{b.filename}</strong>
                      <span className={b.integrity_ok ? "pill ok" : "pill err"}>
                        {b.integrity_ok ? "OK" : "ERROR"}
                      </span>
                    </div>
                    <div className="mission-meta" style={{ marginTop: "0.3rem" }}>
                      <span className="mono">{(b.size_bytes / 1024).toFixed(1)} KB</span>
                      <span className="mono">{formatUnixTimestamp(b.created_at)}</span>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}
