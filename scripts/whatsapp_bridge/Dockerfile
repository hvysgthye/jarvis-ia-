# Stage 1: build reproducible sin git en la imagen final
FROM node:20-alpine AS builder

WORKDIR /app

RUN apk add --no-cache git

COPY package.json package-lock.json ./
RUN npm ci --omit=dev

# Stage 2: imagen de producción mínima (sin git, usuario no-root)
FROM node:20-alpine

WORKDIR /app

COPY --from=builder /app/node_modules ./node_modules
COPY package.json package-lock.json server.js ./

RUN mkdir -p /app/auth_info_baileys /app/media_staging \
    && chown -R node:node /app

ENV NODE_ENV=production \
    WA_BRIDGE_HOST=0.0.0.0 \
    WA_BRIDGE_PORT=8090 \
    WA_AUTH_DIR=/app/auth_info_baileys \
    WA_MEDIA_STAGING_DIR=/app/media_staging

USER node

EXPOSE 8090

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["node", "-e", "fetch('http://127.0.0.1:8090/health').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"]

CMD ["node", "server.js"]
