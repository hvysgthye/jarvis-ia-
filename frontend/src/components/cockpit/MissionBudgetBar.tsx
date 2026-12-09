"use client";

import React from "react";
import { IntelligenceBudgetItem } from "@/lib/jarvisApi";

interface MissionBudgetBarProps {
  budgets: IntelligenceBudgetItem[];
  loading: boolean;
  onRefresh: () => void;
}

function pct(used: number, max: number): number {
  if (max <= 0) return 0;
  return Math.min(100, Math.max(0, Math.round((used / max) * 100)));
}

export function MissionBudgetBar({ budgets, loading, onRefresh }: MissionBudgetBarProps) {
  return (
    <section className="cockpit-card" aria-label="Telemetría SharedMissionBudget">
      <div className="cockpit-card-header">
        <h2>3. Telemetría SharedMissionBudget (ADR-020)</h2>
        <button type="button" className="btn-secondary btn-sm" disabled={loading} onClick={onRefresh}>
          {loading ? "Actualizando..." : "Actualizar"}
        </button>
      </div>

      {budgets.length === 0 ? (
        <p className="cockpit-muted">No hay presupuestos de misión registrados para este alcance.</p>
      ) : (
        <div className="cockpit-budget-list">
          {budgets.map((b) => {
            const tokensUsed = b.tokens.committed + b.tokens.reserved;
            const costUsed = b.cost_usd.committed + b.cost_usd.reserved;
            const stepsUsed = b.steps.committed + b.steps.reserved;
            const wallUsed = b.wall_time_s.elapsed;

            const dims = [
              {
                key: "tokens",
                label: "Tokens",
                usedLabel: `${tokensUsed.toLocaleString()} / ${b.tokens.max.toLocaleString()} (restante: ${b.tokens.remaining.toLocaleString()})`,
                percent: pct(tokensUsed, b.tokens.max),
              },
              {
                key: "cost",
                label: "Coste USD",
                usedLabel: `$${costUsed.toFixed(4)} / $${b.cost_usd.max.toFixed(2)} (restante: $${b.cost_usd.remaining.toFixed(4)})`,
                percent: pct(costUsed, b.cost_usd.max),
              },
              {
                key: "steps",
                label: "Pasos",
                usedLabel: `${stepsUsed} / ${b.steps.max} (restante: ${b.steps.remaining})`,
                percent: pct(stepsUsed, b.steps.max),
              },
              {
                key: "wall",
                label: "Wall Time",
                usedLabel: `${wallUsed.toFixed(1)}s / ${b.wall_time_s.max.toFixed(1)}s (restante: ${b.wall_time_s.remaining.toFixed(1)}s)`,
                percent: pct(wallUsed, b.wall_time_s.max),
              },
            ];

            return (
              <div key={b.mission_id} className="cockpit-budget-card">
                <div className="cockpit-card-header">
                  <strong className="mono">Misión: {b.mission_id}</strong>
                  <div className="row">
                    <span className="cockpit-chip cockpit-chip-fact">
                      Reservas activas: {b.active_reservations}
                    </span>
                    <span className={b.exhausted ? "cockpit-chip cockpit-chip-err" : "cockpit-chip cockpit-chip-ok"}>
                      {b.exhausted ? "AGOTADO" : "DISPONIBLE"}
                    </span>
                  </div>
                </div>

                <div className="cockpit-bars-grid">
                  {dims.map((d) => (
                    <div key={d.key} className="cockpit-bar-item">
                      <div className="cockpit-bar-labels">
                        <span>{d.label}</span>
                        <span className="mono cockpit-muted">{d.usedLabel}</span>
                      </div>
                      <div
                        className="cockpit-bar-track"
                        role="progressbar"
                        aria-label={d.label}
                        aria-valuenow={d.percent}
                        aria-valuemin={0}
                        aria-valuemax={100}
                      >
                        <div
                          className={`cockpit-bar-fill ${d.percent >= 85 ? "cockpit-bar-warn" : ""}`}
                          style={{ width: `${d.percent}%` }}
                        />
                      </div>
                    </div>
                  ))}
                </div>

                {b.aborted_branches.length > 0 && (
                  <div className="cockpit-aborted-box">
                    <span className="cockpit-chip cockpit-chip-challenge">
                      Ramas abortadas ({b.aborted_branches.length})
                    </span>
                    <span className="mono cockpit-muted">{b.aborted_branches.join(", ")}</span>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}
