# Stage 1: Build frontend
FROM node:22-alpine AS frontend-build
WORKDIR /app/web
COPY web/package.json web/package-lock.json* ./
RUN npm ci
COPY web/ ./
RUN npm run build

# Stage 2: Python runtime
FROM python:3.12-slim AS runtime
WORKDIR /app

# Install build dependencies for Python packages
RUN apt-get update && apt-get install -y --no-install-recommends gcc g++ && \
    rm -rf /var/lib/apt/lists/*

# Install Python dependencies (editable so __file__ stays under /app)
COPY pyproject.toml ./
COPY skill_registry/ ./skill_registry/
RUN pip install --no-cache-dir -e ".[openai]"

# Copy frontend build output
COPY --from=frontend-build /app/web/dist ./web/dist

# Create default skills data directory
RUN mkdir -p /app/data/skills

EXPOSE 8010

ENTRYPOINT ["skill-registry"]
CMD ["--port", "8010"]
