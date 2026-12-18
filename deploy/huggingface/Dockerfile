# syntax=docker/dockerfile:1
# The public read-only demo, as one container for a Hugging Face Space (Docker SDK): the cvscan API
# on loopback and the web app in front of it on port 7860, over the database build_demo_db.py made
# from the sample CVs. No model key is in it and none is needed: CVSCAN_DEMO=1 refuses every change
# and every model call. Build from the repository root:
#
#   docker build -f deploy/huggingface/Dockerfile -t cvscan-demo .
#
# docs/demo.md has the steps for the Space.

# --- the API's virtualenv: no dev tools, no chat runtime (the demo asks no questions) ---
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS api
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-install-project --no-dev
COPY pyproject.toml uv.lock README.md LICENSE NOTICE ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-editable

# --- the web app, as a standalone Next.js server ---
FROM node:24-bookworm-slim AS web
WORKDIR /web
ENV NEXT_TELEMETRY_DISABLED=1 \
    # The Space page shows the app in a frame on huggingface.co. Read at build time.
    CVSCAN_FRAME_ANCESTORS=https://huggingface.co \
    # Built into the pages, so the demo's banner and read-only controls are there from the first
    # paint rather than once /capabilities has answered.
    NEXT_PUBLIC_CVSCAN_DEMO=1
COPY web/package.json web/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# --- the demo ---
FROM python:3.12-slim-bookworm
# The standalone server needs node and nothing else from its image.
COPY --from=web /usr/local/bin/node /usr/local/bin/node
# Spaces run the container as uid 1000.
RUN useradd --uid 1000 --create-home user
COPY --from=api /app/.venv /app/.venv
COPY --from=web /web/.next/standalone /web
COPY --from=web /web/.next/static /web/.next/static
# The PDFs behind each record, at the path the database was built with (build_demo_db.py).
COPY samples /app/samples
COPY deploy/huggingface/demo.db /app/demo.db
COPY deploy/huggingface/entrypoint.sh /app/entrypoint.sh

ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    # The read-only demo: every request but a read is refused (src/cvscan/api/demo.py).
    CVSCAN_DEMO=1 \
    # Belt and braces: never call a model or the network, whatever reaches the code.
    CVSCAN_BACKEND=sidecar \
    CVSCAN_LOOKUP_H_INDEX=0 \
    CVSCAN_ANALYSIS=0 \
    # The labels the stored vectors were made under (build_demo_db.py), so similar candidates
    # ranks with them. Never called: .invalid does not resolve, and the demo computes no vector.
    CVSCAN_EMBED_MODEL=precomputed-demo-vectors \
    CVSCAN_EMBED_URL=http://embeddings.invalid/v1/embeddings \
    CVSCAN_API_URL=http://127.0.0.1:8000 \
    PORT=7860 \
    HOSTNAME=0.0.0.0

USER user
EXPOSE 7860
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=3 \
  CMD ["node", "-e", "fetch('http://127.0.0.1:7860/api/backend/health').then(r=>process.exit(r.ok?0:1),()=>process.exit(1))"]
CMD ["/app/entrypoint.sh"]
