# 旧版 BH（v0.2.x）重启丢数据 —— 备份 · 原地修复 · 升级迁移

> 适用：仍在运行**旧架构 skill_registry（v0.2.x）**、以 docker compose 部署的盒子。
> 本指南覆盖三部分：**① 判断是否受影响 → ② 备份老数据（两条路线均需）→ ③ 按需二选一**：
> 【路线 A】留在旧版，通过修改挂载修复数据丢失 ／ 【路线 B】升级新版，将备份迁入 Gitea 架构。
> 全程可离线执行，仅需 docker 与基础命令。

**整体流程**：先执行 `第 0 步`判断 → 再执行 `第 1 步`备份（两条路线均需）→ 然后参阅 [第三节（留旧版）](#三路线-a留在旧版修改挂载) 或 [第四节（升新版）](#四路线-b升级到新版迁入-gitea-架构)。

---

## 一、症状与根因

**症状**：导入的 skill、配置的资源（数据源/工具/知识库）、登录用户，在
`docker compose down && up` / 更换镜像 / 重建容器后**全部丢失**（仅 `restart` 不丢）。

**根因**：旧版应用将以下数据默认写入**容器内 `/app/data`**：

| 数据 | 容器内路径 | 内容 |
|---|---|---|
| `auth.db` | `/app/data/auth.db` | 用户、登录、skill 归属、安装记录 |
| `tool_registry.db` | `/app/data/tool_registry.db` | 配置的资源 + 凭据 |
| `users/` | `/app/data/users/` | 用户**私有** skill 内容 |

但不少版本的 compose **只挂载了 `/data`（skill 内容），未挂载 `/app/data`**，导致上述数据
保存在容器可写层，容器重建后即被清除。compose 中的 `SKILL_REGISTRY_DATA_DIR=/data`
**为无效配置**（应用并不读取），不具备持久化作用。

> 数据分布在两处：`/data`（已挂载，存放 skill 内容）与 `/app/data`（未挂载，存放 DB 与私有 skill）。修复方法即把 `/app/data` 也挂载到宿主盘。

---

## 二、先判断 + 备份（两条路线均需）

> 无论留旧版还是升新版，都需先完成本节。其中备份尤为关键：容器一旦重建，`/app/data` 即被清除，无法补救。

### 第 0 步：判断是否受影响

```bash
docker inspect <容器名> --format '{{range .Mounts}}{{.Destination}}{{"\n"}}{{end}}'
```
- 输出中**没有 `/app/data`** → 受影响（DB 与私有 skill 会丢失），继续后续步骤。
- 输出中**有 `/app/data`** → 该部分已持久化。请同时确认 skill 内容未落在未挂载的目录：
  ```bash
  docker exec <容器名> sh -c 'env | grep SKILL_REGISTRY_SKILL_PATHS'
  ```
  只要 `SKILL_PATHS` 指向的前缀（`/app/data` 或 `/data`）在上述挂载列表中 → 数据均已持久化，无需修复。

（`<容器名>` 通常为 `skill-registry`，可用 `docker ps` 确认。）

### 第 1 步：备份（需在容器仍运行时执行）

将 `scripts/backup_v1_bh.sh`（单文件、自包含）拷贝到盒子上执行：

```bash
bash backup_v1_bh.sh -c <容器名>
# 产出：当前目录下 bh-backup-<容器名>-<时间>.tar.gz  及同名目录
```

确认备份中确有数据（关键步骤，请勿跳过）：
```bash
ls bh-backup-*/app-data/        # 应包含 auth.db、tool_registry.db、users/
```
> 注意：备份含**明文凭据**（tool_registry.db），请妥善保管，用完删除。

**完成以上两步后，按需求选择下列其中一条路线。**

---

## 三、路线 A：留在旧版，修改挂载

> 操作顺序必须遵守：**已备份 → 修改 compose → 将备份恢复进新挂载 → 重建容器**。顺序颠倒将导致数据丢失。

### A-1 修改 compose：为 `/app/data` 增加宿主挂载

编辑该盒子的 `docker-compose.yaml`，在 skill-registry 服务的 `volumes:` 下**新增一行**，
将 `/app/data` 挂载到宿主的一个持久目录：

```yaml
  skill-registry:
    # ... 其余不变 ...
    volumes:
      - ./data:/data                 # ← 原有，保留（skill 内容）
      - ./bh-appdata:/app/data       # ← 【新增】将应用数据根挂载到宿主，DB/用户从此持久化
    # environment 中的 SKILL_REGISTRY_DATA_DIR=/data 为无效配置，保留或删除均可
```

> 路径采用与现有 `:/data` 相同的风格。例如现有为
> `/opt/box-deploy/agent/skill_registry/data:/data`，则新增
> `/opt/box-deploy/agent/skill_registry/bh-appdata:/app/data`。下文 `<宿主bh-appdata>`
> 即指该行冒号左侧的宿主目录。

### A-2 将备份数据恢复进新挂载目录

将备份的 `app-data/` 复制到 A-1 的宿主目录，使新容器启动时即可读到老数据：

```bash
tar -xzf bh-backup-*.tar.gz                       # 若仅保留了 .tar.gz
mkdir -p <宿主bh-appdata>
cp -a bh-backup-*/app-data/.  <宿主bh-appdata>/   # 用 cp -a，连同 -wal/-shm 一并复制以保证一致
ls <宿主bh-appdata>/                               # 核对 auth.db / tool_registry.db / users/ 均到位
```

### A-3 重建并验证

```bash
docker compose up -d        # 检测到 volumes 变更会重建该服务
```
1. 打开页面，确认 skill / 资源 / 登录均存在（即恢复成功）。
2. **持久化验证**：导入一个新 skill → `docker compose restart` → 该 skill 仍在，即修复生效。
3. 复核挂载：`docker inspect <容器名> --format '{{range .Mounts}}{{.Source}} -> {{.Destination}}{{"\n"}}{{end}}'`，应出现 `<宿主bh-appdata> -> /app/data`。

### 备选改法（不修改 volumes）

在 `environment:` 中将数据**显式指向已挂载的 `/data`**：

```yaml
    environment:
      - SKILL_REGISTRY_AUTH_DB_PATH=/data/auth.db
      - SKILL_REGISTRY_DB_PATH=/data/tool_registry.db
      - SKILL_REGISTRY_USER_SKILL_PATH=/data/users
```
再将备份 `app-data/` 中的 `auth.db`、`tool_registry.db`、`users/` 放入**宿主 `/data` 的对应位置**
（即现有 `:/data` 挂载的宿主目录），重建容器。效果与上方一致，区别仅在于不新增 volume。

---

## 四、路线 B：升级到新版，迁入 Gitea 架构

老数据不会自动迁移，但**第 1 步的备份包正是迁移的输入**，导入新版即可。
两条路线共用同一个 `bh-backup-*.tar.gz`，因此第 1 步的备份在任一路线下都需要。

### 前提
- 新版以 **Gitea 模式**部署（已连接 Gitea），可正常登录。
- 持有第 1 步产出的 `bh-backup-*.tar.gz`。
- **无需**配置 `LEGACY_DATA_PATH`、也无需挂载任何 legacy 目录——新版迁移通过**页面上传**完成。

### 步骤
1. 打开新版 BH 并登录（确认为本人账号——迁移内容均归属该账号）。
2. **头像 →「旧版数据迁移」**（Gitea 模式下常驻）。
3. 将 `bh-backup-*.tar.gz` **拖入面板**（或点击选择）→ 系统自动解包、识别其中的 Skill 与资源。
4. 勾选条目（默认已选中"无冲突、未迁过"的项）→ 点击**「迁移所选」**。
5. 结果：**Skill** 推送至本人的 Gitea 个人空间；**资源（含凭据）** 写入新版 `resources.db`，归属本人。

### 可迁移与不可迁移的内容
| 类别 | 结果 |
|---|---|
| 用户私有 skill（`users/`） | ✅ 迁移 |
| 用户发布到共享 org 的 skill | ✅ 迁移（依据归属记录或 SHA256SUMS 自动与预置区分） |
| 配置的资源 + 凭据 | ✅ 迁移 |
| 预置 skill（官方提供的部分） | ⛔ 跳过（新版自带，不重复导入） |
| 安装/收藏记录、原始归属人 | ⛔ 不迁移（统一归属执行迁移的当前账号） |

> 迁移具备**幂等性**：重复执行不会覆盖新版中已存在的同名 skill（会标记"已存在同名"并默认不选）。
> 详细设计见 [`legacy-data-migration-and-generation.md`](./legacy-data-migration-and-generation.md)。

---

## 五、注意事项

- **顺序**：未备份即执行 `down`/`up`，`/app/data` 会被立即清除且无法恢复。
- **复制命令**：请使用 `cp -a` 而非 `cp -r`，以一并复制 `-wal`/`-shm`，否则可能丢失最后一批未落盘的写入。
- **权限**：旧容器多以 root 运行，恢复后目录属主一般无碍；若容器以非 root 用户运行且启动报权限错误，
  将目标目录 `chown` 为容器用户即可。
- **`SKILL_REGISTRY_DATA_DIR`**：为无效配置（应用始终不读取），保留或删除均可，但不能依赖它做持久化。
- **org skill 内容**：始终位于 `/data`（已挂载），路线 A 仅处理 `/app/data` 部分；若你的
  `SKILL_PATHS` 指向了未挂载的目录（见第 0 步），还需将该目录一并挂载。
