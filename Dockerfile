# ─────────────────────────────────────────────────────────────────────────────
# gtm-engine — runtime image
#
# The "brain" is headless Claude Code driven through the Python claude-agent-sdk.
# The SDK works by spawning the Claude Code CLI as a child process, so this image
# MUST contain BOTH:
#   1. Node.js + the `@anthropic-ai/claude-code` CLI (the thing the SDK spawns), and
#   2. Python 3.13 + this project (the agent/ + cockpit/ packages).
#
# Source-vs-state discipline (spec §10/§14, PHASE-0-1-PLAN §C):
#   - SOURCE  (plugin/, profiles/) is read from the git checkout, bind-mounted
#     READ-ONLY by docker-compose. It is NOT copied into the image so that a
#     `git pull` on the host is the source deploy — no stale baked-in copy.
#   - STATE   (content/<profile>/…) is a READ-WRITE volume, also mounted by compose.
# The image therefore only needs the *code* of this project (pyproject + packages),
# not the mounted source/state trees.
#
# Secrets: NEVER baked in. Doppler injects env at `docker compose up` runtime.
# ─────────────────────────────────────────────────────────────────────────────

# 3.13, not newer: CI, local dev and uv.lock are all 3.13, and the lock pins wheels (e.g.
# onnxruntime 1.20.1) that ship no cp314 build. Dependabot moved this to 3.14 (#200) — keep it in
# step with the CI python-version and .python-version, never ahead of them.
# Pinned by digest (PRD-092 BD-R9): `.github/dependabot.yml`
# (`/` docker ecosystem) bumps this independently from `/deploy`.
FROM python:3.13-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f AS base

# ----- Build-time knobs ------------------------------------------------------
# Pin Node to the current LTS major. The Agent SDK shells out to the Claude Code
# CLI which is a Node program; LTS keeps it on a supported runtime.
ARG NODE_MAJOR=20
# Pin the CLI so a surprise upstream bump can't change brain behaviour silently.
# Bump deliberately (matches the project's dependency-pinning discipline).
#
# This said `latest` until 2026-08-12, which contradicted the comment above and had teeth: an
# unrecognised tool classifies as `escalate`, which the cockpit turns into a deny plus a "Blocked a
# tool the brain tried to use" notice. With `latest`, ANY rebuild could pull a CLI that adds a new
# built-in tool and have it silently auto-denied — no code change, no signal, just a broken skill
# run. That is exactly how `Skill` came to deny every skill invocation. Pinning makes the brain's
# tool surface change only when a human bumps this line.
#
# NOTE (PRD-089 §1.4 item 13): `agent/` sessions invoke the CLI bundled inside the
# `claude-agent-sdk` Python package (pinned in `uv.lock`), NOT this global Node
# `CLAUDE_CODE_VERSION`. Interactive shells in the container use this binary, while
# `sdk-live-proof.yml` (`OP-T1g`) tests `claude-agent-sdk` bumps in `uv.lock`.
#
# When bumping: re-check `_ALWAYS_ALLOW` in agent/permissions.py against the CLI's built-in tool
# list, or the next new tool lands in the same blind spot.
ARG CLAUDE_CODE_VERSION=2.1.331

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    UV_NO_SYNC=1 \
    UV_NO_MANAGED_PYTHON=1 \
    UV_PYTHON_DOWNLOADS=never \
    # Where the bind-mounted source / state trees land inside the container.
    # agent/config.py derives plugin_path/profiles_root/content_root from this.
    APP_HOME=/app \
    # NodeSource globals land here; set early so the smoke-check RUN and runtime
    # both resolve require('docx') without an explicit node_modules lookup.
    NODE_PATH=/usr/lib/node_modules

# ----- OS deps: curl + git (clone/pull awareness) + Node.js LTS + Claude CLI --
# We install Node from NodeSource so we get a real LTS, then install the Claude
# Code CLI globally so `claude` is on PATH for the Agent SDK to spawn.
#
# Document-rendering toolchain (account-dossier Step 5/7, via the docx skill):
#   - libreoffice-writer  → `soffice --convert-to pdf` for .docx → PDF (the docx
#     skill's scripts/office/soffice.py wrapper shells out to it). Writer-only keeps
#     the footprint far smaller than full `libreoffice` on a disk-tight CPX31.
#   - poppler-utils        → `pdftoppm` to rasterise the PDF for the page-count check.
#   - `docx` (npm, global)  → docx-js, required by the committed scripts/build_dossier.js
#     renderer. NODE_PATH (set above) makes `require('docx')` resolve the global module.
#   - ffmpeg                → local voice-over mux for video-render's Step 4d (Phase 12,
#     PRD §5.6): muxes a generated VO track into a rendered video. A local editing pass,
#     not egress — no new network surface. `ffmpeg` is not in the Bash classifier's
#     _DANGEROUS_PROGRAMS denylist, so this is purely an image-availability concern; the
#     skill degrades honestly (saves the VO track beside the video) if it is ever absent.
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        ffmpeg \
        gnupg \
        git \
        libreoffice-writer \
        poppler-utils \
        zlib1g \
        libzstd1; \
    # NodeSource setup for the chosen LTS major
    curl -fsSL "https://deb.nodesource.com/setup_${NODE_MAJOR}.x" | bash -; \
    apt-get install -y --no-install-recommends nodejs; \
    # The CLI the Agent SDK spawns + docx-js for the dossier renderer + the firecrawl stdio
    # MCP server the brain spawns for web research (the news server is in-repo Python,
    # agent/mcp/news, since 2026-11-25). All global. firecrawl-mcp is BAKED (not fetched by
    # `npx -y` at runtime): in an ephemeral `docker compose run --rm` pipeline container the
    # npm cache is empty, so `npx -y` cold-downloads on every spawn, which blew past the SDK's
    # MCP-init window and surfaced as "Stream closed" (2026-06-27). Pre-installing the pinned
    # version spawns it instantly with no registry round-trip — and is strictly better
    # supply-chain posture (no live fetch; OWASP ASI04 / NIST SR-3,SR-4). Pinned; bump
    # deliberately, and re-check `_FIRECRAWL_TOOLS` in agent/permissions/mcp.py against the
    # new version's tools. agent/mcp_config.py invokes the bin directly, NOT via npx.
    # Install global runtime Node CLIs/modules, then strip npm/npx/corepack in the same layer so
    # build-time package managers and their bundled node-tar (CVE-2026-140234..140252) never ship
    # in the runtime image.
    npm install -g \
        "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}" \
        docx \
        "firecrawl-mcp@3.41.0"; \
    # axios override: firecrawl-mcp 3.41.0 pins axios 1.20.0 (CVE-2026-139876, fixed in 1.21.0). Not a
    # firecrawl-mcp bump: 3.44.0, the first with a fixed axios, drops the scrape tool's `queryOptions`,
    # which the events-tracker skill uses. Drop the override when that skill moves and the pin is bumped.
    npm pkg set overrides.axios=1.22.0 --prefix /usr/lib/node_modules/firecrawl-mcp; \
    npm install --prefix /usr/lib/node_modules/firecrawl-mcp --omit=dev --ignore-scripts --no-audit --no-fund; \
    npm cache clean --force; \
    rm -rf /usr/lib/node_modules/npm /usr/bin/npm /usr/bin/npx /usr/lib/node_modules/corepack /usr/bin/corepack; \
    # Sanity-check the runtime toolchain after stripping npm (fail fast).
    node --version; \
    claude --version || true; \
    soffice --version; \
    pdftoppm -v || true; \
    node -e "require('docx'); console.log('docx-js OK')"; \
    command -v firecrawl-mcp; \
    test "$(node -p "require('/usr/lib/node_modules/firecrawl-mcp/node_modules/axios/package.json').version")" = 1.22.0; \
    # Trim apt + npm caches to keep the image small (CPX31 is tight on disk).
    apt-get purge -y --auto-remove gnupg; \
    rm -rf /var/lib/apt/lists/* /root/.npm

# OpenSSL (Trivy CVE-2026-107494, fixed in 3.5.10-1~deb13u1) over the base image's;
# glibc (CVE-2026-136270, fixed in 2.41-12+deb13u6): likewise for libc6 and libc-bin.
# shadow (CVE-2026-150246, fixed in 1:4.17.5-0+deb13u1): likewise for passwd and login.defs.
# --only-upgrade adds nothing. Drop this step once the python:3.13-slim digest ships all three fixes.
RUN apt-get update && \
    apt-get install -y --no-install-recommends --only-upgrade openssl libssl3t64 openssl-provider-legacy \
        libc6 libc-bin passwd login.defs && \
    rm -rf /var/lib/apt/lists/*

WORKDIR ${APP_HOME}

# Install uv for fast dependency management and hermetic skill execution. It must read
# uv.lock's format (revision 3), which the old 0.5.x line cannot — keep this at the version
# that writes the lock.
RUN pip install --no-cache-dir uv==0.13.4

# ----- Python project install ------------------------------------------------
# Copy only what's needed to install the project, in cache-friendly order:
# pyproject + lock first (deps layer), then the actual packages.
COPY pyproject.toml ./
COPY uv.lock        ./
# Pre-create the source/state mount points so the bind/volume mounts have a
# target even before compose attaches them (and so a bare `docker run` doesn't
# explode looking for these paths). They are OVERLAID by the compose mounts.
# tests/linter is mounted read-only at runtime for the tenant denylist
# (safe_share_denylist.txt) the baked-in content linter reads; the linters
# themselves ship inside gtm_core/ (PI-R4.2).
RUN mkdir -p plugin profiles content tests/linter

# Bring in the runtime packages, then install exactly what uv.lock pins and the project itself
# with no re-resolution. A bare `pip install .` resolved every `>=` floor to the newest release
# at build time, so the deployed Agent SDK (and the Claude CLI it bundles) drifted to versions no
# test had run against (client issue #337). Editable not needed: the packages are baked, only
# plugin/profiles/content are mounted.
COPY agent/ ./agent/
COPY cockpit/ ./cockpit/
COPY gtm_core/ ./gtm_core/
# Hash-checked install (PRD-092 BD-R9): `--no-config` prevents
# uv from re-reading `[tool.uv]` overrides/constraints in pyproject.toml alongside `--require-hashes`.
RUN uv export --frozen --no-emit-project -o /tmp/requirements.txt && \
    uv pip install --system --no-cache --no-config --require-hashes -r /tmp/requirements.txt && \
    uv pip install --system --no-cache --no-deps . && \
    python -m compileall -q /usr/local/lib/python3.13/site-packages /app/gtm_core /app/agent && \
    rm /tmp/requirements.txt && \
    pip uninstall -y setuptools wheel pip

# ----- Non-root user ---------------------------------------------------------
# Run as an unprivileged user. The content/ volume must be writable by this uid;
# compose/host should chown the named volume to match (documented in the runbook).
RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin gtm \
    && chown -R gtm:gtm ${APP_HOME} \
    && install -d -o gtm -g gtm /home/gtm/.claude \
    && install -d -o gtm -g gtm /home/gtm/.claude/projects
# ^ The cockpit mounts a named volume at exactly /home/gtm/.claude/projects (F1/F9). Docker seeds a
#   new named volume's ownership from the image directory, so it must exist here owned by gtm —
#   otherwise the volume is created root-owned and the CLI (uid 10001) cannot write transcripts.
#   The parent gets its own line because `install -d` creates missing parents root-owned: the CLI
#   then cannot create ~/.claude/session-env, and every Bash tool call in the container fails.
USER gtm

# Claude Code CLI keeps its config under $HOME; ensure it points at the gtm user.
ENV HOME=/home/gtm

# ----- Healthcheck -----------------------------------------------------------
# Heartbeat freshness (F7): the cockpit touches content/_system/cockpit-heartbeat only while Telegram
# polling is alive, so this proves the bot is polling — not merely that its code imports. A real
# serving-layer check (Telegram round-trip) is still done out-of-band.
HEALTHCHECK --interval=30s --timeout=10s --start-period=20s --retries=3 \
    CMD python -m cockpit.health

# ----- Entrypoint ------------------------------------------------------------
# The cockpit (Telegram bot) is the long-running process. It owns the per-chat
# session store and drives the Agent SDK. Cron/headless skill runs use the
# `python -m agent …` CLI instead (invoked ad hoc / by timers, not by CMD).
ARG GIT_SHA=""
ENV SENTRY_RELEASE=${GIT_SHA}

CMD ["python", "-m", "cockpit.bot"]
