#!/usr/bin/env python3
"""抢救 V1（重构前 ≤0.2.x）盒子上的 resource 配置——趁老服务还活着。

背景（见 docs/legacy-data-migration-and-generation.md）:
  V1 把 resource 存在容器内 /app/data/tool_registry.db，**没挂宿主盘**，容器一重建
  就焚毁，且没有 skill 那种宿主文件 + SHA256SUMS 的事后打捞手段。唯一时机是"服务
  还活着"时把它捞出来。

为什么走 HTTP 而不是 docker cp:
  v0.2.x 的 GET /api/resources、/api/resources/{id} 是 optional_user_id——**免鉴权可读**；
  且 resource_to_response 把 secrets **明文 merge 进 config** 才返回（注释原话
  "frontend handles masking display"）。所以一条免鉴权 GET 就能连密码/apikey 一起拉出来，
  不用进容器、可远程、可批量。

  ⚠️ 这本身是 V1 的未授权敏感信息泄露——抢救完这些盒子应尽快下线/隔离。

用法:
  python rescue_v1_resources.py http://192.168.130.12:8010 [http://其他盒子:8010 ...]
  python rescue_v1_resources.py --targets boxes.txt        # 每行一个 base url
  # 可选:对种子做差集，标出"用户自配"（种子来自该盒子的 resources.json）
  python rescue_v1_resources.py http://box:8010 --seed /path/to/resources.json

输出:
  v1-rescue/<host>-<port>-<UTCstamp>.json   每盒一份完整 dump
  终端打印汇总表（总数 / 含 secret / 用户自配）
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

TIMEOUT = 15


def _get_json(url: str):
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _has_secret(cfg: dict, seed_secret_keys: set[str]) -> bool:
    """粗判:config 里有非空、且像凭据的字段。仅用于汇总提示，不影响 dump。"""
    hints = ("key", "token", "secret", "password", "pwd", "apikey", "api_key")
    for k, v in (cfg or {}).items():
        kl = k.lower()
        if v and (any(h in kl for h in hints) or k in seed_secret_keys):
            return True
    return False


def _load_seed_names(seed_path: str | None) -> set[str]:
    """从 resources.json 种子读 name 集合，用于差集判定"用户自配"。"""
    if not seed_path:
        return set()
    try:
        data = json.loads(Path(seed_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"  [warn] 读种子失败 {seed_path}: {exc}", file=sys.stderr)
        return set()
    names = set()
    for item in data if isinstance(data, list) else []:
        n = item.get("name")
        if n:
            names.add(n)
    return names


def _fetch_all_resources(base: str) -> list:
    """分页拉全 /api/resources（默认 limit=200），翻完所有页再返回。

    端点分页,单次只回第一页;超过一页的资源必须翻页才能全拿到（Codex P2 r7）。
    兼容 {items,total} / {resources} / 裸数组三种形态。
    """
    out: list = []
    off, lim, total = 0, 200, None
    while True:
        d = _get_json(f"{base}/api/resources?limit={lim}&offset={off}")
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
            break
        off += len(it)
        if off > 1_000_000:  # 安全上限,防异常分页死循环
            break
    return out


def rescue_box(base_url: str, seed_names: set[str], out_dir: Path) -> dict:
    base = base_url.rstrip("/")
    parsed = urlparse(base)
    tag = f"{parsed.hostname}-{parsed.port or 80}"
    result = {"base_url": base, "ok": False, "resources": [], "error": None}

    try:
        items = _fetch_all_resources(base)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError) as exc:
        result["error"] = f"列表拉取失败: {exc}"
        print(f"[{tag}] ✗ {result['error']}")
        return result

    ids = [it.get("id") for it in items if isinstance(it, dict) and it.get("id") is not None]

    full = []
    for rid in ids:
        try:
            # detail 接口必经 resource_to_response → secret 明文 merge 进 config
            detail = _get_json(f"{base}/api/resources/{rid}")
            full.append(detail)
        except Exception as exc:  # noqa: BLE001 — 单条失败不该中断整盒
            full.append({"id": rid, "_fetch_error": str(exc)})

    # 标注 user_configured（差集）+ secret 提示
    seed_secret_keys: set[str] = set()
    for r in full:
        cfg = r.get("config") if isinstance(r, dict) else None
        r["_user_configured"] = (
            (r.get("name") not in seed_names) if seed_names else None
        )
        r["_likely_has_secret"] = _has_secret(cfg or {}, seed_secret_keys)

    result["ok"] = True
    result["resources"] = full

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"{tag}-{stamp}.json"
    out_file.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    result["_out_file"] = str(out_file)

    n = len(full)
    nsec = sum(1 for r in full if r.get("_likely_has_secret"))
    nuser = sum(1 for r in full if r.get("_user_configured")) if seed_names else None
    extra = f"，用户自配 {nuser}" if nuser is not None else "（未给种子，未做差集）"
    print(f"[{tag}] ✓ 共 {n} 条，含凭据 {nsec}{extra}  -> {out_file}")
    return result


def main():
    ap = argparse.ArgumentParser(description="抢救 V1 盒子 resource 配置（HTTP 免鉴权）")
    ap.add_argument("targets", nargs="*", help="盒子 base url，如 http://192.168.130.12:8010")
    ap.add_argument("--targets", dest="targets_file", help="文件，每行一个 base url")
    ap.add_argument("--seed", help="该盒子的 resources.json 路径，用于差集标注用户自配")
    ap.add_argument("--out", default="v1-rescue", help="输出目录（默认 ./v1-rescue）")
    args = ap.parse_args()

    targets = list(args.targets)
    if args.targets_file:
        targets += [
            ln.strip()
            for ln in Path(args.targets_file).read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        ]
    if not targets:
        ap.error("至少给一个盒子 base url（或 --targets 文件）")

    seed_names = _load_seed_names(args.seed)
    if seed_names:
        print(f"种子 resources.json: {len(seed_names)} 条已知 → 用于差集\n")

    out_dir = Path(args.out)
    summary = [rescue_box(t, seed_names, out_dir) for t in targets]

    ok = sum(1 for s in summary if s["ok"])
    print(f"\n完成: {ok}/{len(summary)} 盒成功，输出在 {out_dir.resolve()}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
