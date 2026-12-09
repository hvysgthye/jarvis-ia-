"use client";

import React, { useState } from "react";
import { CockpitApprovalAuditRecord, CockpitApprovalItem } from "@/lib/jarvisApi";

interface HumanApprovalInboxProps {
  approvals: CockpitApprovalItem[];
  auditLog: CockpitApprovalAuditRecord[];
  busyActionId: string | null;
  onRefresh: () => void;
  onResolve: (actionId: string, approved: boolean, reason: string) => void;
}

function formatEpochTs(ts: number): string {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleString();
}

export function HumanApprovalInbox({
  approvals,
  auditLog,
  busyActionId,
  onRefresh,
  onResolve,
}: HumanApprovalInboxProps) {
  const [reasons, setReasons] = useState<Record<string, string>>({});

  return (
    <section className="cockpit-card" aria-label="Bandeja de Aprobaciones Humanas ADR-002">
      <div className="cockpit-card-header">
        <h2>4. Bandeja de Aprobaciones Humanas (ADR-002)</h2>
        <button type="button" className="btn-secondary btn-sm" onClick={onRefresh}>
          Refrescar Bandeja
        </button>
      </div>

      {approvals.length === 0 ? (
        <p className="cockpit-muted">No hay solicitudes de aprobación humana en este workspace/usuario.</p>
      ) : (
        <div className="cockpit-approval-list">
          {approvals.map((item) => {
            const isPending = item.status === "PENDING";
            const busy = busyActionId === item.action_id;
            const reasonVal = reasons[item.action_id] ?? "";
            return (
              <div key={item.action_id} className="cockpit-approval-item">
                <div className="cockpit-card-header">
                  <strong className="mono">
                    {item.action_id} · {item.action_type}
                  </strong>
                  <span
                    className={
                      item.status === "APPROVED"
                        ? "cockpit-chip cockpit-chip-ok"
                        : item.status === "PENDING"
                          ? "cockpit-chip cockpit-chip-proposal"
                          : "cockpit-chip cockpit-chip-err"
                    }
                  >
                    {item.status}
                  </span>
                </div>

                <p className="cockpit-claim-text">{item.description}</p>
                <div className="row mono cockpit-muted">
                  <span>Alcance: ({item.workspace_id}, {item.user_id})</span>
                  <span>Clave paso: {item.step_idempotency_key}</span>
                  <span>Expira: {formatEpochTs(item.expires_at)}</span>
                </div>

                {isPending && (
                  <div className="row" style={{ marginTop: "6px" }}>
                    <input
                      aria-label={`Motivo para ${item.action_id}`}
                      placeholder="Motivo auditable (opcional)..."
                      value={reasonVal}
                      onChange={(e) =>
                        setReasons((prev) => ({ ...prev, [item.action_id]: e.target.value }))
                      }
                      disabled={busy}
                      style={{ flex: 1, minWidth: "180px" }}
                    />
                    <button
                      type="button"
                      className="cockpit-btn-approve"
                      disabled={busy}
                      onClick={() => onResolve(item.action_id, true, reasonVal || "Aprobado en Cockpit")}
                    >
                      {busy ? "Enviando..." : "Aprobar"}
                    </button>
                    <button
                      type="button"
                      className="cockpit-btn-reject"
                      disabled={busy}
                      onClick={() => onResolve(item.action_id, false, reasonVal || "Rechazado en Cockpit")}
                    >
                      Rechazar
                    </button>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {auditLog.length > 0 && (
        <div className="cockpit-audit-section">
          <h3 className="section-subtitle">Historial Auditable Inmutable ({auditLog.length})</h3>
          <ul className="cockpit-audit-list">
            {auditLog.map((rec) => (
              <li key={rec.audit_id} className="cockpit-audit-row mono">
                <span>{rec.decision}</span>
                <span>acción={rec.action_id}</span>
                <span>por={rec.approved_by}</span>
                <span>alcance=({rec.workspace_id},{rec.user_id})</span>
                <span>resultado={rec.execution_outcome}</span>
                <span>{formatEpochTs(rec.decided_at)}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
