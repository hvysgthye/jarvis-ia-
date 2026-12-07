FROM node:20-alpine

WORKDIR /app

RUN apk add --no-cache git

COPY package*.json ./
RUN npm install --omit=dev --no-audit --no-fund

COPY server.js ./

RUN mkdir -p /app/auth_info_baileys \
    && chown -R node:node /app

ENV NODE_ENV=production \
    WA_BRIDGE_HOST=0.0.0.0 \
    WA_BRIDGE_PORT=8090 \
    WA_AUTH_DIR=/app/auth_info_baileys

USER node

EXPOSE 8090

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["node", "-e", "fetch('http://127.0.0.1:8090/health').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"]

CMD ["node", "server.js"]
