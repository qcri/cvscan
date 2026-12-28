# syntax=docker/dockerfile:1

# Build the virtualenv with uv, then copy it into a plain Python image: the runtime image
# carries no build tooling and no uv cache.
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS builder

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

# Dependencies first, from the lockfile alone, so a source edit does not re-resolve or
# re-download them.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-install-project --no-dev --extra chat

COPY pyproject.toml uv.lock README.md LICENSE NOTICE ./
COPY src ./src
# `--extra chat` carries the DeepSeek Harness runtime behind the API's chat routes and `cvscan chat`.
# It is a bundled executable of about 57 MB, which is why it is an extra rather than a dependency --
# but a container serving the API serves those routes, so it has the runtime.
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --extra chat


FROM python:3.12-slim-bookworm AS runtime

# Where the database lives by default, and where CVs are expected to be mounted. Both are
# declared as volumes so a container started without mounts still works, and its data is
# visibly ephemeral rather than silently inside the image layer.
ENV CVSCAN_DB=/data/cvscan.db \
    CVSCAN_CV_ROOT=/cvs \
    CVSCAN_ERASURE_JOURNAL=/erasures \
    CVSCAN_API_HOST=0.0.0.0 \
    PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1

# A fixed non-root uid, overridable at build time so it can be lined up with the owner of
# a mounted CV directory -- sidecars are written next to the PDFs, so that mount needs to
# be writable by this user.
# bubblewrap holds the chat agent's shell inside the conversation's own directory. A CV is a
# document written by the person being judged and the agent reads it, so the container that serves
# the API's chat is exactly where that confinement should not be optional.
RUN apt-get update \
    && apt-get install -y --no-install-recommends bubblewrap \
    && rm -rf /var/lib/apt/lists/*

ARG UID=1000
ARG GID=1000
RUN groupadd --gid "$GID" cvscan \
 && useradd --uid "$UID" --gid "$GID" --create-home cvscan \
 && mkdir -p /data /cvs /erasures \
 && chown -R "$UID:$GID" /data /cvs /erasures && chmod 700 /erasures

COPY --from=builder --chown=$UID:$GID /app /app

WORKDIR /app
USER cvscan
VOLUME ["/data", "/cvs", "/erasures"]
# The REST API, which the web app in `web/` talks to.
EXPOSE 8000

# `docker run <image> search --skill python` reads naturally; `--help` when given nothing.
ENTRYPOINT ["cvscan"]
CMD ["--help"]
