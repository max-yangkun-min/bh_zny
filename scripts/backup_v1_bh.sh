#!/usr/bin/env bash
#
# backup_v1_bh.sh —— 把【还活着的】旧版(V1 / 老架构,甚至 4 月份的版本)skill_registry
# 容器里的全部数据抢救备份出来。一次性、只读、版本无关。
#
# 为什么这么做(见 docs/legacy-data-migration-and-generation.md):
#   旧版 BH 的真实数据落在【容器内 /app/data】(auth.db / tool_registry.db / users/),
#   多数版本没把它挂到宿主盘 → 容器一重建就焚毁。而 skill 内容可能在 /app/data 或
#   挂载的 /data,随版本而异。本脚本不猜版本——直接从活着的容器把【两个候选数据根
#   /app/data 和 /data 都整个 cp 出来】,哪个版本的数据都一网打尽。
#
# ⚠️ 只在旧服务【还活着】时有效;容器一旦重建/删除,临时层数据就没了,本脚本也救不回。
# ⚠️ 备份里含明文凭据(tool_registry.db 的 secret),产物目录权限已设 700,妥善保管、用完即删。
#
# 用法:
#   ./backup_v1_bh.sh                         # 自动找 skill-registry 容器,备份到 ./bh-backup-<时间>
#   ./backup_v1_bh.sh -c skill-registry       # 指定容器名
#   ./backup_v1_bh.sh -o /path/to/out         # 指定输出目录
#   ./backup_v1_bh.sh -p 8010                 # 指定 BH 对外端口(用于 API 兜底拉 resource)
#   在远端盒子上:  scp 过去再跑,或  ssh box 'bash -s' < backup_v1_bh.sh
#
set -uo pipefail

CONTAINER=""
OUTDIR=""
PORT="8010"
while getopts "c:o:p:h" opt; do
  case "$opt" in
    c) CONTAINER="$OPTARG" ;;
    o) OUTDIR="$OPTARG" ;;
    p) PORT="$OPTARG" ;;
    h) grep '^#' "$0" | sed 's/^#//'; exit 0 ;;
    *) echo "用法: $0 [-c 容器名] [-o 输出目录] [-p BH端口]"; exit 2 ;;
  esac
done

# 颜色仅在交互终端用;重定向/非 tty(如 ssh bash -s、日志)下纯文本,避免乱码。
if [ -t 1 ]; then C_I='\033[1;36m'; C_W='\033[1;33m'; C_E='\033[1;31m'; C_0='\033[0m'
else C_I=''; C_W=''; C_E=''; C_0=''; fi
log() { printf '%s[backup]%s %s\n' "$C_I" "$C_0" "$*"; }
warn() { printf '%s[warn]%s %s\n' "$C_W" "$C_0" "$*"; }
err() { printf '%s[err]%s %s\n' "$C_E" "$C_0" "$*"; }

# 依赖自检:核心只需 docker(+ 能连上 daemon)。其余(curl/gzip)缺了走降级,不致命。
command -v docker >/dev/null 2>&1 || { err "找不到 docker 命令"; exit 1; }
docker info >/dev/null 2>&1 || { err "docker daemon 连不上(需 root 或在 docker 组)"; exit 1; }
# 注意:本脚本全程【无外网调用】——docker cp/exec/inspect 都是本地 daemon 操作,
# 唯一的 curl 是打 127.0.0.1 本机端口且可选。离线环境可直接跑。

# --- 1. 定位旧 BH 容器 -------------------------------------------------------
if [ -z "$CONTAINER" ]; then
  # 自动找:容器名或镜像名含 skill[-_]registry,优先 running
  CONTAINER=$(docker ps --format '{{.Names}}\t{{.Image}}' 2>/dev/null \
    | grep -iE 'skill[-_]registry' | awk '{print $1}' | head -1)
  [ -z "$CONTAINER" ] && CONTAINER=$(docker ps -a --format '{{.Names}}\t{{.Image}}' 2>/dev/null \
    | grep -iE 'skill[-_]registry' | awk '{print $1}' | head -1)
fi
if [ -z "$CONTAINER" ]; then
  err "没找到 skill-registry 容器。用 -c 指定容器名,或 docker ps -a 看一眼。"; exit 1
fi
RUNNING=$(docker inspect -f '{{.State.Running}}' "$CONTAINER" 2>/dev/null || echo "false")
IMAGE=$(docker inspect -f '{{.Config.Image}}' "$CONTAINER" 2>/dev/null || echo "?")
log "目标容器: $CONTAINER  (镜像 $IMAGE, running=$RUNNING)"
[ "$RUNNING" != "true" ] && warn "容器没在运行——/app/data 仍可能 cp 出来,但若曾被重建过,数据可能已丢。"

# --- 2. 准备输出目录 ---------------------------------------------------------
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
[ -z "$OUTDIR" ] && OUTDIR="./bh-backup-${CONTAINER}-${STAMP}"
mkdir -p "$OUTDIR" && chmod 700 "$OUTDIR"
log "输出目录: $OUTDIR"

# --- 3. 记录现场(env + 目录布局),便于事后判断数据在哪、版本几何 -----------
{
  echo "# BH V1 数据备份清单"
  echo "时间(UTC): $STAMP"
  echo "容器: $CONTAINER"
  echo "镜像: $IMAGE"
  echo "running: $RUNNING"
  echo
  echo "## 容器内路径相关 env(看 app 把数据读哪)"
  docker exec "$CONTAINER" sh -c 'env | grep -iE "SKILL_REGISTRY_(SKILL_PATHS|USER_SKILL_PATH|AUTH_DB_PATH|DB_PATH|DATA_DIR|SKILL_FLAGS_PATH)|^OAUTH" 2>/dev/null' 2>/dev/null || echo "(取不到 env)"
  echo
  echo "## /app/data 布局"
  docker exec "$CONTAINER" sh -c 'ls -la /app/data 2>/dev/null' 2>/dev/null || echo "(无 /app/data)"
  echo
  echo "## /data 布局"
  docker exec "$CONTAINER" sh -c 'ls -la /data 2>/dev/null' 2>/dev/null || echo "(无 /data)"
} > "$OUTDIR/MANIFEST.txt" 2>&1
log "现场已记录 → MANIFEST.txt"

# --- 4. 把两个候选数据根整个 cp 出来(含 sqlite -wal/-shm,保一致) -----------
copy_root() {
  local src="$1" dst="$2"
  if docker exec "$CONTAINER" sh -c "[ -e '$src' ]" 2>/dev/null; then
    if docker cp "$CONTAINER:$src/." "$dst" 2>/dev/null; then
      log "已备份 $src → $dst"
    else
      # 某些路径 cp 整目录失败时退到 cp 目录本身
      docker cp "$CONTAINER:$src" "$dst" 2>/dev/null && log "已备份 $src → $dst" \
        || warn "cp 失败: $src"
    fi
  else
    warn "容器内不存在 $src,跳过"
  fi
}
mkdir -p "$OUTDIR/app-data" "$OUTDIR/data"
copy_root /app/data "$OUTDIR/app-data"   # 权威数据根:auth.db / tool_registry.db / users/
copy_root /data     "$OUTDIR/data"        # 挂载内容根:org skills / SHA256SUMS / skill_flags

# --- 5. sqlite 行数小结(用容器内 python,只读) -------------------------------
summarize_db() {
  local dbpath="$1"
  docker exec -i "$CONTAINER" python3 - "$dbpath" 2>/dev/null <<'PY' || true
import sqlite3, sys, os
p = sys.argv[1]
if not os.path.exists(p):
    print(f"  {p}: (无)"); sys.exit()
try:
    c = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    tabs = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    out = []
    for t in tabs:
        try: out.append(f"{t}={c.execute(f'SELECT count(*) FROM {t}').fetchone()[0]}")
        except Exception: out.append(f"{t}=?")
    print(f"  {p}: " + ", ".join(out))
except Exception as e:
    print(f"  {p}: 读取失败 {e}")
PY
}
{
  echo; echo "## 数据库行数小结(抢救时点)"
  summarize_db /app/data/auth.db
  summarize_db /app/data/tool_registry.db
} >> "$OUTDIR/MANIFEST.txt"
log "DB 行数已写入 MANIFEST.txt"

# --- 6. resource 兜底:免鉴权 API 拉一份(plaintext secret,防 DB cp 的 WAL 漏写) -
# /api/resources 分页(默认 limit=200),必须翻完所有页,否则超过一页的资源会漏(Codex P2)。
# 用 python(stdlib urllib)分页合并;app 镜像必带 python3,失败再退宿主 python3。
RES_URL="http://127.0.0.1:${PORT}/api/resources"
_PAGER='import json, sys, urllib.request
base = sys.argv[1]
out = []; off = 0; lim = 200; total = None; complete = False
for _ in range(10000):
    try:
        with urllib.request.urlopen(f"{base}?limit={lim}&offset={off}", timeout=8) as r:
            d = json.loads(r.read().decode())
    except Exception:
        break  # complete 仍为 False → 下面 sys.exit(1),不输出半截 dump
    if isinstance(d, dict):
        it = d.get("items") or d.get("resources") or []
        total = d.get("total", total)
    elif isinstance(d, list):
        it = d
    else:
        it = []
    out += it
    # total 缺失 = 端点不分页(裸数组 / {resources} 无 total)→ 首响即完整,别再翻页,
    # 否则忽略 limit/offset 的老端点会重复回同一页、append 出海量重复（Codex P2 r11）。
    if not it or total is None or len(out) >= total or len(it) < lim:
        complete = True
        break
    off += len(it)
if not complete:
    sys.exit(1)  # 首页就失败 或 中途某页出错没翻完 → 不输出,让上层判失败(别写半截 dump)
print(json.dumps({"items": out, "total": total if total is not None else len(out)}, ensure_ascii=False))'

echo "$_PAGER" | docker exec -i "$CONTAINER" python3 - "$RES_URL" > "$OUTDIR/resources-api.json" 2>/dev/null
if [ ! -s "$OUTDIR/resources-api.json" ] && command -v python3 >/dev/null 2>&1; then
  echo "$_PAGER" | python3 - "$RES_URL" > "$OUTDIR/resources-api.json" 2>/dev/null
fi
if [ -s "$OUTDIR/resources-api.json" ]; then
  log "resource API 兜底已存(分页全量) → resources-api.json"
else
  rm -f "$OUTDIR/resources-api.json"
  warn "resource API 没拉到(端口不通/无 python);tool_registry.db 已在 app-data 里,无碍"
fi

# --- 7. 打包(gzip 缺失则退到不压缩 tar;再不行就留目录) ----------------------
PARENT="$(dirname "$OUTDIR")"; BASE="$(basename "$OUTDIR")"; TAR=""
if tar -czf "${OUTDIR%/}.tar.gz" -C "$PARENT" "$BASE" 2>/dev/null; then
  TAR="${OUTDIR%/}.tar.gz"
elif tar -cf "${OUTDIR%/}.tar" -C "$PARENT" "$BASE" 2>/dev/null; then
  TAR="${OUTDIR%/}.tar"; warn "无 gzip,已打成未压缩 tar"
else
  warn "tar 打包失败,备份目录仍在: $OUTDIR"
fi
[ -n "$TAR" ] && chmod 600 "$TAR" && log "已打包 → $TAR"

echo
log "完成。关键产物:"
echo "  $OUTDIR/app-data/   ← auth.db / tool_registry.db / users/(私有 skill)——最该保的"
echo "  $OUTDIR/data/       ← org skills / SHA256SUMS / skill_flags"
echo "  $OUTDIR/MANIFEST.txt← 现场 env + 目录 + DB 行数"
[ -n "$TAR" ] && echo "  $TAR                ← 整包(scp 走这个)"
echo
echo "下一步:把这个 .tar.gz 拷到能访问新版 BH 的机器上,登录新版 →"
echo "       头像菜单「旧版数据迁移」→ 把 .tar.gz 拖进面板上传,即可勾选迁回。"
echo "       (无需挂载、无需配任何环境变量;数据源完全来自这次上传)"
