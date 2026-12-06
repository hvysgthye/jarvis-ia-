/**
 * Puente local QR de WhatsApp (Baileys) para JARVIS IA.
 *
 * Uso:
 *   cd scripts/whatsapp_bridge
 *   npm install
 *   set JARVIS_API_TOKEN=tu_token_bearer
 *   node server.js
 *
 * Endpoints locales (127.0.0.1:8090):
 *   GET  /status    -> estado de sesión, usuario conectado, QR ASCII y QR DataURL
 *   GET  /health    -> alias healthcheck JSON con status: "ok"
 *   POST /send      -> envía mensajes de texto o archivos hacia WhatsApp Web
 *   POST /reconnect -> reinicia limpiamente la conexión del socket Baileys
 *   POST /logout    -> cierra sesión, borra credenciales y genera nuevo QR
 */

"use strict";

const http = require("http");
const fs = require("fs");
const path = require("path");
const pino = require("pino");
const QRCode = require("qrcode");
const {
  default: makeWASocket,
  DisconnectReason,
  fetchLatestBaileysVersion,
  fetchLatestWaWebVersion,
  useMultiFileAuthState,
} = require("@whiskeysockets/baileys");

const BRIDGE_HOST = process.env.WA_BRIDGE_HOST || "127.0.0.1";
const BRIDGE_PORT = Number(process.env.WA_BRIDGE_PORT || 8090);
const JARVIS_WEBHOOK_URL =
  process.env.JARVIS_WEBHOOK_URL ||
  "http://127.0.0.1:8000/api/v1/channels/whatsapp/webhook";
const JARVIS_API_TOKEN = process.env.JARVIS_API_TOKEN || process.env.JARVIS_API_KEY || "";
const DEFAULT_WORKSPACE = process.env.JARVIS_WA_WORKSPACE || "default_workspace";
const AUTH_DIR = path.resolve(
  process.env.WA_AUTH_DIR || path.join(__dirname, "auth_info_baileys")
);

const logger = pino({ level: process.env.WA_LOG_LEVEL || "warn" });

const bridgeState = {
  connected: false,
  status: "INITIALIZING",
  qr: null,
  qr_data_url: null,
  qr_ascii: null,
  user: null,
  lastError: null,
};

let sock = null;
let reconnecting = false;
let reconnectTimer = null;
let socketGeneration = 0;

function extractPhoneFromJid(jid) {
  return String(jid || "")
    .split("@")[0]
    .split(":")[0]
    .replace(/\D+/g, "");
}

function buildStatusPayload() {
  return {
    status: "ok",
    bridge_status: bridgeState.status,
    connected: bridgeState.connected,
    qr: bridgeState.qr,
    qr_data_url: bridgeState.qr_data_url,
    qr_ascii: bridgeState.qr_ascii,
    user: bridgeState.user,
    lastError: bridgeState.lastError,
  };
}

function closeSocketCleanly() {
  if (reconnectTimer) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  reconnecting = false;
  const current = sock;
  sock = null;
  socketGeneration += 1;
  if (!current) return;
  try {
    if (current.ws && typeof current.ws.close === "function") {
      current.ws.close();
    }
  } catch (_) {
    // Ignore errors when closing an already-closed WebSocket.
  }
  try {
    if (typeof current.end === "function") {
      current.end(undefined);
    }
  } catch (_) {
    // Ignore errors when ending socket lifecycle.
  }
}

function toJid(phoneOrJid) {
  const raw = String(phoneOrJid || "").trim();
  if (!raw) return "";
  if (raw.includes("@")) return raw;
  const digits = raw.replace(/\D+/g, "");
  return digits ? `${digits}@s.whatsapp.net` : "";
}

function extractTextMessage(msg) {
  const content = msg && msg.message ? msg.message : {};
  if (content.conversation) return content.conversation;
  if (content.extendedTextMessage && content.extendedTextMessage.text) {
    return content.extendedTextMessage.text;
  }
  if (content.imageMessage && content.imageMessage.caption) {
    return content.imageMessage.caption;
  }
  if (content.documentMessage && content.documentMessage.caption) {
    return content.documentMessage.caption;
  }
  if (content.videoMessage && content.videoMessage.caption) {
    return content.videoMessage.caption;
  }
  return "";
}

async function forwardToJarvis(payload) {
  const jid = String(payload.from || "");
  const senderPhone =
    payload.sender_phone || jid.split("@")[0].split(":")[0].replace(/\D+/g, "");
  const outbound = {
    ...payload,
    from: jid,
    sender_phone: senderPhone,
  };
  const headers = {
    "Content-Type": "application/json",
    "X-Workspace-ID": outbound.workspace_id || DEFAULT_WORKSPACE,
  };
  if (JARVIS_API_TOKEN) {
    headers["Authorization"] = `Bearer ${JARVIS_API_TOKEN}`;
  }
  const resp = await fetch(JARVIS_WEBHOOK_URL, {
    method: "POST",
    headers,
    body: JSON.stringify(outbound),
  });
  if (!resp.ok) {
    const errText = await resp.text().catch(() => "");
    throw new Error(`Webhook JARVIS HTTP ${resp.status}: ${errText}`);
  }
  return resp.json();
}

async function startWhatsAppSocket() {
  closeSocketCleanly();
  const gen = socketGeneration;
  fs.mkdirSync(AUTH_DIR, { recursive: true });
  const { state, saveCreds } = await useMultiFileAuthState(AUTH_DIR);
  let version;
  try {
    if (typeof fetchLatestWaWebVersion === "function") {
      const waVer = await fetchLatestWaWebVersion({});
      if (waVer && waVer.isLatest && Array.isArray(waVer.version)) {
        version = waVer.version;
      }
    }
  } catch (_) {
    // Fallback to Baileys default lookup below.
  }
  if (!version) {
    const latest = await fetchLatestBaileysVersion();
    version = latest.version;
  }

  if (gen !== socketGeneration) return;

  const mySock = makeWASocket({
    version,
    logger,
    auth: state,
    printQRInTerminal: false,
    browser: ["JARVIS IA", "Desktop", "1.0.0"],
  });
  sock = mySock;

  mySock.ev.on("creds.update", saveCreds);

  mySock.ev.on("connection.update", async (update) => {
    if (gen !== socketGeneration || sock !== mySock) return;
    const { connection, lastDisconnect, qr } = update;
    if (qr) {
      bridgeState.connected = false;
      bridgeState.status = "AWAITING_QR_SCAN";
      bridgeState.qr = qr;
      bridgeState.lastError = null;
      try {
        bridgeState.qr_data_url = await QRCode.toDataURL(qr, {
          margin: 1,
          width: 260,
        });
      } catch (err) {
        bridgeState.qr_data_url = null;
      }
      try {
        bridgeState.qr_ascii = await QRCode.toString(qr, {
          type: "utf8",
          small: true,
        });
        console.log("\n[WA-BRIDGE] Escanea este código QR desde WhatsApp:");
        console.log(bridgeState.qr_ascii);
      } catch (err) {
        bridgeState.qr_ascii = qr;
      }
    }

    if (connection === "open") {
      bridgeState.connected = true;
      bridgeState.status = "CONNECTED";
      bridgeState.qr = null;
      bridgeState.qr_data_url = null;
      bridgeState.qr_ascii = null;
      bridgeState.user = mySock.user || null;
      bridgeState.lastError = null;
      console.log("[WA-BRIDGE] Conectado a WhatsApp:", mySock.user ? mySock.user.id : "OK");
    }

    if (connection === "close") {
      const code = lastDisconnect?.error?.output?.statusCode;
      const shouldReconnect = code !== DisconnectReason.loggedOut;
      bridgeState.connected = false;
      bridgeState.status = shouldReconnect ? "RECONNECTING" : "LOGGED_OUT";
      bridgeState.lastError = lastDisconnect?.error?.message || `Disconnect(${code})`;

      if (shouldReconnect && !reconnecting) {
        reconnecting = true;
        reconnectTimer = setTimeout(() => {
          reconnectTimer = null;
          reconnecting = false;
          if (gen !== socketGeneration) return;
          startWhatsAppSocket().catch((err) => {
            bridgeState.lastError = err.message;
          });
        }, 3000);
      }
    }
  });

  mySock.ev.on("messages.upsert", async ({ messages, type }) => {
    if (gen !== socketGeneration || sock !== mySock) return;
    if (type !== "notify" || !Array.isArray(messages)) return;
    for (const msg of messages) {
      try {
        if (!msg.key || msg.key.fromMe) continue;
        const jid = msg.key.remoteJid || "";
        if (!jid || jid === "status@broadcast") continue;

        const text = extractTextMessage(msg).trim();
        if (!text) continue;

        const payload = {
          from: jid,
          sender_phone: extractPhoneFromJid(jid),
          sender_name: msg.pushName || "",
          text,
          message_id: msg.key.id || "",
          workspace_id: DEFAULT_WORKSPACE,
          auto_send: true,
          provider: "baileys_qr",
          timestamp: Number(msg.messageTimestamp || Math.floor(Date.now() / 1000)),
        };
        await forwardToJarvis(payload);
      } catch (err) {
        bridgeState.lastError = err.message;
        console.error("[WA-BRIDGE] Error reenviando mensaje a JARVIS:", err.message);
      }
    }
  });
}

function readJsonBody(req) {
  return new Promise((resolve, reject) => {
    let body = "";
    req.on("data", (chunk) => {
      body += chunk.toString("utf8");
      if (body.length > 2 * 1024 * 1024) {
        reject(new Error("Payload too large"));
      }
    });
    req.on("end", () => {
      try {
        resolve(body.trim() ? JSON.parse(body) : {});
      } catch (err) {
        reject(err);
      }
    });
    req.on("error", reject);
  });
}

function applyCorsHeaders(req, res) {
  const origin = req.headers.origin;
  if (origin && /^https?:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/i.test(origin)) {
    res.setHeader("Access-Control-Allow-Origin", origin);
    res.setHeader("Vary", "Origin");
  }
  res.setHeader("Access-Control-Allow-Methods", "GET, POST, OPTIONS");
  res.setHeader("Access-Control-Allow-Headers", "Content-Type, Authorization, X-Workspace-ID");
}

const server = http.createServer(async (req, res) => {
  applyCorsHeaders(req, res);
  if (req.method === "OPTIONS") {
    res.writeHead(204);
    res.end();
    return;
  }

  res.setHeader("Content-Type", "application/json; charset=utf-8");
  const reqPath = String(req.url || "/").split("?")[0];

  if (req.method === "GET" && (reqPath === "/status" || reqPath === "/health")) {
    res.writeHead(200);
    res.end(JSON.stringify(buildStatusPayload()));
    return;
  }

  if (req.method === "POST" && reqPath === "/reconnect") {
    try {
      closeSocketCleanly();
      bridgeState.connected = false;
      bridgeState.status = "RECONNECTING";
      bridgeState.lastError = null;
      await startWhatsAppSocket();
      res.writeHead(200);
      res.end(JSON.stringify({ ok: true, action: "reconnect", ...buildStatusPayload() }));
    } catch (err) {
      bridgeState.status = "ERROR";
      bridgeState.lastError = err.message;
      res.writeHead(500);
      res.end(JSON.stringify({ ok: false, error: err.message }));
    }
    return;
  }

  if (req.method === "POST" && reqPath === "/logout") {
    try {
      const current = sock;
      if (current && bridgeState.connected && typeof current.logout === "function") {
        await Promise.race([
          current.logout().catch(() => undefined),
          new Promise((resolve) => setTimeout(resolve, 1500)),
        ]);
      }
      closeSocketCleanly();
      fs.rmSync(AUTH_DIR, { recursive: true, force: true });
      bridgeState.connected = false;
      bridgeState.status = "LOGGED_OUT";
      bridgeState.qr = null;
      bridgeState.qr_data_url = null;
      bridgeState.qr_ascii = null;
      bridgeState.user = null;
      bridgeState.lastError = null;
      await startWhatsAppSocket();
      res.writeHead(200);
      res.end(JSON.stringify({ ok: true, action: "logout", ...buildStatusPayload() }));
    } catch (err) {
      bridgeState.status = "ERROR";
      bridgeState.lastError = err.message;
      res.writeHead(500);
      res.end(JSON.stringify({ ok: false, error: err.message }));
    }
    return;
  }

  if (req.method === "POST" && reqPath === "/send") {
    try {
      if (!sock || !bridgeState.connected) {
        res.writeHead(503);
        res.end(
          JSON.stringify({
            ok: false,
            error: "WhatsApp no está conectado todavía.",
            status: bridgeState.status,
          })
        );
        return;
      }

      const payload = await readJsonBody(req);
      const jid = toJid(payload.to);
      if (!jid) {
        res.writeHead(400);
        res.end(JSON.stringify({ ok: false, error: "Destinatario inválido ('to')." }));
        return;
      }

      let sent;
      if (payload.action === "send_media" && payload.media_path && fs.existsSync(payload.media_path)) {
        const fileBuf = fs.readFileSync(payload.media_path);
        const fileName = path.basename(payload.media_path);
        sent = await sock.sendMessage(jid, {
          document: fileBuf,
          fileName,
          mimetype: "application/octet-stream",
          caption: payload.message || "",
        });
      } else {
        sent = await sock.sendMessage(jid, {
          text: String(payload.message || ""),
        });
      }

      res.writeHead(200);
      res.end(
        JSON.stringify({
          ok: true,
          jid,
          id: sent && sent.key ? sent.key.id : null,
        })
      );
    } catch (err) {
      res.writeHead(500);
      res.end(JSON.stringify({ ok: false, error: err.message }));
    }
    return;
  }

  res.writeHead(404);
  res.end(JSON.stringify({ ok: false, error: "Ruta no encontrada." }));
});

server.listen(BRIDGE_PORT, BRIDGE_HOST, () => {
  console.log(`[WA-BRIDGE] HTTP escuchando en http://${BRIDGE_HOST}:${BRIDGE_PORT}`);
  startWhatsAppSocket().catch((err) => {
    bridgeState.status = "ERROR";
    bridgeState.lastError = err.message;
    console.error("[WA-BRIDGE] Error iniciando socket Baileys:", err.message);
  });
});
