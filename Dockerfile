# One container: the Temporal dev server and the Cockpit, side by side.
#   docker build -t temporal-cockpit .
#   docker run --rm -p 8000:8000 -p 8233:8233 temporal-cockpit
ARG TEMPORAL_CLI_VERSION=1.7.2

# The temporal CLI, which carries the dev server and its Web UI. Unpacked in its own
# stage so the tarball never lands in the final image.
FROM python:3.12-slim AS temporal-cli
ARG TARGETARCH
ARG TEMPORAL_CLI_VERSION
ADD https://github.com/temporalio/cli/releases/download/v${TEMPORAL_CLI_VERSION}/temporal_cli_${TEMPORAL_CLI_VERSION}_linux_${TARGETARCH}.tar.gz /tmp/temporal.tar.gz
RUN tar -xzf /tmp/temporal.tar.gz -C /usr/local/bin temporal

FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.12.22 /uv /usr/local/bin/uv
COPY --from=temporal-cli /usr/local/bin/temporal /usr/local/bin/temporal
RUN temporal --version

RUN useradd --create-home --uid 1000 cockpit
WORKDIR /app
RUN chown cockpit:cockpit /app
USER cockpit

ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_NO_CACHE=1 \
    PATH="/app/.venv/bin:${PATH}"

# Dependencies first, so editing the app does not reinstall them.
COPY --chown=cockpit:cockpit pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY --chown=cockpit:cockpit . .
RUN uv sync --frozen --no-dev

ENV COCKPIT_HOST=0.0.0.0 \
    COCKPIT_PORT=8000 \
    TEMPORAL_ADDRESS=127.0.0.1:7233 \
    PYTHONUNBUFFERED=1

EXPOSE 8000 8233
ENTRYPOINT ["/app/docker/entrypoint.sh"]
