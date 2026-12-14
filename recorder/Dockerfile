# Recorder: the Discord bot that records each player on their own track.
FROM node:22-slim AS build
WORKDIR /app/recorder
COPY recorder/package.json recorder/package-lock.json ./
RUN npm ci
COPY recorder/tsconfig.json ./
COPY recorder/src ./src
RUN npm run build && npm prune --omit=dev

FROM node:22-slim
ENV NODE_ENV=production \
    DATA_DIR=/app/data \
    CAMPAIGNS_DIR=/app/config/campaigns \
    RECORDER_HOST=0.0.0.0
WORKDIR /app/recorder
COPY --from=build /app/recorder/node_modules ./node_modules
COPY --from=build /app/recorder/dist ./dist
COPY recorder/package.json ./
# The node image already has an unprivileged "node" user (uid 1000).
RUN mkdir -p /app/data && chown -R node /app
USER node
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD node -e "fetch('http://127.0.0.1:8765/health').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"
CMD ["node", "dist/index.js"]
