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

# 应用版本：发版时 CI 把 git release tag 透过 build-arg 传进来（见
# .github/workflows/release-image.yml + ci.yml），运行时 _app_version() 读这个 env
# 当版本号，确保镜像里显示的版本 = 发版 tag。本地裸 build 不传则为空，回退包元数据。
ARG APP_VERSION=""
ENV SKILL_REGISTRY_APP_VERSION=${APP_VERSION}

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

# 镜像内置兜底 oauth yaml（mock 模式 + 静态登录页）。
# settings.oauth_config_yaml_path 默认值就是 ./configs/oauth_config.yaml，
# 直接命中下面这个 COPY 进去的文件，裸 `docker run` 即可启动到 mock 登录页。
# 运维要切真 Casdoor: bind mount /app/configs/oauth_config.yaml 或显式
# 设 OAUTH_CONFIG_YAML_PATH 环境变量。
COPY configs/oauth_config.mock.yaml /app/configs/oauth_config.yaml

EXPOSE 8010

ENTRYPOINT ["skill-registry"]
CMD ["--port", "8010"]
