"use client";

import React, { useEffect, useMemo, useRef } from "react";

export type ReactorState =
  | "IDLE"
  | "RUNNING"
  | "AWAITING_CONFIRMATION"
  | "LISTENING"
  | "SPEAKING"
  | "ERROR"
  | string;

interface StarkArcReactorProps {
  state?: ReactorState;
  size?: "compact" | "hero";
  audioLevel?: number;
  label?: string;
  onClick?: () => void;
}

interface Particle {
  angle: number;
  radiusRatio: number;
  speed: number;
  size: number;
  alpha: number;
}

function resolvePalette(state: ReactorState): {
  primary: string;
  glow: string;
  secondary: string;
  speedMult: number;
  statusText: string;
} {
  const s = (state || "IDLE").toUpperCase();
  if (s === "LISTENING" || s === "SPEAKING") {
    return {
      primary: "#00ff9d",
      glow: "rgba(0, 255, 157, 0.55)",
      secondary: "#00f0ff",
      speedMult: s === "SPEAKING" ? 2.1 : 1.65,
      statusText: s === "SPEAKING" ? "JARVIS HABLANDO" : "ESCUCHANDO VOZ",
    };
  }
  if (s === "AWAITING_CONFIRMATION" || s === "ERROR" || s === "FAILED" || s === "REJECTED") {
    return {
      primary: "#ff2a55",
      glow: "rgba(255, 42, 85, 0.58)",
      secondary: "#ffb700",
      speedMult: 1.9,
      statusText: s === "AWAITING_CONFIRMATION" ? "CONFIRMACIÓN ADR-002" : s,
    };
  }
  if (s === "RUNNING" || s === "IN_PROGRESS" || s === "PENDING" || s === "ACCEPTED") {
    return {
      primary: "#ffb700",
      glow: "rgba(255, 183, 0, 0.55)",
      secondary: "#00f0ff",
      speedMult: 2.35,
      statusText: "MISIÓN EN CURSO",
    };
  }
  return {
    primary: "#00f0ff",
    glow: "rgba(0, 240, 255, 0.45)",
    secondary: "#38bdf8",
    speedMult: 1.0,
    statusText: "EN ESPERA // ONLINE",
  };
}

export function StarkArcReactor({
  state = "IDLE",
  size = "compact",
  audioLevel = 0,
  label,
  onClick,
}: StarkArcReactorProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const audioRef = useRef<number>(0);
  const palette = useMemo(() => resolvePalette(state), [state]);
  const paletteRef = useRef(palette);

  useEffect(() => {
    audioRef.current = Math.max(0, Math.min(1, Number.isFinite(audioLevel) ? audioLevel : 0));
  }, [audioLevel]);

  useEffect(() => {
    paletteRef.current = palette;
  }, [palette]);

  const dim = size === "hero" ? 252 : 52;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const dpr = typeof window !== "undefined" ? Math.min(window.devicePixelRatio || 1, 2) : 1;
    canvas.width = dim * dpr;
    canvas.height = dim * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const particleCount = size === "hero" ? 44 : 16;
    const particles: Particle[] = Array.from({ length: particleCount }, (_, i) => ({
      angle: (i / particleCount) * Math.PI * 2,
      radiusRatio: 0.24 + ((i * 19) % 100) / 145,
      speed: (i % 2 === 0 ? 1 : -1) * (0.012 + ((i * 7) % 15) * 0.0014),
      size: size === "hero" ? 1.4 + (i % 3) * 0.8 : 1.1 + (i % 2) * 0.6,
      alpha: 0.42 + ((i * 13) % 55) / 100,
    }));

    const reducedMotion =
      typeof window !== "undefined" &&
      window.matchMedia &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    let animId = 0;
    let phase = 0;

    const render = () => {
      const pal = paletteRef.current;
      const lvl = audioRef.current;
      const cx = dim / 2;
      const cy = dim / 2;
      const maxR = dim * 0.45;

      ctx.clearRect(0, 0, dim, dim);

      // Core radial aura reactive to audioLevel
      const coreR = maxR * (0.36 + lvl * 0.16 + Math.sin(phase * 2.2) * 0.03);
      const grad = ctx.createRadialGradient(cx, cy, 1, cx, cy, maxR * (0.85 + lvl * 0.15));
      grad.addColorStop(0, "#ffffff");
      grad.addColorStop(0.24, pal.primary);
      grad.addColorStop(0.58, pal.glow);
      grad.addColorStop(1, "rgba(0, 0, 0, 0)");

      ctx.beginPath();
      ctx.fillStyle = grad;
      ctx.arc(cx, cy, maxR, 0, Math.PI * 2);
      ctx.fill();

      // Dynamic plasma arcs
      const arcCount = size === "hero" ? 3 : 2;
      for (let a = 0; a < arcCount; a++) {
        const arcR = maxR * (0.48 + a * 0.16 + lvl * 0.08);
        const start = phase * (a % 2 === 0 ? 1 : -1.35) + a * 2.1;
        const span = Math.PI * (0.42 + lvl * 0.35);
        ctx.beginPath();
        ctx.strokeStyle = a % 2 === 0 ? pal.primary : pal.secondary;
        ctx.lineWidth = size === "hero" ? 2.2 + lvl * 1.6 : 1.4;
        ctx.globalAlpha = 0.72;
        ctx.arc(cx, cy, arcR, start, start + span);
        ctx.stroke();
      }

      // Orbiting energy particles
      for (let i = 0; i < particles.length; i++) {
        const p = particles[i];
        if (!reducedMotion) {
          p.angle += p.speed * pal.speedMult * (1 + lvl * 1.8);
        }
        const r = maxR * (p.radiusRatio + Math.sin(phase * 2 + i) * 0.03 + lvl * 0.09);
        const px = cx + Math.cos(p.angle) * r;
        const py = cy + Math.sin(p.angle) * r;

        ctx.beginPath();
        ctx.fillStyle = i % 4 === 0 ? "#ffffff" : pal.primary;
        ctx.globalAlpha = Math.min(1, p.alpha + lvl * 0.3);
        ctx.arc(px, py, p.size * (1 + lvl * 0.4), 0, Math.PI * 2);
        ctx.fill();
      }

      // Audio reactive spectrum ring in hero mode
      if (size === "hero") {
        const bars = 32;
        ctx.strokeStyle = pal.primary;
        ctx.lineWidth = 1.6;
        for (let b = 0; b < bars; b++) {
          const theta = (b / bars) * Math.PI * 2 + phase * 0.3;
          const wave = 0.5 + 0.5 * Math.sin(phase * 4 + b * 0.85);
          const barLen = 3 + wave * (5 + lvl * 18);
          const r0 = maxR * 0.78;
          const r1 = r0 + barLen;
          ctx.globalAlpha = 0.45 + wave * 0.4;
          ctx.beginPath();
          ctx.moveTo(cx + Math.cos(theta) * r0, cy + Math.sin(theta) * r0);
          ctx.lineTo(cx + Math.cos(theta) * r1, cy + Math.sin(theta) * r1);
          ctx.stroke();
        }
      }

      // Inner bright core ring
      ctx.globalAlpha = 0.92;
      ctx.beginPath();
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = size === "hero" ? 2 : 1.2;
      ctx.arc(cx, cy, coreR * 0.48, 0, Math.PI * 2);
      ctx.stroke();
      ctx.globalAlpha = 1;

      if (!reducedMotion) {
        phase += 0.028 * pal.speedMult;
        animId = window.requestAnimationFrame(render);
      }
    };

    render();
    return () => {
      if (animId) window.cancelAnimationFrame(animId);
    };
  }, [dim, size]);

  const WrapperTag = onClick ? "button" : "div";

  return (
    <WrapperTag
      type={onClick ? "button" : undefined}
      onClick={onClick}
      className={`reactor-wrap ${size === "hero" ? "reactor-hero" : "reactor-compact"}`}
      style={
        {
          "--reactor-color": palette.primary,
          "--reactor-glow": palette.glow,
        } as React.CSSProperties
      }
      aria-label={label || `Arc Reactor JARVIS (${palette.statusText})`}
      title={palette.statusText}
    >
      <div className="reactor-stage" style={{ width: dim, height: dim }}>
        <canvas ref={canvasRef} className="reactor-canvas" width={dim} height={dim} />
        <svg
          className="reactor-svg"
          viewBox="0 0 120 120"
          width={dim}
          height={dim}
          aria-hidden="true"
        >
          <circle
            className="reactor-ring-outer"
            cx="60"
            cy="60"
            r="55"
            fill="none"
            stroke={palette.primary}
            strokeWidth={size === "hero" ? "1.6" : "2.2"}
            strokeDasharray="16 8 4 8"
            opacity="0.82"
          />
          <circle
            className="reactor-ring-mid"
            cx="60"
            cy="60"
            r="44"
            fill="none"
            stroke={palette.secondary}
            strokeWidth={size === "hero" ? "1.4" : "1.8"}
            strokeDasharray="28 10 8 10"
            opacity="0.72"
          />
          <circle
            className="reactor-ring-inner"
            cx="60"
            cy="60"
            r="26"
            fill="none"
            stroke={palette.primary}
            strokeWidth="1.5"
            strokeDasharray="6 4"
            opacity="0.9"
          />
        </svg>
      </div>
      {size === "hero" && (
        <div className="reactor-caption">
          <span className="reactor-state-badge">{label || palette.statusText}</span>
        </div>
      )}
    </WrapperTag>
  );
}
