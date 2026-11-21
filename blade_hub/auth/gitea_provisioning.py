"""Casdoor 用户首次出现时，自动在 Gitea 里创建对应账号并签 PAT。

调用入口是 ``ensure_gitea_user``，由 ``BladeHubProvisioner.provision_user``
在每个受保护请求触发；做了 fast path 检查，已签 PAT 的用户直接 return。

幂等 + 可恢复:
    凭证有两种"已落库"形态——pending（仅 gitea_username）/ ready（username + PAT）。
    任一阶段失败下次重试时复用已写入的 username，绝不为同一个 user_id 创建第二个
    Gitea 账号。username 跨进程互斥由 oauth_accounts 上的 UNIQUE INDEX 提供，
    单进程并发由模块级 asyncio.Lock 串行化。

失败语义:
    - Gitea 未配置（base_url/admin_token 缺）→ 静默跳过，登录照常完成。
    - PAT_ENCRYPTION_KEY 未配置 → 跳过且不做任何远端写入（避免孤儿账号）。
    - Gitea 调用失败 → log error 但不抛——用户能登录，写操作在后续端点报错。
"""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
import time
from contextlib import contextmanager
from contextvars import ContextVar

import httpx
from blade_auth_client import CasdoorClaims

from ..config import settings
from ..endpoints import service_url
from ..gitea import service as gitea_service
from ..gitea.crypto import assert_encryption_ready, decrypt_pat, encrypt_pat
from ..gitea.errors import GiteaError, GiteaNotFound
from ..gitea.runtime import get_gitea_client
from .db import User, UserDB
from .models import AUTOMATIC_INSTALL_SOURCES, AUTOMATIC_REMOVED_SOURCES, LEGACY_CUTOVER_DONE

logger = logging.getLogger(__name__)

# 改名 blade_hub 后**故意保留** "skill-registry":这是每个用户在 Gitea 建的 PAT 名,
# 改了幂等检查按新名找不到旧 PAT、会给老用户重复建 PAT 留孤儿。别跟随品牌改。
PAT_TOKEN_NAME = "skill-registry"

# PAT scope 版本——改 PAT_SCOPES 时 +1。落库的 gitea_pat_scope_version 落后此值
# 即触发重签。重签用固定 token 名 + 「先删后建」（见下），既幂等可重试、又不
# 累积同名旧 token；不靠版本化名字绕同名冲突。
PAT_SCOPES_VERSION = 2
# read:repository / write:repository 覆盖 list/get/fork/delete repo 与 contents；
# read:organization 覆盖列 org；write:user 覆盖 star/unstar（user starred endpoint
# 算作 user 写权限）。
PAT_SCOPES = [
    "read:repository",
    "write:repository",
    "read:user",
    "write:user",
    "read:organization",
    "write:organization",  # 建 org、管 org team/成员（Phase 4 授权）
]

# Gitea 用户名规则: 字母开头，长度 1-40，允许字母数字 . _ -
_GITEA_USERNAME_INITIAL = re.compile(r"[a-z]")
_GITEA_USERNAME_INVALID = re.compile(r"[^a-z0-9._-]")
_MAX_USERNAME_LEN = 30  # 留 10 字符给后缀
_MAX_USERNAME_PROBES = 50

# 进程级串行化所有"首次 provisioning"分支。fast path（已 ready）不需要锁，
# 这把锁只在新用户进入时短暂持有。跨进程互斥另由 UNIQUE INDEX 保证。
_provision_lock = asyncio.Lock()


_bo_pat_client: httpx.AsyncClient | None = None
_defer_presets = ContextVar("defer_preset_sync", default=False)
_preset_jobs: dict[str, asyncio.Task] = {}


def start_gitea_provisioning_runtime() -> None:
    global _bo_pat_client
    if settings.delegate_pat_to_bo():
        _bo_pat_client = httpx.AsyncClient(timeout=settings.gitea_http_timeout, trust_env=False)


async def close_gitea_provisioning_runtime() -> None:
    global _bo_pat_client
    jobs = list(_preset_jobs.values())
    for job in jobs:
        job.cancel()
    await asyncio.gather(*jobs, return_exceptions=True)
    if _bo_pat_client is not None:
        await _bo_pat_client.aclose()
        _bo_pat_client = None


@contextmanager
def defer_preset_sync():
    """Catalog reads can show current stars while automatic installs run separately."""
    marker = _defer_presets.set(True)
    try:
        yield
    finally:
        _defer_presets.reset(marker)


def _slug_from_email(email: str | None, fallback: str) -> str:
    """从 email 前缀派生 Gitea 用户名；email 派生为空时回落到 fallback。
    若 fallback 是纯中文 / 非 ASCII，最后尝试转拼音——避免退化成 "user"。"""
    from ..gitea.service import pinyin_slug

    def clean(raw: str) -> str:
        s = _GITEA_USERNAME_INVALID.sub("-", raw.lower()).strip("-._")
        return s[:_MAX_USERNAME_LEN]

    candidates: list[str] = []
    if email:
        candidates.append(email.split("@", 1)[0])
    if fallback:
        candidates.append(fallback)
        # 中文/非 ASCII fallback 兜底：转拼音再清洗
        candidates.append(pinyin_slug(fallback))

    from ..gitea.service import COMPANY_ORG_PREFIX, POOL_ORG_PREFIX

    for raw in candidates:
        cleaned = clean(raw)
        if cleaned:
            if not _GITEA_USERNAME_INITIAL.match(cleaned[0]):
                cleaned = ("u" + cleaned)[:_MAX_USERNAME_LEN]
            # pool- / org- 是 bo 投影渠道/公司 org 的前缀：个人用户名不能长成那样，否则
            # 既会被当成精选 org 分类，也会抢掉 bo 将来要建的同名 org。
            if cleaned.startswith((POOL_ORG_PREFIX, COMPANY_ORG_PREFIX)):
                cleaned = ("u-" + cleaned)[:_MAX_USERNAME_LEN]
            return cleaned
    return "user"


async def _allocate_username(
    user_id: str,
    base: str,
    *,
    udb: UserDB,
    admin_token: str,
) -> str | None:
    """探测一个 Gitea 没人占、本地 UNIQUE INDEX 可写入的用户名，并预占。

    成功返回最终用户名；探测耗尽返回 None。预占用 ``reserve_gitea_username``——
    它通过 UNIQUE INDEX 提供跨进程屏障，撞了就换名重试。
    """
    client = get_gitea_client()
    assert client is not None  # 调用方已检查

    candidate = base
    for attempt in range(_MAX_USERNAME_PROBES):
        in_gitea = await client.get_user(candidate, token=admin_token)
        owner = udb.find_gitea_username_owner(candidate)
        if in_gitea is None and (owner is None or owner == user_id):
            # 候选用户名 Gitea 没人占；本地要么没人占，要么就是我们自己。
            if udb.reserve_gitea_username(user_id, candidate):
                return candidate
            # UNIQUE 撞车——并发进程刚刚抢走了这个名字，换名重试。
        candidate = f"{base}-{secrets.token_hex(2)}"  # base-a1b2
    return None


class GiteaAccessRevoked(Exception):
    """bo 用 401/403 权威拒绝了该用户的 Gitea PAT 请求：管理员撤销、账号非活跃，
    或服务间内部密钥不符等。

    与"bo 不可达/出错"区分开：这是权威的拒绝信号，调用方应直接拒绝、
    不要回退到 bh 本地缓存的旧 PAT。"""


async def fetch_gitea_pat_from_bo(user_id: str) -> tuple[str, str]:
    """delegate 模式：直接问 bo 要该用户当前的 Gitea 账号 + 明文 PAT（bo 权威）。

    返回 (gitea_username, pat)。
        - 被管理员撤销 → raise GiteaAccessRevoked（调用方应 403 拒绝，不吃本地缓存）。
        - bo 不可达 / 其它错误 → raise（调用方可回退本地缓存做 best-effort 可用性）。
    每次都问 bo，使撤销/重签即时生效——不依赖 bh 本地缓存的陈旧 PAT。
    """
    url = service_url("oauth") + "/api/v1/internal/gitea/pat"
    # trust_env=False：这是带 X-Internal-Secret 的内部服务调用，别被部署/开发 shell 里的
    # HTTP(S)_PROXY 劫持去走代理（既有 gitea 内部客户端同样 trust_env=False）。
    headers = {"X-Internal-Secret": settings.bo_internal_secret}
    payload = {"sub": user_id}
    if _bo_pat_client is not None:
        resp = await _bo_pat_client.post(url, headers=headers, json=payload)
    else:
        async with httpx.AsyncClient(timeout=settings.gitea_http_timeout, trust_env=False) as client:
            resp = await client.post(url, headers=headers, json=payload)
    # bo 用 401/403 明确拒绝本次请求（撤销 / 账号非活跃 / 内部密钥不符）——这是权威拒绝，
    # 调用方必须硬失败，绝不能回退到本地缓存的旧 PAT；仅 bo 不可达/5xx/网络错误才回退。
    if resp.status_code in (401, 403):
        err = None
        try:
            err = resp.json().get("error")
        except Exception:
            pass
        raise GiteaAccessRevoked(
            user_id if err == "gitea_disabled" else f"{user_id}: bo 拒绝 {resp.status_code}/{err}"
        )
    resp.raise_for_status()
    data = resp.json()
    gitea_username = (data.get("gitea_username") or "").strip()
    pat = data.get("token") or ""
    if not gitea_username or not pat:
        raise RuntimeError("bo 返回缺 gitea_username/token")
    return gitea_username, pat


async def _provision_via_bo(user: User, claims: CasdoorClaims, *, udb: UserDB) -> None:
    """委托 bo 经纪人：带 sub + 内部密钥取该用户的 Gitea 账号 + PAT，存进本地库。
    bh 不再持 Gitea admin token、不再自建账号——账号由 bo 统一管理。
    本地库主要作 bo 不可达时的兜底缓存（读路径优先走 bo，见 require_gitea_session）。"""
    try:
        assert_encryption_ready()
    except RuntimeError as exc:
        logger.error("PAT 加密未就绪，跳过 provisioning user=%s: %s", user.id, exc)
        return

    try:
        gitea_username, pat = await fetch_gitea_pat_from_bo(claims.sub)
    except GiteaAccessRevoked:
        logger.info("bo 报告 user=%s 的 Gitea 已被撤销，跳过 provision", user.id)
        return
    except Exception:
        logger.exception("向 bo 取 Gitea PAT 失败 user=%s", user.id)
        return

    # 原子写入 用户名 + 加密PAT + 版本(单条 UPDATE)：
    # ① 切换用户名时不会出现"新名 + 旧PAT"的中间错配(即便崩在两步之间);
    # ② UNIQUE 撞别的 user 时返回 False → 中止,不落错配凭证。
    # encrypt_pat 先算,失败则不触发任何写入。
    if not udb.set_gitea_identity(user.id, gitea_username, encrypt_pat(pat), PAT_SCOPES_VERSION):
        logger.error(
            "Gitea 用户名 %s 已被占用，中止 provision user=%s", gitea_username, user.id,
        )
        return
    logger.info(
        "Provisioned Gitea creds via bo for user %s -> %s (scope v%d)",
        user.id, gitea_username, PAT_SCOPES_VERSION,
    )


async def _ensure_gitea_user_locked(
    user: User,
    claims: CasdoorClaims,
    *,
    udb: UserDB,
) -> None:
    """主流程；调用方负责拿 _provision_lock。fast path 不进这里。"""
    # 配了 bo 经纪人 → 不自建，改向 bo 取该用户的 Gitea 账号 + PAT。
    if settings.delegate_pat_to_bo():
        await _provision_via_bo(user, claims, udb=udb)
        return

    client = get_gitea_client()
    if client is None:
        logger.info("Gitea not configured; skipping provisioning for user %s", user.id)
        return

    admin_token = settings.gitea_admin_token
    if not admin_token:
        logger.error(
            "GITEA_ADMIN_TOKEN 未配置——无法为用户 %s 在 Gitea 建账号", user.id
        )
        return

    # 提前校验加密密钥 —— 没密钥就别去 Gitea 建用户（避免孤儿账号）。
    try:
        assert_encryption_ready()
    except RuntimeError as exc:
        logger.error("PAT 加密未就绪，跳过 Gitea provisioning user=%s: %s", user.id, exc)
        return

    # 1. 选定 username：复用已 pending 的，或派生 + 预占新的
    username = udb.get_gitea_username(user.id)
    if username is None:
        email = (claims.email or "").strip() or None
        base_slug = _slug_from_email(email, user.username)
        try:
            username = await _allocate_username(
                user.id, base_slug, udb=udb, admin_token=admin_token
            )
        except GiteaError:
            logger.exception("查找 Gitea 用户名失败 user=%s base=%s", user.id, base_slug)
            return
        if username is None:
            logger.error(
                "探测 %d 次仍未找到可用 Gitea 用户名 user=%s base=%s",
                _MAX_USERNAME_PROBES,
                user.id,
                base_slug,
            )
            return

    # 2. 用合成 email 建 Gitea 用户——合成 domain 保证跨用户不冲突。
    #    真实 email 万一别人也用同一个 Casdoor 邮箱注册过 Gitea，会撞 422；
    #    user.id 是 12 字符 hex，全局唯一。
    # 改名后**故意保留** local.skill-registry 域:它是 Gitea 账号接管的幂等键,改了会让
    # 老用户合成邮箱不匹配、provisioning 拒绝接管。别跟随品牌改。
    synthetic_email = f"{user.id}@local.skill-registry"
    random_password = secrets.token_urlsafe(32)
    existing = await client.get_user(username, token=admin_token)

    if existing is None:
        try:
            await client.admin_create_user(
                admin_token=admin_token,
                username=username,
                email=synthetic_email,
                password=random_password,
                full_name=user.username or username,
            )
        except GiteaError:
            logger.exception(
                "在 Gitea 建用户失败 user=%s username=%s", user.id, username
            )
            return
    else:
        # 用户已存在——可能是我们上次 pending 状态留下的，也可能是别处建的。
        # 只允许接管 app 自己建的账号（synthetic email 匹配），否则拒绝重置——
        # 不能拿别人在 Gitea 自建的同名账号当本应用用户（Codex P1 反馈：账号接管）。
        if (existing.email or "") != synthetic_email:
            logger.error(
                "Gitea 账号 %s 不是本应用建的（email=%r），拒绝接管 user=%s",
                username, existing.email, user.id,
            )
            return
        try:
            await client.admin_set_user_password(
                username, admin_token=admin_token, password=random_password
            )
        except GiteaError:
            logger.exception(
                "重置 Gitea 用户密码失败 user=%s username=%s", user.id, username
            )
            return

    # 3. BasicAuth 签 PAT（Gitea 的 /users/{name}/tokens 不接受 admin token）。
    #    先删同名旧 token：Gitea 不允许重名，删后建让重签幂等可重试，且不累积。
    try:
        await client.delete_access_token(
            username, password=random_password, name=PAT_TOKEN_NAME
        )
    except GiteaError:
        logger.warning("删除旧 PAT 失败（继续尝试签新的）user=%s", user.id)
    try:
        pat = await client.create_access_token_for_user(
            username,
            password=random_password,
            name=PAT_TOKEN_NAME,
            scopes=PAT_SCOPES,
        )
    except GiteaError:
        logger.exception(
            "为 Gitea 用户签 PAT 失败 user=%s gitea_username=%s",
            user.id,
            username,
        )
        return

    # 4. 加密 + 落库（密钥已在头部校验过，正常不会失败）
    try:
        encrypted = encrypt_pat(pat)
    except Exception:
        logger.exception("加密 PAT 失败 user=%s", user.id)
        return

    udb.set_gitea_pat(user.id, encrypted, PAT_SCOPES_VERSION)
    logger.info(
        "Provisioned Gitea user %s for blade-hub user %s (scope v%d)",
        username, user.id, PAT_SCOPES_VERSION,
    )


async def ensure_gitea_user(
    user: User,
    claims: CasdoorClaims,
    *,
    udb: UserDB,
) -> None:
    """已 ready 且 scope 版本最新走 fast path；其余路径由进程级 lock 串行化。
    PAT 就位后再做一次幂等的 preset 预装（标志位守卫）。"""

    def _ready() -> bool:
        # 已有凭证且 scope 版本最新。版本落后（如新增了 write:organization）→
        # 需落锁重签，拿到带新 scope 的 PAT。
        return (
            udb.get_gitea_credentials(user.id) is not None
            and (udb.get_gitea_pat_scope_version(user.id) or 0) >= PAT_SCOPES_VERSION
        )

    # Fast path：已 ready 不抢锁，直接落到下面的预装检查。
    if not _ready():
        async with _provision_lock:
            # 拿锁后再查一次——并发同 user_id 的另一个请求可能刚刚完成
            if not _ready():
                await _ensure_gitea_user_locked(user, claims, udb=udb)

    # PAT 即时可用。SQL 目录读请求把自动预装交给应用后台，避免为读目录去翻精选仓库。
    pool_id, org_id = getattr(claims, "pool_id", None), getattr(claims, "org_id", None)
    if not _defer_presets.get():
        await _maybe_install_presets(user, udb=udb, pool_id=pool_id, org_id=org_id)
    elif user.id not in _preset_jobs:
        async def sync():
            try:
                await _maybe_install_presets(user, udb=udb, pool_id=pool_id, org_id=org_id)
            except Exception:
                logger.exception("后台预装 Skill 失败 user=%s", user.id)
            finally:
                _preset_jobs.pop(user.id, None)

        _preset_jobs[user.id] = asyncio.create_task(sync())


def _moved_key(parent_id) -> str:
    """"这个原件的安装已经挪到某个渠道副本上了"的登记键。"""
    return f"moved:{parent_id}"


async def _carry_over_install(client, token: str, org: str, repo, parent, moved: bool, on_moved) -> bool | None:
    """原件还装着 → 改装副本（装副本、卸原件）；原件已卸 → 不装。返回装没装；None = 没做完。

    先装后卸。卸原件失败算没做完：调用方不登记这个副本，下次同步再来一遍
    （原件还装着 → 副本再装一次是幂等的 → 重试卸载），否则两份会一直都装着。

    moved：原件是被上一个渠道的搬迁卸掉的，不是他自己卸的——换了渠道，新渠道的副本照装。
    ponytail: 搬过之后他自己卸了旧渠道的副本、再换渠道，会被装回来；要精确得按副本记安装状态。
    """
    if not await client.is_starred(parent.owner_login, parent.name, token=token):
        if moved:
            await client.star_repo(org, repo.name, token=token)
        return moved
    await client.star_repo(org, repo.name, token=token)
    # 卸原件之前先把"搬过了"落库：卸完之后这一轮要是在别处失败、整批登记作废，
    # 重试时原件已经没装着，没有这条就会被当成他自己卸载的
    on_moved()
    try:
        await client.unstar_repo(parent.owner_login, parent.name, token=token)
    except GiteaError:
        logger.warning("卸载平台精选原件失败 %s/%s（副本已装，下次重试）", parent.owner_login, parent.name)
        return None
    return True


# 每用户最近一次预装同步的单调时间。ensure_gitea_user 每个鉴权请求都跑，不节流的话
# 每个请求都去 Gitea 列一次精选 org。
# ponytail: 进程内字典，多实例各自节流（顶多各扫一次）；进程重启清零也无妨。
_PRESET_SYNC_INTERVAL = 600.0
_preset_sync_at: dict[str, float] = {}


def invalidate_preset_sync(*, org_id: str | None = None) -> None:
    """预装清单刚变（新设公司预装 / 打开渠道预装）：清掉节流，相关的人**下一个请求**就补装，
    不用等满十分钟——页面上写的是「下次访问时自动装上」。

    ``org_id`` 给了只清这个公司的人（键是 ``user:pool:org``）；不给清全部（渠道预装，
    扫一次精选 org 的代价可以接受）。
    ponytail: 只清本进程；多实例时别的实例最多再等一个节流周期（十分钟）。
    """
    if org_id is None:
        _preset_sync_at.clear()
        return
    want = org_id.casefold()
    for key in [k for k in _preset_sync_at if len(k.split(":")) >= 3 and k.split(":")[2].casefold() == want]:
        del _preset_sync_at[key]


async def _company_presets(org_id: str, pool_id: str | None = None) -> list[tuple[str, str, int]]:
    """本公司的公司预装：(org, Gitea 仓库名, 仓库 id)。

    来源是本公司 skill 的，此刻还得分享在全公司（设的时候要求过，owner 之后可能撤了）：撤了就不再装，
    否则只有还看得见它的那部分人（owner、同 Team 的）被装上，不再是"全公司预装"。"""
    from sqlmodel import select

    from .. import database
    from ..gitea.service import company_org_slug, to_gitea_repo
    from ..skill_acl_models import CompanyPreset, SkillScope

    company = company_org_slug(org_id).lower()
    async with database.async_session_factory() as session:
        rows = (await session.exec(select(CompanyPreset).where(CompanyPreset.company_org == company))).all()
        shared = set((await session.exec(select(SkillScope.repo_id).where(
            SkillScope.repo_id.in_([r.repo_id for r in rows]), SkillScope.scope_type == "org",
            SkillScope.scope_id == org_id.lower(),
        ))).all()) if rows else set()
    return [
        (r.skill_org, to_gitea_repo(r.skill_name), r.repo_id)
        for r in rows if (r.skill_org != company or r.repo_id in shared)
        and (not pool_id or not gitea_service.is_pool_org(r.skill_org)
             or r.skill_org.casefold() == gitea_service.pool_org_slug(pool_id).casefold())
    ]


async def _maybe_install_presets(
    user: User, *, udb: UserDB, pool_id: str | None = None, org_id: str | None = None
) -> None:
    """用「用户自己的 PAT」把 preset org 下带 ``preset`` topic、且还没替这个用户处理过的
    skill star 上（star = 已安装）。精选 org 里不带该 topic 的 = 只上架不预装。

    - 按 (用户, skill) 记账（preset_installs 表）：装过一次就登记，用户事后卸载不重装；
      管理员**之后**新标为预装的 skill 没有记录，用户下次登录补装。
    - 老用户切换：旧「每人一次」标志位在、且没有 LEGACY_CUTOVER_DONE 哨兵行 → 把当时
      的精选整批登记为已处理、不补装（否则老用户主动卸载过的会被重装回来），再写哨兵
      ——一次性状态转换，之后和新用户一样按记录补装。
    - 与旧副本共存（滚动升级）：旧标志位**保留**，新用户第一次记账时也把旧标志位和
      哨兵一起写上——旧副本见标志位为空会把所有预装重 star 一遍，之后新代码又会把
      这个用户误判成老用户。
    - 失败不抛：非切换时装成功的逐个登记、失败的下次重试；切换必须整批成功才落库
      （登记一半就清标志位，下个周期会把没登记的那半 star 回来）。不阻断登录。
    - 用用户 PAT（非 admin token）列 + star，所以委托 bo 模式下 bh 没 admin token 也能跑。
    """
    from ..company_presets import install_policy
    from . import bo_directory
    if bo_directory.directory_enabled() and hasattr(udb, "get_provider_sub"):
        sub = udb.get_provider_sub(user.id)
        if not sub:
            return
        try:
            membership = await bo_directory.get_memberships_checked(sub, stale_ok=False)
        except bo_directory.DirectoryUnavailable:
            logger.warning("无法确认当前公司，暂缓预装同步 user=%s", user.id)
            return
        if membership is None or membership.status != "active":
            return
        pool_id = membership.pool_id or None
        org_id = membership.org_id or None
    try:
        customized, revision = await install_policy(org_id) if org_id else (False, 0)
    except Exception:
        logger.warning("公司预装策略读取失败，暂缓安装同步", exc_info=True)
        return
    now = time.monotonic()
    # 节流按 (用户, 渠道) 记：令牌里的渠道变了要立刻按新渠道补装，不能等旧计时器过期。
    sync_key = f"{user.id}:{pool_id or ''}:{org_id or ''}" + (f":{revision}" if revision else "")
    if now - _preset_sync_at.get(sync_key, -_PRESET_SYNC_INTERVAL) < _PRESET_SYNC_INTERVAL:
        return
    # 普通请求复用 TTL 内的有效目录答复与失败退避；真正要同步时才重新确认归属。
    # 不能把缓存中的旧公司用于安装/收回，也不能让每个请求都等待 BO 网络超时。
    if bo_directory.directory_enabled() and hasattr(udb, "get_provider_sub"):
        try:
            membership = await bo_directory.get_memberships_checked(sub, force=True, stale_ok=False)
            if membership is None or membership.status != "active":
                return
            pool_id, org_id = membership.pool_id or None, membership.org_id or None
            customized, revision = await install_policy(org_id) if org_id else (False, 0)
        except bo_directory.DirectoryUnavailable:
            return
        except Exception:
            logger.warning("公司预装策略读取失败，暂缓安装同步", exc_info=True)
            return
        sync_key = f"{user.id}:{pool_id or ''}:{org_id or ''}" + (f":{revision}" if revision else "")
        if now - _preset_sync_at.get(sync_key, -_PRESET_SYNC_INTERVAL) < _PRESET_SYNC_INTERVAL:
            return
    creds = udb.get_gitea_credentials(user.id)
    if creds is None:
        return  # PAT 还没就位（provisioning 没成功）——下次再说
    client = get_gitea_client()
    if client is None:
        return
    # 顺手清掉过期项，字典大小 ≤ 十分钟内活跃用户数
    for uid in [u for u, t in _preset_sync_at.items() if now - t >= _PRESET_SYNC_INTERVAL]:
        del _preset_sync_at[uid]
    _preset_sync_at[sync_key] = now

    from ..gitea.service import (
        SKILL_REPO_PREFIX,
        TOPIC_PRESET,
        is_skill_repo,
        preset_org_names,
        resolve_pool_org,
    )

    handled: list[str] = []
    failed = 0
    legacy_cutover = False
    defer_cutover = False
    seen: set[str] | None = None  # None = 还没读到记录，此时什么都不能写
    try:
        seen = udb.preset_installs_seen(user.id)
        intents = udb.skill_install_intents(user.id) if hasattr(udb, "skill_install_intents") else {}
        restorable = {key for key, value in intents.items() if value["source"] in AUTOMATIC_REMOVED_SOURCES}
        seen = seen - restorable
        # 老用户首次走新逻辑：只登记不 star
        legacy_cutover = LEGACY_CUTOVER_DONE not in seen and udb.has_installed_presets(user.id)
        token = decrypt_pat(creds[1])  # creds = (gitea_username, encrypted_pat)
        # 只扫 skill 的预置 org——模板 org 里一个 skill 都没有；再加上本渠道的 pool-<id>
        # org（bo 投影，渠道管理员标了 preset topic 的就是渠道预装）。org 不存在 / 没权限
        # 时 Gitea 404，按空处理，不影响其它 org。
        # 渠道按**本次令牌**的 pool_id 算，不读用户表里存的：老令牌没带渠道时列表也退回全局
        # 精选，预装口径要和它一致。
        yaml_orgs = list(preset_org_names(SKILL_REPO_PREFIX))
        orgs = list(yaml_orgs)
        # 与列表同一个判据：只认 bo 投影的（private）渠道 org，同名的用户自建 org 不扫。
        pool_org = await resolve_pool_org(client, token, pool_id)
        if pool_id and not pool_org:
            # 令牌里有渠道、但 bo 还没把渠道 org 投影出来：一分钟后再看（和列表发现它的节奏
            # 一致），别等满十分钟——那期间「精选」已经切到新出现的空渠道库，却没人去灌
            _preset_sync_at[sync_key] = now - _PRESET_SYNC_INTERVAL + 60.0
        if pool_org:
            # 有渠道精选就只扫它，和这个人在「精选」页签里看到的一致。平台精选不再扫：
            # 渠道里的是它的副本，两边都扫会把同一个 skill 装两遍。
            orgs = [pool_org]
            # 渠道精选库刚投影出来是空的：后台从平台精选灌一次。灌完把这个渠道的节流清掉，
            # 下一个请求就会重扫，把刚灌进去的预装项装上。
            from ..featured_seed import is_pending, seed_in_background

            seeding = await is_pending(pool_org)
            if seeding and settings.gitea_admin_token:
                # 还在灌：一分钟后再扫。灌完的可能是别的实例，它清不到这个进程的节流
                # （没配 admin token 的部署灌不了，不为它缩短——否则永远每分钟扫一次）
                _preset_sync_at[sync_key] = now - _PRESET_SYNC_INTERVAL + 60.0
            seed_in_background(
                client, settings.gitea_admin_token, pool_org, yaml_orgs,
                # 节流键是 user:pool:org，按中间的渠道段清
                on_seeded=lambda part=f":{pool_id or ''}:": [
                    _preset_sync_at.pop(k, None) for k in list(_preset_sync_at) if part in k
                ],
            )
            # 老用户的切换要等渠道精选灌完才算完成：现在扫到的可能是空的（或只灌了一半），
            # 这时写下"已切换"，之后灌进来的副本就会被当成新 skill 全装上——包括他卸载过的。
            # 这一轮照常处理扫得到的，只是不写哨兵，下一轮仍按老用户对待。
            defer_cutover = legacy_cutover and seeding
        async def carry_platform_copy(org, repo):
            nonlocal failed, defer_cutover
            key = str(repo.id)
            # 渠道精选里从平台精选复制来的副本：这个人对原件已经有过结论（装过，
            # 或装了又卸了），副本沿用那个结论，不当成新 skill 再装一遍。
            # 老用户没有逐个 skill 的记录（只有"装过预装"的总标志），同样按原件
            # 此刻装没装着来定。
            parent = getattr(repo, "parent", None)
            if org == pool_org and parent is None and getattr(repo, "fork", False):
                # 列表里的 fork 不一定带 parent：单独取一次，否则副本会被当成新 skill
                detail = await client.get_repo(org, repo.name, token=token)
                parent = getattr(detail, "parent", None)
            # 只有从平台精选来的副本才沿用：管理员从别处 fork 来当预装的，走正常安装
            from_platform = parent is not None and parent.owner_login.casefold() in {
                o.casefold() for o in yaml_orgs
            }
            if org == pool_org and from_platform and (str(parent.id) in seen or legacy_cutover):
                moved = _moved_key(parent.id)
                installed = await _carry_over_install(
                    client, token, org, repo, parent, moved in seen,
                    lambda moved=moved, pid=str(parent.id): udb.mark_preset_installs(
                        user.id, [k for k in (moved, pid) if k not in seen]
                    ),
                )
                if installed is None:
                    failed += 1
                    # 老用户只有总标志：这时写下"已切换"，下次就不再走这条路，原件永远卸不掉
                    defer_cutover = defer_cutover or legacy_cutover
                else:
                    # 原件也登记上（老用户没有逐个记录）：以后换渠道，新渠道的副本
                    # 还走这条路沿用结论，不当成新 skill 装
                    handled.extend(k for k in (key, str(parent.id)) if k not in seen and k not in handled)
                    if installed and moved not in seen and moved not in handled:
                        handled.append(moved)
                return True
            return False

        desired_company_ids = set()
        for org in ([] if customized else orgs):
            # 老用户切换（只登记不 star）只针对旧的全局精选。渠道精选里管理员自己新建的
            # 照常补装；从平台精选复制来的副本沿用原件的安装状态（见下）。
            cutover_here = legacy_cutover and org in yaml_orgs
            page = 1
            while True:
                try:
                    repos = await client.list_repos_in_org(org, token=token, page=page, limit=50)
                except GiteaNotFound:
                    repos = []
                if not repos:
                    break
                for repo in repos:
                    # 预装只针对 skill。正向按前缀过滤：顺带挡掉 solution--（必须
                    # 用户自己显式安装，否则新用户一上来一堆"已安装"方案）和
                    # template--（万一混进 skill org）。
                    if not is_skill_repo(repo.name):
                        continue
                    key = str(repo.id)
                    topics = repo.topics
                    if topics is None:
                        topics = await client.get_repo_topics(org, repo.name, token=token)
                    if TOPIC_PRESET not in {t.lower() for t in topics}:
                        continue
                    desired_company_ids.add(key)
                    if not org_id and intents.get(key, {}).get("source") == "company_automatic":
                        # 离开公司后该项仍是渠道默认，接续为渠道来源；将来的个人渠道取消行为不变。
                        udb.set_skill_install_intent(user.id, key, "automatic", org, repo.name)
                    if key in seen:
                        continue
                    if await carry_platform_copy(org, repo):
                        continue
                    if not cutover_here:
                        try:
                            await _install_automatic(client, udb, user.id, org, repo, token)
                        except GiteaError:
                            failed += 1
                            logger.warning(
                                "预装 star 失败 user=%s repo=%s/%s", user.id, org, repo.name
                            )
                            continue
                    handled.append(key)
                if len(repos) < 50:
                    break
                page += 1
        # 公司未定制时补上历史额外项；已定制时只安装公司快照，同一个仓库 id 只处理一次
        if org_id:
            for org, repo_name, repo_id in await _company_presets(org_id, pool_id=pool_id):
                key = str(repo_id)
                desired_company_ids.add(key)
                if key in seen or key in handled:
                    continue
                try:
                    # 先按用户自己的 PAT 认一下：看不到（还没分享到他）、或名字下已换了仓库，都先不装
                    repo = await client.get_repo(org, repo_name, token=token)
                    if repo is None or repo.id != repo_id:
                        continue
                    if await carry_platform_copy(org, repo):
                        continue
                    await _install_automatic(client, udb, user.id, org, repo, token, company=True)
                except GiteaError:
                    failed += 1
                    logger.warning("公司预装 star 失败 user=%s repo=%s/%s", user.id, org, repo_name)
                    continue
                handled.append(key)
        await _remove_automatic_not_selected(client, udb, user.id, token, desired_company_ids, org_id, revision, customized)
    except Exception:
        # 下个节流周期重试（不立刻重试：PAT 失效之类的持续失败会把每个请求都变成
        # 一次 Gitea 列表调用）
        logger.warning(
            "Preset 预装同步失败 user=%s（不阻断登录，下次请求重试）", user.id, exc_info=True
        )
        if legacy_cutover or seen is None:
            return  # 切换整批作废，下次从头来；记录都没读到就更不能写
    # 非切换：已 star 的即使中途异常也先登记，别每个周期重 star 一遍。
    # star 失败的不登记 → 下个周期重试。记账失败同样不能炸掉这次请求。
    try:
        first_time = LEGACY_CUTOVER_DONE not in seen and not defer_cutover
        if first_time:
            handled.append(LEGACY_CUTOVER_DONE)
        # 哨兵 + 旧标志位（让旧副本别再碰这个用户）+ 登记行：同一事务
        udb.mark_preset_installs(user.id, handled, set_legacy_flag=first_time)
    except Exception:
        logger.warning("Preset 预装记账失败 user=%s（下次重试）", user.id, exc_info=True)
        return
    if handled or failed:
        logger.info(
            "Preset 预装同步 user=%s 新登记=%d 失败=%d%s",
            user.id, len(handled), failed, "（老用户切换，仅登记）" if legacy_cutover else "",
        )


async def _install_automatic(client, udb, user_id, org, repo, token, *, company=False):
    """只给来源明确的新自动安装记账，未知旧安装与个人主动选择始终保留。"""
    if not hasattr(udb, "skill_install_intents"):
        await client.star_repo(org, repo.name, token=token)
        return
    key = str(repo.id)
    intent = udb.skill_install_intents(user_id).get(key)
    if intent and intent["source"] in ("manual", "manual_removed", "legacy"):
        return
    already = await client.is_starred(org, repo.name, token=token)
    if already and (intent is None or intent["source"] in AUTOMATIC_REMOVED_SOURCES):
        udb.set_skill_install_intent(user_id, key, "legacy", org, repo.name)
        return
    source = "company_automatic" if company else "automatic"
    udb.set_skill_install_intent(user_id, key, source, org, repo.name)
    # 个人操作可能在上一步期间到达，不能用自动流程覆盖它的远程状态。
    if udb.skill_install_intents(user_id)[key]["source"] not in AUTOMATIC_INSTALL_SOURCES:
        return
    await client.star_repo(org, repo.name, token=token)
    latest = udb.skill_install_intents(user_id)[key]
    if latest["source"] == "manual_removed":
        await client.unstar_repo(org, repo.name, token=token)


async def _remove_automatic_not_selected(client, udb, user_id, token, desired, org_id, revision, customized):
    from ..company_presets import install_policy
    if not hasattr(udb, "skill_install_intents"):
        return
    for key, intent in udb.skill_install_intents(user_id).items():
        if intent["source"] not in AUTOMATIC_INSTALL_SOURCES or key in desired:
            continue
        if not org_id and intent["source"] != "company_automatic" and not gitea_service.is_company_org(intent["skill_org"]):
            continue  # 个人用户只清理已离开公司的自动预装，渠道默认仍沿用取消不收回。
        # 管理员在同步期间修改了清单：不继续执行旧版本的减法。
        if await install_policy(org_id) != (customized, revision):
            return
        from ..skill_scopes import name_lock
        async with name_lock(intent["skill_org"], intent["repo_name"]):
            org, name = intent["skill_org"], intent["repo_name"]
            repo = (await client.get_repo_by_id(int(key), token=token) if hasattr(client, "get_repo_by_id")
                    else await client.get_repo(org, name, token=token))
            if repo is None or str(repo.id) != key:
                continue  # 删除/读不到：不能误卸载另一个仓库
            org, name = repo.owner_login, repo.name
            latest = udb.skill_install_intents(user_id).get(key)
            if not latest or latest["source"] not in AUTOMATIC_INSTALL_SOURCES:
                continue
            await client.unstar_repo(org, name, token=token)
            latest = udb.skill_install_intents(user_id).get(key)
            if latest and latest["source"] == "manual":
                await _restore_unless_manually_removed(client, udb, user_id, key, org, name, token)
                continue
            if latest and latest["source"] == "manual_removed":
                continue
            if await install_policy(org_id) != (customized, revision):
                # 新清单可能重新包含它，留作下一次同步判断；不把旧动作记成已收回。
                await _restore_unless_manually_removed(client, udb, user_id, key, org, name, token)
                return
            if latest and latest["source"] in AUTOMATIC_INSTALL_SOURCES:
                udb.set_skill_install_intent(user_id, key, latest["source"] + "_removed", org, name)


async def _restore_unless_manually_removed(client, udb, user_id, key, org, name, token):
    """补偿安装期间也可能出现个人卸载，补偿完成后必须再次让个人选择生效。"""
    await client.star_repo(org, name, token=token)
    latest = udb.skill_install_intents(user_id).get(key)
    if latest and latest["source"] == "manual_removed":
        await client.unstar_repo(org, name, token=token)
