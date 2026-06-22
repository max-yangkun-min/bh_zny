# 解决方案 UI 原型

可交互的静态原型，演示 [`解决方案schema.md`](../解决方案schema.md) 第九/十节的展示与生命周期设计。

## 打开方式

直接双击 `index.html`，或：

```bash
python3 -m http.server -d docs/solution-ui 5180
# 浏览器打开 http://localhost:5180
```

## 覆盖的页面 / 状态

| 页面 | 说明 |
|------|------|
| 列表页 | 卡片网格 + 状态徽标（未上线/启动中/运行中/异常） |
| 详情·上线前 | README 渲染 + 元信息侧栏，主按钮「上线」→ 部署 + 探活进度 |
| 详情·上线后 | 顶部运行状态条 + 服务地址 + 探活信息 |
| 用户安装（免部署） | `install_required:false` → 角色/技能装入工作区弹窗 |
| 用户打开（直链） | `install_required:true` → 直接链接 `service_url`（异常态置灰） |

## 数据来源

页面数据由 `index.html` 内的 `SOLUTIONS` 数组驱动，字段对应 schema：
`solution.yaml`（name/description/version/roles/skills）+ `deploy/meta.yaml`（install_required / service_url / health_check）。

纯静态、零依赖，仅作设计交付与评审用，非生产代码。
