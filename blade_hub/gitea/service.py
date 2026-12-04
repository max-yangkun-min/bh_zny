"""Gitea entity → 应用 DTO 的转换 + 可见性逻辑 + 共享查询。

router 不直接调 client，而是过这一层；这里集中处理:
- preset org / user namespace 的区分（应用层概念，Gitea 不直接表达）
- SKILL.md frontmatter 解析（纯字符串，不依赖文件系统）
- Repo + Release + Topics → SkillSummary/SkillDetail 的拼装
"""

from __future__ import annotations

from collections.abc import Collection, Mapping

import base64
import hashlib
import io
import logging
import re
import time
import zipfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml
from pypinyin import Style, lazy_pinyin

from ..config import settings
from ..skill_flows import flow_outline
from ..models import (
    DirEntry,
    FileEntry,
    SkillDetail,
    SkillSummary,
    SkillSource,
    VersionInfo,
    VersionListResponse,
)
from .client import GiteaClient
from .errors import GiteaError, GiteaNotFound
from .models import GiteaContent, GiteaRelease, GiteaRepo

logger = logging.getLogger(__name__)

SKILL_FILENAME = "SKILL.md"
TOOLS_FILENAME = "tools.py"

TOPIC_PRESET = "preset"
TOPIC_LOCKED = "locked"
TOPIC_HAS_TOOLS = "has-tools"
TOPIC_HAS_FLOW = "has-flow"  # flows/main.yaml 存在（主体是固定流程）；写入路径同步设/清
FLOW_MAIN_PATH = "flows/main.yaml"

# 内容文件大小上限（与旧 settings.max_skill_md_bytes 同源）
_FRONTMATTER_RE = re.compile(r"\A---[ \t]*\n(.*?\n)---[ \t]*\n(.*)", re.DOTALL)


# ---------------------------------------------------------------------------
# skill repo 前缀映射
#
# Gitea 将来是整个产品的存储后端（不只 skill），所以 skill 的 repo 名带 `skill--`
# 前缀区分。前缀只活在 Gitea 一侧——bh 对前端/ba 暴露的 id 一律是 `org/name`
# （不含前缀）。所有"对外名 ↔ Gitea repo 名"的转换都过这几个 helper，路由层不
# 自己拼字符串。
# ---------------------------------------------------------------------------

SKILL_REPO_PREFIX = "skill--"

# 公司（bo Organization）在 Gitea 里的 org，由 bo 的身份投影建出来（bo #188）。
# 组织用户的 skill 从建立起就放这里："仅自己"靠不授权实现，分享靠加进 Team / all 团队。
COMPANY_ORG_PREFIX = "org-"


def company_org_slug(org_id: str) -> str:
    """bo 的 org_id 只允许字母数字 . _ -，直接拼前缀即可，与 bo 投影的命名一致。"""
    return COMPANY_ORG_PREFIX + org_id


def is_company_org(login: str) -> bool:
    return login.casefold().startswith(COMPANY_ORG_PREFIX)


COMPANY_ALL_TEAM = "all"  # 公司 org 里装全员的只读团队（不含全部仓库，仓库要逐个加）


def team_slug(team_id: str) -> str:
    """bo 的 Team 在 Gitea 里的团队名：uuid 去连字符取前 12 位。与 bo 的 GiteaTeamForTeam 一致。"""
    return "t-" + team_id.replace("-", "")[:12]


# 渠道（bo UserPool）在 Gitea 里的 org，同样由 bo 投影。里面放的是本渠道的精选 skill：
# 渠道全员在 members 团队（read，含全部仓库），渠道管理员在 curators 团队（write）。
POOL_ORG_PREFIX = "pool-"


def pool_org_slug(pool_id: str) -> str:
    return POOL_ORG_PREFIX + pool_id


def is_pool_org(login: str) -> bool:
    return login.casefold().startswith(POOL_ORG_PREFIX)


# 渠道 org 是否已由 bo 投影到 Gitea：按 pool 缓存一分钟，别每个请求都 GET 一次。
# key = (pool_id, 调用者 token 摘要)：get_org 用的是用户 PAT，私有 org 是否可见取决于
# 他自己有没有被投影进去，结果不能跨用户共享（投影滞后期会互相污染）。
_pool_org_seen: dict[tuple[str, str], tuple[bool, float]] = {}
_POOL_ORG_TTL = 60.0


async def resolve_pool_org(client, token: str, pool_id: str | None) -> str | None:
    """bo 投影的渠道 org slug；没有 / 未投影 / 查询失败 → None。

    只认 **private** 的同名 org：bo 投影的一律 private，升级前用户自建的同名 org 默认
    public——不能把后者当渠道精选，否则它的主人就能往"官方精选"里塞东西、还会被预装。
    列表、搜索、详情、已安装、预装都必须经这一个判据。
    """
    if not pool_id:
        return None
    slug = pool_org_slug(pool_id)
    now = time.monotonic()
    key = (pool_id, hashlib.sha256(token.encode()).hexdigest()[:16])
    cached = _pool_org_seen.get(key)
    if cached is not None and now - cached[1] < _POOL_ORG_TTL:
        return slug if cached[0] else None
    try:
        org_info = await client.get_org(slug, token=token)
    except GiteaError:
        logger.warning("查渠道 org %s 失败，本次按未投影处理", slug, exc_info=True)
        return None
    exists = org_info is not None and org_info.visibility == "private"
    if org_info is not None and not exists:
        logger.warning("Gitea org %s 不是 bo 投影的（visibility=%s），忽略", slug, org_info.visibility)
    if len(_pool_org_seen) >= 1000:
        _pool_org_seen.clear()
    _pool_org_seen[key] = (exists, now)
    return slug if exists else None


def _is_owner(
    repo: GiteaRepo,
    gitea_username: str | None,
    owners: Mapping[int, bool] | None = None,
) -> bool | None:
    """谁是这个 skill 的 owner。个人空间：仓库归他名下。公司 org：查 bh 的 skill_owners
    （``owners`` = 仓库 id → 是不是我的，只含登记过的）。

    没登记的（表上线前建的、或在 bh 之外建的）退回老判据：admin 协作者位。只当兜底——
    管理员代行、转让之后 admin 位就不等于"我建的"了，所以登记过的一律以表为准。

    这里只管展示（归到哪个页签）；动作放不放行由 skill_authz 判，同一张表、同一个兜底。
    """
    if gitea_username is None:
        return None
    if repo.owner_login == gitea_username:
        return True
    if not is_company_org(repo.owner_login):
        return False
    mine = owners.get(repo.id) if owners else None
    if mine is not None:
        return mine
    perms = repo.permissions
    return bool(perms and perms.admin)

# Gitea repo 名合法字符（AlphaDashDot）：字母数字 . _ -
_SLUG_INVALID = re.compile(r"[^a-z0-9._-]+")


def to_gitea_repo(name: str) -> str:
    """对外 skill 名 → Gitea repo 名（加前缀）。

    **不做幂等**：外部名不该带前缀（路由层 `_validate_path_component` 已拒绝
    `skill--` 开头）；bootstrap 传的是纯 pinyin slug。如果这里幂等，外部请求
    `org/skill--x` 会被 alias 到本应暴露为 `org/x` 的 repo——边界泄漏。
    """
    return f"{SKILL_REPO_PREFIX}{name}"


def from_gitea_repo(repo_name: str) -> str | None:
    """Gitea repo 名 → 对外 skill 名（剥前缀）。非 skill repo / 空后缀返回 None。"""
    if not repo_name.startswith(SKILL_REPO_PREFIX):
        return None
    suffix = repo_name[len(SKILL_REPO_PREFIX):]
    return suffix or None  # `skill--`（空后缀）不是合法 skill repo


def is_skill_repo(repo_name: str) -> bool:
    return from_gitea_repo(repo_name) is not None


def public_skill_name(repo_name: str) -> str:
    """剥前缀，失败即不变量破坏（调用方应已 is_skill_repo 过滤）。fail-closed。"""
    name = from_gitea_repo(repo_name)
    if name is None:
        raise ValueError(f"非 skill repo 进入 DTO 映射: {repo_name!r}")
    return name


def pinyin_slug(display_name: str) -> str:
    """中文/任意展示名 → Gitea 合法 slug（不含 skill-- 前缀）。

    中文转拼音（`发票报销` → `fa-piao-bao-xiao`），非中文小写化；非法字符替成 `-`，
    收尾去多余分隔符。空结果回退 `skill`。调用方负责拼前缀 + 处理重名。
    """
    parts = lazy_pinyin(display_name.strip(), style=Style.NORMAL, errors="default")
    raw = "-".join(p for p in parts if p)
    slug = _SLUG_INVALID.sub("-", raw.lower())
    # 合并连续分隔符（避免 `a--b`，也避免跟 skill-- 前缀视觉混淆）+ 去收尾
    slug = re.sub(r"[-._]{2,}", "-", slug).strip("-._")
    return slug or "skill"


# ---------------------------------------------------------------------------
# 可见性 / org 分类
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _load_presets_config() -> dict:
    """从 settings.presets_yaml_path 读 YAML 一次，cache 住。

    文件不存在 → 返回空 dict（没有 preset org，匿名读会拿到空列表）。
    YAML 损坏 → 抛——配置错误不应静默吞掉。
    """
    path = Path(settings.presets_yaml_path)
    if not path.is_file():
        logger.info("presets.yaml not found at %s; no preset orgs configured", path)
        return {}
    try:
        with path.open(encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
    except yaml.YAMLError as exc:
        raise RuntimeError(f"presets.yaml 解析失败 {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise RuntimeError(f"presets.yaml 顶层必须是 dict，得到 {type(data)}")
    return data


def _preset_org_entries() -> list[tuple[str, dict]]:
    """[(org 名, 该 org 的 yaml 条目)]，按出现顺序。纯字符串条目补成空 dict。"""
    out: list[tuple[str, dict]] = []
    for item in _load_presets_config().get("preset_orgs") or []:
        if isinstance(item, str):
            out.append((item, {}))
        elif isinstance(item, dict) and item.get("name"):
            out.append((str(item["name"]), item))
    return out


def preset_org_prefix(org: str) -> str:
    """该 preset org 存放哪类资源——用 repo 名前缀表达。

    默认 `skill--`（skill 与 solution 同住这批默认 org，靠各自前缀区分）。软件工厂
    模板 org 在 presets.yaml 里声明 ``repo_prefix: template--``，于是同一套 bootstrap
    既能灌预置 skill、也能灌预置模板。
    """
    for name, entry in _preset_org_entries():
        if name == org:
            return str(entry.get("repo_prefix") or SKILL_REPO_PREFIX)
    return SKILL_REPO_PREFIX


def preset_org_names(prefix: str) -> list[str]:
    """存放 ``prefix`` 这类资源的 preset org，按 yaml 出现顺序（影响展示排序）。

    **prefix 必填、没有"全部"这个默认值**——历史上这里给过无过滤默认值，结果每个
    调用方都悄悄拿到了别的资源类型的 org：新用户首登把预置模板全 star 进"已安装"、
    solution 列表白扫模板目录、skill 的 org 选择器里冒出空的模板 org。签名强制表态，
    这一类问题就写不出来。

    要"所有 preset org"（例如匿名白名单，与资源类型无关）请用 `all_preset_orgs()`。

    ⚠️ 不要拿 SOLUTION_REPO_PREFIX 来调这个函数：solution 没有专属 preset org，
    它散在默认那批里，按 `solution--` 过滤会返回空列表、让 solution 全部消失。
    solution 应当用 `SKILL_REPO_PREFIX`（= 通用预置 org）。
    """
    return [name for name, _ in _preset_org_entries() if preset_org_prefix(name) == prefix]


def all_preset_orgs() -> list[str]:
    """所有 preset org，不分资源类型。只给"与类型无关"的判断用（如匿名白名单）。"""
    return [name for name, _ in _preset_org_entries()]


def is_any_preset_org(org: str) -> bool:
    """这个 org 是不是**任意一类**资源的预置 org。

    名字里的 any 是刻意的。它回答不了「匿名能不能读这个 org」——那个问题必须**按
    资源类型**回答：模板的预置 org 里可能躺着一个私有的 skill-- 仓库（维护者直接
    git push 进去的），拿本函数当 skill 的匿名白名单，那个私有仓库就会被 admin
    token 端给未登录访客。

    - 「匿名能读吗」→ 用本资源自己的 `preset_org_names(prefix)`
    - 「这名字是不是平台保留的」→ 用 `reserved_orgs.is_reserved_org()`
    - 「这 org 是不是用户自己的」→ 才是本函数
    """
    return org in all_preset_orgs()


@lru_cache(maxsize=1)
def preset_skill_rank() -> dict[tuple[str, str], int]:
    """``(org_name, gitea_repo_name) -> 展示序号``，取自 presets.yaml 里 seed_repos
    的出现顺序——让前端预置 skill 按 yaml 顺序展示（改 yaml + 重启即重排）。

    slug 推导跟 bootstrap 一致：显式 ``name`` 优先，否则 ``display_name`` 转拼音。
    未在 yaml 声明的 skill 不进此表，列表里会排到所有已声明的之后（保持创建序）。
    """
    cfg = _load_presets_config()
    rank: dict[tuple[str, str], int] = {}
    counter = 0
    for org_entry in cfg.get("preset_orgs") or []:
        if not isinstance(org_entry, dict):
            continue  # 纯字符串 org 没有 seed_repos
        org_name = org_entry.get("name")
        if not org_name:
            continue
        for repo_entry in org_entry.get("seed_repos") or []:
            if isinstance(repo_entry, str):
                slug = repo_entry
            elif isinstance(repo_entry, dict):
                explicit = repo_entry.get("name")
                display_name = repo_entry.get("display_name")
                if explicit:
                    slug = str(explicit)
                elif display_name:
                    slug = pinyin_slug(str(display_name))
                else:
                    continue
            else:
                continue
            key = (str(org_name), preset_org_prefix(str(org_name)) + slug)
            if key not in rank:  # 撞名时以首次出现为准
                rank[key] = counter
                counter += 1
    return rank


def reset_presets_cache() -> None:
    """测试用——presets.yaml 在测试间会变。"""
    _load_presets_config.cache_clear()
    preset_skill_rank.cache_clear()


def is_user_namespace(org: str, gitea_username: str | None) -> bool:
    """org 是该用户的个人 namespace 吗？"""
    if gitea_username is None:
        return False
    return org == gitea_username


# ---------------------------------------------------------------------------
# Org 维护者 team（Phase 4 授权）
# ---------------------------------------------------------------------------

# 默认只有 Owners team。给同事「维护」权限 = 加进一个 write team。bh 约定用一个
# 名为 maintainers 的 write team（覆盖 org 下所有 repo）。write team 必须给
# units_map（每 unit→权限），否则 Gitea 拒建。
MAINTAINERS_TEAM_NAME = "maintainers"
# 只给 skill 维护实际需要的最小 unit：code（上传内容）+ releases（切正式版）。
# 不给 issues/pulls/wiki——维护者不该顺带能改这些。
MAINTAINER_UNITS = {
    "repo.code": "write",
    "repo.releases": "write",
}


def find_team(teams: list[dict], name: str) -> int | None:
    for t in teams:
        if t.get("name") == name:
            return int(t["id"])
    return None


async def ensure_maintainers_team(
    client: GiteaClient, org: str, *, token: str
) -> int:
    """取 org 的 maintainers team id；不存在就建。调用方的 token 须是 org owner
    （Gitea 对 create/list team 自行判权）。"""
    teams = await client.list_org_teams(org, token=token)
    existing = find_team(teams, MAINTAINERS_TEAM_NAME)
    if existing is not None:
        return existing
    try:
        created = await client.create_team(
            org,
            name=MAINTAINERS_TEAM_NAME,
            units_map=MAINTAINER_UNITS,
            token=token,
        )
        return int(created["id"])
    except GiteaError as exc:
        # 并发：另一个请求刚建好同名 team → Gitea 回 422/409。重列拿它的 id。
        if exc.status_code in (409, 422):
            teams = await client.list_org_teams(org, token=token)
            found = find_team(teams, MAINTAINERS_TEAM_NAME)
            if found is not None:
                return found
        raise


# ---------------------------------------------------------------------------
# SKILL.md frontmatter
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ParsedSkillMd:
    name: str
    description: str
    content: str


def parse_skill_md_text(text: str, *, fallback_id: str) -> ParsedSkillMd:
    """纯字符串解析 SKILL.md frontmatter——无副作用、不读文件系统。

    frontmatter 缺失/损坏时 name/description 留空，content = 原文。
    """
    # 归一化换行：srd 等来源用 CRLF，frontmatter 正则只认 \n，否则整段
    # frontmatter 漏进正文、name 也解析不出（详情标题回退成 slug）。
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    name = fallback_id
    description = ""
    content = text

    match = _FRONTMATTER_RE.match(text)
    if match:
        try:
            fm = yaml.safe_load(match.group(1))
        except yaml.YAMLError:
            logger.debug("invalid SKILL.md frontmatter; id=%s", fallback_id)
            fm = None
        if isinstance(fm, dict):
            raw_name = fm.get("name")
            if raw_name is not None:
                name = str(raw_name)
            raw_desc = fm.get("description")
            if raw_desc is not None:
                description = str(raw_desc).strip()
        content = match.group(2).strip()
    return ParsedSkillMd(name=name, description=description, content=content)


def decode_file_text(file: GiteaContent) -> str | None:
    """把 Gitea Contents API 返回的 base64 内容还原成 utf-8 字符串。

    返回 None 表示空文件、非 utf-8 文本、或超出大小限制。
    """
    if file.encoding != "base64" or file.content is None:
        return None
    if file.size > settings.max_file_read_bytes:
        return None
    try:
        raw = base64.b64decode(file.content)
    except (ValueError, TypeError):
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


# ---------------------------------------------------------------------------
# Topic 解读
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# 分类（挪用 repo website 字段，见 docs §12.1）。读写都收在这里，将来换 topic/
# 词表方案只改这一处。
# ---------------------------------------------------------------------------

CATEGORY_MAX_LEN = 64


def repo_category(repo: GiteaRepo) -> str | None:
    """从 repo.website 读分类。挡掉真 URL（有人当主页用过）——URL 不算分类。"""
    val = (repo.website or "").strip()
    if not val:
        return None
    low = val.lower()
    if low.startswith("http://") or low.startswith("https://"):
        return None
    return val


def normalize_category_input(value: str) -> str:
    """写入前规整分类值：去首尾空白、去换行、限长、拒 URL-like。返回要写进
    website 的值（空串 = 清除分类）。非法抛 ValueError。"""
    v = (value or "").strip().replace("\r", " ").replace("\n", " ").strip()
    if not v:
        return ""
    if len(v) > CATEGORY_MAX_LEN:
        raise ValueError(f"分类过长（>{CATEGORY_MAX_LEN}）")
    low = v.lower()
    if low.startswith("http://") or low.startswith("https://"):
        raise ValueError("分类不能是 URL")
    return v


def _flags_from_topics(topics: list[str]) -> tuple[bool, bool, bool, bool]:
    """topics → (preinstalled, uninstall_disabled, has_tools, has_flow)。"""
    topic_set = {t.lower() for t in topics}
    preinstalled = TOPIC_PRESET in topic_set
    uninstall_disabled = TOPIC_LOCKED in topic_set
    has_tools = TOPIC_HAS_TOOLS in topic_set
    has_flow = TOPIC_HAS_FLOW in topic_set
    return preinstalled, uninstall_disabled, has_tools, has_flow


# ---------------------------------------------------------------------------
# Repo → DTO 映射
# ---------------------------------------------------------------------------


def _org_display(
    repo_owner_login: str,
    gitea_username: str | None,
    owner_display: str | None = None,
) -> str:
    """personal namespace（owner.login == gitea_username）显示"我的"；
    否则用 org 展示名（full_name，可中文），缺省回退 login。"""
    if gitea_username and repo_owner_login == gitea_username:
        return "我的"
    return owner_display or repo_owner_login


def split_repo_description(
    description: str | None, *, fallback: str = ""
) -> tuple[str, str]:
    """约定 repo.description = "中文名" 或 "中文名\\n一句话简介"。

    返回 ``(display_name, blurb)``：首行=中文展示名（空则回退 fallback，通常是拼音
    slug），第二行起=简介。供 repo_to_summary 与 search 共用，避免两处剥离逻辑漂移。
    """
    lines = (description or "").split("\n", 1)
    display = lines[0].strip() or fallback
    blurb = lines[1].strip() if len(lines) > 1 else ""
    return display, blurb


def repo_readable(repo: GiteaRepo) -> bool | None:
    """当前请求 token 对该 repo 是否仍有读权限——按 Gitea 返回的 permissions 判定。

    star 是按用户存的，用户失去 org 访问权（被踢出维护者 team / org 转私有等）后
    star **不会自动清除**，而 Gitea ``GET /user/starred`` 是 star 表纯 join、不按
    当前权限过滤——直接信任会把用户已不该看到的 (private/limited org) skill 暴露到
    installed 列表 / installed_only 搜索里。读 star 列表时据此复核、丢弃不可读项。

    返回：``True``/``False`` = permissions 明确可读/不可读；``None`` = permissions
    缺省（部分端点不返回 permissions）——**不能臆断**：可读会泄漏、不可读会误伤正常
    已安装项。调用方拿到 None 时须二次确认（用当前 token 实拉一次 repo，404=不可读）。
    这是安全边界，故不在缺省时 fail-open。
    """
    p = repo.permissions
    if p is None:
        return None
    return p.pull or p.push or p.admin


async def readable_starred_skill_repos(
    client: GiteaClient, *, token: str
) -> list[GiteaRepo]:
    """用户已 star、且**当前仍可读**的 skill repo——installed 列表 / installed_only
    搜索的可信候选集。

    star 失去访问权后不自动清除、Gitea /user/starred 又是 star 表纯 join 不按权限
    过滤（见 repo_readable）。逐个按 permissions 复核：明确可读才收；permissions 缺省
    （None）时**用当前 token 实拉一次 repo 二次确认**（404 = 已失权 → 丢弃），既不
    fail-open 泄漏、也不 fail-closed 误伤。注意：不能用 get_repo_topics 探活——它内部
    吞掉 404 返回 []，无法区分"无 topics"和"无权限"。
    """
    repos: list[GiteaRepo] = []
    page = 1
    while True:
        try:
            chunk = await client.list_starred(token=token, page=page, limit=50)
        except GiteaError:
            logger.exception("list_starred 失败 page=%d", page)
            break
        for repo in chunk:
            if not is_skill_repo(repo.name):
                continue
            readable = repo_readable(repo)
            if readable is None:
                try:
                    readable = (
                        await client.get_repo(repo.owner_login, repo.name, token=token)
                        is not None
                    )
                except GiteaError:
                    readable = False
            if readable:
                repos.append(repo)
        if len(chunk) < 50:
            break
        page += 1
    return repos


async def topics_for_listing(client, repo: GiteaRepo, *, token: str | None) -> list[str]:
    """列表/搜索页取某个 repo 的 topics。

    优先用列表响应里已经带回来的——Gitea 的 repo 列表端点本来就返回 topics，
    而这些页面是按条渲染的，逐条再打一次 /topics 会让耗时随条数线性上涨
    （119 条实测 ~2.2s，每条 ~18ms，全花在这次白打的往返上）。

    只有响应里确实没这个字段（topics is None）才回退去捞。取不到按无 topic 处理：
    这里全是只读展示路径，缺 topic 顶多少个徽标，不值得让整页 500。
    写路径（如 unstar 的 locked 校验）另说，那边必须实时取且 fail-closed。
    """
    if repo.topics is not None:
        return repo.topics
    try:
        return await client.get_repo_topics(repo.owner_login, repo.name, token=token)
    except GiteaError:
        return []


def _is_preset_repo(owner_login: str, gitea_username: str | None, pool_orgs: Collection[str]) -> bool:
    return owner_login != gitea_username and (
        is_any_preset_org(owner_login) or owner_login.casefold() in {p.casefold() for p in pool_orgs}
    )


def repo_tab(
    repo: GiteaRepo,
    *,
    gitea_username: str | None,
    pool_orgs: Collection[str] = (),
    owners: Mapping[int, bool] | None = None,
) -> str:
    """这个 skill 归哪个页签：mine（我是 owner）/ featured（精选）/ shared（别人分享给我的）。

    同一个 skill 只归一个，owner 优先。和 SkillSummary 的 is_owner / is_preset 是同一套
    判据——前端按这两个字段分、后端按这里筛，两边必须一致。
    """
    if _is_owner(repo, gitea_username, owners):
        return "mine"
    return "featured" if _is_preset_repo(repo.owner_login, gitea_username, pool_orgs) else "shared"


def repo_fork_source(repo: GiteaRepo) -> SkillSource | None:
    # Gitea 原生 fork 带 parent；列表未带 parent 时不逐仓库补请求。
    parent = repo.parent
    if not repo.fork or parent is None or not is_skill_repo(parent.name):
        return None
    name = public_skill_name(parent.name)
    display, _ = split_repo_description(parent.description, fallback=name)
    return SkillSource(id=f"{parent.owner_login}/{name}", display_name=display)


def repo_to_summary(
    repo: GiteaRepo,
    *,
    topics: list[str],
    gitea_username: str | None,
    starred_repo_ids: set[int] | None,
    pool_orgs: Collection[str] = (),
    owners: Mapping[int, bool] | None = None,
) -> SkillSummary:
    owner_login = repo.owner_login
    # 对外名 = 剥掉 skill-- 前缀；非 skill repo 不该走到这（调用方已过滤），
    # fail-closed：真漏过来宁可 500 也不把原始 Gitea 名泄漏给前端/ba
    skill_name = public_skill_name(repo.name)
    preinstalled, uninstall_disabled, has_tools, has_flow = _flags_from_topics(topics)

    is_owner = _is_owner(repo, gitea_username, owners)
    is_installed: bool | None = None
    if starred_repo_ids is not None:
        is_installed = repo.id in starred_repo_ids

    # 渠道精选 = 调用方解析出来的那个 pool org（pool_orgs），不按 "pool-" 前缀猜——存量里
    # 可能有恰好叫 pool-x 的个人账号，他分享出去的仓库不能被当成精选；自己名下的一定是我的。
    is_user_owned_org = not _is_preset_repo(owner_login, gitea_username, pool_orgs)
    org_is_mine = is_user_namespace(owner_login, gitea_username)

    # 约定：repo.description = "中文名" 或 "中文名\n一句话简介"。首行作列表标题
    # （避免露拼音 slug），其余作副标题简介。Gitea 保留 description 里的换行。
    _display, _blurb = split_repo_description(repo.description, fallback=skill_name)

    return SkillSummary(
        id=f"{owner_login}/{skill_name}",
        name=skill_name,
        display_name=_display,
        description=_blurb,
        org_display_name=_org_display(owner_login, gitea_username, repo.owner_display_name),
        org_is_mine=org_is_mine,
        created_at=repo.created_at.isoformat() if repo.created_at else None,
        is_owner=is_owner,
        is_installed=is_installed,
        owner_user_id=owner_login if is_user_owned_org else None,
        is_preset=not is_user_owned_org,
        preinstalled=preinstalled,
        uninstall_disabled=uninstall_disabled,
        has_tools=has_tools,
        has_flow=has_flow,
        category=repo_category(repo),
        updated_at=repo.updated_at.isoformat() if repo.updated_at else None,
        install_count=repo.stars_count,
        forked_from=repo_fork_source(repo),
    )


# ---------------------------------------------------------------------------
# 高层查询
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SkillView:
    """detail 端点用的视图：repo + 最近 release + main 上的 SKILL.md 文本。"""

    repo: GiteaRepo
    topics: list[str]
    latest_release: GiteaRelease | None
    skill_md_text: str
    skill_md_ref: str  # 实际读取所用的 ref（release tag 或 default branch）
    has_tools_file: bool
    has_flow_file: bool = False  # flows/main.yaml 在该 ref 下存在
    flow_main_text: str = ""  # 同一次读取拿到的 flows/main.yaml 内容（详情页步骤列表用）


async def fetch_skill_view(
    client: GiteaClient,
    *,
    token: str,
    owner: str,
    name: str,
    version: str | None = None,
) -> SkillView | None:
    """统一抓 repo + topics + release + SKILL.md。

    version 未指定时：**一律读 default branch（main）的最新提交**——检索/下载/展示都
    对齐 main，版本/release 只是可选语义层，不再因为有 release 就改读 release tag
    （避免"详情看的是 tag、下载跑的是 main"的不一致）。
    version 指定时：精确按那个 tag 读，找不到 None。
    """
    repo = await client.get_repo(owner, name, token=token)
    if repo is None:
        return None

    topics = await client.get_repo_topics(owner, name, token=token)

    # latest_release 仍抓来填详情的 release/latest 字段（"正式版"徽标用），但**不**拿它
    # 当读取 ref——内容一律读 main（或显式 version）。
    latest_release = None
    ref = version if version is not None else repo.default_branch
    if version is None:
        try:
            latest_release = await client.get_latest_release(owner, name, token=token)
        except GiteaError:
            logger.exception("拉取 latest release 失败 %s/%s", owner, name)
            latest_release = None

    skill_md = await client.get_file(owner, name, SKILL_FILENAME, ref=ref, token=token)
    if skill_md is None:
        # 该 ref 下没有 SKILL.md——返回空文本，调用方决定是否当 404。
        skill_md_text = ""
    else:
        skill_md_text = decode_file_text(skill_md) or ""

    # tools.py / flows/main.yaml 存在性检查——各一次便宜的 contents 调用
    tools_file = await client.get_file(owner, name, TOOLS_FILENAME, ref=ref, token=token)
    flow_file = await client.get_file(owner, name, FLOW_MAIN_PATH, ref=ref, token=token)

    return SkillView(
        repo=repo,
        topics=topics,
        latest_release=latest_release,
        skill_md_text=skill_md_text,
        skill_md_ref=ref,
        has_tools_file=tools_file is not None,
        has_flow_file=flow_file is not None,
        flow_main_text=(decode_file_text(flow_file) or "") if flow_file is not None else "",
    )


def view_to_detail(
    view: SkillView,
    *,
    gitea_username: str | None,
    starred_repo_ids: set[int] | None,
    version: str | None = None,
    pool_orgs: Collection[str] = (),
    owners: Mapping[int, bool] | None = None,
) -> SkillDetail:
    owner_login = view.repo.owner_login
    skill_name = public_skill_name(view.repo.name)
    skill_id = f"{owner_login}/{skill_name}"
    parsed = parse_skill_md_text(view.skill_md_text, fallback_id=skill_id)

    preinstalled, uninstall_disabled, _has_tools_topic, _has_flow_topic = _flags_from_topics(view.topics)
    # 详情页刚读过这个 ref 下的文件：只信文件。topic 只给列表/搜索用——它是尽力同步的，
    # 删流程后 topic 没撤掉也不该让详情页继续挂 ⚡；看历史版本时同理
    has_flow = view.has_flow_file
    flow_steps = flow_outline(view.flow_main_text) if has_flow else None

    is_installed: bool | None = None
    is_owner = _is_owner(view.repo, gitea_username, owners)
    if starred_repo_ids is not None:
        is_installed = view.repo.id in starred_repo_ids

    # can_manage 必须真登录用户才可能 True：匿名走 admin token 时 repo.permissions
    # 是 admin 的（对所有 repo 有 push），不 gate 会让匿名 UI 误显管理按钮。
    can_manage = gitea_username is not None and view.repo.can_manage
    # can_share 比 can_manage 更窄：点对点分享 = 加 repo 协作者，Gitea 要求 repo
    # admin 权（个人 owner / org owner 有；org 维护者只有 push，没有）。同样 gate
    # 掉匿名 admin token。
    perms = view.repo.permissions
    can_share = gitea_username is not None and bool(perms and perms.admin)
    # 公司名下的 skill 不能再新增点对点分享（那条路不看公司边界，接口已拒）；它分享到
    # Team / 公司。can_share 仍为真是为了让 owner 能看到并撤回存量的点对点分享——
    # 路由层会在没有存量时把它关掉（见 routers.skills._limit_legacy_share）。
    can_add_share = can_share and not is_company_org(view.repo.owner_login)

    release_tag = view.latest_release.tag_name if view.latest_release else None
    # latest = release tag 如有；否则 default branch 名
    latest = release_tag or view.repo.default_branch

    # 渠道精选 = 调用方解析出来的那个 pool org（pool_orgs），不按 "pool-" 前缀猜——存量里
    # 可能有恰好叫 pool-x 的个人账号，他分享出去的仓库不能被当成精选；自己名下的一定是我的。
    is_user_owned_org = not _is_preset_repo(owner_login, gitea_username, pool_orgs)

    # 中文展示名跟列表一致：repo.description 首行；缺失回退拼音 slug。详情页标题用它，
    # 而不是 SKILL.md frontmatter 里的英文/拼音 name（那个会露出拼音 slug）。
    display_name, _ = split_repo_description(view.repo.description, fallback=skill_name)

    return SkillDetail(
        id=skill_id,
        name=parsed.name,
        display_name=display_name,
        description=parsed.description,
        content=parsed.content,
        org_display_name=_org_display(owner_login, gitea_username, view.repo.owner_display_name),
        org_is_mine=is_user_namespace(owner_login, gitea_username),
        version=version or view.skill_md_ref,
        release=release_tag,
        latest=latest,
        owner_user_id=owner_login if is_user_owned_org else None,
        is_preset=not is_user_owned_org,
        is_owner=is_owner,
        is_installed=is_installed,
        preinstalled=preinstalled,
        uninstall_disabled=uninstall_disabled,
        has_flow=has_flow,
        flow_steps=flow_steps,
        category=repo_category(view.repo),
        can_manage=can_manage,
        can_share=can_share,
        can_add_share=can_add_share,
        can_manage_scopes=is_company_org(view.repo.owner_login) and is_owner is True,
        owner_recorded=bool(owners) and view.repo.id in owners,
        updated_at=view.repo.updated_at.isoformat() if view.repo.updated_at else None,
        install_count=view.repo.stars_count,
        forked_from=repo_fork_source(view.repo),
    )


# ---------------------------------------------------------------------------
# 文件列表 / 单文件
# ---------------------------------------------------------------------------


_BINARY_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".webp",
    ".mp4", ".webm", ".mov", ".mkv", ".avi", ".mp3", ".wav", ".ogg",
    ".zip", ".gz", ".tar", ".bz2", ".7z", ".rar",
    ".exe", ".dll", ".so", ".dylib",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx",
    ".pyc", ".pyo", ".class", ".o", ".obj",
    ".woff", ".woff2", ".ttf", ".eot",
}

_EXTENSION_LANGUAGE_MAP = {
    ".py": "python", ".js": "javascript", ".ts": "typescript",
    ".tsx": "tsx", ".jsx": "jsx", ".json": "json", ".yaml": "yaml",
    ".yml": "yaml", ".md": "markdown", ".html": "html", ".css": "css",
    ".sh": "bash", ".bash": "bash", ".zsh": "bash",
    ".toml": "toml", ".ini": "ini", ".cfg": "ini",
    ".xml": "xml", ".sql": "sql", ".rs": "rust", ".go": "go",
    ".java": "java", ".rb": "ruby", ".php": "php", ".c": "c",
    ".cpp": "cpp", ".h": "c", ".hpp": "cpp", ".txt": "text",
}


def file_language(path: str) -> str:
    suffix = "." + path.rsplit(".", 1)[-1].lower() if "." in path else ""
    return _EXTENSION_LANGUAGE_MAP.get(suffix, "text")


def is_binary_path(path: str) -> bool:
    suffix = "." + path.rsplit(".", 1)[-1].lower() if "." in path else ""
    return suffix in _BINARY_EXTENSIONS


MAX_RECURSIVE_FILES = 2000
MAX_RECURSIVE_DIRS = 500


@dataclass(frozen=True)
class RecursiveListing:
    files: list[FileEntry]
    truncated: bool  # 命中 MAX_FILES / MAX_DIRS 上限
    error: bool  # 任何子目录调用失败——给调用方机会决定 502 还是返回 partial


async def list_repo_files_recursive(
    client: GiteaClient,
    *,
    owner: str,
    repo: str,
    token: str,
    ref: str,
    max_files: int = MAX_RECURSIVE_FILES,
    max_dirs: int = MAX_RECURSIVE_DIRS,
) -> RecursiveListing:
    """按 BFS 递归列 repo 全部文件——Gitea 没有"list all files" endpoint，
    只能逐层 contents 调用。

    设上限避免极端 repo 打爆请求：超过 max_files / max_dirs 即停止，标记 truncated。
    任一子目录调用失败标 error；调用方可据此决定是否对客户端 5xx。
    """
    entries: list[FileEntry] = []
    queue: list[str] = [""]
    dirs_visited = 0
    truncated = False
    error = False

    while queue:
        if dirs_visited >= max_dirs or len(entries) >= max_files:
            truncated = True
            break
        path = queue.pop()
        dirs_visited += 1
        try:
            items = await client.list_dir(owner, repo, path, ref=ref, token=token)
        except GiteaError:
            logger.exception("list_dir 失败 %s/%s path=%r ref=%r", owner, repo, path, ref)
            error = True
            continue
        for item in items:
            if item.type == "dir":
                queue.append(item.path)
            elif item.type == "file":
                if len(entries) >= max_files:
                    truncated = True
                    break
                entries.append(
                    FileEntry(
                        path=item.path,
                        size=item.size,
                        is_binary=is_binary_path(item.path),
                    )
                )
        if truncated:
            break

    entries.sort(key=lambda e: e.path)
    return RecursiveListing(files=entries, truncated=truncated, error=error)


def dir_entries_from_contents(items: list[GiteaContent]) -> list[DirEntry]:
    """把一层 Gitea contents 结果转成文件树条目（懒加载文件树用，非递归）。

    - 只保留 dir / file，跳过 symlink / submodule（前端没法展开/预览）；
    - dir 与 file 都走 is_sensitive_archive_path 过滤：既挡敏感文件（.env/凭据），
      也挡噪声目录（.git/node_modules/.venv 等）——否则用户能展开这些目录、还触发
      大量无谓的懒加载请求（旧递归 /files 是按全路径过滤的，这里要对齐）；
    - 目录在前、同类按名排序，和旧 buildTree 的展示顺序一致。
    """
    out: list[DirEntry] = []
    for it in items:
        if it.type not in ("dir", "file"):
            continue
        if is_sensitive_archive_path(it.path):
            continue
        out.append(
            DirEntry(
                name=it.name,
                path=it.path,
                type=it.type,
                size=it.size,
                is_binary=is_binary_path(it.path) if it.type == "file" else False,
            )
        )
    out.sort(key=lambda e: (e.type != "dir", e.name.lower()))
    return out


# ---------------------------------------------------------------------------
# Releases / Versions
# ---------------------------------------------------------------------------


def releases_to_versions(releases: list[GiteaRelease]) -> list[VersionInfo]:
    """Gitea Release → 旧 VersionInfo 形态（version + created_at + changelog）。"""
    return [
        VersionInfo(
            version=r.tag_name,
            created_at=(r.published_at or r.created_at).isoformat()
            if (r.published_at or r.created_at)
            else "",
            changelog=r.body or None,
        )
        for r in releases
    ]


def build_version_list_response(
    releases: list[GiteaRelease],
    *,
    default_branch: str,
) -> VersionListResponse:
    versions = releases_to_versions(releases)
    # release = is_latest（非 prerelease/draft 中最新一条），由 Gitea 通过
    # /releases/latest 单独提供——这里只是把 list 排好；上层负责设 latest pointer。
    release_tag = next(
        (r.tag_name for r in releases if not r.prerelease and not r.draft), None
    )
    latest_tag = release_tag or default_branch
    return VersionListResponse(versions=versions, latest=latest_tag, release=release_tag)


def build_version_list_from_tags(
    tags: list[dict],
    *,
    release_tag: str | None,
    default_branch: str,
    head_sha: str | None = None,
) -> VersionListResponse:
    """版本列表用 tag 全集（上传创建的都是 tag）；release_tag 标出哪个是正式版。

    latest = release_tag 如有；否则指向默认分支 HEAD 的那个 tag（= 最新上传）；
    再否则 default branch 名。不靠 tag 顺序猜最新——Gitea tags 端点按名字排序，
    且不把 default branch 当版本暴露给上层（否则前端会选中 "main" 并据此调
    「设正式版」，给一个分支名当 tag 发布）。
    """
    versions = [
        VersionInfo(
            version=t["name"],
            created_at=((t.get("commit") or {}).get("created")) or "",
            changelog=None,
        )
        for t in tags
        if t.get("name")
    ]
    head_tag = None
    if head_sha:
        head_tag = next(
            (t["name"] for t in tags
             if t.get("name") and ((t.get("commit") or {}).get("sha")) == head_sha),
            None,
        )
    latest = release_tag or head_tag or default_branch
    return VersionListResponse(versions=versions, latest=latest, release=release_tag)


# ---------------------------------------------------------------------------
# Star 集合（用于 is_installed 标注）
# ---------------------------------------------------------------------------


async def starred_repo_ids(client: GiteaClient, *, token: str) -> set[int]:
    """拉取当前 token 用户已 star 的所有 repo id 集合。

    一次调用拿全部页——单用户 star 数量通常不大；后续若量级失控再做分页缓存。
    """
    # GiteaError 不在这吞——直接上抛给唯一调用方 _maybe_starred_ids，由它决定
    # 策略（fail-open 返回 _STARS_ERROR 哨兵）。在这吞成空集会让 gate 误判「真没装」。
    ids: set[int] = set()
    page = 1
    while True:
        repos = await client.list_starred(token=token, page=page, limit=50)
        ids.update(r.id for r in repos)
        if len(repos) < 50:
            break
        page += 1
    return ids


# ---------------------------------------------------------------------------
# 上传 / 版本：zip 解包 + 同步操作 + 版本 diff
# ---------------------------------------------------------------------------

MAX_UPLOAD_FILES = 500
MAX_UPLOAD_TOTAL_BYTES = 50 * 1024 * 1024  # 50 MB 解压后
_UPLOAD_IGNORE_PARTS = {".git", "__pycache__", "node_modules", ".venv", ".DS_Store"}
# 下载归档时要剔除的敏感/噪声路径——避免泄漏 .env / 凭据等。
# 包含两类：路径段命中（任一 part 落在 _UPLOAD_IGNORE_PARTS）+ basename 命中
# 下面的 glob 模式。
_DOWNLOAD_SENSITIVE_GLOBS = (
    ".env", ".env.*",
    "credentials.json", "secrets.json",
    "id_rsa", "id_rsa.*", "id_ed25519", "id_ed25519.*",
    "*.pem", "*.key", "*.p12", "*.pfx", "*.crt",
)


def is_sensitive_archive_path(rel_path: str) -> bool:
    """归档里的相对路径是否敏感（噪声目录 / 凭据文件）——下载时按此过滤。

    rel_path 已剥过归档自带的顶层目录，形如 "scripts/run.py" 或 ".env"。
    """
    import fnmatch

    parts = rel_path.split("/")
    if any(p in _UPLOAD_IGNORE_PARTS for p in parts):
        return True
    name = parts[-1]
    return any(fnmatch.fnmatch(name, pat) for pat in _DOWNLOAD_SENSITIVE_GLOBS)


class UploadError(ValueError):
    """zip 解包/校验失败——路由映射成 400。"""


def unpack_skill_zip(
    data: bytes, *, max_bytes: int = MAX_UPLOAD_TOTAL_BYTES
) -> dict[str, bytes]:
    """解一个上传 zip → {相对路径: 内容}。带安全约束:
    拒 path traversal/绝对路径、跳常见 noise、限文件数 + 解压总大小。

    ``max_bytes`` 同时约束单文件与解压总量。skill 用默认 50MB；软件工厂模板要带
    演示素材，用自己的更大上限——只改路由层的检查没用，这里会二次拦下。
    """
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise UploadError("不是合法的 zip 文件") from exc

    out: dict[str, bytes] = {}
    total = 0
    # 若 zip 内所有条目共享同一个顶层目录（常见：解压出一个文件夹），剥掉它
    names = [n for n in zf.namelist() if not n.endswith("/")]
    top = _common_top_dir(names)
    for info in zf.infolist():
        if info.is_dir():
            continue
        name = info.filename
        rel = name[len(top):] if top and name.startswith(top) else name
        rel = rel.lstrip("/")
        if not rel:
            continue
        parts = rel.split("/")
        if any(p in ("", ".", "..") for p in parts):
            raise UploadError(f"非法路径: {name}")
        if any(p in _UPLOAD_IGNORE_PARTS for p in parts):
            continue
        if info.file_size > max_bytes:
            raise UploadError(f"文件过大: {rel}")
        total += info.file_size
        if total > max_bytes:
            raise UploadError("解压总大小超限")
        if len(out) >= MAX_UPLOAD_FILES:
            raise UploadError(f"文件数超过 {MAX_UPLOAD_FILES}")
        out[rel] = zf.read(info)
    if not out:
        raise UploadError("zip 为空（无有效文件）")
    return out


def _common_top_dir(names: list[str]) -> str:
    """若所有文件都在同一个顶层目录下，返回 `dir/`，否则空串。"""
    tops = {n.split("/", 1)[0] for n in names if "/" in n}
    no_slash = any("/" not in n for n in names)
    if len(tops) == 1 and not no_slash:
        return next(iter(tops)) + "/"
    return ""


def build_sync_operations(
    current_tree: list[dict], new_files: dict[str, bytes]
) -> list[dict]:
    """对比当前 main tree 与新文件集，生成 batch_contents 的 files 操作列表
    （create/update/delete），让 main 变成恰好等于 new_files。"""
    current_sha = {
        e["path"]: e["sha"]
        for e in current_tree
        if e.get("type") == "blob"
    }
    ops: list[dict] = []
    for path, content in new_files.items():
        b64 = base64.b64encode(content).decode("ascii")
        if path in current_sha:
            ops.append({"operation": "update", "path": path, "sha": current_sha[path], "content": b64})
        else:
            ops.append({"operation": "create", "path": path, "content": b64})
    for path, sha in current_sha.items():
        if path not in new_files:
            ops.append({"operation": "delete", "path": path, "sha": sha})
    return ops


def tree_diff(base_tree: list[dict], head_tree: list[dict]) -> list[dict]:
    """两个 ref 的 tree 比较 → 文件级 diff（added/modified/deleted），按 path 排序。

    版本级比较（不下钻 commit）。只看 blob 的 path→sha 异同。
    """
    base = {e["path"]: e["sha"] for e in base_tree if e.get("type") == "blob"}
    head = {e["path"]: e["sha"] for e in head_tree if e.get("type") == "blob"}
    out: list[dict] = []
    for path in sorted(set(base) | set(head)):
        if path not in base:
            out.append({"path": path, "status": "added"})
        elif path not in head:
            out.append({"path": path, "status": "deleted"})
        elif base[path] != head[path]:
            out.append({"path": path, "status": "modified"})
    return out


# ---------------------------------------------------------------------------
# Path resolution
# ---------------------------------------------------------------------------


async def resolve_owner_name(
    client: GiteaClient,
    org: str,
    name: str,
    *,
    token: str,
) -> GiteaRepo | None:
    """统一在 service 层做 404 → None 的归一化。"""
    try:
        return await client.get_repo(org, name, token=token)
    except GiteaNotFound:
        return None
