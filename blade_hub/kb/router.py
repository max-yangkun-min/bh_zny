"""/api/kb —— 契约见 docs/knowledge-base-design.md §3。"""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import asynccontextmanager
import logging
import time
import uuid
from pathlib import Path, PurePosixPath
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.responses import FileResponse

from ..auth import bo_authz
from ..auth.deps import optional_user_id_strict_token, require_admin, require_write_access
from ..config import settings
from ..endpoints import public_service_url

from .bos_source import BosFiles, BosSourceError, BosStat
from .engines import engine_names, get_engine
from .engines.probe import run_probe
from .external import resolve as _resolve
from .external import search_external
from .parse import SUPPORTED_EXT
from .platform_config import dump_config, identity_keys, load_config, masked_config, merge_config
from .pipeline import get_indexer, get_store
from .schemas import (
    ChunkOut,
    CollectionCreate,
    CollectionDetail,
    CollectionOut,
    CollectionUpdate,
    DocumentOut,
    EngineOut,
    FromBosError,
    FromBosIn,
    FromBosOut,
    HitOut,
    PlatformCreate,
    PlatformOut,
    PlatformPublicOut,
    PlatformUpdate,
    RefreshAllOut,
    RefreshOut,
    RejectIn,
    SearchIn,
    SearchOut,
)
from .store import Hit, PlatformChanged, RemoteRollingBack
from .store import _now as _store_now

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/kb", tags=["kb"])

_MAX_UPLOAD_BYTES = 50 * 1024 * 1024
# 单文件上限挡不住"很多个各自合规的文件"：一个 multipart 请求可以塞任意多个 50MB 文件，
# 整批在 kick indexer 之前就全落到 kb_files_dir 了，足以撑爆数据卷（连带打挂库和服务）。
# 所以再加一层整批的件数 + 总字节上限。
_MAX_UPLOAD_FILES = 50
_MAX_UPLOAD_BATCH_BYTES = 200 * 1024 * 1024


def _local_name(name: str) -> str:
    """源文件在 kb_files_dir 里的落盘名：不透明 uuid + 有界后缀。原文件名只进数据库的 title/path，
    不拼进路径——接近 255 字节的合法文件名加上 uuid 前缀会 ENAMETOOLONG。"""
    suffix = PurePosixPath(name).suffix.lower()[:16]
    return f"{uuid.uuid4().hex}{suffix}"


# 同一 (kb, 网盘路径) 的导入和刷新在进程内串行：两次重叠的写不管谁先到，后一次都会重新 stat /
# 重读行看最新状态，不会出现旧字节盖新的、或「同秒不同大小」这类版本条件分不出先后的情况。
# ponytail: 进程内锁；bh 拆多实例时要换成库级锁。
_bos_locks: dict[tuple[int, str], tuple[asyncio.Lock, int]] = {}  # key → (lock, 持有+等待人数)


@asynccontextmanager
async def _bos_lock(kb_id: int, path: str):
    """按 (kb_id, path) 串行；最后一个用完就把条目删掉——key 里有用户给的路径，不能常驻积累。"""
    key = (kb_id, path)
    lock, n = _bos_locks.get(key) or (asyncio.Lock(), 0)
    _bos_locks[key] = (lock, n + 1)
    try:
        async with lock:
            yield
    finally:
        lock, n = _bos_locks[key]
        if n <= 1:
            del _bos_locks[key]
        else:
            _bos_locks[key] = (lock, n - 1)
async def kb_reader(request: Request) -> str | None:
    """读路由：auth 开着必须登录（匿名不能看别人的库）；auth 关着（本地模式）返回 None=全可见。"""
    uid = await optional_user_id_strict_token(request)
    if uid is None and settings.auth_enabled():
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Unauthorized")
    return uid


async def kb_admin(request: Request, _uid: str | None = Depends(kb_reader)) -> bool:
    """管理员审核前可以读取待审库和文档。"""
    return await bo_authz.is_platform_admin(request, fresh=False)



# ---------------------------------------------------------------- helpers
async def _get_kb_or_404(kb_id: int, user_id: str | None, *, admin: bool = False) -> dict:
    store = get_store()
    kb = await asyncio.to_thread(store.get_collection, kb_id)
    if kb is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "知识库不存在")
    visible = await asyncio.to_thread(store.visible_kb_ids, user_id, admin=admin)
    if kb_id not in visible:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "知识库不存在")
    return kb


def _require_edit(kb: dict, user_id: str | None, *, reading_documents: bool = False) -> None:
    """主人、无主库，或未开鉴权（user_id 为 None）才通过。沿用 store.can_edit，不把平台管理员算进去。"""
    if get_store().can_edit(kb, user_id):
        return
    detail = "只有创建者可以查看该知识库的文档" if reading_documents else "只有创建者可以修改该知识库"
    raise HTTPException(status.HTTP_403_FORBIDDEN, detail)


async def _documents_kb(kb_id: int, user_id: str | None) -> dict:
    """文档目录和正文只给创建者。库若对当前用户不可见，仍是原来的 404，不改成把整库藏掉或放开。"""
    kb = await _get_kb_or_404(kb_id, user_id, admin=False)
    _require_edit(kb, user_id, reading_documents=True)
    return kb


def _owner_name(user_id: str | None) -> str | None:
    if not user_id:
        return None
    if not settings.auth_enabled():
        return user_id
    from ..auth.db import get_user_db

    u = get_user_db().get_by_id(user_id)
    return u.username if u else user_id


def _effective_retrieval(data: dict) -> None:
    """按实际生效的值返回智能检索设置。2610 及更早保存的库可能留着不生效的组合
    （关键词库带权重/重排，或关键词占 100% 仍开重排），原样返回会让客户端回写时被拒。"""
    if data.get("engine", "local") != "local" or data.get("retrieval_mode") != "smart":
        data["keyword_weight_percent"] = None
        data["semantic_rerank"] = False
    elif data.get("keyword_weight_percent") == 100:
        data["semantic_rerank"] = False


def _out(row: dict, *, full: bool = False) -> CollectionOut:
    """列表不带 user_dict（每库最多 20KB，几百个库的市场列表会变成几 MB）；详情 / 建库 / 改库才带。"""
    data = dict(row)
    if not full:
        data.pop("user_dict", None)
    data.pop("user_key", None)  # 永远不出网
    data.pop("external_kb_id", None)
    _effective_retrieval(data)
    return CollectionOut(**data, owner_name=_owner_name(row.get("owner_user_id")))


def _hub_public_base() -> str:
    """浏览器可达的 bh 自己的地址：走公开投影 public_service_url("hub")。预览链接是给 ba
    前端在新标签页打开的，必须是绝对地址；没配就不给 preview_url。"""
    return (public_service_url("hub") or "").rstrip("/")


def _preview_url(hit: Hit, hub_base: str) -> str | None:
    if not hub_base:
        return None
    url = f"{hub_base}/kb/{hit.kb_id}/docs/{hit.doc_id}/preview"
    page = hit.meta.get("page")
    if page:
        url += f"?page={page}"
    return url


def _hit_out(h: Hit, hub_base: str) -> HitOut:
    return HitOut(
        chunk_id=h.chunk_id,
        kb_id=h.kb_id,
        kb_name=h.kb_name,
        doc_id=h.doc_id,
        title=h.title,
        path=h.path,
        score=h.score,
        bm25=h.bm25,
        text=h.text,
        meta=h.meta,
        preview_url=_preview_url(h, hub_base),
    )


def _interleave(a: list[Hit], b: list[Hit], top_k: int) -> list[Hit]:
    """本地 BM25 分和外部引擎的分没法比大小，按各自名次轮流取（设计 §1）。"""
    out: list[Hit] = []
    for i in range(max(len(a), len(b))):
        if i < len(a):
            out.append(a[i])
        if i < len(b):
            out.append(b[i])
        if len(out) >= top_k:
            break
    return out[:top_k]


async def _external_call(kb: dict, fn, what: str) -> None:
    """对库所在外部平台调一下；平台不通给 502 而不是 500，附上原因。"""
    try:
        engine, cfg = await asyncio.to_thread(_resolve, get_store(), kb)
        await fn(engine, cfg)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"{what}失败：{exc}") from exc


def _worker_busy(doc: dict) -> bool:
    """行是不是正被 worker 拿着：indexing 且还没传到平台。外部引擎传完就走了（行在等平台解析，可能要几小时），
    这段时间刷新 / 重建 / 删除都该放行——上传期间那几秒才是真的「正在索引」。"""
    return doc["status"] == "indexing" and not (doc.get("external_doc_id") and doc.get("content_hash"))


def _supported_ext(kb: dict) -> frozenset[str]:
    """上传能收哪些扩展名：本地按解析器，外部按引擎能力表。"""
    if kb.get("engine", "local") == "local":
        return SUPPORTED_EXT
    return get_engine(kb["engine"]).caps.supported_ext or SUPPORTED_EXT


async def _check_retrieval(mode: str, *, external: bool) -> None:
    if mode != "smart":
        return
    if external:
        raise HTTPException(400, "外部知识库的检索方式请在对应平台设置")
    from .embedding import EmbeddingUnavailable, get_embedder

    try:
        await asyncio.to_thread(get_embedder().check_files)
    except EmbeddingUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc


# ---------------------------------------------------------------- collections
@router.get("", response_model=list[CollectionOut])
async def list_collections(
    scope: Literal["default", "mine", "installed", "market", "all"] = Query(default="default"),
    user_id: str | None = Depends(kb_reader),
):
    """default = 自己的 + 已安装的（ba @ 联想和默认检索范围用同一口径）。"""
    started = time.monotonic()
    rows = await asyncio.to_thread(get_store().list_collections, user_id, scope=scope)
    logger.info("hub_kb scope=%s rows=%d list_ms=%.1f", scope, len(rows), (time.monotonic() - started) * 1000)
    return [_out(r) for r in rows]


@router.post("", response_model=CollectionOut, status_code=201)
async def create_collection(body: CollectionCreate, user_id: str | None = Depends(require_write_access)):
    store = get_store()
    if body.keyword_weight_percent is not None and (body.retrieval_mode != "smart" or body.platform_id is not None):
        raise HTTPException(400, "关键词占比仅适用于本地知识库的智能检索")
    if body.semantic_rerank and (body.retrieval_mode != "smart" or body.platform_id is not None):
        raise HTTPException(400, "语义重排仅适用于本地知识库的智能检索")
    # 关键词占 100% 时不算向量，重排不会执行；存成关闭，避免界面和查询结果对不上
    semantic_rerank = body.semantic_rerank and body.keyword_weight_percent != 100
    await _check_retrieval(body.retrieval_mode, external=body.platform_id is not None)
    engine_name, external_kb_id, engine, cfg = "local", "", None, {}
    if body.platform_id is not None:
        platform = await asyncio.to_thread(store.get_platform, body.platform_id)
        if not platform or not platform["probe_ok"]:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "平台不存在或尚未探测通过")
        if await asyncio.to_thread(store.collection_exists, user_id, body.name):
            raise HTTPException(status.HTTP_409_CONFLICT, f"已有同名知识库: {body.name}")
        engine_name = platform["engine"]
        try:
            engine, cfg = await asyncio.to_thread(_resolve, store, {"engine": engine_name, "platform_id": platform["id"]})
        except Exception as exc:  # noqa: BLE001 — 密钥解不开 / 平台刚被删：给个能看懂的错，不 500
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"平台 {platform['name']} 的配置无法使用：{exc}") from exc
        # 先建远端再插行（设计 §5）：远端库名带 bh 标记且确定，上一次建了但响应丢了的话这次按名反查认领，不重复建
        remote_name = f"blade-kb-{user_id or 'anon'}-{body.name}"
        created_here = False
        try:
            external_kb_id = await engine.find_kb(cfg, remote_name) or ""
            # 反查到的远端库已被本地别的库引用（比如那个库后来改了名）：不能两个库共用一个远端，重新建
            if external_kb_id and await asyncio.to_thread(store.external_kb_referenced, platform["id"], external_kb_id):
                external_kb_id = ""
            if not external_kb_id:
                external_kb_id = await engine.create_kb(cfg, remote_name, body.description)
                created_here = True
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"在 {platform['name']} 上建库失败：{exc}") from exc
    try:
        row = await asyncio.to_thread(
            store.create_collection,
            owner_user_id=user_id,
            name=body.name,
            description=body.description,
            auto_search=body.auto_search,
            agent_hint=body.agent_hint,
            chunk_mode=body.chunk_mode,
            retrieval_mode=body.retrieval_mode,
            keyword_weight_percent=body.keyword_weight_percent,
            semantic_rerank=semantic_rerank,
            user_dict=body.user_dict,
            engine=engine_name,
            platform_id=body.platform_id,
            external_kb_id=external_kb_id,
            # 建远端期间平台还没有库引用、管理员可能改了地址 / 密钥：插行时在同一把锁里核对快照，变了就回滚远端
            platform_snapshot=(platform["config_json"], platform["created_at"]) if body.platform_id is not None else None,
        )
    except Exception as exc:  # UNIQUE / PlatformChanged / RemoteRollingBack
        # 只回滚本次新建的远端库。「没被别的请求认领」的检查和预留在 store 同一把锁里做（并发同名建库：
        # 对方按名反查到我建的、抢先插行），预留期间别人的 create_collection 会拒绝认领这个远端 id
        if (
            engine is not None and external_kb_id and created_here
            and await asyncio.to_thread(store.reserve_remote_rollback, platform["id"], external_kb_id)
        ):
            try:
                await engine.delete_kb(cfg, external_kb_id)
            except Exception as e:  # noqa: BLE001
                logger.warning("kb: 回滚远端库 %s 失败: %s", external_kb_id, e)
            finally:
                await asyncio.to_thread(store.release_remote_rollback, platform["id"], external_kb_id)
        if isinstance(exc, (PlatformChanged, RemoteRollingBack)):
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
        if "UNIQUE" in str(exc):
            raise HTTPException(status.HTTP_409_CONFLICT, f"已有同名知识库: {body.name}") from exc
        raise
    return _out(row, full=True)


# ---------------------------------------------------------- market / review
# 注意：/admin/* 必须声明在 /{kb_id} 之前，否则 "admin" 会先匹配 {kb_id} 然后 422。
@router.post("/{kb_id}/publish", status_code=204)
async def publish(kb_id: int, user_id: str | None = Depends(require_write_access)):
    """主人申请公开：private → pending，等管理员审。"""
    kb = await _get_kb_or_404(kb_id, user_id)
    _require_edit(kb, user_id)
    if kb.get("engine", "local") != "local":
        # 建库时承诺的「其他用户不可见」：外部库第一版不进市场（平台侧公用 key 下的数据不该被安装者拿到）
        raise HTTPException(status.HTTP_409_CONFLICT, "存放在外部平台的知识库不能上架到市场")
    if not await asyncio.to_thread(get_store().set_visibility, kb_id, "pending", only_from=("private",), reject_reason=""):
        raise HTTPException(status.HTTP_409_CONFLICT, "只有私有库可以申请公开")
    return None


@router.post("/{kb_id}/unpublish", status_code=204)
async def unpublish(kb_id: int, user_id: str | None = Depends(require_write_access)):
    """主人撤回：pending / public → private，已安装者立刻失去检索权。"""
    kb = await _get_kb_or_404(kb_id, user_id)
    _require_edit(kb, user_id)
    await asyncio.to_thread(get_store().set_visibility, kb_id, "private", only_from=("pending", "public"))
    return None


@router.post("/{kb_id}/install", status_code=204)
async def install(kb_id: int, user_id: str | None = Depends(require_write_access)):
    kb = await _get_kb_or_404(kb_id, user_id)
    if user_id is None or get_store().can_edit(kb, user_id):
        return None  # auth 关 / 自己的库：本来就在默认范围里，装了也没意义
    if not await asyncio.to_thread(get_store().install, kb_id, user_id):
        raise HTTPException(status.HTTP_409_CONFLICT, "只能安装已上架的知识库")
    return None


@router.delete("/{kb_id}/install", status_code=204)
async def uninstall(kb_id: int, user_id: str | None = Depends(require_write_access)):
    if user_id is not None:
        await asyncio.to_thread(get_store().uninstall, kb_id, user_id)
    return None


async def _admin_kb_or_404(kb_id: int) -> dict:
    kb = await asyncio.to_thread(get_store().get_collection, kb_id)
    if kb is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "知识库不存在")
    return kb


@router.get("/admin/pending", response_model=list[CollectionOut], dependencies=[Depends(require_admin)])
async def admin_pending(user_id: str | None = Depends(kb_reader)):
    rows = await asyncio.to_thread(get_store().list_collections, user_id, scope="pending")
    return [_out(r) for r in rows]


@router.post("/admin/{kb_id}/approve", status_code=204, dependencies=[Depends(require_admin)])
async def admin_approve(kb_id: int, user_id: str | None = Depends(kb_reader)):
    kb = await _admin_kb_or_404(kb_id)
    if kb.get("engine", "local") != "local":
        # 外部库不进市场；万一有在加拦截之前提交的待审外部库，审核这里也拒绝，让它退回 private
        await asyncio.to_thread(
            get_store().set_visibility, kb_id, "private", only_from=("pending",), reviewed_by=user_id or "",
            reject_reason="存放在外部平台的知识库不能上架到市场",
        )
        raise HTTPException(status.HTTP_409_CONFLICT, "存放在外部平台的知识库不能上架到市场")
    if not await asyncio.to_thread(
        get_store().set_visibility, kb_id, "public", only_from=("pending",), reviewed_by=user_id or "", reject_reason=""
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, "该库不在待审状态")
    return None


@router.post("/admin/{kb_id}/reject", status_code=204, dependencies=[Depends(require_admin)])
async def admin_reject(kb_id: int, body: RejectIn, user_id: str | None = Depends(kb_reader)):
    await _admin_kb_or_404(kb_id)
    if not await asyncio.to_thread(
        get_store().set_visibility, kb_id, "private", only_from=("pending",), reviewed_by=user_id or "",
        reject_reason=body.reason,
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, "该库不在待审状态")
    return None


@router.post("/admin/{kb_id}/takedown", status_code=204, dependencies=[Depends(require_admin)])
async def admin_takedown(kb_id: int, body: RejectIn, user_id: str | None = Depends(kb_reader)):
    """下架：public → private，安装记录清空。主人想再上要重新申请。"""
    await _admin_kb_or_404(kb_id)
    if not await asyncio.to_thread(
        get_store().set_visibility, kb_id, "private", only_from=("public",), reviewed_by=user_id or "",
        reject_reason=body.reason,
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, "该库不在上架状态")
    return None


@router.post("/admin/reindex-all", dependencies=[Depends(require_admin)])
async def admin_reindex_all():
    n = await asyncio.to_thread(get_store().reindex_all)
    if n:
        get_indexer().kick()
    return {"queued": n}


# ---------------------------------------------------------------- 外部平台（设计 §4）
def _platform_out(row: dict) -> PlatformOut:
    data = dict(row)
    data["config"] = masked_config(data.pop("config_json", "{}"))
    data["probe_ok"] = bool(data.get("probe_ok"))
    data.setdefault("kb_count", 0)
    return PlatformOut(**data)


def _external_engine_or_400(name: str):
    if name == "local":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "local 是内置引擎，不需要登记平台")
    try:
        return get_engine(name)
    except KeyError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"未知的知识库引擎：{name}") from None


def _check_base_url(config: dict) -> None:
    url = str(config.get("base_url") or "")
    if not url.startswith(("http://", "https://")):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "base_url 必须以 http:// 或 https:// 开头")


async def _platform_or_404(platform_id: int) -> dict:
    row = await asyncio.to_thread(get_store().get_platform, platform_id)
    if not row:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "平台不存在")
    return row


@router.get("/engines", response_model=list[EngineOut], dependencies=[Depends(require_admin)])
async def list_engines():
    out = []
    for n in engine_names():
        if n == "local":
            continue
        caps = get_engine(n).caps
        out.append(EngineOut(name=n, min_version=caps.min_version, max_file_mb=caps.max_file_mb, supported_ext=sorted(caps.supported_ext)))
    return out


@router.get("/platforms", response_model=list[PlatformPublicOut])
async def list_platforms_public(_uid: str | None = Depends(kb_reader)):
    rows = await asyncio.to_thread(get_store().list_platforms)
    return [PlatformPublicOut(id=r["id"], engine=r["engine"], name=r["name"]) for r in rows if r["probe_ok"]]


@router.get("/admin/platforms", response_model=list[PlatformOut], dependencies=[Depends(require_admin)])
async def admin_list_platforms():
    return [_platform_out(r) for r in await asyncio.to_thread(get_store().list_platforms)]


@router.post("/admin/platforms", response_model=PlatformOut, status_code=201, dependencies=[Depends(require_admin)])
async def admin_create_platform(body: PlatformCreate, user_id: str | None = Depends(kb_reader)):
    _external_engine_or_400(body.engine)
    _check_base_url(body.config)
    try:
        config_json = dump_config(body.config)
    except ValueError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from None
    try:
        row = await asyncio.to_thread(
            get_store().create_platform, engine=body.engine, name=body.name,
            config_json=config_json, created_by=user_id or "",
        )
    except sqlite3.IntegrityError:
        raise HTTPException(status.HTTP_409_CONFLICT, "已有同名平台") from None
    return _platform_out(row)


@router.patch("/admin/platforms/{platform_id}", response_model=PlatformOut, dependencies=[Depends(require_admin)])
async def admin_update_platform(platform_id: int, body: PlatformUpdate):
    row = await _platform_or_404(platform_id)
    fields: dict = {"name": body.name}
    identity_changed = False
    if body.config is not None:
        frozen = await asyncio.to_thread(get_store().platform_kb_count, platform_id) > 0
        try:
            merged = merge_config(row["config_json"], body.config, frozen=frozen)
        except ValueError as e:
            code = status.HTTP_409_CONFLICT if "引用" in str(e) else status.HTTP_400_BAD_REQUEST
            raise HTTPException(code, str(e)) from None
        _check_base_url(load_config(merged))
        old, new = load_config(row["config_json"]), load_config(merged)
        if new != old:
            # 配置变了（比解密后的值：Fernet 每次密文都不同），之前的探测结果不作数
            fields.update(config_json=merged, probe_ok=False, probe_version="", probe_error="", probed_at="")
            identity_changed = any(old.get(k) != new.get(k) for k in identity_keys(new) | identity_keys(old))
    try:
        # 改身份字段的写和「没有库引用」的检查在同一条 UPDATE 里（和建库同一把锁），没有竞争窗口
        # 也按读到时的 config_json 做 CAS：两个管理员同时改不同字段，后写的不能把先写的覆盖掉
        row = await asyncio.to_thread(
            get_store().update_platform, platform_id, only_if_config=row["config_json"], only_if_created_at=row["created_at"],
            only_if_unreferenced=identity_changed, **fields,
        )
    except sqlite3.IntegrityError:
        raise HTTPException(status.HTTP_409_CONFLICT, "已有同名平台") from None
    if row is None:
        if identity_changed and await asyncio.to_thread(get_store().platform_kb_count, platform_id):
            raise HTTPException(status.HTTP_409_CONFLICT, "平台已有知识库引用，不能修改地址或密钥；先删掉引用它的库再改")
        raise HTTPException(status.HTTP_409_CONFLICT, "平台配置刚被别人修改，请刷新后重试")
    return _platform_out(row)


@router.delete("/admin/platforms/{platform_id}", status_code=204, dependencies=[Depends(require_admin)])
async def admin_delete_platform(platform_id: int):
    row = await _platform_or_404(platform_id)
    if not await asyncio.to_thread(get_store().delete_platform, platform_id, expect_created_at=row["created_at"]):
        raise HTTPException(status.HTTP_409_CONFLICT, "仍有知识库引用该平台，先删掉这些库；或平台刚被别人改动，请刷新")
    return None


@router.post("/admin/platforms/{platform_id}/probe", response_model=PlatformOut, dependencies=[Depends(require_admin)])
async def admin_probe_platform(platform_id: int):
    row = await _platform_or_404(platform_id)
    engine = _external_engine_or_400(row["engine"])
    res = await run_probe(engine, load_config(row["config_json"]))
    # 探测期间配置若被 PATCH 过，结果作废（只在 config_json 没变时落库）
    row = await asyncio.to_thread(
        get_store().update_platform, platform_id, only_if_config=row["config_json"], only_if_created_at=row["created_at"],
        probe_ok=res.ok, probe_version=res.version, probe_error=res.error, probed_at=_store_now(),
    )
    if row is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "探测期间平台配置被修改，本次结果作废，请重新探测")
    out = _platform_out(row)
    out.config.update({f"probe_{k}": v for k, v in res.detail.items()})
    return out


@router.get("/bos/files")
async def bos_list_files(request: Request, path: str = Query(default=""), user_id: str | None = Depends(kb_reader)):
    """代理 Blade OS 网盘目录列表（「从网盘选择」用），带用户自己的令牌，不让前端跨域直连。"""
    try:
        return await BosFiles.from_request(request).list_dir(path)
    except BosSourceError as exc:
        raise HTTPException(exc.status_code or status.HTTP_502_BAD_GATEWAY, str(exc)) from exc


@router.post("/search", response_model=SearchOut)
async def search_all(body: SearchIn, user_id: str | None = Depends(kb_reader)):
    return await _search(body, user_id, kb_id=None)


@router.get("/{kb_id}", response_model=CollectionDetail)
async def get_collection(kb_id: int, user_id: str | None = Depends(kb_reader), admin: bool = Depends(kb_admin)):
    await _get_kb_or_404(kb_id, user_id, admin=admin)
    store = get_store()
    counts = await asyncio.to_thread(store.status_counts, kb_id)
    view = await asyncio.to_thread(store.collection_view, kb_id, user_id)
    view.pop("user_key", None)
    view.pop("external_kb_id", None)
    _effective_retrieval(view)
    return CollectionDetail(  # type: ignore[arg-type]
        **view, owner_name=_owner_name(view.get("owner_user_id")), status=counts, supported_ext=sorted(_supported_ext(view)),
    )


@router.patch("/{kb_id}", response_model=CollectionOut)
async def update_collection(kb_id: int, body: CollectionUpdate, user_id: str | None = Depends(require_write_access)):
    kb = await _get_kb_or_404(kb_id, user_id)
    _require_edit(kb, user_id)
    fields = body.model_dump(exclude_none=True)
    external = kb.get("engine", "local") != "local"
    smart = not external and (body.retrieval_mode or kb["retrieval_mode"]) == "smart"
    if "keyword_weight_percent" in body.model_fields_set:
        if body.keyword_weight_percent is not None and not smart:
            raise HTTPException(400, "关键词占比仅适用于本地知识库的智能检索")
        fields["keyword_weight_percent"] = body.keyword_weight_percent  # 显式 null 恢复默认 RRF
    if body.semantic_rerank and not smart:
        raise HTTPException(400, "语义重排仅适用于本地知识库的智能检索")
    # 只在本次请求真正改检索设置时整理（显式 null 的重排/模式视为没传），改名之类的请求不碰这几列
    touched = bool({"retrieval_mode", "semantic_rerank"} & fields.keys()) or "keyword_weight_percent" in fields
    if not external and touched:
        # 以当前实际生效的值为底，库里留着的不生效旧值（2610 保存的组合）不随这次保存重新生效
        current = dict(kb)
        _effective_retrieval(current)
        for key in ("keyword_weight_percent", "semantic_rerank"):
            fields.setdefault(key, current[key])
        if not smart:
            # 这两项只对智能检索生效。切回关键词时一并清掉，否则响应里带着的设置原样回写会被上面拒绝
            fields["keyword_weight_percent"] = None
            fields["semantic_rerank"] = False
        else:
            weight = fields["keyword_weight_percent"] if "keyword_weight_percent" in fields else kb.get("keyword_weight_percent")
            if weight == 100:
                fields["semantic_rerank"] = False  # 关键词占 100% 时不算向量，重排不会执行
    if "retrieval_mode" in fields:
        await _check_retrieval(fields["retrieval_mode"], external=external)
    # 切片方式或词典变了，已索引的内容就过期了：改完把这个库的文档打回队列重建
    reindex = any(k in fields and fields[k] != kb.get(k) for k in ("chunk_mode", "user_dict", "retrieval_mode"))
    try:
        row = await asyncio.to_thread(get_store().update_collection, kb_id, reindex=reindex, **fields)
    except Exception as exc:  # UNIQUE：改成自己已有的重名，和创建接口一样翻成 409 而不是 500
        if "UNIQUE" in str(exc):
            raise HTTPException(
                status.HTTP_409_CONFLICT, f"已有同名知识库: {fields.get('name', '')}"
            ) from exc
        raise
    if reindex:
        get_indexer().kick()
    return _out(row, full=True)  # type: ignore[arg-type]


@router.delete("/{kb_id}", status_code=204)
async def delete_collection(kb_id: int, user_id: str | None = Depends(require_write_access)):
    """级联删文档、切片、源文件；源文件目录一并清掉。"""
    kb = await _get_kb_or_404(kb_id, user_id)
    _require_edit(kb, user_id)
    if kb.get("engine", "local") != "local":
        # 先删平台侧（404 视为成功），删不掉就不动 bh 行——否则远端数据成孤儿
        await _external_call(kb, lambda e, c: e.delete_kb(c, kb["external_kb_id"]), "删除平台侧知识库")
    await asyncio.to_thread(get_store().delete_collection, kb_id)
    # 文件已随文档行删掉（indexing 态的由 worker 收尾），目录空了就收掉；没空（worker 还没跑到）就留着，无害
    # 尽力而为：并发的上传可能正往里写、目录可能已经没了，都不该让已经提交的删库变成 500
    kb_dir = Path(settings.kb_files_dir) / str(kb_id)
    try:
        if kb_dir.is_dir() and not any(kb_dir.iterdir()):
            kb_dir.rmdir()
    except OSError:
        pass
    return None


@router.get("/{kb_id}/status")
async def kb_status(kb_id: int, user_id: str | None = Depends(kb_reader), admin: bool = Depends(kb_admin)):
    await _get_kb_or_404(kb_id, user_id, admin=admin)
    counts = await asyncio.to_thread(get_store().status_counts, kb_id)
    return {"documents": counts}


@router.get("/{kb_id}/documents", response_model=list[DocumentOut])
async def list_documents(
    kb_id: int,
    status_: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    response: Response = None,  # type: ignore[assignment]
    user_id: str | None = Depends(kb_reader),
):
    """分页返回；总数放在 ``X-Total-Count`` 响应头里（响应体保持数组，前端不用改结构）。

    没有分页参数时超出 200 份的文档在 UI 和 API 上都枚举不到——它们的失败状态、重建
    索引、删除入口全都够不着，前端轮询也会因为看不到仍在 pending 的旧文档而提前停。
    目录只给创建者，平台管理员也不例外。
    """
    await _documents_kb(kb_id, user_id)
    store = get_store()
    rows = await asyncio.to_thread(store.list_documents, kb_id, status=status_, limit=limit, offset=offset)
    total = await asyncio.to_thread(store.count_documents, kb_id, status=status_)
    if response is not None:
        response.headers["X-Total-Count"] = str(total)
    return [DocumentOut(**r, reindexable=_reindexable(r)) for r in rows]


_UPLOAD_READ_CHUNK = 1024 * 1024


# 配额检查到文档行落库之间按用户串行：并发的两个上传各自读到同一个用量、各自放行，
# 硬上限就成了软上限。锁只挡同一个用户自己，别人不受影响。
# ponytail: 锁按 user_id 常驻不清理——用户数是几十个量级，一把锁几十字节。
_quota_locks: dict[str, asyncio.Lock] = {}


def _quota_lock(user_id: str | None) -> asyncio.Lock:
    return _quota_locks.setdefault(user_id or "", asyncio.Lock())


async def _quota_left(user_id: str | None, is_admin: bool) -> int | None:
    """还能再存多少字节；None = 不限（auth 关 / 配额配 0）。"""
    if user_id is None:
        return None
    limit_mb = settings.kb_admin_quota_mb if is_admin else settings.kb_user_quota_mb
    if limit_mb <= 0:
        return None
    used = await asyncio.to_thread(get_store().owner_total_bytes, user_id)
    return max(0, limit_mb * 1024 * 1024 - used)


def _quota_message(is_admin: bool, left: int) -> str:
    limit_mb = settings.kb_admin_quota_mb if is_admin else settings.kb_user_quota_mb
    used_mb = limit_mb - left / 1024 / 1024
    return f"超出存储配额：已用 {used_mb:.0f} MB / 上限 {limit_mb} MB，请删除不用的文档后再试"


async def _read_bounded(f: UploadFile, limit: int, name: str) -> bytes:
    """分块读，边读边计数，一超过上限立刻中断——不读完整个文件再判断长度，防止没有
    上游请求体限制的部署被超大/并发上传撑爆内存。"""
    buf = bytearray()
    while True:
        chunk = await f.read(_UPLOAD_READ_CHUNK)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > limit:
            raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, f"{name} 超过 50MB")
    return bytes(buf)


async def _source(kb_id: int, type: str = "upload") -> dict:
    # 幂等交给库里的唯一索引 + ON CONFLICT：原来的"先 list 再 add"在两个上传请求并发
    # 打到同一个还没有 upload source 的库时，会双双查到"没有"然后各建一条，之后同名文件
    # 并发上传就落成两份内容冲突的文档，而不是覆盖语义。
    return await asyncio.to_thread(get_store().get_or_create_source, kb_id, type)


@router.post("/{kb_id}/upload", response_model=list[DocumentOut], status_code=202)
async def upload_files(
    kb_id: int,
    request: Request,
    files: list[UploadFile] = File(...),
    user_id: str | None = Depends(require_write_access),
):
    """上传文件进库：落到 KB_FILES_DIR/<kb_id>/ 永久保留，再排队索引。"""
    kb = await _get_kb_or_404(kb_id, user_id)
    _require_edit(kb, user_id)
    # 两段式：先把整批都校验 + 落盘，全过了才写文档行。落的就是永久位置，索引完不删。混着做的话
    # 「第一个文件合法、第三个超限」会变成：调用方收到 413/415 且拿不到任何 document
    # id，但前两个文件已经入库并会被索引——请求语义是整体失败，实际却部分生效。
    if len(files) > _MAX_UPLOAD_FILES:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            f"一次最多上传 {_MAX_UPLOAD_FILES} 个文件（本次 {len(files)} 个）",
        )
    staged: list[tuple[str, Path, int]] = []  # (name, local_path, size)
    total = 0
    async with _quota_lock(user_id):
        is_admin = await bo_authz.is_platform_admin(request, fresh=True)
        src = await _source(kb_id)
        store = get_store()
        updir = Path(settings.kb_files_dir) / str(kb_id)
        updir.mkdir(parents=True, exist_ok=True)
        return await _upload_locked(kb_id, files, src, store, updir, staged, total, user_id, is_admin)


async def _upload_locked(kb_id, files, src, store, updir, staged, total, user_id, is_admin):
    quota_left = await _quota_left(user_id, is_admin)
    kb_row = await asyncio.to_thread(store.get_collection, kb_id) or {}
    allowed_ext = _supported_ext(kb_row)
    # 无扩展名的文件本地解析器按纯文本兜底；外部引擎没有这条退路，必须命中它声明的扩展名
    ext_optional = kb_row.get("engine", "local") == "local"
    # 配额按**这一批落库之后的净增量**判：同名只留最后一份（upsert 覆盖），替换只算差额。
    final_sizes: dict[str, int] = {}  # name → 这一批里最后一份的大小
    prev_sizes: dict[str, int] = {}  # name → 库里已有的大小（替换时会被删）
    try:
        for f in files:
            name = PurePosixPath(f.filename or "file").name
            if PurePosixPath(name).suffix.lower() not in allowed_ext and (PurePosixPath(name).suffix or not ext_optional):
                raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, f"不支持的文件类型: {name}")
            data = await _read_bounded(f, _MAX_UPLOAD_BYTES, name)
            # 总量在**写盘之前**判：单文件已被 _read_bounded 卡在 50MB，所以内存占用有界，
            # 而磁盘占用严格不超过上限（不会先写下去再发现超了）。
            total += len(data)
            if quota_left is not None:
                if name not in prev_sizes:
                    prev_sizes[name] = await asyncio.to_thread(store.document_size_by_path, src["id"], name)
                final_sizes[name] = len(data)
                delta = sum(final_sizes.values()) - sum(prev_sizes.values())
                if delta > quota_left:
                    raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, _quota_message(is_admin, quota_left))
            if total > _MAX_UPLOAD_BATCH_BYTES:
                raise HTTPException(
                    status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                    f"整批超过 {_MAX_UPLOAD_BATCH_BYTES // (1024 * 1024)}MB 上限",
                )
            local = updir / _local_name(name)
            await asyncio.to_thread(local.write_bytes, data)
            staged.append((name, local, len(data)))
    except BaseException:
        # 校验失败（也包括客户端断连导致的 cancel）：把这一批已经落盘的源文件删干净，
        # 否则它们既没有文档行引用、也没人认领，会永久留在 kb_files_dir 里。
        for _, local, _size in staged:
            try:
                local.unlink(missing_ok=True)
            except OSError:
                pass
        raise

    out: list[dict] = []
    # 单独记"文档行已提交"的条数，不能用 len(out)：out 是在**第二个 await**（回读文档）
    # 之后才追加的，如果在 upsert 提交之后、回读完成之前被取消或读失败，len(out) 还认为
    # 这份源文件没人引用，清理逻辑就把它删了——可 pending 行已经指向它，indexer 之后
    # 必然因为内容源消失而失败。
    committed = 0
    try:
        for name, local, size in staged:
            # shield：取消时线程里的写入照样跑完，这份文件按"可能已落库"处理、不清理
            # （否则 indexer 会拿到一条指向不存在文件的 pending 行）。
            upsert = asyncio.ensure_future(asyncio.to_thread(
                store.upsert_document,
                kb_id=kb_id,
                source_id=src["id"],
                path=name,
                title=name,
                mtime=int(time.time()),
                size=size,
                local_path=str(local),
                force=True,  # 上传同名文件就是要覆盖，不做 mtime/size 去重
            ))
            try:
                doc_id, _ = await asyncio.shield(upsert)
            except asyncio.CancelledError:
                # 这份不进下面的清理列表；写库真失败（库被删、磁盘满）再由完成回调删文件
                committed += 1
                upsert.add_done_callback(
                    lambda t, p=local: p.unlink(missing_ok=True) if (t.cancelled() or t.exception()) else None
                )
                raise
            committed += 1  # 行已落库并引用 local，从这一刻起这份文件归 indexer 管
            out.append(await asyncio.to_thread(store.get_document, doc_id))  # type: ignore[arg-type]
    except BaseException:
        # 写文档行中途出错：已经提交的那些行归 indexer 正常处理（文件必须留着），
        # 剩下没被任何行引用的源文件要清掉。
        for name, local, _size in staged[committed:]:
            try:
                local.unlink(missing_ok=True)
            except OSError:
                pass
        raise
    get_indexer().kick()
    return [DocumentOut(**d, reindexable=True) for d in out]


async def _get_doc_or_404(kb_id: int, doc_id: int, user_id: str | None) -> dict:
    await _documents_kb(kb_id, user_id)
    doc = await asyncio.to_thread(get_store().get_document, doc_id)
    if not doc or doc["kb_id"] != kb_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "文档不存在")
    return doc


@router.get("/{kb_id}/documents/{doc_id}", response_model=DocumentOut)
async def get_document(kb_id: int, doc_id: int, user_id: str | None = Depends(kb_reader)):
    doc = await _get_doc_or_404(kb_id, doc_id, user_id)
    return DocumentOut(**doc, reindexable=_reindexable(doc))


_INLINE_MIME = {".pdf": "application/pdf", ".html": "text/html", ".htm": "text/html", ".md": "text/markdown"}


@router.get("/{kb_id}/documents/{doc_id}/file")
async def get_document_file(
    kb_id: int, doc_id: int, user_id: str | None = Depends(kb_reader)
):
    """源文件字节（预览页用）。只给创建者，不因库可见或平台管理员放行。"""
    doc = await _get_doc_or_404(kb_id, doc_id, user_id)
    local = Path(doc["local_path"]) if doc["local_path"] else None
    if local is None or not local.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "源文件不存在")
    ext = PurePosixPath(doc["path"]).suffix.lower()
    # 只有浏览器能安全内联渲染的几种给 inline；其余 attachment，避免把 html 之外的东西当页面执行
    media = _INLINE_MIME.get(ext, "application/octet-stream")
    disposition = "inline" if ext == ".pdf" else "attachment"
    return FileResponse(
        local, media_type=media, filename=PurePosixPath(doc["path"]).name, content_disposition_type=disposition
    )


@router.get("/{kb_id}/documents/{doc_id}/chunks", response_model=list[ChunkOut])
async def list_document_chunks(
    kb_id: int,
    doc_id: int,
    page: int | None = Query(default=None, ge=1),
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    response: Response = None,  # type: ignore[assignment]
    user_id: str | None = Depends(kb_reader),
):
    """转换后的文本，按切片分页给（预览页对非 pdf 文档展示 + 高亮用）；总数在 ``X-Total-Count``。

    只有 ``ready`` 的文档才给切片：同名重传后行回到 pending、旧切片要等替换成功才删，这时
    /file 已经是新字节、切片却还是旧版本，两边对不上；解析失败的话这个错位会一直留着。
    非 ready 一律给空列表，调用方看文档 status 决定提示什么。
    """
    doc = await _get_doc_or_404(kb_id, doc_id, user_id)
    if doc["status"] != "ready":
        if response is not None:
            response.headers["X-Total-Count"] = "0"
        return []
    rows, total = await asyncio.to_thread(get_store().list_chunks, doc_id, page=page, limit=limit, offset=offset)
    if response is not None:
        response.headers["X-Total-Count"] = str(total)
    return [ChunkOut(**r) for r in rows]


def _reindexable(d: dict) -> bool:
    # 网盘里已不存在的文档保留 local_path 只是为了能预览/让用户决定删不删；本地重建会让
    # 已删内容重新可搜，所以不算可重建——要么从网盘刷新（源回来了），要么删。
    return bool(d["local_path"]) and d["status"] != "source_missing"


def _doc_out(d: dict) -> DocumentOut:
    return DocumentOut(**d, reindexable=_reindexable(d))


async def _pull_from_bos(
    bos: BosFiles, client, kb_id: int, path: str, *, st: BosStat | None = None, budget: int | None = None,
    quota_left: int | None = None, quota_msg: str = "",
    doc: dict | None = None,
) -> dict:
    """网盘文件 → 落到 kb_files_dir → 写文档行。返回文档行。

    budget 是这一批剩余的字节预算：按**实际下载到的字节**封顶（stat 到 download 之间文件可能变大）。
    doc 给了就是刷新：按 id + 刷新开始时的 (source_path, mtime, size) 条件更新；行没了或已被更新的
    刷新写过则丢弃下载并抛 410，不按 path 复活、不用旧字节盖新的。"""
    store = get_store()
    st = st or await bos.stat(client, path)
    allowed_ext = _supported_ext(await asyncio.to_thread(store.get_collection, kb_id) or {})
    if PurePosixPath(st.name).suffix.lower() not in allowed_ext:
        raise BosSourceError(f"不支持的文件类型: {st.name}", status_code=415)
    if quota_left is not None and st.size > quota_left:  # quota_left 已由调用方加回被替换文档的大小
        raise BosSourceError(quota_msg or "超出存储配额", status_code=413)
    if budget is not None and st.size > budget:
        raise BosSourceError(
            f"整批超过 {_MAX_UPLOAD_BATCH_BYTES // (1024 * 1024)}MB 上限，剩余文件请分批加入", status_code=413
        )
    # 下载按 budget 和配额里更小的那个封顶：stat 到 download 之间文件可能变大
    limit = min(x for x in (budget, quota_left, _MAX_UPLOAD_BYTES) if x is not None)
    data = await bos.download(client, path, limit=limit)
    if quota_left is not None and len(data) > quota_left:
        raise BosSourceError(quota_msg or "超出存储配额", status_code=413)
    updir = Path(settings.kb_files_dir) / str(kb_id)
    updir.mkdir(parents=True, exist_ok=True)
    local = updir / _local_name(st.name)
    # 文件归属：upsert（shield 过的）一旦启动，行就可能落库指向这份文件，之后不能再删；
    # 在那之前（写盘、取 source 行）任何失败或取消都要把文件清掉。写盘线程被取消时可能
    # 还没跑完，所以清理挂在写盘任务的完成回调上，而不是立刻 unlink。
    write = asyncio.ensure_future(asyncio.to_thread(local.write_bytes, data))
    commit: asyncio.Future | None = None  # 写库任务；它成功且返回真值时文件才归 indexer 管
    try:
        await asyncio.shield(write)
        # 网盘来源单独一个 source 行：文档唯一键是 (source_id, path)，否则根目录的网盘文件
        # 会跟同名的手动上传件互相覆盖（导入毁上传、再上传又抹掉网盘关联）。
        if doc is None:
            src = await _source(kb_id, "bos")
            commit = asyncio.ensure_future(asyncio.to_thread(
                store.upsert_document,
                kb_id=kb_id, source_id=src["id"], path=path, title=st.name, mtime=st.mtime, size=len(data),
                local_path=str(local), force=True, source_type="bos", source_path=path,
            ))
            doc_id, _ = await asyncio.shield(commit)
        else:
            doc_id = int(doc["id"])
            commit = asyncio.ensure_future(asyncio.to_thread(
                store.replace_document_source,
                doc_id, expect=doc, title=st.name, mtime=st.mtime, size=len(data), local_path=str(local),
            ))
            if not await asyncio.shield(commit):
                commit = None  # 行没了 / 被更新的刷新抢先了：没人引用这份文件
                raise BosSourceError("文档已被删除或已被更新的刷新覆盖", status_code=410)
    except asyncio.CancelledError:
        # 取消：写库还没启动就直接清理；启动了的话等它跑完再看——失败或返回 False 也清理，
        # 只有真正落库（行指向这份文件）才留。
        if commit is None:
            write.add_done_callback(lambda _t: local.unlink(missing_ok=True))
        else:
            commit.add_done_callback(
                lambda t: local.unlink(missing_ok=True) if (t.cancelled() or t.exception() or not t.result()) else None
            )
        raise
    except BaseException:
        # 真正的异常（写库自己失败、库被删、磁盘满…）或 410：没有任何行指向这份文件，删
        write.add_done_callback(lambda _t: local.unlink(missing_ok=True))
        raise
    row = await asyncio.to_thread(store.get_document, doc_id)
    # 落库成功后、回读之前被用户删了：文件已随行一起清掉，按「文档已删除」处理（refresh 计为 skipped）。
    # SQLite 的 INTEGER PRIMARY KEY 会复用刚删掉的最大 id，所以 None 之外还要核身份：同库、同网盘路径。
    if row is None or row["kb_id"] != kb_id or row["source_type"] != "bos" or row["source_path"] != path:
        raise BosSourceError("文档已被删除", status_code=410)
    return row


_BOS_EXPAND_MAX_FILES = 200
_BOS_EXPAND_MAX_DEPTH = 5
_BOS_EXPAND_MAX_DIRS = 100  # 一次导入最多列多少个目录：目录多、支持的文件少（比如照片库）时不能无限发请求


async def _expand_bos_paths(bos: BosFiles, paths: list[str], allowed_ext: frozenset[str] = SUPPORTED_EXT) -> tuple[list[str], list[FromBosError]]:
    """把用户选的路径展开成文件列表：目录递归列出里面支持的文件，文件原样。

    三个预算：文件 200 个、目录 100 个（= list 请求数）、5 层。任何一个耗尽后，剩下的选择项
    都进 errors 提示分批，不能悄悄漏掉。"""
    files: list[str] = []
    errors: list[FromBosError] = []
    seen: set[str] = set()
    visited_dirs: set[str] = set()  # 先勾子目录再勾父目录：子树不列第二遍，别白花目录预算
    dirs_listed = 0

    def full() -> bool:
        return len(files) >= _BOS_EXPAND_MAX_FILES

    def add_file(p: str, *, origin: str) -> bool:
        if p in seen:
            return True
        if full():
            errors.append(FromBosError(path=origin, error=f"一次最多导入 {_BOS_EXPAND_MAX_FILES} 个文件，这一项没有导完，请分批"))
            return False
        seen.add(p)
        files.append(p)
        return True

    async def walk(client, path: str, depth: int, origin: str) -> bool:
        """返回 False 表示预算耗尽、这棵目录没走完。"""
        nonlocal dirs_listed
        if depth > _BOS_EXPAND_MAX_DEPTH:
            errors.append(FromBosError(path=path, error=f"目录层级超过 {_BOS_EXPAND_MAX_DEPTH} 层，未进入"))
            return True
        if path in visited_dirs:
            return True
        if dirs_listed >= _BOS_EXPAND_MAX_DIRS:
            errors.append(FromBosError(path=origin, error=f"一次最多展开 {_BOS_EXPAND_MAX_DIRS} 个目录，这一项没有导完，请分批"))
            return False
        visited_dirs.add(path)  # 真正列过才算 visited：预算不够没列的，之后被单独选中时还要能报错
        dirs_listed += 1
        try:
            listing = await bos.list_dir(path, client)
        except BosSourceError as exc:
            errors.append(FromBosError(path=path, error=str(exc)))
            return True
        for item in listing.get("items") or []:
            p = str(item.get("path") or "").lstrip("/")
            if not p:
                continue
            if item.get("is_dir"):
                if not await walk(client, p, depth + 1, origin):
                    return False
            elif PurePosixPath(p).suffix.lower() in allowed_ext:
                if not add_file(p, origin=origin):
                    return False
        return True

    async with bos.client() as client:
        for p in paths:
            if p in seen or p in visited_dirs:
                continue  # 前面的目录展开已经覆盖了它，不重复导也不报「未处理」
            if full():
                errors.append(FromBosError(path=p, error=f"一次最多导入 {_BOS_EXPAND_MAX_FILES} 个文件，这一项未处理，请分批"))
                continue
            try:
                st = await bos.stat_any(client, p)
            except BosSourceError as exc:
                errors.append(FromBosError(path=p, error=str(exc)))
                continue
            if st.get("is_dir"):
                await walk(client, p, 1, p)
            else:
                add_file(p, origin=p)
    return files, errors


@router.post("/{kb_id}/documents/from-bos", response_model=FromBosOut, status_code=202)
async def add_documents_from_bos(
    kb_id: int, body: FromBosIn, request: Request, user_id: str | None = Depends(require_write_access),
):
    """从 Blade OS 网盘选文件复制进库（一次性复制，之后靠「刷新」跟进）。逐个尽力而为，失败的单独列出来。"""
    kb = await _get_kb_or_404(kb_id, user_id)
    _require_edit(kb, user_id)
    bos = BosFiles.from_request(request)
    out = FromBosOut()
    # 选的可能是目录：先展开成文件列表（目录递归、只收支持的类型、封顶 200）
    expanded, expand_errors = await _expand_bos_paths(bos, [x.lstrip("/") for x in body.paths if x.strip()], _supported_ext(kb))
    out.errors.extend(expand_errors)
    total = 0  # 整批字节上限和 multipart 上传一致：50 个路径 × 50MB 不能绕过 200MB 的卷保护
    async with _quota_lock(user_id), bos.client() as client:
        is_admin = await bo_authz.is_platform_admin(request, fresh=True)
        quota_left = await _quota_left(user_id, is_admin)
        quota_delta = 0  # 配额看净增量（替换只算差额），和 200MB 的传输预算 total 分开记
        bos_src = await _source(kb_id, "bos") if quota_left is not None else None
        # 只去掉开头的 /，不动空白：网盘里合法的文件名可以以空格开头/结尾，改了就指向别的文件
        for p in dict.fromkeys(expanded):
            try:
                async with _bos_lock(kb_id, p):
                    prev = 0 if bos_src is None else await asyncio.to_thread(get_store().document_size_by_path, bos_src["id"], p)
                    doc = await _pull_from_bos(
                        bos, client, kb_id, p, budget=_MAX_UPLOAD_BATCH_BYTES - total,
                        quota_left=None if quota_left is None else quota_left - quota_delta + prev,
                        quota_msg=_quota_message(is_admin, quota_left or 0),
                    )
                    quota_delta += int(doc["size"]) - prev
                total += int(doc["size"])
                out.documents.append(_doc_out(doc))
            except BosSourceError as exc:
                out.errors.append(FromBosError(path=p, error=str(exc)))
    if out.documents:
        get_indexer().kick()
    return out


async def _refresh_one(bos: BosFiles, client, doc: dict, *, budget: int | None = None) -> tuple[str, int]:
    """返回 (状态, 本次下载的字节数)。budget 给了就是这一批剩余的字节预算，不够不拉。"""
    doc_id = int(doc["id"])
    async with _bos_lock(int(doc["kb_id"]), doc["source_path"]):
        # 拿到锁之后重读一次：前一个重叠的刷新可能已经把行更新了。重读到的必须还是同一份
        # 文档（同库、同网盘路径、同来源）——等锁期间被删又被 SQLite 复用了 id 的话就是别的文档，跳过。
        fresh = await asyncio.to_thread(get_store().get_document, doc_id)
        if not fresh or (fresh["kb_id"], fresh["source_type"], fresh["source_path"]) != (
            doc["kb_id"], doc["source_type"], doc["source_path"]
        ):
            return "skipped", 0
        return await _refresh_one_locked(bos, client, fresh, budget=budget)


async def _refresh_one_locked(bos: BosFiles, client, doc: dict, *, budget: int | None = None) -> tuple[str, int]:
    store = get_store()
    if doc["source_type"] != "bos":
        return "skipped", 0
    try:
        st = await bos.stat(client, doc["source_path"])
    except BosSourceError as exc:
        if exc.status_code == 404:
            ok = await asyncio.to_thread(store.mark_source_missing, int(doc["id"]), expect=doc)
            return ("source_missing" if ok else "skipped"), 0
        raise
    if st.mtime == doc["mtime"] and st.size == doc["size"] and doc["status"] in ("ready", "pending", "indexing"):
        return "unchanged", 0
    try:
        row = await _pull_from_bos(bos, client, int(doc["kb_id"]), doc["source_path"], st=st, budget=budget, doc=doc)
    except BosSourceError as exc:
        if exc.status_code == 404:  # stat 之后、download 之前被删了：和 stat 404 一样处理
            ok = await asyncio.to_thread(store.mark_source_missing, int(doc["id"]), expect=doc)
            return ("source_missing" if ok else "skipped"), 0
        if exc.status_code == 410:  # 文档本身在刷新期间被用户删了：没什么可做的
            return "skipped", 0
        raise
    return "queued", int(row["size"])


@router.post("/{kb_id}/documents/{doc_id}/refresh", response_model=RefreshOut)
async def refresh_document(kb_id: int, doc_id: int, request: Request, user_id: str | None = Depends(require_write_access)):
    """从网盘重新拉一次：mtime+size 没变就跳过；网盘里没了标 source_missing，让用户决定删不删。"""
    kb = await _get_kb_or_404(kb_id, user_id)
    _require_edit(kb, user_id)
    doc = await _get_doc_or_404(kb_id, doc_id, user_id)
    if doc["source_type"] != "bos":
        raise HTTPException(status.HTTP_409_CONFLICT, "手动上传的文档没有网盘来源，请重新上传")
    if _worker_busy(doc):
        raise HTTPException(status.HTTP_409_CONFLICT, "文档正在索引中，请稍后再试")
    bos = BosFiles.from_request(request)
    try:
        async with bos.client() as client:
            result, _ = await _refresh_one(bos, client, doc)
    except BosSourceError as exc:
        raise HTTPException(exc.status_code or status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    if result == "skipped":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "文档已被删除")
    if result == "queued":
        get_indexer().kick()
    return RefreshOut(status=result)  # type: ignore[arg-type]


@router.post("/{kb_id}/refresh", response_model=RefreshAllOut)
async def refresh_all(kb_id: int, request: Request, user_id: str | None = Depends(require_write_access)):
    """全部网盘来源刷新一遍。"""
    kb = await _get_kb_or_404(kb_id, user_id)
    _require_edit(kb, user_id)
    bos = BosFiles.from_request(request)
    out = RefreshAllOut()
    docs = await asyncio.to_thread(get_store().list_bos_documents, kb_id)
    total = 0  # 整批字节上限同 from-bos：很多小文件同时变大不能一次拉几十 GB
    async with bos.client() as client:
        for doc in docs:
            if _worker_busy(doc):
                # 正在索引的这份不动（换文件会让 worker 的 CAS 白跑）；如实报 skipped，
                # 让用户知道要再刷一次，而不是谎称 unchanged。
                out.skipped += 1
                continue
            try:
                r, n = await _refresh_one(bos, client, doc, budget=_MAX_UPLOAD_BATCH_BYTES - total)
                total += n
                setattr(out, r, getattr(out, r) + 1)
            except BosSourceError as exc:
                out.errors.append(FromBosError(path=doc["source_path"], error=str(exc)))
    if out.queued:
        get_indexer().kick()
    return out


@router.delete("/{kb_id}/documents/{doc_id}", status_code=204)
async def delete_document(kb_id: int, doc_id: int, user_id: str | None = Depends(require_write_access)):
    kb = await _get_kb_or_404(kb_id, user_id)
    _require_edit(kb, user_id)
    store = get_store()
    doc = await asyncio.to_thread(store.get_document, doc_id)
    if not doc or doc["kb_id"] != kb_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "文档不存在")
    if kb.get("engine", "local") != "local":
        if doc.get("external_doc_id"):
            await _external_call(kb, lambda e, c: e.delete_doc(c, kb["external_kb_id"], doc["external_doc_id"]), "删除平台侧文档")
        # 删远端期间行可能被同名重传换成了新内容（远端 id 可能还没来得及换）：不能把行删了让新远端成孤儿
        if not await asyncio.to_thread(store.delete_document, doc_id, expect=doc):
            raise HTTPException(status.HTTP_409_CONFLICT, "文档刚被重新上传，请刷新后再删")
        return None
    await asyncio.to_thread(store.delete_document, doc_id)
    return None


@router.post("/{kb_id}/documents/{doc_id}/reindex", status_code=202)
async def reindex_document(kb_id: int, doc_id: int, user_id: str | None = Depends(require_write_access)):
    kb = await _get_kb_or_404(kb_id, user_id)
    _require_edit(kb, user_id)
    store = get_store()
    doc = await asyncio.to_thread(store.get_document, doc_id)
    if not doc or doc["kb_id"] != kb_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "文档不存在")
    if not doc["local_path"]:
        raise HTTPException(status.HTTP_409_CONFLICT, "文档没有源文件，无法重新索引；请重新上传")
    if doc["status"] == "source_missing":
        raise HTTPException(status.HTTP_409_CONFLICT, "网盘里已不存在这份文件，不能重建索引；请从网盘刷新或删除该文档")
    if _worker_busy(doc):
        # 正在跑的 worker 拿着 claim() 时的快照；这时候把行改回 pending 会让它随后的 CAS
        # 校验失败、白跑一轮。索引中直接拒绝，等它跑完（很快）再重试。
        raise HTTPException(status.HTTP_409_CONFLICT, "文档正在索引中，请稍后再试")
    if kb.get("engine", "local") != "local":
        # 外部引擎：删远端（404 视为成功）→ 同一条 UPDATE 清远端 id + 打回 pending → worker 重传
        if doc.get("external_doc_id"):
            await _external_call(kb, lambda e, c: e.delete_doc(c, kb["external_kb_id"], doc["external_doc_id"]), "删除平台侧文档")
        if not await asyncio.to_thread(store.reset_for_reindex, doc_id, expect=doc):
            raise HTTPException(status.HTTP_409_CONFLICT, "文档刚被重新上传，请刷新后再试")
    else:
        await asyncio.to_thread(store.set_document_status, doc_id, "pending")
    get_indexer().kick()
    return {"ok": True}


# ---------------------------------------------------------------- search
@router.post("/{kb_id}/search", response_model=SearchOut)
async def search_one(
    kb_id: int, body: SearchIn, user_id: str | None = Depends(kb_reader), admin: bool = Depends(kb_admin)
):
    await _get_kb_or_404(kb_id, user_id, admin=admin)  # 管理员审核时要能在待审库里试搜
    return await _search(body, user_id, kb_id=kb_id)


async def _search(body: SearchIn, user_id: str | None, *, kb_id: int | None) -> SearchOut:
    t0 = time.perf_counter()
    store = get_store()
    visible = set(await asyncio.to_thread(store.visible_kb_ids, user_id))
    if kb_id is not None:
        ids = [kb_id]
    elif body.kb_ids:
        ids = [i for i in body.kb_ids if i in visible]
    else:
        ids = await asyncio.to_thread(store.default_scope_kb_ids, user_id)  # 自己的 + 已安装的
    if not ids:
        return SearchOut(took_ms=0, hits=[])

    kbs = await asyncio.to_thread(store.get_collections, ids)
    local_ids = [int(k["id"]) for k in kbs if k.get("engine", "local") == "local"]
    external = [k for k in kbs if k.get("engine", "local") != "local"]
    hits: list[Hit] = []
    if local_ids:
        from .embedding import EmbeddingUnavailable

        try:
            hits = await asyncio.to_thread(
                store.search,
                kb_ids=local_ids,
                query=body.q,
                top_k=body.top_k,
                doc_ids=body.filters.doc_ids or None,
                path_prefix=body.filters.path_prefix,
                rerank=body.rerank,
            )
        except EmbeddingUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
    if external:
        ext_hits = await search_external(
            store, external, body.q, body.top_k,
            doc_ids=body.filters.doc_ids or None, path_prefix=body.filters.path_prefix,
        )
        hits = _interleave(hits, ext_hits, body.top_k)
    hub_base = _hub_public_base()
    return SearchOut(
        took_ms=int((time.perf_counter() - t0) * 1000),
        hits=[_hit_out(h, hub_base) for h in hits],
    )
