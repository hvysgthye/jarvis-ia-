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
 *   GET  /status -> estado de sesión, usuario conectado y código QR actual
 *   POST /send   -> envía mensajes de texto o archivos hacia WhatsApp Web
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
  qr_ascii: null,
  user: null,
  lastError: null,
};

let sock = null;
let reconnecting = false;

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
  const headers = {
    "Content-Type": "application/json",
    "X-Workspace-ID": payload.workspace_id || DEFAULT_WORKSPACE,
  };
  if (JARVIS_API_TOKEN) {
    headers["Authorization"] = `Bearer ${JARVIS_API_TOKEN}`;
  }
  const resp = await fetch(JARVIS_WEBHOOK_URL, {
    method: "POST",
    headers,
    body: JSON.stringify(payload),
  });
  if (!resp.ok) {
    const errText = await resp.text().catch(() => "");
    throw new Error(`Webhook JARVIS HTTP ${resp.status}: ${errText}`);
  }
  return resp.json();
}

async function startWhatsAppSocket() {
  fs.mkdirSync(AUTH_DIR, { recursive: true });
  const { state, saveCreds } = await useMultiFileAuthState(AUTH_DIR);
  const { version } = await fetchLatestBaileysVersion();

  sock = makeWASocket({
    version,
    logger,
    auth: state,
    printQRInTerminal: false,
    browser: ["JARVIS IA", "Desktop", "1.0.0"],
  });

  sock.ev.on("creds.update", saveCreds);

  sock.ev.on("connection.update", async (update) => {
    const { connection, lastDisconnect, qr } = update;
    if (qr) {
      bridgeState.connected = false;
      bridgeState.status = "AWAITING_QR_SCAN";
      bridgeState.qr = qr;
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
      bridgeState.qr_ascii = null;
      bridgeState.user = sock.user || null;
      bridgeState.lastError = null;
      console.log("[WA-BRIDGE] Conectado a WhatsApp:", sock.user ? sock.user.id : "OK");
    }

    if (connection === "close") {
      const code = lastDisconnect?.error?.output?.statusCode;
      const shouldReconnect = code !== DisconnectReason.loggedOut;
      bridgeState.connected = false;
      bridgeState.status = shouldReconnect ? "RECONNECTING" : "LOGGED_OUT";
      bridgeState.lastError = lastDisconnect?.error?.message || `Disconnect(${code})`;

      if (shouldReconnect && !reconnecting) {
        reconnecting = true;
        setTimeout(() => {
          reconnecting = false;
          startWhatsAppSocket().catch((err) => {
            bridgeState.lastError = err.message;
          });
        }, 3000);
      }
    }
  });

  sock.ev.on("messages.upsert", async ({ messages, type }) => {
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

const server = http.createServer(async (req, res) => {
  res.setHeader("Content-Type", "application/json; charset=utf-8");

  if (req.method === "GET" && req.url === "/status") {
    res.writeHead(200);
    res.end(JSON.stringify(bridgeState));
    return;
  }

  if (req.method === "POST" && req.url === "/send") {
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
