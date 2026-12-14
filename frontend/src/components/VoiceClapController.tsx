"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";

interface SpeechRecognitionAlternativeLike {
  transcript: string;
  confidence: number;
}

interface SpeechRecognitionResultLike {
  isFinal: boolean;
  length: number;
  [index: number]: SpeechRecognitionAlternativeLike;
}

interface SpeechRecognitionEventLike extends Event {
  resultIndex: number;
  results: {
    length: number;
    [index: number]: SpeechRecognitionResultLike;
  };
}

interface SpeechRecognitionErrorEventLike extends Event {
  error: string;
  message?: string;
}

interface SpeechRecognitionInstanceLike extends EventTarget {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  maxAlternatives: number;
  start(): void;
  stop(): void;
  abort(): void;
  onresult: ((event: SpeechRecognitionEventLike) => void) | null;
  onerror: ((event: SpeechRecognitionErrorEventLike) => void) | null;
  onend: (() => void) | null;
  onstart: (() => void) | null;
}

type SpeechRecognitionConstructorLike = new () => SpeechRecognitionInstanceLike;

declare global {
  interface Window {
    SpeechRecognition?: SpeechRecognitionConstructorLike;
    webkitSpeechRecognition?: SpeechRecognitionConstructorLike;
    webkitAudioContext?: typeof AudioContext;
  }
}

export type VoiceActivityState = "IDLE" | "LISTENING" | "SPEAKING";

interface VoiceClapControllerProps {
  latestAssistantText: string;
  latestResponseKey: string;
  onTranscript: (text: string, autoSubmit: boolean) => void;
  onDoubleClap: () => void;
  onUrlModeDetected?: (mode: "hud" | "mission") => void;
  onVoiceStateChange?: (state: VoiceActivityState) => void;
  onAudioLevel?: (level: number) => void;
  onMicActiveChange?: (active: boolean) => void;
  compact?: boolean;
}

function cleanSpeechText(raw: string): string {
  return raw
    .replace(/```[\s\S]*?```/g, " bloque de código omitido. ")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/[#*_~>\[\]]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

export function VoiceClapController({
  latestAssistantText,
  latestResponseKey,
  onTranscript,
  onDoubleClap,
  onUrlModeDetected,
  onVoiceStateChange,
  onAudioLevel,
  onMicActiveChange,
  compact = false,
}: VoiceClapControllerProps) {
  const [sttSupported, setSttSupported] = useState<boolean>(true);
  const [ttsSupported, setTtsSupported] = useState<boolean>(true);
  const [sttEnabled, setSttEnabled] = useState<boolean>(false);
  const [ttsAutoSpeak, setTtsAutoSpeak] = useState<boolean>(false);
  const [clapEnabled, setClapEnabled] = useState<boolean>(false);
  const [autoSubmitVoice, setAutoSubmitVoice] = useState<boolean>(true);
  const [activeLang, setActiveLang] = useState<"es-MX" | "es-ES">("es-MX");
  const [interimTranscript, setInterimTranscript] = useState<string>("");
  const [isSpeaking, setIsSpeaking] = useState<boolean>(false);
  const [voiceNotice, setVoiceNotice] = useState<string | null>(null);
  const [lastClapAt, setLastClapAt] = useState<number | null>(null);

  const recognitionRef = useRef<SpeechRecognitionInstanceLike | null>(null);
  const sttEnabledRef = useRef<boolean>(false);
  const isSpeakingRef = useRef<boolean>(false);
  const autoSubmitRef = useRef<boolean>(true);
  const activeLangRef = useRef<"es-MX" | "es-ES">("es-MX");
  const lastSpokenKeyRef = useRef<string>("");

  const audioCtxRef = useRef<AudioContext | null>(null);
  const mediaStreamRef = useRef<MediaStream | null>(null);
  const analyserRef = useRef<AnalyserNode | null>(null);
  const clapRafRef = useRef<number>(0);
  const firstClapTimeRef = useRef<number>(0);
  const lastPeakTimeRef = useRef<number>(0);
  const cooldownUntilRef = useRef<number>(0);
  const noiseFloorRef = useRef<number>(0.02);

  const onTranscriptRef = useRef(onTranscript);
  const onDoubleClapRef = useRef(onDoubleClap);
  const onVoiceStateChangeRef = useRef(onVoiceStateChange);
  const onAudioLevelRef = useRef(onAudioLevel);
  const onUrlModeDetectedRef = useRef(onUrlModeDetected);
  const onMicActiveChangeRef = useRef(onMicActiveChange);

  useEffect(() => {
    onTranscriptRef.current = onTranscript;
    onDoubleClapRef.current = onDoubleClap;
    onVoiceStateChangeRef.current = onVoiceStateChange;
    onAudioLevelRef.current = onAudioLevel;
    onUrlModeDetectedRef.current = onUrlModeDetected;
    onMicActiveChangeRef.current = onMicActiveChange;
  }, [onTranscript, onDoubleClap, onVoiceStateChange, onAudioLevel, onUrlModeDetected, onMicActiveChange]);

  useEffect(() => {
    sttEnabledRef.current = sttEnabled;
  }, [sttEnabled]);

  useEffect(() => {
    autoSubmitRef.current = autoSubmitVoice;
  }, [autoSubmitVoice]);

  useEffect(() => {
    activeLangRef.current = activeLang;
  }, [activeLang]);

  useEffect(() => {
    onMicActiveChangeRef.current?.(sttEnabled || clapEnabled);
  }, [sttEnabled, clapEnabled]);

  useEffect(() => {
    return () => {
      onMicActiveChangeRef.current?.(false);
    };
  }, []);

  useEffect(() => {
    if (isSpeaking) {
      onVoiceStateChangeRef.current?.("SPEAKING");
    } else if (sttEnabled) {
      onVoiceStateChangeRef.current?.("LISTENING");
    } else {
      onVoiceStateChangeRef.current?.("IDLE");
    }
  }, [isSpeaking, sttEnabled]);

  // Detect browser capabilities + query params (?mode=hud&autolisten=1) cleanly on mount
  useEffect(() => {
    if (typeof window === "undefined") return;
    const t = window.setTimeout(() => {
      const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
      setSttSupported(Boolean(SR));
      setTtsSupported("speechSynthesis" in window);

      const params = new URLSearchParams(window.location.search);
      const mode = params.get("mode");
      if (mode === "hud") {
        onUrlModeDetectedRef.current?.("hud");
      } else if (mode === "mission") {
        onUrlModeDetectedRef.current?.("mission");
      }
      if (params.get("autolisten") === "1") {
        setTtsAutoSpeak(true);
        if (SR) {
          setSttEnabled(true);
          setVoiceNotice("Modo escucha automática activado por URL (?autolisten=1).");
        }
      }
    }, 0);
    return () => window.clearTimeout(t);
  }, []);

  const stopRecognitionNow = useCallback(() => {
    const rec = recognitionRef.current;
    if (rec) {
      try {
        rec.onend = null;
        rec.stop();
      } catch {
        // ignore stop errors
      }
      recognitionRef.current = null;
    }
  }, []);

  const startRecognitionRef = useRef<() => void>(() => {});

  const startRecognitionNow = useCallback(() => {
    if (typeof window === "undefined") return;
    if (!sttEnabledRef.current || isSpeakingRef.current) return;
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) {
      setSttSupported(false);
      setVoiceNotice("SpeechRecognition no disponible en este navegador.");
      return;
    }

    stopRecognitionNow();
    const rec = new SR();
    rec.lang = activeLangRef.current;
    rec.continuous = true;
    rec.interimResults = true;
    rec.maxAlternatives = 1;

    rec.onresult = (event: SpeechRecognitionEventLike) => {
      if (isSpeakingRef.current) return;
      let interim = "";
      let finalChunk = "";
      for (let i = event.resultIndex; i < event.results.length; i += 1) {
        const res = event.results[i];
        const text = res[0]?.transcript ?? "";
        if (res.isFinal) {
          finalChunk += `${text} `;
        } else {
          interim += text;
        }
      }
      setInterimTranscript(interim.trim());
      const cleanedFinal = finalChunk.trim();
      if (cleanedFinal) {
        setInterimTranscript("");
        onTranscriptRef.current(cleanedFinal, autoSubmitRef.current);
      }
    };

    rec.onerror = (evt: SpeechRecognitionErrorEventLike) => {
      if (evt.error === "language-not-supported" && activeLangRef.current === "es-MX") {
        setActiveLang("es-ES");
        activeLangRef.current = "es-ES";
        setVoiceNotice("es-MX no soportado; cambiando a es-ES.");
        return;
      }
      if (evt.error === "not-allowed" || evt.error === "service-not-allowed") {
        setSttEnabled(false);
        sttEnabledRef.current = false;
        setVoiceNotice("Permiso de micrófono denegado para STT.");
      } else if (evt.error !== "no-speech" && evt.error !== "aborted") {
        setVoiceNotice(`Aviso STT: ${evt.error}`);
      }
    };

    rec.onend = () => {
      recognitionRef.current = null;
      if (sttEnabledRef.current && !isSpeakingRef.current) {
        window.setTimeout(() => {
          if (sttEnabledRef.current && !isSpeakingRef.current) {
            startRecognitionRef.current();
          }
        }, 280);
      }
    };

    try {
      rec.start();
      recognitionRef.current = rec;
    } catch {
      // ignore concurrent start
    }
  }, [stopRecognitionNow]);

  useEffect(() => {
    startRecognitionRef.current = startRecognitionNow;
  }, [startRecognitionNow]);

  useEffect(() => {
    if (sttEnabled && !isSpeaking) {
      const t = window.setTimeout(() => {
        startRecognitionNow();
      }, 0);
      return () => {
        window.clearTimeout(t);
        stopRecognitionNow();
      };
    }
    stopRecognitionNow();
    return () => {
      stopRecognitionNow();
    };
  }, [sttEnabled, isSpeaking, startRecognitionNow, stopRecognitionNow]);

  const speakText = useCallback(
    (text: string) => {
      if (typeof window === "undefined" || !("speechSynthesis" in window)) {
        setTtsSupported(false);
        return;
      }
      const cleaned = cleanSpeechText(text);
      if (!cleaned) return;

      window.speechSynthesis.cancel();
      const utterance = new SpeechSynthesisUtterance(cleaned);
      utterance.lang = activeLangRef.current;
      const voices = window.speechSynthesis.getVoices();
      const esVoice =
        voices.find((v) => v.lang.toLowerCase().startsWith("es-mx")) ||
        voices.find((v) => v.lang.toLowerCase().startsWith("es"));
      if (esVoice) {
        utterance.voice = esVoice;
      }
      utterance.rate = 1.03;

      let pulseTimer = 0;

      utterance.onstart = () => {
        isSpeakingRef.current = true;
        setIsSpeaking(true);
        stopRecognitionNow();
        pulseTimer = window.setInterval(() => {
          onAudioLevelRef.current?.(0.32 + Math.random() * 0.45);
        }, 120);
      };

      const finishSpeak = () => {
        if (pulseTimer) window.clearInterval(pulseTimer);
        onAudioLevelRef.current?.(0);
        window.setTimeout(() => {
          isSpeakingRef.current = false;
          setIsSpeaking(false);
        }, 350);
      };

      utterance.onend = finishSpeak;
      utterance.onerror = finishSpeak;

      try {
        window.speechSynthesis.speak(utterance);
      } catch {
        finishSpeak();
      }
    },
    [stopRecognitionNow]
  );

  const stopSpeaking = useCallback(() => {
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    isSpeakingRef.current = false;
    setIsSpeaking(false);
    onAudioLevelRef.current?.(0);
  }, []);

  // Auto-speak new assistant responses when TTS toggle is active
  useEffect(() => {
    if (!ttsAutoSpeak || !latestAssistantText.trim()) return;
    if (!latestResponseKey || latestResponseKey === lastSpokenKeyRef.current) return;
    lastSpokenKeyRef.current = latestResponseKey;
    speakText(latestAssistantText);
  }, [ttsAutoSpeak, latestAssistantText, latestResponseKey, speakText]);

  // Web Audio API Double-Clap (220ms–900ms) transient peak detector
  useEffect(() => {
    if (!clapEnabled || typeof window === "undefined") {
      if (clapRafRef.current) window.cancelAnimationFrame(clapRafRef.current);
      if (mediaStreamRef.current) {
        mediaStreamRef.current.getTracks().forEach((t) => t.stop());
        mediaStreamRef.current = null;
      }
      if (audioCtxRef.current) {
        void audioCtxRef.current.close().catch(() => undefined);
        audioCtxRef.current = null;
      }
      analyserRef.current = null;
      onAudioLevelRef.current?.(0);
      return;
    }

    let cancelled = false;

    const initAudio = async () => {
      try {
        if (!navigator.mediaDevices?.getUserMedia) {
          setVoiceNotice("getUserMedia no disponible para detector de palmadas.");
          setClapEnabled(false);
          return;
        }
        const stream = await navigator.mediaDevices.getUserMedia({
          audio: {
            echoCancellation: true,
            noiseSuppression: false,
            autoGainControl: false,
          },
        });
        if (cancelled) {
          stream.getTracks().forEach((t) => t.stop());
          return;
        }
        mediaStreamRef.current = stream;
        const AudioCtx = window.AudioContext || window.webkitAudioContext;
        if (!AudioCtx) {
          setVoiceNotice("AudioContext no soportado.");
          setClapEnabled(false);
          return;
        }
        const ctx = new AudioCtx();
        audioCtxRef.current = ctx;
        const source = ctx.createMediaStreamSource(stream);
        const analyser = ctx.createAnalyser();
        analyser.fftSize = 1024;
        analyser.smoothingTimeConstant = 0.15;
        source.connect(analyser);
        analyserRef.current = analyser;

        const timeData = new Float32Array(analyser.fftSize);

        const tick = () => {
          if (cancelled || !analyserRef.current) return;
          analyserRef.current.getFloatTimeDomainData(timeData);

          let sumSq = 0;
          let peak = 0;
          for (let i = 0; i < timeData.length; i += 1) {
            const v = Math.abs(timeData[i]);
            sumSq += v * v;
            if (v > peak) peak = v;
          }
          const rms = Math.sqrt(sumSq / timeData.length);

          if (!isSpeakingRef.current) {
            onAudioLevelRef.current?.(Math.min(1, rms * 5.2));
          }

          // Suppress clap detection while JARVIS speaks (anti-echo)
          const now = performance.now();
          if (!isSpeakingRef.current && now > cooldownUntilRef.current) {
            noiseFloorRef.current = noiseFloorRef.current * 0.96 + rms * 0.04;
            const threshold = Math.max(0.18, noiseFloorRef.current * 5.5);

            if (peak > threshold && rms > 0.035 && now - lastPeakTimeRef.current > 140) {
              lastPeakTimeRef.current = now;
              const gap = now - firstClapTimeRef.current;

              if (firstClapTimeRef.current > 0 && gap >= 220 && gap <= 900) {
                // Double clap detected!
                firstClapTimeRef.current = 0;
                cooldownUntilRef.current = now + 1500;
                setLastClapAt(Date.now());
                setVoiceNotice("Doble palmada detectada 👏👏 — Activando escucha HUD.");
                if (sttSupported) {
                  setSttEnabled(true);
                }
                onDoubleClapRef.current();
              } else {
                firstClapTimeRef.current = now;
              }
            }

            if (firstClapTimeRef.current > 0 && now - firstClapTimeRef.current > 950) {
              firstClapTimeRef.current = 0;
            }
          }

          clapRafRef.current = window.requestAnimationFrame(tick);
        };

        clapRafRef.current = window.requestAnimationFrame(tick);
      } catch (err) {
        setClapEnabled(false);
        setVoiceNotice(
          err instanceof Error ? `Micrófono no accesible: ${err.message}` : "Error accediendo al micrófono"
        );
      }
    };

    void initAudio();

    return () => {
      cancelled = true;
      if (clapRafRef.current) window.cancelAnimationFrame(clapRafRef.current);
      if (mediaStreamRef.current) {
        mediaStreamRef.current.getTracks().forEach((t) => t.stop());
        mediaStreamRef.current = null;
      }
      if (audioCtxRef.current) {
        void audioCtxRef.current.close().catch(() => undefined);
        audioCtxRef.current = null;
      }
      analyserRef.current = null;
    };
  }, [clapEnabled, sttSupported]);

  useEffect(() => {
    return () => {
      if (typeof window !== "undefined" && "speechSynthesis" in window) {
        window.speechSynthesis.cancel();
      }
    };
  }, []);

  return (
    <div className={`voice-bar ${compact ? "voice-bar-compact" : ""}`} role="region" aria-label="Control de Voz y Palmadas">
      <div className="row">
        <button
          type="button"
          className={sttEnabled ? "btn-approve" : "btn-secondary"}
          disabled={!sttSupported}
          onClick={() => {
            setSttEnabled((v) => {
              if (v) setInterimTranscript("");
              return !v;
            });
          }}
          title={sttSupported ? `Reconocimiento de voz (${activeLang})` : "STT no soportado"}
        >
          {sttEnabled ? `🎙️ Escuchando (${activeLang})` : "🎙️ Voz STT"}
        </button>

        <button
          type="button"
          className={ttsAutoSpeak ? "btn-primary" : "btn-secondary"}
          disabled={!ttsSupported}
          onClick={() => {
            if (ttsAutoSpeak) stopSpeaking();
            setTtsAutoSpeak((v) => !v);
          }}
        >
          {ttsAutoSpeak ? "🔊 Auto-Voz ON" : "🔇 Auto-Voz OFF"}
        </button>

        {isSpeaking ? (
          <button type="button" className="btn-reject" onClick={stopSpeaking}>
            ⏹️ Callar JARVIS
          </button>
        ) : (
          latestAssistantText.trim().length > 0 && (
            <button
              type="button"
              className="btn-secondary"
              disabled={!ttsSupported}
              onClick={() => speakText(latestAssistantText)}
            >
              ▶️ Leer Respuesta
            </button>
          )
        )}

        <button
          type="button"
          className={clapEnabled ? "btn-primary" : "btn-secondary"}
          onClick={() => setClapEnabled((v) => !v)}
        >
          {clapEnabled ? "👏👏 Doble Palmada ON" : "👏 Detector Palmadas"}
        </button>

        <label className="row mono" style={{ fontSize: "0.76rem", gap: "0.35rem" }}>
          <input
            type="checkbox"
            checked={autoSubmitVoice}
            onChange={(e) => setAutoSubmitVoice(e.target.checked)}
          />
          Auto-enviar voz
        </label>

        {!sttSupported && <span className="pill warn">STT no soportado en este navegador</span>}
        {lastClapAt && <span className="pill ok">👏 Activado {new Date(lastClapAt).toLocaleTimeString()}</span>}
      </div>

      {interimTranscript && (
        <div className="mono voice-interim">
          Transcripción en vivo: &ldquo;{interimTranscript}&rdquo;
        </div>
      )}
      {voiceNotice && <div className="mono voice-notice">{voiceNotice}</div>}
    </div>
  );
}
