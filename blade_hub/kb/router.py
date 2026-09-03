"""/api/kb —— 契约见 docs/knowledge-base-design.md §3。"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile, status

from ..auth.deps import optional_user_id_strict_token, require_write_access
from ..config import settings
from ..endpoints import public_service_url

from .deps import Caller, require_service, user_or_service
from .embedding import get_embedder, get_reranker, NoneEmbedder
from .parse import SUPPORTED_EXT
from .pipeline import content_url_allowed, get_indexer, get_store, notify_bos_unsubscribe
from .schemas import (
    CollectionCreate,
    CollectionDetail,
    CollectionOut,
    CollectionUpdate,
    DocumentOut,
    HitOut,
    KBEventsIn,
    SearchIn,
    SearchOut,
    SharesIn,
    SourceCreateBosFile,
    SourceOut,
)
from .store import Hit

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/kb", tags=["kb"])

_MAX_UPLOAD_BYTES = 50 * 1024 * 1024
# 单文件上限挡不住"很多个各自合规的文件"：一个 multipart 请求可以塞任意多个 50MB 文件，
# 整批在 kick indexer 之前就全落到 kb_files_dir 了，足以撑爆数据卷（连带打挂库和服务）。
# 所以再加一层整批的件数 + 总字节上限。
_MAX_UPLOAD_FILES = 50
_MAX_UPLOAD_BATCH_BYTES = 200 * 1024 * 1024
async def kb_reader(request: Request) -> str | None:
    """读路由：auth 开着必须登录（匿名不能看别人的库）；auth 关着（本地模式）返回 None=全可见。"""
    uid = await optional_user_id_strict_token(request)
    if uid is None and settings.auth_enabled():
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Unauthorized")
    return uid



# ---------------------------------------------------------------- helpers
async def _get_kb_or_404(kb_id: int, user_id: str | None, *, anonymous_ok: bool = True) -> dict:
    store = get_store()
    kb = await asyncio.to_thread(store.get_collection, kb_id)
    if kb is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "知识库不存在")
    visible = await asyncio.to_thread(store.visible_kb_ids, user_id)
    if kb_id not in visible:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "知识库不存在")
    return kb


def _require_edit(kb: dict, user_id: str | None) -> None:
    if not get_store().can_edit(kb, user_id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "只有创建者可以修改该知识库")


def _map_external_subject(subject: str) -> str | None:
    """外部 casdoor sub → bh 内部 user_id（服务票入口用）。auth 关着时原样返回。"""
    if not settings.auth_enabled():
        return subject
    from ..auth.db import get_user_db

    udb = get_user_db()
    uid = udb.find_user_id_by_provider_user_id(subject)
    if uid:
        return uid
    # 兜底：有的部署 bh 内部 id 直接等于 sub（如测试 mock 或未走 bo 委托），按内部 id 认。
    return subject if udb.get_by_id(subject) else None


def _resolve_user_id(name_or_id: str) -> str | None:
    """bh 用户名 → id；不是用户名就当 id（须存在）。auth 关着时原样接受。"""
    if not settings.auth_enabled():
        return name_or_id
    from ..auth.db import get_user_db

    udb = get_user_db()
    uid = udb.find_user_id_by_username(name_or_id)
    if uid:
        return uid
    return name_or_id if udb.get_by_id(name_or_id) else None


def _display_names(user_ids: list[str]) -> list[str]:
    if not settings.auth_enabled():
        return user_ids
    from ..auth.db import get_user_db

    udb = get_user_db()
    out = []
    for uid in user_ids:
        u = udb.get_by_id(uid)
        out.append(u.username if u else uid)
    return out


def _bos_public_base() -> str:
    """浏览器可达的 bos 地址：走公开投影 public_service_url("os")。没配就是没配——
    不拿内部投影顶、不按请求 host 推导端口（线上部署方案 RFC v2.1：两个投影独立，
    互不回退/推导；预览链接是给浏览器点的用户可见地址，必须走公开投影）。"""
    return (public_service_url("os") or "").rstrip("/")


def _preview_url(hit: Hit, bos_base: str) -> str | None:
    if hit.source_type != "bos_file" or not bos_base:
        return None
    url = f"{bos_base}/#open-app?id=file-preview&path={quote(hit.path, safe='')}"
    page = hit.meta.get("page")
    if page:
        url += f"&page={page}"
    return url


def _hit_out(h: Hit, bos_base: str, rerank: float | None = None) -> HitOut:
    return HitOut(
        chunk_id=h.chunk_id,
        kb_id=h.kb_id,
        kb_name=h.kb_name,
        doc_id=h.doc_id,
        title=h.title,
        path=h.path,
        score=h.score,
        bm25=h.bm25,
        vector=h.vector,
        rerank=rerank,
        text=h.text,
        meta=h.meta,
        preview_url=_preview_url(h, bos_base),
    )


# ---------------------------------------------------------------- collections
@router.get("", response_model=list[CollectionOut])
async def list_collections(user_id: str | None = Depends(kb_reader)):
    rows = await asyncio.to_thread(get_store().list_collections, user_id)
    return [CollectionOut(**r) for r in rows]


@router.post("", response_model=CollectionOut, status_code=201)
async def create_collection(body: CollectionCreate, user_id: str | None = Depends(require_write_access)):
    store = get_store()
    try:
        row = await asyncio.to_thread(
            store.create_collection,
            owner_user_id=user_id,
            name=body.name,
            description=body.description,
            visibility=body.visibility,
        )
    except Exception as exc:  # UNIQUE
        if "UNIQUE" in str(exc):
            raise HTTPException(status.HTTP_409_CONFLICT, f"已有同名知识库: {body.name}") from exc
        raise
    return CollectionOut(**row)


@router.get("/sources/lookup")
async def lookup_sources(
    paths: list[str] = Query(..., description="重复传参：?paths=a&paths=b"),
    user_id: str | None = Depends(kb_reader),
):
    """哪些路径已经在（调用方可见的）知识库里——bos 文件管理器画「已入库」角标用。

    用重复的 ``paths`` 参数而不是逗号分隔：文件名和目录名里合法地可以带逗号
    （``docs/Q1,Q2/report.pdf``），而 FastAPI 在我们拿到值之前就已经把查询串解码了，
    所以调用方就算把逗号百分号编码也救不回来——照样会被切成两个不相干的路径，真实文件
    反而标不出已入库。分隔符方案在这里没有可用的转义，所以直接换成结构化的重复传参。
    """
    items = [p for p in paths if p]
    return await asyncio.to_thread(get_store().lookup_paths, user_id, items)


@router.post("/search", response_model=SearchOut)
async def search_all(body: SearchIn, user_id: str | None = Depends(kb_reader)):
    return await _search(body, user_id, kb_id=None)


@router.get("/{kb_id}", response_model=CollectionDetail)
async def get_collection(kb_id: int, user_id: str | None = Depends(kb_reader)):
    kb = await _get_kb_or_404(kb_id, user_id)
    store = get_store()
    sources = await asyncio.to_thread(store.list_sources, kb_id)
    counts = await asyncio.to_thread(store.status_counts, kb_id)
    listing = await asyncio.to_thread(store.list_collections, user_id)
    me = next((r for r in listing if r["id"] == kb_id), kb)
    # 分享名单只给 owner：被分享者之间互相枚举、public 库被任何登录用户枚举，都是
    # 不必要的信息泄露。只读访问者拿到空列表（字段保留，前端不用分支）。
    shares: list[str] = []
    if store.can_edit(kb, user_id):
        rows = await asyncio.to_thread(store.list_shares, kb_id)
        shares = _display_names([r["recipient_user_id"] for r in rows])
    return CollectionDetail(
        **{**kb, "doc_count": me.get("doc_count", 0), "ready_count": me.get("ready_count", 0)},
        sources=[SourceOut(**s) for s in sources],
        status=counts,
        shares=shares,
    )


@router.patch("/{kb_id}", response_model=CollectionOut)
async def update_collection(kb_id: int, body: CollectionUpdate, user_id: str | None = Depends(require_write_access)):
    kb = await _get_kb_or_404(kb_id, user_id)
    _require_edit(kb, user_id)
    fields = body.model_dump(exclude_none=True)
    try:
        row = await asyncio.to_thread(get_store().update_collection, kb_id, **fields)
    except Exception as exc:  # UNIQUE：改成自己已有的重名，和创建接口一样翻成 409 而不是 500
        if "UNIQUE" in str(exc):
            raise HTTPException(
                status.HTTP_409_CONFLICT, f"已有同名知识库: {fields.get('name', '')}"
            ) from exc
        raise
    return CollectionOut(**row)  # type: ignore[arg-type]


@router.delete("/{kb_id}", status_code=204)
async def delete_collection(kb_id: int, user_id: str | None = Depends(require_write_access)):
    """级联删文档、切片、源文件；源文件目录一并清掉。"""
    kb = await _get_kb_or_404(kb_id, user_id)
    _require_edit(kb, user_id)
    subs = await asyncio.to_thread(get_store().delete_collection, kb_id)
    await notify_bos_unsubscribe(subs)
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
async def kb_status(kb_id: int, user_id: str | None = Depends(kb_reader)):
    await _get_kb_or_404(kb_id, user_id)
    counts = await asyncio.to_thread(get_store().status_counts, kb_id)
    return {"documents": counts, "vector_enabled": get_store().vector_enabled}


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
    """
    await _get_kb_or_404(kb_id, user_id)
    store = get_store()
    rows = await asyncio.to_thread(store.list_documents, kb_id, status=status_, limit=limit, offset=offset)
    total = await asyncio.to_thread(store.count_documents, kb_id, status=status_)
    if response is not None:
        response.headers["X-Total-Count"] = str(total)
    return [DocumentOut(**r, reindexable=bool(r["content_url"] or r["local_path"])) for r in rows]


# ---------------------------------------------------------------- shares
@router.post("/{kb_id}/shares", status_code=204)
async def add_shares(kb_id: int, body: SharesIn, user_id: str | None = Depends(require_write_access)):
    kb = await _get_kb_or_404(kb_id, user_id)
    _require_edit(kb, user_id)
    store = get_store()
    ids: list[str] = []
    for r in body.recipients:
        r = r.strip()
        if not r:
            continue
        uid = _resolve_user_id(r)
        if uid is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"用户不存在: {r}")
        ids.append(uid)
    # private → shared 的翻转在 store.add_shares 里跟写名单一起做（见那里的说明）。
    await asyncio.to_thread(store.add_shares, kb_id, ids, user_id or "")
    return None


@router.delete("/{kb_id}/shares/{recipient}", status_code=204)
async def remove_share(kb_id: int, recipient: str, user_id: str | None = Depends(require_write_access)):
    kb = await _get_kb_or_404(kb_id, user_id)
    _require_edit(kb, user_id)
    uid = _resolve_user_id(recipient) or recipient
    await asyncio.to_thread(get_store().remove_share, kb_id, uid)
    return None


# ---------------------------------------------------------------- sources
@router.post("/{kb_id}/sources", response_model=SourceOut, status_code=201)
async def add_bos_source(kb_id: int, body: SourceCreateBosFile, caller: Caller = Depends(user_or_service)):
    """bos_file 来源：bos 建完订阅后调（服务票 + owner_user_id），或用户票直接调。

    服务票带的 owner_user_id 是**外部 casdoor sub**（bos 手里只有它）；bh 内部用自己
    生成的短 user_id，须先经 oauth 映射翻译，否则可见性判定必然 404（库 owner 存的是内部 id）。"""
    if caller.is_service:
        if not body.owner_user_id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "服务票调用需带 owner_user_id")
        user_id = _map_external_subject(body.owner_user_id)
        if user_id is None:
            raise HTTPException(
                status.HTTP_404_NOT_FOUND,
                f"未知用户身份（该 sub 尚未在本系统登录过）: {body.owner_user_id}",
            )
    else:
        user_id = caller.user_id
    kb = await _get_kb_or_404(kb_id, user_id)
    _require_edit(kb, user_id)
    store = get_store()
    # 幂等靠库里的唯一约束 + ON CONFLICT，不做"先查后插"——bos 并发重试时两个请求会
    # 双双查到"不存在"然后各插一条，产生重复的活跃 source（之后按 subscription 删只
    # 删得掉一条，另一条继续收事件）。
    row = await asyncio.to_thread(
        store.add_bos_source_idempotent,
        kb_id,
        root_path=body.root_path,
        subscription_id=body.subscription_id,
    )
    return SourceOut(**{**row, "doc_count": 0})


_UPLOAD_READ_CHUNK = 1024 * 1024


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


async def _upload_source(kb_id: int) -> dict:
    # 幂等交给库里的唯一索引 + ON CONFLICT：原来的"先 list 再 add"在两个上传请求并发
    # 打到同一个还没有 upload source 的库时，会双双查到"没有"然后各建一条，之后同名文件
    # 并发上传就落成两份内容冲突的文档，而不是覆盖语义。
    return await asyncio.to_thread(get_store().get_or_create_upload_source, kb_id)


@router.post("/{kb_id}/upload", response_model=list[DocumentOut], status_code=202)
async def upload_files(
    kb_id: int,
    files: list[UploadFile] = File(...),
    user_id: str | None = Depends(require_write_access),
):
    """无 bos 时的兜底：直接传文件进库。"""
    kb = await _get_kb_or_404(kb_id, user_id)
    _require_edit(kb, user_id)
    src = await _upload_source(kb_id)
    store = get_store()
    updir = Path(settings.kb_files_dir) / str(kb_id)
    updir.mkdir(parents=True, exist_ok=True)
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
    try:
        for f in files:
            name = PurePosixPath(f.filename or "file").name
            if PurePosixPath(name).suffix.lower() not in SUPPORTED_EXT and PurePosixPath(name).suffix:
                raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, f"不支持的文件类型: {name}")
            data = await _read_bounded(f, _MAX_UPLOAD_BYTES, name)
            # 总量在**写盘之前**判：单文件已被 _read_bounded 卡在 50MB，所以内存占用有界，
            # 而磁盘占用严格不超过上限（不会先写下去再发现超了）。
            total += len(data)
            if total > _MAX_UPLOAD_BATCH_BYTES:
                raise HTTPException(
                    status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                    f"整批超过 {_MAX_UPLOAD_BATCH_BYTES // (1024 * 1024)}MB 上限",
                )
            local = updir / f"{uuid.uuid4().hex}_{name}"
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
            doc_id, _ = await asyncio.to_thread(
                store.upsert_document,
                kb_id=kb_id,
                source_id=src["id"],
                path=name,
                title=name,
                mtime=int(time.time()),
                size=size,
                local_path=str(local),
                force=True,  # 上传同名文件就是要覆盖，不做 mtime/size 去重
            )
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


@router.delete("/{kb_id}/sources/{source_id}", status_code=204)
async def delete_source(kb_id: int, source_id: int, user_id: str | None = Depends(require_write_access)):
    """用户解绑来源。服务侧（bos）请走 by-subscription 端点，只能动自己订阅对应的来源。"""
    kb = await _get_kb_or_404(kb_id, user_id)
    _require_edit(kb, user_id)
    store = get_store()
    src = await asyncio.to_thread(store.get_source, source_id)
    if not src or src["kb_id"] != kb_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "来源不存在")
    await asyncio.to_thread(store.delete_source, source_id)
    if src["type"] == "bos_file" and src["bos_subscription_id"]:
        await notify_bos_unsubscribe([src["bos_subscription_id"]])
    return None


@router.delete("/{kb_id}/sources/by-subscription/{subscription_id}", status_code=204)
async def delete_source_by_subscription(
    kb_id: int, subscription_id: str, caller: Caller = Depends(require_service)
):
    """bos 侧用户撤订阅 → 通知 bh 解绑该来源（服务票）。找不到也 204（幂等）。"""
    store = get_store()
    src = await asyncio.to_thread(store.find_source_by_subscription, kb_id, subscription_id)
    if src is not None:
        await asyncio.to_thread(store.delete_source, src["id"])
    return None


@router.delete("/{kb_id}/documents/{doc_id}", status_code=204)
async def delete_document(kb_id: int, doc_id: int, user_id: str | None = Depends(require_write_access)):
    kb = await _get_kb_or_404(kb_id, user_id)
    _require_edit(kb, user_id)
    store = get_store()
    doc = await asyncio.to_thread(store.get_document, doc_id)
    if not doc or doc["kb_id"] != kb_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "文档不存在")
    await asyncio.to_thread(store.delete_document_by_path, doc["source_id"], doc["path"])
    return None


@router.post("/{kb_id}/documents/{doc_id}/reindex", status_code=202)
async def reindex_document(kb_id: int, doc_id: int, user_id: str | None = Depends(require_write_access)):
    kb = await _get_kb_or_404(kb_id, user_id)
    _require_edit(kb, user_id)
    store = get_store()
    doc = await asyncio.to_thread(store.get_document, doc_id)
    if not doc or doc["kb_id"] != kb_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "文档不存在")
    if not doc["content_url"] and not doc["local_path"]:
        raise HTTPException(status.HTTP_409_CONFLICT, "文档没有可用的内容来源，无法重新索引；请重新上传")
    if doc["status"] == "indexing":
        # 正在跑的 worker 拿着 claim() 时的快照；这时候把行改回 pending 会让它随后的 CAS
        # 校验失败、白跑一轮。索引中直接拒绝，等它跑完（很快）再重试。
        raise HTTPException(status.HTTP_409_CONFLICT, "文档正在索引中，请稍后再试")
    await asyncio.to_thread(store.set_document_status, doc_id, "pending")
    get_indexer().kick()
    return {"ok": True}


# ---------------------------------------------------------------- events (bos → bh)
@router.post("/{kb_id}/events", status_code=202)
async def ingest_events(kb_id: int, body: KBEventsIn, caller: Caller = Depends(require_service)):
    store = get_store()
    kb = await asyncio.to_thread(store.get_collection, kb_id)
    if kb is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "知识库不存在")
    src = await asyncio.to_thread(store.find_source_by_subscription, kb_id, body.subscription_id)
    if src is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "订阅不存在或已撤销")
    # 先整批校验、再整批应用：混着做的话「第 3 条 content_url 非法」会变成前两条已经
    # 提交生效、后面的合法事件全被跳过、响应里还没有 accepted 计数——发送方若把校验
    # 失败当作不可重试就会丢掉后半段，并且看到一个没有文档说明的部分生效状态。
    # content_url 的 origin 必须是配置的 bos。真正的安全硬门在 pipeline._fetch 里，
    # 这里是让误配/攻击在入队前就对调用方可见。
    for ev in body.events:
        if ev.op != "upsert":
            continue
        if PurePosixPath(ev.path).suffix.lower() not in SUPPORTED_EXT:
            continue  # 和下面的应用循环一致：这类事件本来就会被跳过，不该在这里判错
        if not ev.content_url:
            # 空 content_url 以前直接放行：事件被算作已接受、返回 202 并入队，然后
            # _fetch() 必然因为"没有可拉取的内容来源"把文档标成 failed。等于畸形批次
            # 拿到成功响应，却在库里留下一堆注定失败的文档。这里当场拒掉。
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                f"upsert 事件缺少 content_url: {ev.path[:80]}",
            )
        if not content_url_allowed(ev.content_url):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                f"content_url 不在允许的 bos origin 内: {ev.content_url[:80]}",
            )
    accepted = 0
    queued = 0
    for ev in body.events:
        if ev.op == "upsert":
            if PurePosixPath(ev.path).suffix.lower() not in SUPPORTED_EXT:
                continue  # 图片/压缩包等直接跳过，不算错
            _, changed = await asyncio.to_thread(
                store.upsert_document,
                kb_id=kb_id,
                source_id=src["id"],
                path=ev.path,
                title=PurePosixPath(ev.path).name,
                mtime=ev.mtime,
                size=ev.size,
                content_url=ev.content_url,
            )
            accepted += 1
            queued += int(changed)
        elif ev.op == "delete":
            if await asyncio.to_thread(store.delete_document_by_path, src["id"], ev.path):
                accepted += 1
        elif ev.op == "rename":
            if ev.old_path and await asyncio.to_thread(store.rename_document, src["id"], ev.old_path, ev.path):
                accepted += 1
    await asyncio.to_thread(store.touch_source, src["id"])
    if queued:
        get_indexer().kick()
    return {"accepted": accepted, "queued": queued}


# ---------------------------------------------------------------- search
@router.post("/{kb_id}/search", response_model=SearchOut)
async def search_one(kb_id: int, body: SearchIn, user_id: str | None = Depends(kb_reader)):
    await _get_kb_or_404(kb_id, user_id)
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
        ids = sorted(visible)
    if not ids:
        return SearchOut(took_ms=0, hits=[])

    qvec = None
    if body.mode != "bm25" and store.vector_enabled:
        emb = get_embedder()
        if not isinstance(emb, NoneEmbedder):
            try:
                vecs = await emb.embed([body.q])
                qvec = vecs[0] if vecs else None
            except Exception as exc:
                logger.warning("kb: 查询 embedding 失败，退化 BM25: %s", exc)
    mode = body.mode
    if mode == "vector" and qvec is None:
        mode = "bm25"

    do_rerank = body.rerank and get_reranker() is not None
    want = max(body.top_k * 2, 10) if do_rerank else body.top_k
    hits = await asyncio.to_thread(
        store.search,
        kb_ids=ids,
        query=body.q,
        query_vec=qvec,
        top_k=want,
        mode=mode,
        doc_ids=body.filters.doc_ids or None,
        path_prefix=body.filters.path_prefix,
    )
    scores: list[float | None] = [None] * len(hits)
    if do_rerank and hits:
        rr = get_reranker()
        if rr is not None:
            try:
                s = await rr.rerank(body.q, [h.text for h in hits])
                order = sorted(range(len(hits)), key=lambda i: s[i], reverse=True)
                hits = [hits[i] for i in order]
                scores = [s[i] for i in order]
            except Exception as exc:
                logger.warning("kb: rerank 失败，按融合分返回: %s", exc)
    hits = hits[: body.top_k]
    scores = scores[: body.top_k]
    bos_base = _bos_public_base()
    return SearchOut(
        took_ms=int((time.perf_counter() - t0) * 1000),
        hits=[_hit_out(h, bos_base, scores[i]) for i, h in enumerate(hits)],
    )
