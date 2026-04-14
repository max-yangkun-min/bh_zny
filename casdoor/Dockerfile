FROM casbin/casdoor:latest

# 将 casbin/static 仓库的静态资源复制到镜像内，
# 由 Casdoor 自身的 web server 托管，实现离线可用。
COPY static/ /web/build/
