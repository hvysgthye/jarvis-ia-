"use client";

import React from "react";
import { EpistemicClaimBlock, EpistemicClaimType } from "@/lib/jarvisApi";

interface EpistemicInspectorProps {
  claims: EpistemicClaimBlock[];
}

function claimChipClass(claimType: EpistemicClaimType): string {
  switch (claimType) {
    case "FACT":
      return "cockpit-chip cockpit-chip-fact";
    case "INFERENCE":
      return "cockpit-chip cockpit-chip-inference";
    case "PROPOSAL":
      return "cockpit-chip cockpit-chip-proposal";
    case "CHALLENGE":
      return "cockpit-chip cockpit-chip-challenge";
  }
}

export function EpistemicInspector({ claims }: EpistemicInspectorProps) {
  const unsourcedFacts = claims.filter(
    (c) => c.claim_type === "FACT" && (!c.source_id || !c.source_id.trim())
  );

  return (
    <section className="cockpit-card" aria-label="Panel Epistémico y Fuentes">
      <div className="cockpit-card-header">
        <h2>2. Panel Epistémico y Fuentes (CONST-002)</h2>
        <span className="cockpit-muted mono">{claims.length} bloques</span>
      </div>

      {unsourcedFacts.length > 0 && (
        <div className="cockpit-alert-err" role="alert">
          <strong>Error de Integridad Epistémica:</strong> Se detectaron {unsourcedFacts.length} bloque(s)
          FACT sin <code className="inline-code">source_id</code> verificable (prohibido por CONST-002 / ADR-026).
        </div>
      )}

      {claims.length === 0 ? (
        <p className="cockpit-muted">No hay afirmaciones epistémicas registradas para el turno actual.</p>
      ) : (
        <ul className="cockpit-claim-list">
          {claims.map((item) => {
            const missingSource =
              item.claim_type === "FACT" && (!item.source_id || !item.source_id.trim());
            return (
              <li
                key={item.id}
                className={`cockpit-claim-item ${missingSource ? "cockpit-claim-invalid" : ""}`}
              >
                <div className="cockpit-claim-meta">
                  <span className={claimChipClass(item.claim_type)}>{item.claim_type}</span>

                  {item.claim_type === "FACT" && (
                    missingSource ? (
                      <span className="cockpit-chip cockpit-chip-err" role="alert">
                        ALERTA: SIN source_id
                      </span>
                    ) : (
                      <span className="cockpit-source-chip mono">
                        source_id: {item.source_id}
                      </span>
                    )
                  )}

                  {item.claim_type === "INFERENCE" && typeof item.confidence === "number" && (
                    <span className="mono cockpit-muted">
                      confianza: {Math.round(item.confidence * 100)}%
                    </span>
                  )}

                  {item.claim_type === "PROPOSAL" && item.status && (
                    <span className="cockpit-chip cockpit-chip-proposal">{item.status}</span>
                  )}

                  {item.claim_type === "CHALLENGE" && (
                    <span className="mono cockpit-muted">constructive_challenger</span>
                  )}
                </div>

                <p className="cockpit-claim-text">{item.statement}</p>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
