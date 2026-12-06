"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  createMemoryNote,
  deleteMemoryItem,
  fetchSkillsCatalog,
  JarvisConnectionConfig,
  MemoryEntry,
  searchMemory,
  SkillCatalogItem,
  SkillsCatalogResponse,
  SystemStatusResponse,
} from "@/lib/jarvisApi";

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

  useEffect(() => {
    void loadMemory("");
    void loadCatalog();
  }, [loadMemory, loadCatalog]);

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
    </div>
  );
}
