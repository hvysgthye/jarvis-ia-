/**
 * Puente local/privado QR de WhatsApp (Baileys) endurecido para JARVIS IA (Fase 2 P0).
 *
 * Controles de seguridad activos:
 * - Autenticación mutua obligatoria con `X-Jarvis-Bridge-Token` (`crypto.timingSafeEqual`)
 *   en `/status`, `/send`, `/reconnect` y `/logout`.
 * - `GET /health` mínimo sin exposición de QR, JID ni errores internos.
 * - `Content-Type: application/json` obligatorio en todos los `POST` y corte inmediato > 2 MB.
 * - Firma HMAC-SHA256 saliente hacia `jarvis-api` (`X-Jarvis-Webhook-Signature` +
 *   `X-Jarvis-Webhook-Timestamp`) con reintentos exponenciales.
 * - Confinamiento estricto anti-LFI en `send_media` vía `fs.realpathSync` dentro de
 *   `WA_MEDIA_STAGING_DIR` (bloqueo de symlinks, extensiones no permitidas y > 16 MB).
 * - Rate-limit token-bucket anti-ban en envíos salientes y supresión de QR en stdout de producción.
 */

"use strict";

const crypto = require("crypto");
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
const BRIDGE_SECRET = (process.env.JARVIS_WA_BRIDGE_SECRET || "").trim();
const DEFAULT_WORKSPACE = (process.env.JARVIS_WA_WORKSPACE || "default_workspace").trim() || "default_workspace";
const IS_PRODUCTION =
  String(process.env.NODE_ENV || "").trim().toLowerCase() === "production" ||
  String(process.env.JARVIS_ENV || "").trim().toLowerCase() === "production";
const PRINT_QR_STDOUT =
  !IS_PRODUCTION && String(process.env.WA_PRINT_QR_STDOUT || "").trim().toLowerCase() === "true";
const SKIP_SOCKET = String(process.env.WA_BRIDGE_SKIP_SOCKET || "").trim() === "1";

const AUTH_DIR = path.resolve(
  process.env.WA_AUTH_DIR || path.join(__dirname, "auth_info_baileys")
);
const MEDIA_STAGING_DIR = path.resolve(
  process.env.WA_MEDIA_STAGING_DIR || path.join(__dirname, "media_staging")
);

const MAX_BODY_BYTES = 2 * 1024 * 1024; // 2 MB
const MAX_MEDIA_BYTES = 16 * 1024 * 1024; // 16 MB
const WEBHOOK_MAX_RETRIES = Math.max(1, Number(process.env.WA_WEBHOOK_MAX_RETRIES || 3));
const WEBHOOK_RETRY_BASE_MS = Math.max(50, Number(process.env.WA_WEBHOOK_RETRY_BASE_MS || 500));

const ALLOWED_MEDIA_EXTENSIONS = new Set([
  ".png",
  ".jpg",
  ".jpeg",
  ".webp",
  ".gif",
  ".pdf",
  ".txt",
  ".csv",
  ".md",
  ".mp3",
  ".ogg",
  ".wav",
  ".mp4",
  ".docx",
  ".xlsx",
]);

const MIME_BY_EXT = {
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".webp": "image/webp",
  ".gif": "image/gif",
  ".pdf": "application/pdf",
  ".txt": "text/plain",
  ".csv": "text/csv",
  ".md": "text/markdown",
  ".mp3": "audio/mpeg",
  ".ogg": "audio/ogg",
  ".wav": "audio/wav",
  ".mp4": "video/mp4",
  ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
};

const logger = pino({ level: process.env.WA_LOG_LEVEL || "warn" });

class TokenBucketRateLimiter {
  constructor(capacity, refillPerSecond) {
    this.capacity = Math.max(1, Number(capacity) || 10);
    this.refillPerSecond = Math.max(0.05, Number(refillPerSecond) || 1);
    this.tokens = this.capacity;
    this.lastRefillMs = Date.now();
  }

  consume(cost = 1) {
    const now = Date.now();
    const elapsedSec = Math.max(0, (now - this.lastRefillMs) / 1000);
    if (elapsedSec > 0) {
      this.tokens = Math.min(this.capacity, this.tokens + elapsedSec * this.refillPerSecond);
      this.lastRefillMs = now;
    }
    if (this.tokens >= cost) {
      this.tokens -= cost;
      return { allowed: true, retryAfterSec: 0 };
    }
    const missing = cost - this.tokens;
    const retryAfterSec = Math.ceil(missing / this.refillPerSecond);
    return { allowed: false, retryAfterSec: Math.max(1, retryAfterSec) };
  }
}

const outboundRateLimiter = new TokenBucketRateLimiter(
  Number(process.env.WA_RATE_LIMIT_BURST || 10),
  Number(process.env.WA_RATE_LIMIT_RPS || 1)
);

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

function timingSafeTokenEquals(provided, expected) {
  if (typeof provided !== "string" || typeof expected !== "string") return false;
  const a = Buffer.from(provided, "utf8");
  const b = Buffer.from(expected, "utf8");
  if (a.length === 0 || b.length === 0 || a.length !== b.length) {
    return false;
  }
  return crypto.timingSafeEqual(a, b);
}

function isBridgeAuthenticated(req) {
  if (!BRIDGE_SECRET) return false;
  const headerVal = req.headers["x-jarvis-bridge-token"];
  const token = Array.isArray(headerVal) ? headerVal[0] : headerVal;
  return timingSafeTokenEquals(String(token || "").trim(), BRIDGE_SECRET);
}

function computeWebhookSignature(timestampSec, rawBody, secret = BRIDGE_SECRET) {
  const mac = crypto
    .createHmac("sha256", secret)
    .update(`${String(timestampSec)}.${String(rawBody)}`, "utf8")
    .digest("hex");
  return `sha256=${mac}`;
}

function resolveSafeMediaPath(candidatePath, stagingRoot = MEDIA_STAGING_DIR) {
  if (typeof candidatePath !== "string" || !candidatePath.trim()) {
    const err = new Error("media_path vacío o inválido.");
    err.statusCode = 400;
    throw err;
  }
  const raw = candidatePath.trim();
  if (/[\x00\r\n]/.test(raw) || raw.startsWith("\\\\") || raw.startsWith("//")) {
    const err = new Error("media_path contiene caracteres o prefijo UNC prohibido.");
    err.statusCode = 403;
    throw err;
  }

  fs.mkdirSync(stagingRoot, { recursive: true });
  const realRoot = fs.realpathSync(stagingRoot);
  const candidateResolved = path.isAbsolute(raw)
    ? path.resolve(raw)
    : path.resolve(realRoot, raw);

  // Verificar que el candidato lexicalmente caiga dentro de realRoot
  const relFromRoot = path.relative(realRoot, candidateResolved);
  if (!relFromRoot || relFromRoot.startsWith("..") || path.isAbsolute(relFromRoot)) {
    const err = new Error("Acceso denegado: media_path fuera de WA_MEDIA_STAGING_DIR.");
    err.statusCode = 403;
    throw err;
  }

  // Verificar cada segmento desde realRoot para bloquear symlinks explícitamente
  const segments = relFromRoot.split(path.sep).filter(Boolean);
  let probe = realRoot;
  for (const seg of segments) {
    probe = path.join(probe, seg);
    if (!fs.existsSync(probe)) {
      const err = new Error("Archivo multimedia no encontrado en WA_MEDIA_STAGING_DIR.");
      err.statusCode = 404;
      throw err;
    }
    const lstat = fs.lstatSync(probe);
    if (lstat.isSymbolicLink()) {
      const err = new Error("Acceso denegado: symlinks prohibidos en send_media.");
      err.statusCode = 403;
      throw err;
    }
  }

  const realTarget = fs.realpathSync(candidateResolved);
  const relReal = path.relative(realRoot, realTarget);
  if (!relReal || relReal.startsWith("..") || path.isAbsolute(relReal)) {
    const err = new Error("Escape fuera de WA_MEDIA_STAGING_DIR bloqueado.");
    err.statusCode = 403;
    throw err;
  }

  const stat = fs.statSync(realTarget);
  if (!stat.isFile()) {
    const err = new Error("media_path debe apuntar a un archivo regular.");
    err.statusCode = 400;
    throw err;
  }
  if (stat.size > MAX_MEDIA_BYTES) {
    const err = new Error(`Archivo excede el límite máximo de ${MAX_MEDIA_BYTES} bytes (16 MB).`);
    err.statusCode = 413;
    throw err;
  }

  const ext = path.extname(realTarget).toLowerCase();
  if (!ALLOWED_MEDIA_EXTENSIONS.has(ext)) {
    const err = new Error(`Extensión de archivo no permitida en send_media: '${ext || "(sin extensión)"}'.`);
    err.statusCode = 403;
    throw err;
  }

  return {
    realPath: realTarget,
    fileName: path.basename(realTarget),
    mimetype: MIME_BY_EXT[ext] || "application/octet-stream",
    size: stat.size,
  };
}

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

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function forwardToJarvis(payload, options = {}) {
  const webhookUrl = options.webhookUrl || JARVIS_WEBHOOK_URL;
  const secret = options.bridgeSecret !== undefined ? options.bridgeSecret : BRIDGE_SECRET;
  const apiToken = options.apiToken !== undefined ? options.apiToken : JARVIS_API_TOKEN;
  const maxRetries = options.maxRetries || WEBHOOK_MAX_RETRIES;
  const baseDelayMs = options.baseDelayMs || WEBHOOK_RETRY_BASE_MS;
  const fetchFn = options.fetchFn || fetch;

  if (!secret) {
    throw new Error("JARVIS_WA_BRIDGE_SECRET no configurado; no se puede firmar webhook saliente.");
  }

  const jid = String(payload.from || "");
  const senderPhone =
    payload.sender_phone || jid.split("@")[0].split(":")[0].replace(/\D+/g, "");
  const workspaceId = String(payload.workspace_id || DEFAULT_WORKSPACE).trim() || DEFAULT_WORKSPACE;
  const outbound = {
    ...payload,
    from: jid,
    sender_phone: senderPhone,
    workspace_id: workspaceId,
  };
  const rawBody = JSON.stringify(outbound);

  let lastError = null;
  for (let attempt = 1; attempt <= maxRetries; attempt += 1) {
    const tsSec = String(Math.floor(Date.now() / 1000));
    const sig = computeWebhookSignature(tsSec, rawBody, secret);
    const headers = {
      "Content-Type": "application/json",
      "X-Workspace-ID": workspaceId,
      "X-Jarvis-Webhook-Timestamp": tsSec,
      "X-Jarvis-Webhook-Signature": sig,
    };
    if (apiToken) {
      headers["Authorization"] = `Bearer ${apiToken}`;
    }

    try {
      const resp = await fetchFn(webhookUrl, {
        method: "POST",
        headers,
        body: rawBody,
      });
      if (resp.ok) {
        return resp.json();
      }
      const errText = await resp.text().catch(() => "");
      lastError = new Error(`Webhook JARVIS HTTP ${resp.status}: ${errText}`);
      // Solo reintentar en 429 o errores transitorios 5xx
      if (resp.status !== 429 && resp.status < 500) {
        throw lastError;
      }
    } catch (err) {
      lastError = err;
      if (err && /Webhook JARVIS HTTP 4\d\d/.test(err.message) && !/HTTP 429/.test(err.message)) {
        throw err;
      }
    }

    if (attempt < maxRetries) {
      await sleep(baseDelayMs * Math.pow(2, attempt - 1));
    }
  }
  throw lastError || new Error("Webhook JARVIS failed after retries.");
}

async function startWhatsAppSocket() {
  if (SKIP_SOCKET) {
    bridgeState.connected = false;
    bridgeState.status = "TEST_IDLE";
    return;
  }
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
      } catch (_) {
        bridgeState.qr_data_url = null;
      }
      try {
        bridgeState.qr_ascii = await QRCode.toString(qr, {
          type: "utf8",
          small: true,
        });
        if (PRINT_QR_STDOUT) {
          console.log("\n[WA-BRIDGE] Escanea este código QR desde WhatsApp:");
          console.log(bridgeState.qr_ascii);
        }
      } catch (_) {
        bridgeState.qr_ascii = null;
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
      console.log("[WA-BRIDGE] Sesión WhatsApp conectada.");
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

function hasJsonContentType(req) {
  const raw = String(req.headers["content-type"] || "").trim().toLowerCase();
  return raw === "application/json" || raw.startsWith("application/json;");
}

function readJsonBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let totalBytes = 0;
    let settled = false;

    const fail = (err) => {
      if (settled) return;
      settled = true;
      reject(err);
    };

    req.on("data", (chunk) => {
      if (settled) return;
      const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
      totalBytes += buf.length;
      if (totalBytes > MAX_BODY_BYTES) {
        const err = new Error("Payload too large (max 2 MB)");
        err.statusCode = 413;
        fail(err);
        req.destroy();
        return;
      }
      chunks.push(buf);
    });
    req.on("end", () => {
      if (settled) return;
      const body = Buffer.concat(chunks).toString("utf8");
      try {
        settled = true;
        resolve(body.trim() ? JSON.parse(body) : {});
      } catch (err) {
        err.statusCode = 400;
        reject(err);
      }
    });
    req.on("error", (err) => fail(err));
  });
}

function createBridgeServer() {
  return http.createServer(async (req, res) => {
    res.setHeader("Content-Type", "application/json; charset=utf-8");
    res.setHeader("X-Content-Type-Options", "nosniff");
    res.setHeader("Cache-Control", "no-store");

    const reqPath = String(req.url || "/").split("?")[0];

    // Healthcheck mínimo sin QR, sin JID ni secretos internos
    if (req.method === "GET" && reqPath === "/health") {
      res.writeHead(200);
      res.end(JSON.stringify({ status: "ok" }));
      return;
    }

    // Todas las rutas operacionales exigen X-Jarvis-Bridge-Token (timingSafeEqual)
    if (!isBridgeAuthenticated(req)) {
      res.writeHead(401);
      res.end(JSON.stringify({ ok: false, error: "Unauthorized bridge request." }));
      return;
    }

    if (req.method === "GET" && reqPath === "/status") {
      res.writeHead(200);
      res.end(JSON.stringify(buildStatusPayload()));
      return;
    }

    // Todos los POST exigen Content-Type: application/json (anti-CSRF simple-POST)
    if (req.method === "POST" && !hasJsonContentType(req)) {
      res.writeHead(415);
      res.end(JSON.stringify({ ok: false, error: "Content-Type must be application/json." }));
      return;
    }

    if (req.method === "POST" && reqPath === "/reconnect") {
      try {
        await readJsonBody(req);
        closeSocketCleanly();
        bridgeState.connected = false;
        bridgeState.status = "RECONNECTING";
        bridgeState.lastError = null;
        await startWhatsAppSocket();
        res.writeHead(200);
        res.end(JSON.stringify({ ok: true, action: "reconnect", ...buildStatusPayload() }));
      } catch (err) {
        const code = err.statusCode || 500;
        if (code >= 500) {
          bridgeState.status = "ERROR";
          bridgeState.lastError = err.message;
        }
        res.writeHead(code);
        res.end(JSON.stringify({ ok: false, error: err.message }));
      }
      return;
    }

    if (req.method === "POST" && reqPath === "/logout") {
      try {
        await readJsonBody(req);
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
        const code = err.statusCode || 500;
        if (code >= 500) {
          bridgeState.status = "ERROR";
          bridgeState.lastError = err.message;
        }
        res.writeHead(code);
        res.end(JSON.stringify({ ok: false, error: err.message }));
      }
      return;
    }

    if (req.method === "POST" && reqPath === "/send") {
      try {
        const payload = await readJsonBody(req);
        const rl = outboundRateLimiter.consume(1);
        if (!rl.allowed) {
          res.setHeader("Retry-After", String(rl.retryAfterSec));
          res.writeHead(429);
          res.end(
            JSON.stringify({
              ok: false,
              error: "Rate limit exceeded (anti-ban protection).",
              retry_after: rl.retryAfterSec,
            })
          );
          return;
        }

        const jid = toJid(payload.to);
        if (!jid) {
          res.writeHead(400);
          res.end(JSON.stringify({ ok: false, error: "Destinatario inválido ('to')." }));
          return;
        }

        // Validar media_path SIEMPRE antes de tocar el socket (anti-LFI fail-closed)
        let safeMedia = null;
        if (payload.action === "send_media") {
          safeMedia = resolveSafeMediaPath(payload.media_path);
        }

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

        let sent;
        if (safeMedia) {
          const fileBuf = fs.readFileSync(safeMedia.realPath);
          sent = await sock.sendMessage(jid, {
            document: fileBuf,
            fileName: safeMedia.fileName,
            mimetype: safeMedia.mimetype,
            caption: String(payload.message || ""),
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
        const code = err.statusCode || 500;
        res.writeHead(code);
        res.end(JSON.stringify({ ok: false, error: err.message }));
      }
      return;
    }

    res.writeHead(404);
    res.end(JSON.stringify({ ok: false, error: "Ruta no encontrada." }));
  });
}

if (require.main === module) {
  if (IS_PRODUCTION && (!BRIDGE_SECRET || BRIDGE_SECRET.length < 16)) {
    console.error(
      "[WA-BRIDGE][FATAL] JARVIS_WA_BRIDGE_SECRET (>= 16 chars) es obligatorio en producción."
    );
    process.exit(1);
  }
  const server = createBridgeServer();
  server.listen(BRIDGE_PORT, BRIDGE_HOST, () => {
    console.log(`[WA-BRIDGE] HTTP escuchando en http://${BRIDGE_HOST}:${BRIDGE_PORT}`);
    startWhatsAppSocket().catch((err) => {
      bridgeState.status = "ERROR";
      bridgeState.lastError = err.message;
      console.error("[WA-BRIDGE] Error iniciando socket Baileys:", err.message);
    });
  });
}

module.exports = {
  ALLOWED_MEDIA_EXTENSIONS,
  MAX_BODY_BYTES,
  MAX_MEDIA_BYTES,
  TokenBucketRateLimiter,
  computeWebhookSignature,
  createBridgeServer,
  forwardToJarvis,
  resolveSafeMediaPath,
  timingSafeTokenEquals,
};
