FROM python:3.14-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV UV_LINK_MODE=copy

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

RUN curl --proto '=https' --tlsv1.2 -LsSf https://astral.sh/uv/install.sh | sh

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN /root/.local/bin/uv sync --frozen --no-dev --no-install-project

ARG GIT_COMMIT_HASH=unknown
RUN echo "$GIT_COMMIT_HASH" > /app/git_commit_hash.txt


FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PATH="/app/.venv/bin:$PATH"

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl libpq5 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY --from=builder /app/.venv /app/.venv
COPY --from=builder /app/git_commit_hash.txt /app/git_commit_hash.txt
COPY . /app

RUN sed -i '/sourceMappingURL=bootstrap/d' \
    /app/static/vendor/bootstrap/css/bootstrap.min.css \
    /app/static/vendor/bootstrap/js/bootstrap.bundle.min.js

RUN chmod +x /app/docker-entrypoint.sh

EXPOSE 8000

ENTRYPOINT ["/app/docker-entrypoint.sh"]
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "3", "QuestBoard.wsgi:application"]
