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


async def run_probe(engine: Engine, cfg: dict[str, Any], *, timeout: float = 60.0) -> ProbeResult:
    try:
        base = await engine.probe(cfg)
    except Exception as e:  # noqa: BLE001 — 网络 / 鉴权错误都要变成 probe_error
        return ProbeResult(ok=False, error=f"连接失败：{e}")
    if not base.ok:
        return base
    detail = dict(base.detail)
    ext_kb = ""
    try:
        ext_kb = await engine.create_kb(cfg, f"blade-probe-{uuid.uuid4().hex[:12]}", "Blade 探测用临时库，可删")
        res = await engine.ingest(
            cfg, {"external_kb_id": ext_kb, "chunk_mode": "section"},
            {"title": "probe.txt", "path": "probe.txt"}, _PROBE_TEXT.encode(),
        )
        if res.status == "failed":
            return ProbeResult(ok=False, version=base.version, detail=detail, error=f"上传失败：{res.error}")
        deadline = time.monotonic() + timeout
        status = res.status
        while status == "indexing":
            if time.monotonic() > deadline:
                return ProbeResult(ok=False, version=base.version, detail=detail, error=f"解析超过 {int(timeout)}s 未完成")
            await asyncio.sleep(2)
            st = await engine.doc_status(cfg, ext_kb, res.external_doc_id)
            status = st.status
            if status == "failed":
                return ProbeResult(ok=False, version=base.version, detail=detail, error=f"解析失败：{st.error}")
        hits = await engine.search(cfg, [ext_kb], _PROBE_QUERY, 5)
        if not any(_PROBE_QUERY in h.text for h in hits):
            return ProbeResult(ok=False, version=base.version, detail=detail, error="检索未命中探测文本")
        # 成功路径上删库也是探测的一部分：key 没有删权限的平台，库的生命周期走不完，不能算通过
        try:
            await engine.delete_kb(cfg, ext_kb)
        except Exception as e:  # noqa: BLE001
            return ProbeResult(ok=False, version=base.version, detail=detail, error=f"删除临时库失败（key 可能没有删除权限）：{e}")
        ext_kb = ""
        return ProbeResult(ok=True, version=base.version, detail=detail)
    except Exception as e:  # noqa: BLE001
        return ProbeResult(ok=False, version=base.version, detail=detail, error=f"探测失败：{e}")
    finally:
        if ext_kb:  # 失败路径：尽力删，删不掉只记日志
            try:
                await engine.delete_kb(cfg, ext_kb)
            except Exception as e:  # noqa: BLE001
                logger.warning("kb: 探测临时库 %s 删除失败：%s", ext_kb, e)
