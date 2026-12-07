# Smart Airport : 5 nœuds (A–E) + passerelle G + visualisation 3D, dans un seul conteneur.
#   docker compose up --build      puis ouvrir http://localhost:5173   (?sim = simulateur interne)

# --- 1. build du frontend (three.js, Vite) ------------------------------------------------------
FROM node:22-alpine AS front
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY data/ /app/data/
COPY ai/model.json /app/ai/model.json
COPY frontend/ ./
ENV VITE_LIVE=1
RUN npm run build

# --- 2. système temps réel (bibliothèque standard Python uniquement) ----------------------------
FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 SA_GATEWAY_BIND=0.0.0.0
COPY __init__.py ./
COPY ai/ ai/
COPY cli/ cli/
COPY common/ common/
COPY data/ data/
COPY dispatch/ dispatch/
COPY gateway/ gateway/
COPY net/ net/
COPY rt/ rt/
COPY sim/ sim/
COPY sync/ sync/
COPY --from=front /app/frontend/dist/ frontend/dist/
RUN mkdir -p docs results
EXPOSE 5173 8765
STOPSIGNAL SIGINT
CMD ["sh", "-c", "python -m http.server 5173 -d frontend/dist >/dev/null 2>&1 & exec python -m net.launcher --duration 0 --gateway --scenario ${SCENARIO:-tu701} --policy ${POLICY:-AI}"]
