"""WeKnora（Tencent/WeKnora ≥ 0.8.0）适配器。

平台配置（kb_platforms.config_json，扁平）：
- base_url          WeKnora 地址，如 http://wk:8080（bh 自己拼 /api/v1）
- api_key           X-API-Key；full_access，或 manage_kbs + ingest + retrieve 且库白名单留空
- embedding_model_id 建库必填；留空时 bh 用 GET /models 取第一个 Embedding 模型（这一步要 manage_models 或 full_access）
- summary_model_id  建库时带上的对话模型（可选）：WeKnora 界面把没配 LLM 的库当「尚未初始化」，点进去只弹设置不显示文档；
                    留空时取第一个 KnowledgeQA 模型（优先 is_default），拿不到就不带（检索不受影响，只是界面上要手配一次）
- timeout           单次请求超时秒数，默认 30

要点（见 docs/knowledge-base-external-engines.md §7）：
- 传文件 multipart，channel=api；平台按 MD5 去重返回 409 且 data 里带已存在的文档 → IngestResult 带回远端 id，由上层按幂等规则认领或判重
- parse_status：pending/processing → indexing；finalizing/completed → ready；failed/cancelled → failed；deleting → 当 failed
- hybrid-search 的 score 是 RRF 小数，只用来排序不当分数；无页码，start_at 当 position
- 删文档 / 删库在平台侧是**异步**的（先标 deleting 再由任务队列删）。删完立刻按同一内容重传会撞 MD5 去重、
  拿回那份正在删的 id（52 上实测）。所以 delete_doc 等到 404 再返回（有上限），ingest 遇到 409 且对方是
  deleting 就等一会再传
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

import httpx

from . import Capabilities, DocState, DocStatus, EngineHit, IngestResult, ProbeResult, register

logger = logging.getLogger(__name__)

_DELETE_WAIT_S = 20.0  # 等平台侧真的删掉的上限
_DUP_DELETING_RETRIES = 6  # 409 撞上正在删的文档：重试次数（每次 2s）

_STATE: dict[str, DocState] = {
    "pending": "indexing",
    "processing": "indexing",
    "finalizing": "ready",
    "completed": "ready",
    "failed": "failed",
    "cancelled": "failed",
    "deleting": "failed",
}

_VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?$")


def _vtuple(v: str) -> tuple[int, ...]:
    """(major, minor, patch, 是否正式版)：0.8.0-rc.1 < 0.8.0（SemVer 预发布版优先级更低），最低版本按正式版算。
    整串必须是 [v]x.y.z[-pre][+build]，别的形态（0.8.0rc1、dev-0.8.0-x）不认。"""
    m = _VERSION_RE.match((v or "").strip())
    if not m:
        return ()
    return (*(int(x) for x in m.groups()[:3]), 0 if m.group(4) else 1)


class WeKnoraError(RuntimeError):
    pass


class WeKnoraEngine:
    name = "weknora"
    caps = Capabilities(
        multi_kb_search=False,  # hybrid-search 虽有 knowledge_base_ids，但命中里不带 knowledge_base_id，归属不了库；逐库扇出
        doc_filter=True,  # knowledge_ids
        hit_page=False,
        download=True,
        per_user_key=True,  # 库级 X-API-Key 换一把就行，接口相同
        min_version="0.8.0",
        max_file_mb=50,
        supported_ext=frozenset({".pdf", ".docx", ".doc", ".txt", ".md", ".markdown", ".pptx", ".xlsx", ".csv", ".html"}),
    )

    # ------------------------------------------------------------ http
    def _client(self, cfg: dict[str, Any]) -> httpx.AsyncClient:
        base = str(cfg.get("base_url", "")).rstrip("/")
        if not base.endswith("/api/v1"):
            base += "/api/v1"
        return httpx.AsyncClient(
            base_url=base,
            headers={"X-API-Key": str(cfg.get("api_key", ""))},
            timeout=float(cfg.get("timeout") or 30),
        )

    @staticmethod
    def _data(r: httpx.Response, *, ok: tuple[int, ...] = (200, 201)) -> Any:
        if r.status_code not in ok:
            msg = ""
            try:
                msg = r.json().get("message") or r.json().get("error") or ""
            except ValueError:
                msg = r.text[:200]
            raise WeKnoraError(f"WeKnora {r.request.method} {r.request.url.path} → {r.status_code} {msg}".strip())
        try:
            body = r.json()
        except ValueError:  # 204 / 404 空 body
            return None
        return body.get("data") if isinstance(body, dict) and "data" in body else body

    # ------------------------------------------------------------ engine api
    async def probe(self, cfg: dict[str, Any]) -> ProbeResult:
        async with self._client(cfg) as c:
            r = await c.get("/system/capabilities")  # 任何 key 都能访问；404 = 版本太老
            if r.status_code == 401:
                return ProbeResult(ok=False, error="api_key 无效")
            if r.status_code == 404:
                return ProbeResult(ok=False, error=f"WeKnora 版本过低，最低 {self.caps.min_version}")
            caps = self._data(r)
            detail: dict[str, Any] = {"edition": (caps or {}).get("edition", "")}
            version = ""
            r = await c.get("/system/info")  # 受限 key 会 403，版本就拿不到，不当失败；别的错误照常算失败
            if r.status_code == 403:
                pass
            elif r.status_code != 200:
                return ProbeResult(ok=False, detail=detail, error=f"GET /system/info → {r.status_code}")
            else:
                info = self._data(r) or {}
                version = str(info.get("version", ""))
                detail["vector_store"] = info.get("vector_store_engine", "")
                if not _vtuple(version):
                    # 能拿到 /system/info 却没有可解析的版本号：不是认识的部署形态，不猜
                    return ProbeResult(ok=False, version=version, detail=detail, error=f"无法识别 WeKnora 版本号：{version!r}")
                if _vtuple(version) < _vtuple(self.caps.min_version):
                    return ProbeResult(ok=False, version=version, detail=detail, error=f"WeKnora {version} 过低，最低 {self.caps.min_version}")
            try:
                detail["embedding_model_id"] = await self._embedding_model(c, cfg)
            except WeKnoraError as e:
                return ProbeResult(ok=False, version=version, detail=detail, error=str(e))
            detail["summary_model_id"] = await self._summary_model(c, cfg)
        return ProbeResult(ok=True, version=version, detail=detail)

    async def _embedding_model(self, c: httpx.AsyncClient, cfg: dict[str, Any]) -> str:
        if cfg.get("embedding_model_id"):
            return str(cfg["embedding_model_id"])
        r = await c.get("/models")
        if r.status_code == 403:
            raise WeKnoraError("平台配置里没填 embedding_model_id，而当前 api_key 没有 manage_models 权限拿不到模型列表")
        models = self._data(r) or []
        for m in models:
            if str(m.get("type", "")).lower() == "embedding":
                return str(m["id"])
        raise WeKnoraError("WeKnora 里没有配置 Embedding 模型，建库会一直卡在 processing")

    async def _summary_model(self, c: httpx.AsyncClient, cfg: dict[str, Any]) -> str:
        """对话模型不是建库的硬条件，拿不到（受限 key / 平台没配）就返回空，不报错。"""
        if cfg.get("summary_model_id"):
            return str(cfg["summary_model_id"])
        r = await c.get("/models")
        if r.status_code != 200:
            return ""
        chat = [m for m in (self._data(r) or []) if str(m.get("type", "")) == "KnowledgeQA"]
        chat.sort(key=lambda m: not m.get("is_default"))
        return str(chat[0]["id"]) if chat else ""

    async def create_kb(self, cfg: dict[str, Any], name: str, description: str) -> str:
        async with self._client(cfg) as c:
            body = {
                "name": name,
                "description": description,
                "embedding_model_id": await self._embedding_model(c, cfg),
                "chunking_config": {"chunk_size": 512, "chunk_overlap": 64},
            }
            # 带上对话模型，不然 WeKnora 界面把库当「尚未初始化」，点进去只弹设置
            if summary := await self._summary_model(c, cfg):
                body["summary_model_id"] = summary
            data = self._data(await c.post("/knowledge-bases", json=body))
            return str(data["id"])

    async def find_kb(self, cfg: dict[str, Any], name: str) -> str | None:
        async with self._client(cfg) as c:
            rows = self._data(await c.get("/knowledge-bases")) or []
        for kb in rows:
            if kb.get("name") == name:
                return str(kb["id"])
        return None

    async def delete_kb(self, cfg: dict[str, Any], external_kb_id: str) -> None:
        async with self._client(cfg) as c:
            self._data(await c.delete(f"/knowledge-bases/{external_kb_id}"), ok=(200, 204, 404))
            # 删库也是异步的：等到 404 再返回，不然同名重建会按名反查认领到这个正在删的库
            deadline = asyncio.get_running_loop().time() + _DELETE_WAIT_S
            while asyncio.get_running_loop().time() < deadline:
                if (await c.get(f"/knowledge-bases/{external_kb_id}")).status_code == 404:
                    return
                await asyncio.sleep(1)
            raise WeKnoraError(f"WeKnora 知识库 {external_kb_id} 删除 {int(_DELETE_WAIT_S)}s 后仍存在，请稍后重试")

    async def ingest(self, cfg: dict[str, Any], kb: dict[str, Any], doc: dict[str, Any], data: bytes) -> IngestResult:
        if len(data) > self.caps.max_file_mb * 1024 * 1024:
            return IngestResult(status="failed", error=f"文件超过 WeKnora 上限 {self.caps.max_file_mb}MB")
        title = doc.get("title") or doc.get("path") or "untitled"
        async with self._client(cfg) as c:
            r = await c.post(
                f"/knowledge-bases/{kb['external_kb_id']}/knowledge/file",
                files={"file": (title, data)},
                data={"fileName": title, "channel": "api"},
            )
            for _ in range(_DUP_DELETING_RETRIES):
                if r.status_code != 409:
                    break
                existing = (r.json() or {}).get("data") or {}
                if existing.get("parse_status") != "deleting":
                    # 平台按 MD5 去重：data 里是已存在的那份。带回 id，认领还是判重由上层按幂等规则定
                    return IngestResult(status="indexing", external_doc_id=str(existing.get("id", "")), error="duplicate")
                # 撞上的是一份正在异步删除的（重建索引 / 换内容重传刚删过）：等它删完再传
                await asyncio.sleep(2)
                r = await c.post(
                    f"/knowledge-bases/{kb['external_kb_id']}/knowledge/file",
                    files={"file": (title, data)},
                    data={"fileName": title, "channel": "api"},
                )
            if r.status_code == 409:
                existing = (r.json() or {}).get("data") or {}
                return IngestResult(status="failed", error=f"平台侧同内容文档 {existing.get('id', '')} 仍在删除中，稍后重试")
            kd = self._data(r) or {}
        return IngestResult(status=_STATE.get(str(kd.get("parse_status", "pending")), "indexing"), external_doc_id=str(kd["id"]))

    async def doc_status(self, cfg: dict[str, Any], external_kb_id: str, external_doc_id: str) -> DocStatus:
        async with self._client(cfg) as c:
            r = await c.get(f"/knowledge/{external_doc_id}")
            if r.status_code == 404:
                return DocStatus(status="failed", error="平台侧文档已不存在")
            kd = self._data(r) or {}
        st = _STATE.get(str(kd.get("parse_status", "")), "indexing")
        return DocStatus(status=st, error=str(kd.get("error_message", "")) if st == "failed" else "")

    async def delete_doc(self, cfg: dict[str, Any], external_kb_id: str, external_doc_id: str) -> None:
        async with self._client(cfg) as c:
            self._data(await c.delete(f"/knowledge/{external_doc_id}"), ok=(200, 204, 404))
            # 平台侧异步删：等到真的没了再返回，不然紧接着的重传会撞 MD5 去重拿回这份的 id
            deadline = asyncio.get_running_loop().time() + _DELETE_WAIT_S
            while asyncio.get_running_loop().time() < deadline:
                if (await c.get(f"/knowledge/{external_doc_id}")).status_code == 404:
                    return
                await asyncio.sleep(1)
            # 确认不了已删就不能报成功：调用方会立刻重传同内容，正好撞上这份
            raise WeKnoraError(f"WeKnora 文档 {external_doc_id} 删除 {int(_DELETE_WAIT_S)}s 后仍存在，请稍后重试")

    async def search(
        self, cfg: dict[str, Any], external_kb_ids: list[str], query: str, top_k: int,
        external_doc_ids: list[str] | None = None,
    ) -> list[EngineHit]:
        if len(external_kb_ids) != 1:
            raise ValueError("weknora 引擎一次只搜一个库（multi_kb_search=False），多库由上层扇出")
        ext_kb = external_kb_ids[0]
        body: dict[str, Any] = {"query_text": query, "match_count": top_k}
        if external_doc_ids:
            body["knowledge_ids"] = external_doc_ids
        async with self._client(cfg) as c:
            rows = self._data(await c.post(f"/knowledge-bases/{ext_kb}/hybrid-search", json=body)) or []
        hits = []
        for i, row in enumerate(rows):
            hits.append(EngineHit(
                external_kb_id=ext_kb,
                external_doc_id=str(row.get("knowledge_id", "")),
                chunk_id=f"weknora:{row.get('knowledge_id', '')}:{row.get('chunk_index', i)}",
                text=str(row.get("content", "")),
                title=str(row.get("knowledge_title", "")),
                position=row.get("start_at"),
                raw_score=row.get("score"),
            ))
        return hits


register(WeKnoraEngine())
