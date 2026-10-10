"""启动期预置 org / repo 的 bootstrap。

读 ``settings.presets_yaml_path``——schema 见下方 YAML 注释——把声明的 org
和 repo 用 admin token 在 Gitea 里幂等地建好；已有就跳过，不覆盖。

种子 repo 的内容来源：
    每条 ``seed_repos[]`` 可选 ``source_dir`` 字段，指向本地一个目录；
    bootstrap 用 Contents API 把目录下所有文件 push 到 main 分支。
    缺省时只创建空 repo（auto_init），后续运维可以 git push 内容上去。

幂等语义：
    - 已有 org → 跳过创建。
    - 已有 repo（不管空不空）→ 跳过内容上传与 topic 写入。这避免每次启动
      覆盖运维或用户在 Gitea Web 上做的改动。
    - 想强制重新 bootstrap 一个 repo：先在 Gitea 删它。

YAML schema 示例:
    preset_orgs:
      - name: official
        description: 官方维护的 skill
        visibility: public
        seed_repos:
          - name: hello-world
            description: A hello world skill
            topics: [preset, locked]
            source_dir: ./presets/official/hello-world
      - name: community
        description: 社区共建
"""

from __future__ import annotations

import base64
import logging
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from .config import settings
from .gitea.client import GiteaClient
from .gitea.errors import GiteaError, GiteaNotFound
from .gitea.runtime import get_gitea_client
from .software_factory import TEMPLATE_REPO_PREFIX
from .gitea.service import (
    SKILL_FILENAME,
    SKILL_REPO_PREFIX,
    FLOW_MAIN_PATH,
    TOOLS_FILENAME,
    TOPIC_HAS_FLOW,
    TOPIC_HAS_TOOLS,
    pinyin_slug,
    preset_org_prefix,
    reset_presets_cache,
)

logger = logging.getLogger(__name__)

# 跳过这些文件/目录——bootstrap 推种子时不会把它们当成 skill 内容
_IGNORE_NAMES = {".git", ".DS_Store", "__pycache__", "node_modules", ".venv"}
_IGNORE_SUFFIXES = (".pyc", ".pyo")

# 单个种子文件上限——超过的跳过并 log warning；避免把意外大文件
# base64 一次性塞进 JSON body 撑爆内存
_MAX_SEED_FILE_BYTES = 5 * 1024 * 1024  # 5 MB，skill 是纯文本资产，够用
# 非 skill 的预置资源（软件工厂模板）带封面/截图/演示视频，5MB 装不下一段视频。
# 仍有上限：种子是一次 batch_contents 全量 base64 推上去的。
_MAX_MEDIA_SEED_FILE_BYTES = 50 * 1024 * 1024  # 50 MB
# 单仓库种子的**总量**上限。单文件上限挡不住「几个各自合规的大视频」——种子会被
# 完整读进内存，再生成一份 base64 副本（约 1.33 倍），两份叠加就是几百 MB，而这
# 一切发生在启动期。何况内容最终是一次 batch_contents 单个 JSON 推上去的，比这
# 更大 gitea 那头也接不住。
_MAX_SEED_TOTAL_BYTES = 80 * 1024 * 1024  # 80 MB


def _skill_md_description(source_dir: Path) -> str:
    """从 source_dir/SKILL.md 的 YAML frontmatter 读 ``description``（无则空串）。

    让预装 skill 的 repo.description 也带上一句话简介（取自 SKILL.md），而不是只有
    一行光秃秃的中文名——和用户上传的 skill 表现一致。容错：文件/frontmatter 缺失
    或解析失败都返回空串，不阻断 seeding。
    """
    md = source_dir / SKILL_FILENAME
    if not md.is_file():
        return ""
    try:
        text = md.read_text(encoding="utf-8")
    except OSError:
        return ""
    m = re.match(r"^---\n(.*?)\n---", text, re.DOTALL)
    if not m:
        return ""
    try:
        fm = yaml.safe_load(m.group(1))
    except yaml.YAMLError:
        return ""
    if not isinstance(fm, dict):
        return ""
    desc = fm.get("description")
    return str(desc).strip() if desc else ""


def _load_presets() -> dict[str, Any]:
    path = Path(settings.presets_yaml_path)
    if not path.is_file():
        return {}
    with path.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict):
        raise RuntimeError(f"presets.yaml 顶层必须是 dict，得到 {type(data)}")
    return data


class SeedFileTooLarge(RuntimeError):
    """种子里有超限文件，且该资源类型不接受"少几个文件照样上架"。"""


def _iter_repo_files(
    source_dir: Path,
    *,
    max_file_bytes: int = _MAX_SEED_FILE_BYTES,
    strict: bool = False,
):
    """yield (relative_path_str, bytes)，跳过常见 noise + 超大文件。

    ``strict`` 决定超限时是跳过还是抛错：
    - skill（非 strict）：跳过 + 告警。文本资产少一个大文件肉眼可见，也不该因此
      阻断启动。
    - 模板（strict）：抛错 → 调用方回滚删仓库。少了视频的模板是**双重静默**——
      bootstrap 报成功，reader 又因文件不存在把 media 引用裁掉，界面上跟"本来就
      没有视频"完全一样，没人会发现。宁可不上架也不铺残缺模板。
    """
    if not source_dir.is_dir():
        return
    for path in sorted(source_dir.rglob("*")):
        if not path.is_file():
            continue
        if any(part in _IGNORE_NAMES for part in path.parts):
            continue
        # macOS AppleDouble 伴随文件（在 Mac 上打包/解包时为每个文件生成 ._xxx），
        # 不是 skill 内容，丢掉
        if any(part.startswith("._") for part in path.parts):
            continue
        if path.suffix in _IGNORE_SUFFIXES:
            continue
        try:
            size = path.stat().st_size
        except OSError:
            logger.exception("stat 种子文件失败 %s", path)
            continue
        if size > max_file_bytes:
            if strict:
                raise SeedFileTooLarge(
                    f"种子文件过大 {path} ({size} bytes > {max_file_bytes})"
                )
            logger.warning(
                "跳过过大种子文件 %s (%d bytes > %d)——该仓库内容将是不完整的",
                path, size, max_file_bytes,
            )
            continue
        rel = path.relative_to(source_dir).as_posix()
        try:
            yield rel, path.read_bytes()
        except OSError:
            logger.exception("读种子文件失败 %s", path)
            continue


def _seed_validator(org_prefix: str) -> Callable[[dict[str, bytes]], None] | None:
    """按资源类型给出种子内容校验器；没有对应校验就返回 None。

    模板必须有一份合法的 manifest.json——缺了或形状不对，reader 读不出来就会跳过，
    于是仓库建成功了却在界面上根本不存在，而下次 bootstrap 又会在"已存在跳过"处
    掠过它，永远修不好。用与用户上传完全相同的那套 schema 校验。
    """
    if org_prefix == TEMPLATE_REPO_PREFIX:
        from .software_factory.manifest import parse_upload

        def _check(files: dict[str, bytes]) -> None:
            parse_upload(files)  # 不合格抛 ManifestError

        return _check
    if org_prefix == SKILL_REPO_PREFIX:
        from .skill_flows import validate_skill_flows

        def _check_flows(files: dict[str, bytes]) -> None:
            # 坏流程一旦建进仓库,之后的启动会在"已存在跳过"处掠过它,永远修不好
            validate_skill_flows(files)

        return _check_flows
    return None


async def _ensure_org(
    client: GiteaClient,
    *,
    admin_token: str,
    name: str,
    description: str,
    visibility: str,
    full_name: str = "",
) -> bool:
    """返回 True = 新建，False = 已存在。full_name 是展示名（可中文）。"""
    existing = await client.get_org(name, token=admin_token)
    if existing is not None:
        return False
    try:
        await client.create_org(
            name,
            token=admin_token,
            description=description,
            visibility=visibility,
            full_name=full_name,
        )
    except GiteaError:
        logger.exception("创建 preset org 失败 %s", name)
        raise
    return True


async def _ensure_repo_with_seed(
    client: GiteaClient,
    *,
    admin_token: str,
    org: str,
    name: str,
    description: str,
    topics: list[str],
    source_dir: Path | None,
    category: str = "",
    max_file_bytes: int = _MAX_SEED_FILE_BYTES,
    strict_file_size: bool = False,
    validate: Callable[[dict[str, bytes]], None] | None = None,
) -> bool:
    """返回 True = 本次新建并 push 了种子内容；False = 已存在跳过 / 种子不合格。

    顺序刻意是「先把种子读齐并校验，再建仓库」——反过来的话，不合格的种子会留下一个
    已经创建、但内容不可用的仓库，而下次启动会在"已存在跳过"处直接掠过它，永远不会
    修好。校验前置之后，源头修好、重启即可重试。
    """
    # 早退 1：source_dir 声明了但目录不存在/不可读
    if source_dir is not None and not source_dir.is_dir():
        logger.error(
            "preset repo %s/%s 跳过：source_dir %s 不存在或不是目录",
            org, name, source_dir,
        )
        return False

    existing = await client.get_repo(org, name, token=admin_token)
    if existing is not None:
        return False

    # 建仓之前先把种子读齐并校验
    files: list[dict[str, str]] = []
    has_tools_file = False
    has_flow_file = False
    if source_dir is not None:
        raw_files: dict[str, bytes] = {}
        total = 0
        try:
            for rel_path, raw in _iter_repo_files(
                source_dir, max_file_bytes=max_file_bytes, strict=strict_file_size
            ):
                total += len(raw)
                if total > _MAX_SEED_TOTAL_BYTES:
                    raise SeedFileTooLarge(
                        f"种子总量超限 {source_dir}"
                        f" ({total} > {_MAX_SEED_TOTAL_BYTES} bytes)"
                    )
                raw_files[rel_path] = raw
        except SeedFileTooLarge:
            logger.exception("preset repo %s/%s 种子超限，不创建", org, name)
            return False
        if not raw_files:
            # 全是 ._*/.DS_Store/超大文件等被过滤掉了——建出来会是个空壳
            logger.error("preset repo %s/%s 无有效种子文件，不创建", org, name)
            return False
        if validate is not None:
            try:
                validate(raw_files)
            except Exception as exc:
                # 内容不合格的预置资源建出来也是隐形的（reader 读不出就跳过），
                # 且会被下次的"已存在跳过"永久卡住。宁可不建。
                logger.error("preset repo %s/%s 种子内容不合格，不创建：%s", org, name, exc)
                return False
        has_tools_file = TOOLS_FILENAME in raw_files
        has_flow_file = FLOW_MAIN_PATH in raw_files
        files = [
            {
                "operation": "create",
                "path": rel_path,
                "content": base64.b64encode(raw).decode("ascii"),
            }
            for rel_path, raw in sorted(raw_files.items())
        ]
        # 原始字节到这里就没用了；不放手的话内存峰值是「原始 + base64」两份叠加。
        raw_files.clear()

    # 创建 repo——auto_init=False 让我们自己推第一个 commit
    auto_init = source_dir is None
    try:
        await client.create_repo_in_org(
            org,
            name,
            token=admin_token,
            description=description,
            private=False,
            auto_init=auto_init,
            default_branch="main",
        )
    except GiteaError:
        logger.exception("创建 preset repo 失败 %s/%s", org, name)
        raise

    upload_error = False
    if files:
        try:
            # 一次 commit 推全部种子文件，而不是每个文件一个 commit
            await client.batch_contents(
                org,
                name,
                files=files,
                message=f"bootstrap: seed {name} ({len(files)} files)",
                branch="main",
                token=admin_token,
            )
        except GiteaError:
            logger.exception("上传种子内容失败 %s/%s", org, name)
            upload_error = True

    if upload_error:
        # 回滚：删掉本次创建的 repo——否则下次启动 get_repo 命中跳过，
        # 留下永久残缺的空 repo
        logger.warning("seed 失败，回滚 %s/%s", org, name)
        try:
            await client.delete_repo(org, name, token=admin_token)
        except GiteaError:
            logger.exception(
                "回滚删 repo 也失败 %s/%s——需要运维手工清理", org, name
            )
        return False

    # 自动追加 has-tools / has-flow topic
    final_topics = list(topics)
    if has_tools_file and TOPIC_HAS_TOOLS not in final_topics:
        final_topics.append(TOPIC_HAS_TOOLS)
    if has_flow_file and TOPIC_HAS_FLOW not in final_topics:
        final_topics.append(TOPIC_HAS_FLOW)
    if final_topics:
        try:
            await client.replace_repo_topics(
                org, name, final_topics, token=admin_token
            )
        except GiteaError:
            logger.exception("写 topics 失败 %s/%s", org, name)

    # 分类（存 website 字段，见 docs §12.1）
    if category:
        try:
            await client.update_repo(org, name, token=admin_token, website=category)
        except GiteaError:
            logger.exception("写 category 失败 %s/%s", org, name)

    return True


async def run_bootstrap() -> dict[str, Any]:
    """启动期一次性 bootstrap。lifespan 调用一次，Gitea 不可达时记 warning 但不抛。"""
    client = get_gitea_client()
    if client is None:
        logger.info("Gitea 未配置（BLADE_SERVICE_GITEA_URL 缺）；跳过 bootstrap")
        return {"skipped": True, "reason": "gitea-not-configured"}

    admin_token = settings.gitea_admin_token
    if not admin_token:
        logger.warning("GITEA_ADMIN_TOKEN 未配置——无法 bootstrap")
        return {"skipped": True, "reason": "admin-token-missing"}

    try:
        presets = _load_presets()
    except Exception:
        logger.exception("读 presets.yaml 失败——跳过 bootstrap")
        return {"skipped": True, "reason": "presets-yaml-error"}

    preset_orgs = presets.get("preset_orgs") or []
    if not preset_orgs:
        logger.info("presets.yaml 未声明 preset_orgs；跳过 bootstrap")
        return {"skipped": True, "reason": "no-preset-orgs"}

    stats = {"orgs_created": 0, "orgs_existing": 0, "repos_created": 0, "repos_existing": 0}

    for org_entry in preset_orgs:
        if isinstance(org_entry, str):
            org_entry = {"name": org_entry}
        name = org_entry.get("name")
        if not name:
            logger.warning("preset_org 缺 name 字段，跳过：%r", org_entry)
            continue
        description = org_entry.get("description", "")
        visibility = org_entry.get("visibility", "public")
        full_name = org_entry.get("full_name", "")  # 展示名，可中文

        try:
            created = await _ensure_org(
                client,
                admin_token=admin_token,
                name=name,
                description=description,
                visibility=visibility,
                full_name=full_name,
            )
        except GiteaError:
            continue
        stats["orgs_created" if created else "orgs_existing"] += 1

        # repos
        seen_repo_names: set[str] = set()  # 本批次撞名检测
        for repo_entry in org_entry.get("seed_repos") or []:
            if isinstance(repo_entry, str):
                repo_entry = {"name": repo_entry}
            # slug 来源：显式 name（ascii） 优先；否则用 display_name 转拼音
            display_name = repo_entry.get("display_name")
            explicit = repo_entry.get("name")
            if explicit:
                slug = explicit
            elif display_name:
                slug = pinyin_slug(display_name)
            else:
                logger.warning("seed_repo 缺 name/display_name，跳过：%r", repo_entry)
                continue
            # 实际 Gitea repo 名带前缀；默认 skill--，模板 org 声明 template--
            org_prefix = preset_org_prefix(name)
            gitea_repo_name = org_prefix + slug
            # 同批次撞名：两个不同 display_name 可能转出同一 slug（如纯标点→skill），
            # 后者会被当"已存在"静默跳过——这里显式告警，避免悄悄丢 seed
            if gitea_repo_name in seen_repo_names:
                logger.warning(
                    "preset org %s 下 seed 撞名 %s（display_name=%r 转出的 slug 与前面重复）"
                    "——后者会被跳过，请用显式 name 区分",
                    name, gitea_repo_name, display_name,
                )
            seen_repo_names.add(gitea_repo_name)
            source_dir_raw = repo_entry.get("source_dir")
            source_dir = Path(source_dir_raw).resolve() if source_dir_raw else None
            # repo.description 约定 = "中文名\n一句话简介"。简介优先用 presets 显式
            # description，否则从 source_dir 的 SKILL.md frontmatter 读——让预装 skill
            # 也有简介（和上传 skill 一致），不只一行光秃秃的名字。
            blurb = (repo_entry.get("description") or "").strip()
            if not blurb and source_dir is not None:
                blurb = _skill_md_description(source_dir)
            title = (display_name or slug).strip()
            repo_description = f"{title}\n{blurb}" if blurb else title
            try:
                created = await _ensure_repo_with_seed(
                    client,
                    admin_token=admin_token,
                    org=name,
                    name=gitea_repo_name,
                    description=repo_description,
                    topics=list(repo_entry.get("topics") or []),
                    source_dir=source_dir,
                    category=repo_entry.get("category") or "",
                    max_file_bytes=(
                        _MAX_SEED_FILE_BYTES
                        if org_prefix == SKILL_REPO_PREFIX
                        else _MAX_MEDIA_SEED_FILE_BYTES
                    ),
                    # 非 skill 资源缺素材看不出来，超限就整体失败
                    strict_file_size=org_prefix != SKILL_REPO_PREFIX,
                    validate=_seed_validator(org_prefix),
                )
            except GiteaError:
                continue
            stats["repos_created" if created else "repos_existing"] += 1

    # 让 service.preset_org_names() 重新拉一次——bootstrap 可能改了 yaml
    reset_presets_cache()

    logger.info(
        "Bootstrap done: orgs new=%d existing=%d, repos new=%d existing=%d",
        stats["orgs_created"],
        stats["orgs_existing"],
        stats["repos_created"],
        stats["repos_existing"],
    )
    return stats
