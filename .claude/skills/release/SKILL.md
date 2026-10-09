---
name: release
description: "Blade Hub 发版规则：两条分支（main + YYMM 维护分支），release 只是打在 main 上的里程碑 tag。用户提到发版、beta、正式版、LTS、维护分支、打 tag、创建 GitHub Release 时必须使用。"
---

# Blade Hub 发版

比 blade-agent 简单：**两条分支，没有 rc，没有 cherry-pick。**

## 规则

| | 分支 | tag | 说明 |
|---|---|---|---|
| 开发 | `main` | `vYYMM.0.0-beta.N` | 永远是最新 beta；所有功能和修复的 PR 都进这里，想打 beta 就打 |
| 里程碑 | 打在 `main` 上 | `vYYMM.0.0` | 不定期。就是一个 tag，与它指向的那个 beta 同一提交，标记「这个 beta 转正了」 |
| 维护 | `YYMM`（从里程碑 tag 切） | `vYYMM.0.N` | 维护两个月。修复从 `YYMM` 切 `fix/xxx`，PR 合回 `YYMM`，合完打 tag；之后开 PR 把 `YYMM` merge 回 `main`（它是 main 的祖先，普通 merge 即可） |

- 版本号 CalVer `YYMM.MINOR.PATCH`，一个 major 一条交付线。里程碑打完，`main` 上的下一个 beta 换下一个 major（`2612.0.0-beta.0`）。
- `beta.N` 序号全局递增、不复用、不覆盖。打之前 `git fetch origin --tags` 看真实最大号。
- 下一个里程碑出来，上一条维护分支到期。分支不删。
- 同一提交可以挂多个 tag（beta.N 与 vYYMM.0.0 常常是同一个 SHA）。每个 tag 都是一次独立 Release，`release-image.yml` 会重新构建镜像并把 tag 写进 `APP_VERSION`。
- 与 blade-agent 的 2612 线只要求 **最新 beta 对最新 beta** 能配合，不要求小版本号一致。

## 执行

`v*` tag 只能由 GitHub Release 创建，禁止手动 push tag。所有操作用本地 `gh`。

正式版和维护版发版前必须让用户明确确认完整 tag；「发下一个 beta」按真实最大号递增直接执行。

```bash
# beta（main）
gh release create vYYMM.0.0-beta.N --target <40位SHA> --title "vYYMM.0.0-beta.N（一句话主题）" --prerelease --generate-notes

# 里程碑：同一个 SHA 转正，之后建维护分支
gh release create vYYMM.0.0 --target <40位SHA> --title "vYYMM.0.0" --latest --notes-file <notes>
git branch YYMM vYYMM.0.0 && git push origin YYMM

# 维护版（修复已合入 YYMM 之后）
gh release create vYYMM.0.N --target YYMM --title "vYYMM.0.N" --notes-file <notes>
```

正式版 Release Notes 至少写：源码提交、与哪个 beta 相同、主要变更、数据库迁移与配置变化、配套的 bo / ba 版本、本版不包含什么。

发完盯 `gh run list --workflow release-image.yml`，失败不复用 tag，修好后发新号。

## 历史

- `2610`：`v2610.0.0` = `v2610.0.0-beta.13`（f7c8b48），2026-10-09 转正。原 beta.14 / beta.15 改号为 `v2612.0.0-beta.0` / `beta.1`（skill 多租户，不进 2610）。
- 更早的 `release/2608` 分支是旧命名，不再沿用。
