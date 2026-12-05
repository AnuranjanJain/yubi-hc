FROM node:24-bookworm-slim@sha256:f3690d9da7fcdea20facb2f14f08cbd0f6e442164d8b4bae44f11e850597b48f AS frontend
WORKDIR /build
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
ENV PYTHONUNBUFFERED=1 PYTHONPATH=/app/src PATH="/app/.venv/bin:${PATH}"
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN pip install --no-cache-dir uv==0.13.7 && uv sync --locked --no-dev --no-install-project
COPY src/ src/
COPY --from=frontend /build/dist web/dist/
RUN useradd --system --no-create-home audit
USER audit
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "callaudit.api:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
