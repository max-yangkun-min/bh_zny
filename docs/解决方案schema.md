# 解决方案 Schema

本文档定义"解决方案（Solution）"的文件结构与各文件字段。一个解决方案就是一个**目录包**，以顶层 `solution.yaml` 为清单，按约定布局组织角色、内嵌技能、部署文件与源码。

## 一、目录结构

```
<solution>/
├── README.md                           # ⓪ 解决方案说明文档（最外层，必需）
├── solution.yaml                       # ① 顶层清单（必需）
├── logo.svg                            # ⑧ 可选 logo（根目录单文件，见 §十二）
│   或 logo/                            #    或 logo/ 目录放多尺寸（512.png / 64.png / logo.svg…）
├── roles/                              # 角色
│   └── <role-id>/
│       ├── role.yaml                   # ② 角色元数据（必需）
│       ├── AGENTS.md.j2                # ③ 可选 Jinja2 模板
│       └── init/run.sh                 # ④ 可选初始化脚本
├── skills/                             # 内嵌技能
│   └── builtin/<skill-id>/SKILL.md     # ⑤ 带 frontmatter 的技能
├── deploy/                             # ⑥ 部署文件
│   ├── meta.yaml                       #    部署元数据（是否安装/探活方式）
│   └── docker-compose.yaml             #    编排定义
├── source_codes/                       # ⑦ 源码
│   └── ...                             #    解决方案配套源代码
└── .gitea/workflows/                   # ⑨ 可选 CI/CD 流水线（见 §十三）
    └── ci.yaml
```

> **一个解决方案 = 一个独立 Git 仓库。** 平台把每个 solution 存成一个带 `solution--`
> 前缀的 Gitea repo（上传即同步到 `main`）。因此它天然支持分支、提交历史、CI/CD
> ——把 `.gitea/workflows/` 放进包里即可让 push 触发流水线（详见 §十三）。

约定常量见 `skill_registry/solutions/parser.py`：

```python
SOLUTION_FILENAME = "solution.yaml"
ROLE_FILENAME     = "role.yaml"
SKILL_FILENAME    = "SKILL.md"
README_FILENAME   = "README.md"
ROLES_DIR         = "roles"
SKILLS_DIR        = "skills"
BUILTIN_DIR       = "builtin"
DEPLOY_DIR        = "deploy"
DEPLOY_META_FILE  = "meta.yaml"
SOURCE_CODES_DIR  = "source_codes"
```

## 二、`README.md` —— 最外层说明文档

位于解决方案根目录的最外层，是给人阅读的总说明，描述该解决方案的用途、角色、部署方式与源码结构。建议至少包含：

- 解决方案简介与适用场景
- 包含的角色（roles）及职责
- 部署方式（指向 `deploy/docker-compose.yaml`）
- 源码说明（指向 `source_codes/`）

示例：

```markdown
# 客服助手解决方案

一套面向客服场景的多角色协作方案。

## 角色
- dispatcher：分派来访问题
- answerer：基于 FAQ 作答

## 部署
见 `deploy/docker-compose.yaml`。

## 源码
见 `source_codes/`。
```

## 三、`solution.yaml` —— 顶层清单

| 字段 | 类型 | 默认 | 说明 |
|------|------|------|------|
| `name` | str | 用 id 兜底 | 显示名称 |
| `description` | str | `""` | 描述 |
| `version` | str | None | 版本号（**纯展示**，不做版本控制） |
| `manifest_version` | int | 3 | 清单版本（当前仅支持 3） |
| `layout_type` | str | `"default"` | 布局类型 |
| `initial_mode` | str | None | 初始模式 |
| `initial_message` | str | None | 初始消息 |
| `skill_tools_enabled` | bool | false | 是否启用 skill tools |
| `roles` | list[str] | `[]` | 角色 ID 列表（对应 `roles/` 子目录名） |
| `data` | dict | `{}` | 自定义数据 |

对应模型：`SolutionInfo` / `SolutionDetail`（`skill_registry/solutions/models.py`）。

示例：

```yaml
name: 客服助手解决方案
description: 一套面向客服场景的多角色协作方案
version: "1.0.0"
manifest_version: 3
layout_type: default
skill_tools_enabled: true
roles:
  - dispatcher
  - answerer
data: {}
```

## 四、`roles/<role-id>/role.yaml` —— 角色

| 字段 | 类型 | 说明 |
|------|------|------|
| `name` | str | 角色显示名（缺省用目录名） |
| `description` | str | 角色描述 |
| `layout_type` | str | 布局类型 |
| `initial_mode` | str | 初始模式 |
| `initial_message` | str | 初始消息 |
| `local_skills` | list[str] | 本地技能 ID |
| `imported_skills` | list[str] | 导入技能 ID |

对应模型：`SolutionRoleInfo`（`skill_registry/solutions/models.py`）。

附带文件：
- `AGENTS.md.j2`：可选 Jinja2 模板。
- `init/run.sh`：可选初始化脚本。

## 五、`skills/builtin/<skill-id>/SKILL.md` —— 内嵌技能

带 frontmatter 的 Markdown，解析为 `SolutionBuiltinSkill`：

| 字段 | 类型 | 说明 |
|------|------|------|
| `id` | str | 技能 ID（目录名） |
| `name` | str | 名称 |
| `description` | str | 描述 |
| `summary` | str \| None | 概要 |
| `content` | str | 去掉 frontmatter 后的正文 |

## 六、`deploy/` —— 部署文件

存放解决方案的部署/编排定义，包含两个核心文件：`meta.yaml`（部署元数据）与 `docker-compose.yaml`（编排定义）。

```
deploy/
├── meta.yaml            # 部署元数据：是否真正安装 + 探活方式
└── docker-compose.yaml  # 服务编排
```

### 6.1 `meta.yaml` —— 部署元数据

描述这份解决方案是否需要真正安装部署，以及部署后如何探活。

| 字段 | 类型 | 默认 | 说明 |
|------|------|------|------|
| `install_required` | bool | false | **是否需要真正安装**。`true` 才会执行 `docker-compose.yaml` 起服务；`false` 表示纯逻辑/技能方案，无需起容器 |
| `compose_file` | str | `docker-compose.yaml` | 编排文件相对路径 |
| `service_url` | str | None | **服务地址**。部署后对外访问的入口地址（如 `http://localhost:8080`），供前端/调用方使用 |
| `health_check` | object | None | **探活方式**，见下表 |

> `service_url` 可用 `${VAR}` 引用环境变量（如 `http://${HOST}:${PORT}`），由部署时解析。

`health_check` 字段：

| 字段 | 类型 | 说明 |
|------|------|------|
| `type` | enum | 探活类型：`http` / `tcp` / `command` |
| `target` | str | 探活目标。`http`→URL；`tcp`→`host:port`；`command`→要执行的命令 |
| `expected_status` | int | 仅 `http`：期望状态码（默认 200） |
| `interval_seconds` | int | 探活间隔（默认 10） |
| `timeout_seconds` | int | 单次超时（默认 5） |
| `retries` | int | 判定失败前的重试次数（默认 3） |
| `start_period_seconds` | int | 启动宽限期，期间失败不计数（默认 30） |

示例 `deploy/meta.yaml`：

```yaml
# 是否需要真正安装（起容器）
install_required: true
compose_file: docker-compose.yaml

# 服务地址（对外访问入口）
service_url: http://localhost:8080

# 探活方式
health_check:
  type: http
  target: http://localhost:8080/healthz
  expected_status: 200
  interval_seconds: 10
  timeout_seconds: 5
  retries: 3
  start_period_seconds: 30
```

不需要安装的方案：

```yaml
install_required: false
```

### 6.2 `docker-compose.yaml` —— 服务编排

- 定义运行该解决方案所需的服务、镜像、端口、卷与环境变量。
- 仅当 `meta.yaml` 中 `install_required: true` 时才会被真正部署。
- 可附带 `.env.example`、`Dockerfile`、`config/` 等部署相关文件。

示例 `deploy/docker-compose.yaml`：

```yaml
services:
  app:
    image: my-org/my-solution:latest
    ports:
      - "8080:8080"
    environment:
      - APP_ENV=production
    volumes:
      - ./data:/app/data
```

## 七、`source_codes/` —— 源码

存放解决方案配套的源代码，结构由具体项目决定。

```
source_codes/
├── README.md
├── src/
└── ...
```

- 用于发布与归档解决方案的完整源码。
- 与 `deploy/` 配合：`deploy/` 描述如何运行，`source_codes/` 提供被运行的代码。

## 八、完整示例

```
my-solution/
├── README.md
├── solution.yaml
├── roles/
│   ├── dispatcher/
│   │   ├── role.yaml
│   │   └── AGENTS.md.j2
│   └── answerer/
│       └── role.yaml
├── skills/
│   └── builtin/
│       └── faq-lookup/
│           └── SKILL.md
├── deploy/
│   ├── meta.yaml
│   ├── docker-compose.yaml
│   └── .env.example
└── source_codes/
    ├── README.md
    └── src/
```

## 九、展示与生命周期

解决方案在平台上有三个展示阶段：**上线前 → 上线后 → 用户安装**。各阶段展示什么、能做什么，主要由 `deploy/meta.yaml` 的 `install_required`、`service_url`、`health_check` 驱动。

### 9.1 上线前（草稿 / 待部署）

解决方案已上传但尚未部署上线，仅作者/管理员可见。

- **展示内容**：`README.md` 渲染、`solution.yaml` 概要（名称、描述、版本、角色列表、内嵌技能数）。
- **状态标识**：`未上线 / Draft`。
- **可执行操作**：编辑、预览、**上线**（触发部署）。
- 若 `install_required: true`，上线时按 `deploy/docker-compose.yaml` 起服务，并用 `health_check` 探活，全部通过才转为"上线后"。
- 若 `install_required: false`，无需起容器，校验通过即可直接上线。

### 9.2 上线后（已发布 / 运行中）

解决方案已发布，对用户可见、可安装。

- **展示内容**：在上线前内容基础上，额外展示运行状态与服务地址。
- **状态标识**：由 `health_check` 实时决定 —— `运行中 ✅ / 异常 ❌ / 启动中 ⏳`（`start_period_seconds` 宽限期内显示"启动中"）。
- **服务地址**：展示 `service_url`，作为"打开服务"入口。
- **可执行操作**：用户**安装 / 打开**；作者可下线、更新（重新上传即替换）。

### 9.3 用户安装（直接链接过去）

用户点击"安装/使用"后的行为，取决于 `install_required`：

| `install_required` | 安装行为 | 入口 |
|--------------------|----------|------|
| `false` | 把方案里的角色 / 技能装入用户工作区（无外部服务） | 安装完成后进入工作区 |
| `true` | **直接链接过去**：跳转到已部署服务的 `service_url` | 打开 `service_url`（探活通过才可点；异常则置灰并提示） |

- "直接链接过去" = 用 `service_url` 作为外链直达，已部署的服务由所有用户共享，用户无需自己再部署。
- 跳转前以 `health_check` 结果做兜底：`运行中` 才允许跳转；`异常/启动中` 时按钮置灰并提示当前状态。

### 9.4 状态流转

```
上传 ──► 上线前(Draft) ──上线──► 部署 + 探活
                                   │
                    ┌──────────────┴──────────────┐
              探活通过                          探活失败
                    │                              │
              上线后(运行中) ◄──恢复──┐        异常(回滚/重试)
                    │                  └────────────┘
       ┌────────────┴────────────┐
 install_required=false   install_required=true
       │                          │
   装入工作区              直接链接到 service_url
```

## 十、页面样式设计

以下为各页面的具体布局（线框示意）。

### 10.1 解决方案列表页（卡片网格）

顶部为筛选/搜索，下方按 org 分组的卡片网格。每张卡片右上角是状态徽标。

```
┌──────────────────────────────────────────────────────────────┐
│  解决方案                          [🔍 搜索…]  [组织▾] [状态▾]  │
├──────────────────────────────────────────────────────────────┤
│                                                                │
│  ┌─────────────────────┐  ┌─────────────────────┐             │
│  │ 客服助手        ●运行中│  │ 数据分析        ○未上线│            │
│  │ ──────────────────  │  │ ──────────────────  │             │
│  │ 多角色协作的客服方案  │  │ 一键生成分析报告     │             │
│  │ 👤2 角色  🧩3 技能    │  │ 👤1 角色  🧩5 技能    │            │
│  │ v1.0.0   org: blade  │  │ v0.2.0   org: blade  │            │
│  │           [打开 ↗]   │  │          [查看]      │             │
│  └─────────────────────┘  └─────────────────────┘             │
│                                                                │
│  ┌─────────────────────┐  ┌─────────────────────┐             │
│  │ 翻译工作流      ●异常 │  │ 知识问答        ⏳启动中│            │
│  │ ...                  │  │ ...                  │             │
│  └─────────────────────┘  └─────────────────────┘             │
└──────────────────────────────────────────────────────────────┘
```

状态徽标：`○未上线`(灰) · `⏳启动中`(黄) · `●运行中`(绿) · `●异常`(红)。

### 10.2 详情页 · 上线前（Draft）

左侧 `README.md` 渲染，右侧元信息侧栏 + 主操作按钮。

```
┌──────────────────────────────────────────────────────────────┐
│ ← 返回    客服助手  ○未上线                  [编辑] [预览] [上线]│
├───────────────────────────────────┬──────────────────────────┤
│  # 客服助手解决方案                 │  概要                      │
│                                   │  ──────────────────────   │
│  一套面向客服场景的多角色协作方案。  │  版本    v1.0.0           │
│                                   │  组织    blade            │
│  ## 角色                          │  角色    2                │
│  - dispatcher：分派来访问题         │  内嵌技能 3               │
│  - answerer：基于 FAQ 作答          │  部署    需安装 (compose) │
│                                   │  服务地址 —（未上线）       │
│  ## 部署                          │                           │
│  见 deploy/docker-compose.yaml     │  角色列表                  │
│                                   │  ▸ dispatcher             │
│  ## 源码                          │  ▸ answerer               │
│  见 source_codes/                  │                           │
│                                   │  内嵌技能                  │
│  〔README.md 渲染区〕              │  ▸ faq-lookup             │
└───────────────────────────────────┴──────────────────────────┘
```

主按钮 **[上线]**：`install_required:true` 时弹出部署确认 → 进度（拉起 compose + 探活）；成功后页面切换到 10.3。

### 10.3 详情页 · 上线后（运行中）

顶部出现运行状态条与服务地址，主按钮变为面向用户的 **[打开服务 ↗] / [安装]**。

```
┌──────────────────────────────────────────────────────────────┐
│ ← 返回    客服助手  ●运行中             [安装] [打开服务 ↗] [⋯] │
├──────────────────────────────────────────────────────────────┤
│  ● 运行中   服务地址 http://localhost:8080  [复制]  探活 200 ✓  │
│             最近探活 2s 前 · 间隔 10s                           │
├───────────────────────────────────┬──────────────────────────┤
│  〔README.md 渲染区〕              │  概要                      │
│                                   │  版本    v1.0.0           │
│                                   │  部署    运行中            │
│                                   │  服务地址 :8080 ↗          │
│                                   │  健康检查 http /healthz    │
│                                   │  ──────────────────────   │
│                                   │  角色 / 技能 …             │
└───────────────────────────────────┴──────────────────────────┘
```

`⋯` 菜单（作者）：更新（重新上传替换）、下线、查看部署日志。

### 10.4 用户安装 / 打开（直接链接过去）

按 `install_required` 分两种交互：

**A. `install_required:false` —— 装入工作区**

```
┌───────────────────────────────┐
│  安装「客服助手」到工作区        │
│  ─────────────────────────    │
│  将导入：                      │
│   ✓ 2 个角色                  │
│   ✓ 3 个内嵌技能              │
│  目标工作区：[我的工作区 ▾]    │
│                               │
│         [取消]   [确认安装]    │
└───────────────────────────────┘
        → 完成后跳转工作区
```

**B. `install_required:true` —— 直接链接到 `service_url`**

```
┌───────────────────────────────┐
│  打开「客服助手」               │
│  ─────────────────────────    │
│  ● 运行中 · http://localhost:8080
│  该服务已部署，将在新标签页打开。│
│                               │
│            [打开服务 ↗]        │
└───────────────────────────────┘

探活异常时：
┌───────────────────────────────┐
│  ● 异常 · 暂时无法打开          │
│  服务探活失败，请稍后重试。      │
│            [打开服务 ↗]（置灰） │
└───────────────────────────────┘
```

- 「打开服务 ↗」= 用 `service_url` 新标签页直达；仅 `运行中` 可点，`异常/启动中` 置灰并提示状态。

### 10.5 状态 → 样式映射

| 状态 | 徽标 | 主色 | 列表卡按钮 | 详情主按钮 |
|------|------|------|-----------|-----------|
| 未上线 Draft | `○` | 灰 #9CA3AF | 查看 | 上线 |
| 启动中 | `⏳` | 黄 #F59E0B | 查看 | 部署中…（loading） |
| 运行中 | `●` | 绿 #22C55E | 打开 ↗ | 安装 / 打开服务 ↗ |
| 异常 | `●` | 红 #EF4444 | 打开（置灰） | 打开服务 ↗（置灰）+ 重试 |

## 十一、约束与说明

- **无版本控制**：上传即替换 main 分支，`solution.yaml` 的 `version` 字段纯展示用。
- **路径安全**：所有 ID 校验 `^[A-Za-z0-9][\w.-]*$`，防止路径遍历。
- **大小限制**：单个 `SKILL.md` ≤ 1 MB；builtin 正文合计 ≤ 4 MB；解决方案上传 ≤ 100 MB；文件数 ≤ 1000。
- **模式无感切换**：本地模式与 Gitea 模式的 API shape 一致，前端可无感切换。

## 十二、logo（图标）

解决方案可带自己的 logo，用于列表卡片与详情页头部展示。三种给法，**按优先级**识别：

1. **`solution.yaml` 显式字段**（最高优先级）：
   ```yaml
   logo: logo.svg          # 仓库内相对路径，可指向根文件或 logo/ 下任一文件
   ```
2. **根目录单文件**（无字段时自动识别，按序）：`logo.svg` → `logo.png` → `logo.webp` → `logo.jpg` → `logo.jpeg`。
3. **`logo/` 目录放多尺寸**：约定放不同尺寸/格式，自动挑代表（优先 `logo/*.svg`，否则按名排序第一个图片）：
   ```
   logo/
   ├── logo.svg     # 矢量，首选
   ├── 512.png      # 大图
   ├── 64.png       # 中图
   └── 16.png       # favicon 尺寸
   ```

**接口**：`GET /api/solutions/{org}/{name}/logo` 直接出图（带正确 `Content-Type` + 缓存头）；
列表 / 详情响应里的 `logo_path` 字段非空即表示有 logo，前端用上面的接口取图，没有则回退到默认色块图标。

- 支持格式：`svg / png / webp / jpg / jpeg`。
- 路径同样过 `^[A-Za-z0-9][\w.-]*$` 安全校验；上传时随 zip 一起带上即可。

## 十三、CI/CD（解决方案即代码仓库）

每个解决方案就是一个独立 Git 仓库（Gitea 上的 `solution--<name>`），因此可以像普通项目
一样挂流水线：把 **Gitea Actions** 工作流放进 `.gitea/workflows/`，push 到 `main` 即触发。
平台对这些文件**不解析、不拦截**，原样随包存入仓库。

典型职责：

- **CI**：校验 `solution.yaml` / `deploy/*.yaml` 合法、lint、跑 `source_codes/` 的测试。
- **CD**：构建 `source_codes/` 的镜像并推到镜像仓库，供 `deploy/docker-compose.yaml` 引用；
  （进阶）push 后回调平台触发重新上线。

示例 `.gitea/workflows/ci.yaml`：

```yaml
name: solution-ci
on:
  push:
    branches: [main]

jobs:
  validate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: 校验清单与编排
        run: |
          python -c "import yaml,sys; yaml.safe_load(open('solution.yaml')); print('solution.yaml ok')"
          test -f deploy/docker-compose.yaml && \
            python -c "import yaml; yaml.safe_load(open('deploy/docker-compose.yaml')); print('compose ok')" || true

  build-and-push:
    needs: validate
    runs-on: ubuntu-latest
    if: hashFiles('source_codes/**/Dockerfile') != ''
    steps:
      - uses: actions/checkout@v4
      - name: 构建并推送镜像
        run: |
          IMAGE="${REGISTRY:-registry.local}/${GITHUB_REPOSITORY}:${GITHUB_SHA::8}"
          docker build -t "$IMAGE" source_codes
          docker push "$IMAGE"
        env:
          REGISTRY: ${{ secrets.REGISTRY }}
```

> 约定层到此为止：**流水线由各解决方案自带**，是否真正运行取决于 Gitea Actions runner
> 是否就位（runner / 镜像仓库属于平台基础设施，单独搭建，不在本 schema 范围）。
> `deploy/` 与 `source_codes/` 的分工正是为 CI/CD 设计：`source_codes/` 提供被构建的代码，
> `deploy/` 描述如何运行构建产物。
