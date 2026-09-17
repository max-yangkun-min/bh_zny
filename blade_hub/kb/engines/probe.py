"""平台探测：一次跑通「版本 → 建临时库 → 传文本 → 等 ready → 检索命中 → 删库」。

引擎自己的 ``probe`` 只负责版本 / 权限这类静态检查；真正的全链路在这里，所有引擎共用。
临时库一旦建成就记下 id，之后不管哪步失败都在 finally 里尽力删掉。
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Any

from . import Engine, ProbeResult

logger = logging.getLogger(__name__)

_PROBE_TEXT = "Blade 知识库连通性探测。这句话里有一个不太常见的词：琥珀色鲸落。"
_PROBE_QUERY = "琥珀色鲸落"


_CLEANUP_TIMEOUT = 15.0


async def run_probe(engine: Engine, cfg: dict[str, Any], *, timeout: float = 60.0, budget: float | None = None) -> ProbeResult:
    """整个探测有总预算 budget（默认 timeout + 30s；timeout 是等解析的上限）：平台挂住不能让管理员的请求和临时库
    一起挂住。临时库的清理单独限时。"""
    budget = timeout + 30 if budget is None else budget
    state: dict[str, Any] = {"ext_kb": "", "name": "", "version": "", "detail": {}}
    try:
        return await asyncio.wait_for(_probe_steps(engine, cfg, timeout, state), timeout=budget)
    except asyncio.TimeoutError:
        return ProbeResult(ok=False, version=state["version"], detail=state["detail"], error=f"探测超过 {int(budget)}s 未完成，平台无响应")
    except Exception as e:  # noqa: BLE001
        return ProbeResult(ok=False, version=state["version"], detail=state["detail"], error=f"探测失败：{e}")
    finally:
        await _cleanup(engine, cfg, state)


async def _cleanup(engine: Engine, cfg: dict[str, Any], state: dict[str, Any]) -> None:
    """失败路径：尽力删临时库，限时，删不掉只记日志。create_kb 丢了响应（或被总预算取消）时 ext_kb 是空的，
    这时按生成的名字反查一次——远端可能已经建好了。"""
    ext_kb = state["ext_kb"]
    try:
        if not ext_kb and state["name"]:
            ext_kb = await asyncio.wait_for(engine.find_kb(cfg, state["name"]), timeout=_CLEANUP_TIMEOUT) or ""
        if ext_kb:
            await asyncio.wait_for(engine.delete_kb(cfg, ext_kb), timeout=_CLEANUP_TIMEOUT)
    except Exception as e:  # noqa: BLE001
        logger.warning("kb: 探测临时库 %s 清理失败：%s", ext_kb or state["name"], e)


async def _probe_steps(engine: Engine, cfg: dict[str, Any], timeout: float, state: dict[str, Any]) -> ProbeResult:
    try:
        base = await engine.probe(cfg)
    except Exception as e:  # noqa: BLE001 — 网络 / 鉴权错误都要变成 probe_error
        return ProbeResult(ok=False, error=f"连接失败：{e}")
    if not base.ok:
        return base
    detail = state["detail"] = dict(base.detail)
    state["version"] = base.version
    fail = lambda msg: ProbeResult(ok=False, version=base.version, detail=detail, error=msg)  # noqa: E731
    state["name"] = f"blade-probe-{uuid.uuid4().hex[:12]}"
    state["ext_kb"] = ext_kb = await engine.create_kb(cfg, state["name"], "Blade 探测用临时库，可删")
    res = await engine.ingest(
        cfg, {"external_kb_id": ext_kb, "chunk_mode": "section"},
        {"title": "probe.txt", "path": "probe.txt"}, _PROBE_TEXT.encode(),
    )
    if res.status == "failed":
        return fail(f"上传失败：{res.error}")
    deadline = time.monotonic() + timeout
    status = res.status
    while status == "indexing":
        if time.monotonic() > deadline:
            return fail(f"解析超过 {int(timeout)}s 未完成")
        await asyncio.sleep(2)
        st = await engine.doc_status(cfg, ext_kb, res.external_doc_id)
        status = st.status
        if status == "failed":
            return fail(f"解析失败：{st.error}")
    hits = await engine.search(cfg, [ext_kb], _PROBE_QUERY, 5)
    if not any(_PROBE_QUERY in h.text for h in hits):
        return fail("检索未命中探测文本")
    # 成功路径上删库也是探测的一部分：key 没有删权限的平台，库的生命周期走不完，不能算通过
    try:
        await engine.delete_kb(cfg, ext_kb)
    except Exception as e:  # noqa: BLE001
        return fail(f"删除临时库失败（key 可能没有删除权限）：{e}")
    state["ext_kb"] = state["name"] = ""
    return ProbeResult(ok=True, version=base.version, detail=detail)
