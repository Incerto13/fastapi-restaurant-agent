# Build stage: install the locked dependencies into /app/.venv with uv.
FROM python:3.13-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-dev

# Run stage: the same Python, the virtualenv and your code. No uv.
FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/app/.venv/bin:$PATH"
WORKDIR /app
COPY --from=build /app/.venv ./.venv
COPY eats ./eats
RUN useradd --create-home --uid 1000 app
USER app
EXPOSE 8082
CMD ["uvicorn", "eats.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8082"]
