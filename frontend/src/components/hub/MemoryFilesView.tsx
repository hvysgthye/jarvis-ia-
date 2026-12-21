"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  createHubMemory,
  deleteHubDocument,
  deleteHubMemory,
  fetchHubDocuments,
  fetchHubMemories,
  HubDocumentItem,
  HubMemoryItem,
  JarvisConnectionConfig,
  uploadHubFile,
} from "@/lib/jarvisApi";

interface MemoryFilesViewProps {
  config: JarvisConnectionConfig;
}

export function MemoryFilesView({ config }: MemoryFilesViewProps) {
  const [documents, setDocuments] = useState<HubDocumentItem[]>([]);
  const [memories, setMemories] = useState<HubMemoryItem[]>([]);
  const [memoryQuery, setMemoryQuery] = useState<string>("");
  const [newMemoryText, setNewMemoryText] = useState<string>("");
  const [busy, setBusy] = useState<boolean>(false);
  const [dragOver, setDragOver] = useState<boolean>(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const refreshData = useCallback(
    async (qOverride?: string, signal?: AbortSignal) => {
      try {
        const [docs, mems] = await Promise.all([
          fetchHubDocuments(config, signal),
          fetchHubMemories(config, qOverride ?? memoryQuery, signal),
        ]);
        if (!signal?.aborted) {
          setDocuments(docs);
          setMemories(mems);
          setErrorMsg(null);
        }
      } catch (err) {
        if ((err as Error).name !== "AbortError") {
          setErrorMsg(err instanceof Error ? err.message : "No se pudo cargar Memoria y Archivos");
        }
      }
    },
    [config, memoryQuery]
  );

  useEffect(() => {
    const ctrl = new AbortController();
    const t = window.setTimeout(() => {
      void refreshData(undefined, ctrl.signal);
    }, 0);
    return () => {
      window.clearTimeout(t);
      ctrl.abort();
    };
  }, [refreshData]);

  const handleUploadFiles = async (files: FileList | File[]) => {
    const list = Array.from(files);
    if (!list.length) return;
    setBusy(true);
    setErrorMsg(null);
    setNotice(null);
    try {
      for (const file of list) {
        const res = await uploadHubFile(config, file);
        setNotice(res.summary || `Archivo "${res.filename}" guardado en Memoria & Archivos.`);
      }
      await refreshData();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Error subiendo archivo");
    } finally {
      setBusy(false);
    }
  };

  const handleForgetDocument = async (docId: string, filename: string) => {
    setBusy(true);
    setErrorMsg(null);
    try {
      await deleteHubDocument(config, docId);
      setDocuments((prev) => prev.filter((d) => d.document_id !== docId));
      setNotice(`"${filename}" eliminado de la biblioteca.`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "No se pudo olvidar el documento");
    } finally {
      setBusy(false);
    }
  };

  const handleCreateMemory = async (e: React.FormEvent) => {
    e.preventDefault();
    const clean = newMemoryText.trim();
    if (!clean) return;
    setBusy(true);
    setErrorMsg(null);
    try {
      const res = await createHubMemory(config, clean);
      setMemories((prev) => [res.memory, ...prev]);
      setNewMemoryText("");
      setNotice("Recuerdo guardado.");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "No se pudo guardar el recuerdo");
    } finally {
      setBusy(false);
    }
  };

  const handleForgetMemory = async (memoryId: string) => {
    setBusy(true);
    setErrorMsg(null);
    try {
      await deleteHubMemory(config, memoryId);
      setMemories((prev) => prev.filter((m) => m.id !== memoryId));
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "No se pudo olvidar el recuerdo");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="explorer-stack">
      {notice && <div className="pill ok">✓ {notice}</div>}
      {errorMsg && (
        <div className="adr002-banner" role="alert">
          <span>{errorMsg}</span>
        </div>
      )}

      <div className="explorer-grid">
        {/* Documentos */}
        <section className="card">
          <div className="mission-meta">
            <h2>Mis Documentos y Notas</h2>
            <span className="pill ok">{documents.length} archivos</span>
          </div>

          <div
            className={`hub-dropzone ${dragOver ? "hub-dropzone-active" : ""}`}
            onDragOver={(e) => {
              e.preventDefault();
              setDragOver(true);
            }}
            onDragLeave={() => setDragOver(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragOver(false);
              if (e.dataTransfer.files?.length) {
                void handleUploadFiles(e.dataTransfer.files);
              }
            }}
          >
            <input
              ref={fileInputRef}
              type="file"
              multiple
              accept=".pdf,.md,.txt,.py,.ts,.tsx,.js,.json,.csv,.yaml,.yml"
              style={{ display: "none" }}
              onChange={(e) => {
                if (e.target.files?.length) {
                  void handleUploadFiles(e.target.files);
                  e.target.value = "";
                }
              }}
            />
            <p className="hub-muted-note">
              Arrastra aquí PDFs, Markdown, notas o código para que JARVIS pueda responder sobre ellos.
            </p>
            <button
              type="button"
              className="btn-secondary"
              disabled={busy}
              onClick={() => fileInputRef.current?.click()}
            >
              Seleccionar archivos
            </button>
          </div>

          <div className="mission-list">
            {documents.length === 0 ? (
              <p className="hub-muted-note">Todavía no has subido documentos.</p>
            ) : (
              documents.map((doc) => (
                <div key={doc.document_id} className="mission-item session-row">
                  <div className="session-select-btn">
                    <strong>{doc.filename}</strong>
                    <span className="hub-muted-note">
                      {doc.doc_format.toUpperCase()} · {doc.chunk_count} secciones
                    </span>
                  </div>
                  <button
                    type="button"
                    className="btn-ghost-sm"
                    disabled={busy}
                    onClick={() => void handleForgetDocument(doc.document_id, doc.filename)}
                  >
                    Olvidar documento
                  </button>
                </div>
              ))
            )}
          </div>
        </section>

        {/* Recuerdos personales */}
        <section className="card">
          <div className="mission-meta">
            <h2>Recuerdos Personales</h2>
            <span className="pill ok">{memories.length} recuerdos</span>
          </div>

          <form onSubmit={(e) => void handleCreateMemory(e)} className="row">
            <input
              placeholder="Ej. Mi correo personal es... o Prefiero resúmenes en viñetas"
              value={newMemoryText}
              onChange={(e) => setNewMemoryText(e.target.value)}
              style={{ flex: 1 }}
            />
            <button type="submit" className="btn-primary" disabled={busy || !newMemoryText.trim()}>
              Recordar
            </button>
          </form>

          <form
            className="row"
            onSubmit={(e) => {
              e.preventDefault();
              void refreshData(memoryQuery);
            }}
          >
            <input
              type="search"
              placeholder="Buscar en tus recuerdos..."
              value={memoryQuery}
              onChange={(e) => setMemoryQuery(e.target.value)}
              style={{ flex: 1 }}
            />
            <button type="submit" className="btn-secondary btn-sm">
              Buscar
            </button>
          </form>

          <div className="mission-list">
            {memories.length === 0 ? (
              <p className="hub-muted-note">
                No hay recuerdos coincidentes. JARVIS también guarda datos importantes automáticamente cuando chateas.
              </p>
            ) : (
              memories.map((mem) => (
                <div key={mem.id} className="mission-item session-row">
                  <div className="session-select-btn">
                    <div>{mem.content}</div>
                    {mem.tags && mem.tags.length > 0 && (
                      <div className="row">
                        {mem.tags.map((t) => (
                          <span key={t} className="pill ok">
                            {t}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                  <button
                    type="button"
                    className="btn-ghost-sm"
                    disabled={busy}
                    onClick={() => void handleForgetMemory(mem.id)}
                  >
                    Olvidar
                  </button>
                </div>
              ))
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
