"""外部引擎的公共小工具：从库行解析出 (engine, cfg)，以及外部检索的扇出 + 名次合并。"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from .engines import Engine, EngineHit, get_engine
from ..gitea.crypto import decrypt_pat
from .platform_config import load_config
from .store import Hit, KBStore

logger = logging.getLogger(__name__)


def resolve(store: KBStore, kb: dict[str, Any]) -> tuple[Engine, dict[str, Any]]:
    """库行 → (引擎, 调用配置)。local 的配置只有 store；外部的是平台配置（解密），库级 user_key 覆盖 api_key。"""
    name = kb.get("engine") or "local"
    engine = get_engine(name)
    if name == "local":
        return engine, {"store": store}
    platform = store.get_platform(int(kb["platform_id"])) if kb.get("platform_id") else None
    if not platform:
        raise RuntimeError(f"知识库 {kb.get('id')} 引用的平台已不存在")
    cfg = load_config(platform["config_json"])
    if kb.get("user_key"):  # 库级用户 key（加密存），第一版没有入口，留着
        cfg["api_key"] = decrypt_pat(kb["user_key"])
    return engine, cfg


def overfetch(top_k: int) -> int:
    """引擎不支持按文档过滤时多取一些再本地过滤（设计 §1）。"""
    return max(top_k * 4, 40)


async def search_external(
    store: KBStore, kbs: list[dict[str, Any]], query: str, top_k: int,
    *, doc_ids: list[int] | None = None, path_prefix: str = "",
) -> list[Hit]:
    """对一组外部库检索，返回按名次合并后的 Hit（score 是引擎原始分，只在同一引擎内有意义）。

    只认 bh 侧 status='ready' 且有远端 id 的文档：failed / source_missing 的远端内容可能还在平台上。
    """
    allowed = store.ready_external_docs([int(k["id"]) for k in kbs], doc_ids=doc_ids, path_prefix=path_prefix)
    kb_by_id = {int(k["id"]): k for k in kbs}
    # 两个独立部署的平台完全可能撞库 id / 文档 id（自增数字），映射和去重都要带上平台
    by_ext: dict[tuple[Any, str, str], dict[str, Any]] = {}  # (platform_id, external_kb_id, external_doc_id) → doc 行
    for d in allowed:
        by_ext[(kb_by_id[int(d["kb_id"])].get("platform_id"), d["external_kb_id"], d["external_doc_id"])] = d
    if not by_ext:
        return []
    per_kb: dict[int, list[str]] = {}
    for d in allowed:
        per_kb.setdefault(int(d["kb_id"]), []).append(d["external_doc_id"])

    # 按 (engine, platform, user_key) 分组：同一把 key 的库可以合并成一次请求（引擎支持多库时）
    groups: dict[tuple, list[dict[str, Any]]] = {}
    for kb_id in per_kb:
        kb = kb_by_id[kb_id]
        groups.setdefault((kb.get("engine"), kb.get("platform_id"), kb.get("user_key") or ""), []).append(kb)

    async def one(
        platform_id: Any, engine: Engine | None, cfg: dict[str, Any], ext_kb_ids: list[str], ext_doc_ids: list[str],
    ) -> tuple[Any, list[EngineHit]]:
        try:
            if engine is None:
                raise RuntimeError(cfg.get("error", "平台配置解析失败"))
            if engine.caps.doc_filter:
                return platform_id, await engine.search(cfg, ext_kb_ids, query, top_k, external_doc_ids=ext_doc_ids)
            return platform_id, await engine.search(cfg, ext_kb_ids, query, overfetch(top_k))
        except Exception as e:  # noqa: BLE001 — 一个平台挂了不该让整次检索 500
            logger.warning("kb: 外部检索失败 engine=%s kbs=%s: %s", getattr(engine, "name", "?"), ext_kb_ids, e)
            return platform_id, []

    calls = []
    for (_, platform_id, _), members in groups.items():
        try:
            engine, cfg = resolve(store, members[0])
        except Exception as e:  # noqa: BLE001 — 平台被删 / 密钥解不开：这一路记警告返回空，别拖累别的库
            engine, cfg = None, {"error": str(e)}  # type: ignore[assignment]
        if engine is not None and engine.caps.multi_kb_search:
            ids = [m["external_kb_id"] for m in members]
            docs = [x for m in members for x in per_kb[int(m["id"])]]
            calls.append(one(platform_id, engine, cfg, ids, docs))
        else:
            for m in members:
                calls.append(one(platform_id, engine, cfg, [m["external_kb_id"]], per_kb[int(m["id"])]))
    results = await asyncio.gather(*calls)

    # 名次合并：各路结果按各自名次轮流取（RRF 小数、余弦分之间没法比大小）
    merged: list[Hit] = []
    seen: set[tuple[Any, str]] = set()
    for rank in range(max((len(r) for _, r in results), default=0)):
        for platform_id, r in results:
            if rank >= len(r):
                continue
            h = r[rank]
            d = by_ext.get((platform_id, h.external_kb_id, h.external_doc_id))
            if d is None or (platform_id, h.chunk_id) in seen:
                continue  # 不在白名单（overfetch 回来的、或平台里的别的文档）
            seen.add((platform_id, h.chunk_id))
            meta: dict[str, Any] = {"engine": kb_by_id[int(d["kb_id"])].get("engine")}
            if h.page is not None:
                meta["page"] = h.page
            if h.position is not None:
                meta["position"] = h.position
            if h.heading:
                meta["heading"] = h.heading
            merged.append(Hit(
                chunk_id=h.chunk_id, kb_id=int(d["kb_id"]), kb_name=d["kb_name"], doc_id=int(d["id"]),
                title=d["title"], path=d["path"], text=h.text, meta=meta, score=float(h.raw_score or 0.0),
            ))
            if len(merged) >= top_k:
                return merged
    return merged
