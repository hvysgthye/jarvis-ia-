"use client";

import React, { useState } from "react";
import { DeletionAuditReportItem } from "@/lib/jarvisApi";

interface DeletionAuditDrawerProps {
  deletions: DeletionAuditReportItem[];
  loading: boolean;
  onRefresh: () => void;
}

export function DeletionAuditDrawer({ deletions, loading, onRefresh }: DeletionAuditDrawerProps) {
  const [open, setOpen] = useState<boolean>(true);

  return (
    <section className="cockpit-card" aria-label="Auditoría de Borrado Verificable ADR-016">
      <div className="cockpit-card-header">
        <div className="row">
          <h2>5. Auditoría de Borrado Verificable (ADR-016)</h2>
          <span className="cockpit-chip cockpit-chip-ok">0 TEXTO BORRADO / 0 PII</span>
        </div>
        <div className="row">
          <button type="button" className="btn-secondary btn-sm" disabled={loading} onClick={onRefresh}>
            {loading ? "Cargando..." : "Actualizar"}
          </button>
          <button
            type="button"
            className="btn-secondary btn-sm"
            aria-expanded={open}
            onClick={() => setOpen((v) => !v)}
          >
            {open ? "Contraer" : "Expandir"}
          </button>
        </div>
      </div>

      {open && (
        deletions.length === 0 ? (
          <p className="cockpit-muted">No existen pruebas de borrado físico registradas en este workspace.</p>
        ) : (
          <div className="cockpit-deletion-list">
            {deletions.map((d) => (
              <div key={d.audit_id} className="cockpit-deletion-row">
                <div className="cockpit-card-header">
                  <strong className="mono">memory_id: {d.memory_id}</strong>
                  <span className={d.verified_clean ? "cockpit-chip cockpit-chip-ok" : "cockpit-chip cockpit-chip-err"}>
                    {d.verified_clean ? "VERIFIED CLEAN" : "UNVERIFIED"}
                  </span>
                </div>
                <div className="row mono cockpit-muted">
                  <span>workspace={d.workspace_id}</span>
                  <span>DEK destruida={String(d.dek_rotated_or_destroyed)}</span>
                  <span>secure_delete={String(d.secure_delete_enabled)}</span>
                  <span>FTS5 purgado={String(d.fts5_purged)}</span>
                  <span>WAL truncado={String(d.wal_checkpoint_truncated)}</span>
                  <span>tombstone_epoch={d.tombstone_epoch}</span>
                </div>
              </div>
            ))}
          </div>
        )
      )}
    </section>
  );
}
