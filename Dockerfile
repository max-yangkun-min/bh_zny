# Stage 1: Build frontend
FROM node:22-alpine AS frontend-build
WORKDIR /app/web
COPY web/package.json web/package-lock.json* ./
RUN npm ci
COPY web/ ./
RUN npm run build
# 低版本浏览器前端（docs/legacy-browser-build.md）：同一镜像多带一份，部署时用
# BLADE_HUB_WEB_DIST_DIR=/app/web/dist-legacy 切换，不另出镜像 tag。
RUN VITE_LEGACY_BROWSERS=1 npm run build -- --outDir dist-legacy

# Stage 2: Python runtime
FROM python:3.12-slim AS runtime
WORKDIR /app

# 应用版本：发版时 CI 把 git release tag 透过 build-arg 传进来（见
# .github/workflows/release-image.yml + ci.yml），运行时 _app_version() 读这个 env
# 当版本号，确保镜像里显示的版本 = 发版 tag。本地裸 build 不传则为空，回退包元数据。
ARG APP_VERSION=""
ENV BLADE_HUB_APP_VERSION=${APP_VERSION}

# Install Python dependencies (editable so __file__ stays under /app)
COPY pyproject.toml ./
COPY blade_hub/ ./blade_hub/
# Alembic 迁移脚本 + 配置：PG/达梦启动时 init_db 会跑 `alembic upgrade head`
# （_run_alembic_upgrade 按 /app/alembic.ini + /app/alembic 定位），必须进镜像。
COPY alembic.ini ./
COPY alembic/ ./alembic/
# license 开发旁路模块绝不进镜像（spec 260707-license-fail-close §5A.3）：COPY 后立即
# 剔除。editable 安装后源文件即运行文件，剔除后 import 恒失败（终态断言兜底）。
RUN rm -f blade_hub/auth/dev_license_unlock.py
# 升级运行时系统包；编译工具在同一镜像层安装和卸载。
RUN apt-get update && \
    DEBIAN_FRONTEND=noninteractive apt-get upgrade -y --no-install-recommends && \
    apt-get install -y --no-install-recommends \
        gcc g++ poppler-utils tesseract-ocr tesseract-ocr-chi-sim tesseract-ocr-eng && \
    pip install --no-cache-dir -e "." && \
    apt-get purge -y --auto-remove gcc g++ && \
    rm -rf /var/lib/apt/lists/*
# 清理编译工具后验证离线 OCR，缺失程序或语言数据则停止构建。
RUN ! command -v gcc && ! command -v g++ && \
    pdftoppm -v && tesseract --list-langs | grep -x chi_sim && \
    tesseract --list-langs | grep -x eng
# 只在构建时下载固定 revision；运行时完全离线。
COPY scripts/download_kb_model.py ./scripts/download_kb_model.py
RUN python scripts/download_kb_model.py
# 终态自校验（§5A.3）：先 sanity import 证明断言环境可用，再断言旁路模块既无源文件
# 也不可导入。剔除逻辑回归（漏 rm / 改名换路径）= 构建直接失败。
RUN python -c "import blade_hub.auth.license" && \
    test ! -e /app/blade_hub/auth/dev_license_unlock.py && \
    ! python -c "import blade_hub.auth.dev_license_unlock" 2>/dev/null

# Copy frontend build output
COPY --from=frontend-build /app/web/dist ./web/dist
COPY --from=frontend-build /app/web/dist-legacy ./web/dist-legacy

# Create default skills data directory
RUN mkdir -p /app/data/skills

# 镜像内置兜底 oauth yaml（mock 模式 + 静态登录页）。
# settings.oauth_config_yaml_path 默认值就是 ./configs/oauth_config.yaml，
# 直接命中下面这个 COPY 进去的文件，裸 `docker run` 即可启动到 mock 登录页。
# 运维要切真 Casdoor: bind mount /app/configs/oauth_config.yaml 或显式
# 设 OAUTH_CONFIG_YAML_PATH 环境变量。
COPY configs/oauth_config.mock.yaml /app/configs/oauth_config.yaml

EXPOSE 8010

ENTRYPOINT ["blade-hub"]
CMD ["--port", "8010"]
