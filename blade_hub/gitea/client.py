"""Gitea REST API v1 异步客户端。

设计原则:
    - 单例 httpx.AsyncClient，复用连接池；token / BasicAuth 按调用注入
    - 只封装本应用实际用到的端点，不追求全 API 覆盖
    - 目录列表合并并发读取，写成功后立即失效
    - 写入路径克制：应用只在 provisioning / bootstrap 期间用 admin token，
      用户路径之后全部用各自 PAT；star/unstar/fork/delete 走 user PAT。
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import quote

import httpx

from .catalog_reads import CatalogReads
from .errors import GiteaError, GiteaNotFound
from .models import GiteaContent, GiteaOrg, GiteaRelease, GiteaRepo, GiteaUser

logger = logging.getLogger(__name__)


def _q(value: str) -> str:
    """URL-encode 单个 path 片段（不允许 `/` 透传）。"""
    return quote(value, safe="")


def _qp(path: str) -> str:
    """URL-encode 一条多段 path——按 `/` 切，每段单独 encode 再拼。

    用于 contents / archive 等会拼整段 repo 内路径的端点：原始路径里
    可能含空格、`#`、`?`、中文，必须按 segment 编码，不能整条 `quote`
    （那会丢掉 `/` 分隔语义）。
    """
    stripped = path.strip("/")
    if not stripped:
        return ""
    return "/".join(_q(seg) for seg in stripped.split("/"))


# 文件树翻页：单页上限 1000（Gitea 上限），最多翻 20 页 = 2 万条目。
_TREE_PAGE_SIZE = 1000
_MAX_TREE_PAGES = 20


class GiteaClient:
    """长生命周期客户端。在 FastAPI lifespan 中创建一次，应用退出时 close。"""

    def __init__(
        self, base_url: str, *, timeout: float = 10.0,
        on_repo_change: Callable[..., Awaitable[None]] | None = None,
        on_acl_change: Callable[..., Awaitable[None]] | None = None,
        on_team_members_change: Callable[..., Awaitable[None]] | None = None,
    ):
        if not base_url:
            raise ValueError("Gitea base_url 不能为空")
        normalized = base_url.rstrip("/")
        self.base_url = normalized
        self.catalog_reads = CatalogReads()
        self._on_repo_change = on_repo_change
        self._on_acl_change = on_acl_change
        self._on_team_members_change = on_team_members_change
        # trust_env=False：不读系统/环境 HTTP 代理。Gitea 是内部服务，
        # 绝不应该走开发机的 clash / 企业 forward proxy——否则 localhost:3000
        # 会被代理拦截返回 502。需要给 Gitea 配代理的极端场景另行显式支持。
        self._http = httpx.AsyncClient(
            base_url=f"{normalized}/api/v1",
            timeout=timeout,
            trust_env=False,
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def _repo_changed(self, *paths: tuple[str, str | None]) -> None:
        if self._on_repo_change is not None:
            await self._on_repo_change(self, *paths)

    # ---- 内部辅助 ----------------------------------------------------------

    async def _request(
        self,
        method: str,
        path: str,
        *,
        token: str | None = None,
        basic_auth: tuple[str, str] | None = None,
        params: dict[str, Any] | None = None,
        json_body: Any | None = None,
        expect_json: bool = True,
        sudo: str | None = None,
        response_headers: dict[str, str] | None = None,
    ) -> Any:
        """统一请求入口。`token` 走 `Authorization: token X`；`basic_auth`
        走 HTTP Basic（Gitea 的 `/users/{name}/tokens` 端点强制要求）。"""
        if token is None and basic_auth is None:
            raise ValueError("必须提供 token 或 basic_auth 其中之一")
        if token is not None and basic_auth is not None:
            raise ValueError("token 与 basic_auth 不能同时使用")

        headers: dict[str, str] = {}
        auth: tuple[str, str] | None = None
        if token is not None:
            headers["Authorization"] = f"token {token}"
        else:
            auth = basic_auth
        if sudo:
            headers["Sudo"] = sudo  # 站点管理员 token 以该用户身份调用

        try:
            resp = await self._http.request(
                method,
                path,
                params=params,
                json=json_body,
                headers=headers,
                auth=auth,
            )
        except httpx.HTTPError as exc:
            raise GiteaError(0, f"网络错误: {exc}", path=path) from exc

        if resp.status_code == 404:
            raise GiteaNotFound(404, "not found", path=path)
        if 300 <= resp.status_code < 400:
            # Gitea 给转移 / 改名过的仓库留跳转（307）。这里不跟：GET 跟过去拿到的是别的路径下的东西，
            # PUT / DELETE 跟过去会变成 GET。按"这个路径下没有"处理，由 bh 自己的别名表负责转发
            raise GiteaNotFound(resp.status_code, "moved", path=path)
        if resp.status_code >= 400:
            raise GiteaError(resp.status_code, resp.text, path=path)
        if method not in ("GET", "HEAD"):
            self.catalog_reads.invalidate()
        if response_headers is not None:
            response_headers.update(resp.headers)
        if not expect_json or not resp.content:
            return None
        return resp.json()

    # ---- Org ---------------------------------------------------------------

    async def list_orgs(self, *, token: str) -> list[GiteaOrg]:
        """列出当前 token 用户能看到的所有 org（含公开）。"""
        data = await self._request("GET", "/orgs", token=token)
        return [GiteaOrg.model_validate(item) for item in (data or [])]

    async def list_all_orgs_page(self, *, token: str, page: int = 1, limit: int = 50) -> list[GiteaOrg]:
        """站点上全部 org（含 private），分页。走 ``/admin/orgs``，token 必须是站点管理员的——
        ``/orgs`` 按文档只保证返回公开的，私有 org 列不列得出来看 Gitea 版本。"""
        data = await self._request("GET", "/admin/orgs", token=token, params={"page": page, "limit": limit})
        return [GiteaOrg.model_validate(item) for item in (data or [])]

    async def get_org(self, name: str, *, token: str) -> GiteaOrg | None:
        try:
            data = await self._request("GET", f"/orgs/{_q(name)}", token=token)
        except GiteaNotFound:
            return None
        return GiteaOrg.model_validate(data)

    async def create_org(
        self,
        name: str,
        *,
        token: str,
        description: str = "",
        visibility: str = "public",
        full_name: str = "",
    ) -> GiteaOrg:
        """name(slug) 必须 ASCII；full_name 是展示名，可中文。"""
        body: dict[str, Any] = {
            "username": name,
            "description": description,
            "visibility": visibility,
        }
        if full_name:
            body["full_name"] = full_name
        data = await self._request("POST", "/orgs", token=token, json_body=body)
        org = GiteaOrg.model_validate(data)
        await self._repo_changed((org.username, None))
        return org

    async def delete_org(self, name: str, *, token: str) -> None:
        await self._request(
            "DELETE", f"/orgs/{_q(name)}", token=token, expect_json=False
        )
        await self._repo_changed((name, None))

    # ---- Org teams / 成员 --------------------------------------------------

    async def list_org_teams(self, org: str, *, token: str) -> list[dict[str, Any]]:
        """org 下全部 team（含 Owners），翻页拉完。需要 read:organization。"""
        teams: list[dict[str, Any]] = []
        page = 1
        while page <= 50:
            data = await self._request(
                "GET",
                f"/orgs/{_q(org)}/teams",
                token=token,
                params={"page": page, "limit": 50},
            )
            batch = list(data or [])
            teams.extend(batch)
            if len(batch) < 50:
                break
            page += 1
        return teams

    async def find_team_id(self, org: str, name: str, *, token: str) -> int | None:
        """按名字找 org 下的团队 id（Gitea 团队名不分大小写）；没有返回 None。

        走搜索接口再精确比对。搜索是模糊的（"all" 能搜出一堆），所以要翻完才能说
        "没有"；翻到上限还没翻完就报错，绝不把"没翻到"当成"没有"——调用方会据此
        认为团队已不存在而跳过撤权。
        """
        limit = 50
        for page in range(1, 51):
            data = await self._request(
                "GET", f"/orgs/{_q(org)}/teams/search", token=token,
                params={"q": name, "page": page, "limit": limit},
            )
            batch = (data or {}).get("data") or []
            for t in batch:
                if str(t.get("name", "")).casefold() == name.casefold():
                    return int(t["id"])
            if len(batch) < limit:
                return None
        raise GiteaError(0, f"org {org} 下匹配 {name!r} 的团队太多，无法确认", path=f"/orgs/{org}/teams/search")

    async def _catalog_collection(self, path: str, *, token: str):
        page = 1
        while True:
            data = await self._request("GET", path, token=token, params={"page": page, "limit": 50})
            if not data:
                return
            for item in data:
                yield item
            page += 1

    async def catalog_org_members(self, org: str, *, token: str) -> list[GiteaUser]:
        return [GiteaUser.model_validate(user) async for user in
                self._catalog_collection(f"/orgs/{_q(org)}/members", token=token)]

    async def catalog_team_members(self, team_id: str, *, token: str) -> list[GiteaUser]:
        return [GiteaUser.model_validate(user) async for user in
                self._catalog_collection(f"/teams/{team_id}/members", token=token)]

    async def catalog_org_teams(self, org: str, *, token: str) -> list[dict[str, Any]]:
        return [team async for team in self._catalog_collection(f"/orgs/{_q(org)}/teams", token=token)]

    async def catalog_team_repo_ids(self, team_id: str, *, token: str) -> list[int]:
        return [repo["id"] async for repo in self._catalog_collection(f"/teams/{team_id}/repos", token=token)]

    async def catalog_team_org(self, team_id: str, *, token: str) -> str | None:
        data = await self._request("GET", f"/teams/{team_id}", token=token)
        return (data.get("organization") or {}).get("username")

    async def catalog_team_repo_id(self, team_id: str, org: str, repo: str, *, token: str) -> int | None:
        try:
            data = await self._request("GET", f"/teams/{team_id}/repos/{_q(org)}/{_q(repo)}", token=token)
        except GiteaNotFound:
            return None
        return data["id"]

    async def add_team_repo(self, team_id: int, org: str, repo: str, *, token: str) -> None:
        """把仓库加进团队（团队成员按团队权限访问它）。重复加幂等。"""
        await self._request(
            "PUT", f"/teams/{team_id}/repos/{_q(org)}/{_q(repo)}", token=token, expect_json=False
        )
        if self._on_acl_change is not None:
            await self._on_acl_change(self, org, repo, team_id=str(team_id))

    async def remove_team_repo(self, team_id: int, org: str, repo: str, *, token: str) -> None:
        """把仓库移出团队。本就不在时 Gitea 返回 204，幂等。"""
        await self._request(
            "DELETE", f"/teams/{team_id}/repos/{_q(org)}/{_q(repo)}", token=token, expect_json=False
        )
        if self._on_acl_change is not None:
            await self._on_acl_change(self, org, repo, team_id=str(team_id))

    async def create_team(
        self,
        org: str,
        *,
        name: str,
        units_map: dict[str, str],
        permission: str = "write",
        includes_all_repositories: bool = True,
        token: str,
    ) -> dict[str, Any]:
        """建 team。写权限 team 必须给 units_map（每个 unit→权限），否则 Gitea
        报 "units permission should not be empty"。需要 write:organization + owner。"""
        data = await self._request(
            "POST",
            f"/orgs/{_q(org)}/teams",
            token=token,
            json_body={
                "name": name,
                "permission": permission,
                "includes_all_repositories": includes_all_repositories,
                "units_map": units_map,
            },
        )
        await self._repo_changed((org, None))
        return dict(data or {})

    async def list_team_members(
        self, team_id: int, *, token: str
    ) -> list[GiteaUser]:
        members: list[GiteaUser] = []
        page = 1
        while page <= 50:
            try:
                data = await self._request(
                    "GET",
                    f"/teams/{team_id}/members",
                    token=token,
                    params={"page": page, "limit": 50},
                )
            except GiteaNotFound:
                break
            batch = [GiteaUser.model_validate(item) for item in (data or [])]
            members.extend(batch)
            if len(batch) < 50:
                break
            page += 1
        return members

    async def add_team_member(self, team_id: int, username: str, *, token: str) -> None:
        """把用户加进 team（也即加进 org）。需要 write:organization + owner。"""
        await self._request(
            "PUT",
            f"/teams/{team_id}/members/{_q(username)}",
            token=token,
            expect_json=False,
        )
        if self._on_team_members_change is not None:
            await self._on_team_members_change(self, str(team_id))

    async def remove_team_member(
        self, team_id: int, username: str, *, token: str
    ) -> None:
        await self._request(
            "DELETE",
            f"/teams/{team_id}/members/{_q(username)}",
            token=token,
            expect_json=False,
        )
        if self._on_team_members_change is not None:
            await self._on_team_members_change(self, str(team_id))

    # ---- Repo --------------------------------------------------------------

    async def _repo_page(self, path: str, token: str, page: int, limit: int):
        async def fetch():
            headers = {}
            data = await self._request(
                "GET", path, token=token, params={"page": page, "limit": limit},
                response_headers=headers,
            )
            return data, headers

        return await self.catalog_reads.page(path, token, page, limit, fetch)

    async def list_repos_in_org(
        self,
        org: str,
        *,
        token: str,
        page: int = 1,
        limit: int = 50,
    ) -> list[GiteaRepo]:
        data, _ = await self._repo_page(f"/orgs/{_q(org)}/repos", token, page, limit)
        return [GiteaRepo.model_validate(item) for item in (data or [])]

    async def list_user_repos(
        self,
        username: str,
        *,
        token: str,
        page: int = 1,
        limit: int = 50,
    ) -> list[GiteaRepo]:
        """指定用户 namespace 下的 repo——视权限可能不全。"""
        data, _ = await self._repo_page(f"/users/{_q(username)}/repos", token, page, limit)
        return [GiteaRepo.model_validate(item) for item in (data or [])]

    async def list_my_repos(
        self,
        *,
        token: str,
        page: int = 1,
        limit: int = 50,
    ) -> list[GiteaRepo]:
        """当前 token 用户能访问的所有 repo：自有 + 协作 + 通过 org/team 拿到的。"""
        data, _ = await self._repo_page("/user/repos", token, page, limit)
        return [GiteaRepo.model_validate(item) for item in (data or [])]

    async def list_my_orgs(self, *, token: str) -> list[GiteaOrg]:
        """当前 token 用户所属的 orgs（不含 public 但未加入的）。"""
        data = await self._request("GET", "/user/orgs", token=token)
        return [GiteaOrg.model_validate(item) for item in (data or [])]

    async def get_org_permissions(
        self, org: str, username: str, *, token: str
    ) -> dict[str, Any]:
        """某用户对某 org 的权限位：is_owner / is_member / can_create_repository
        / can_read / can_write 等。fork 到 org 前用 can_create_repository 判权
        （维护者 write team 不含建 repo 权，只有 owner 默认有）。org 不存在抛
        GiteaNotFound。"""
        return await self._request(
            "GET",
            f"/users/{_q(username)}/orgs/{_q(org)}/permissions",
            token=token,
        )

    async def get_repo(self, owner: str, name: str, *, token: str) -> GiteaRepo | None:
        try:
            data = await self._request(
                "GET", f"/repos/{_q(owner)}/{_q(name)}", token=token
            )
        except GiteaNotFound:
            return None
        return GiteaRepo.model_validate(data)

    async def get_repo_by_id(self, repo_id: int, *, token: str) -> GiteaRepo | None:
        """按仓库 id 找，不管它现在在谁名下、叫什么（改名 / 转移都不影响 id）。"""
        try:
            data = await self._request("GET", f"/repositories/{int(repo_id)}", token=token)
        except GiteaNotFound:
            return None
        return GiteaRepo.model_validate(data)

    async def search_repos(
        self,
        *,
        token: str,
        q: str = "",
        owner_id: int | None = None,
        exclusive_owner: bool = False,
        topic: str | None = None,
        page: int = 1,
        limit: int = 50,
    ) -> list[GiteaRepo]:
        """Gitea repo 搜索。

        owner_id + exclusive_owner=True 用来"只搜某个 user/org **owned** 的 repo"，
        而不是该用户参与协作的 repo——匿名按 preset org 累加结果时必用，
        否则会混入 collab repo。
        """
        params: dict[str, Any] = {"page": page, "limit": limit}
        if q:
            params["q"] = q
        if owner_id is not None:
            params["uid"] = owner_id
            if exclusive_owner:
                params["exclusive"] = "true"
        if topic:
            params["topic"] = "true"
            params["q"] = topic  # Gitea: topic 搜索是 q + topic=true
        data = await self._request("GET", "/repos/search", token=token, params=params)
        return [GiteaRepo.model_validate(item) for item in (data or {}).get("data", [])]

    async def list_catalog_repos(self, *, token: str, page: int) -> list[GiteaRepo]:
        """Site-wide metadata scan using the Gitea administrator credential."""
        data = await self._request(
            "GET", "/repos/search", token=token,
            params={"q": "skill--", "private": "true", "sort": "id", "order": "asc",
                    "page": page, "limit": 50},
        )
        return [GiteaRepo.model_validate(item) for item in data["data"]]

    async def fork_repo(
        self,
        owner: str,
        name: str,
        *,
        token: str,
        organization: str | None = None,
        fork_name: str | None = None,
    ) -> GiteaRepo:
        """Fork 到当前 token 用户名下；如指定 organization 则 fork 到该 org。fork_name：副本另起的仓库名。"""
        body: dict[str, Any] = {}
        if organization:
            body["organization"] = organization
        if fork_name:
            body["name"] = fork_name
        data = await self._request(
            "POST", f"/repos/{_q(owner)}/{_q(name)}/forks", token=token, json_body=body
        )
        repo = GiteaRepo.model_validate(data)
        await self._repo_changed((repo.owner_login, repo.name))
        return repo

    async def delete_repo(self, owner: str, name: str, *, token: str) -> None:
        await self._request(
            "DELETE",
            f"/repos/{_q(owner)}/{_q(name)}",
            token=token,
            expect_json=False,
        )
        await self._repo_changed((owner, name))

    async def create_repo_in_org(
        self,
        org: str,
        name: str,
        *,
        token: str,
        description: str = "",
        private: bool = False,
        auto_init: bool = True,
        default_branch: str = "main",
    ) -> GiteaRepo:
        """admin/bootstrap 才会用——普通用户不在应用里创建 repo。"""
        data = await self._request(
            "POST",
            f"/orgs/{_q(org)}/repos",
            token=token,
            json_body={
                "name": name,
                "description": description,
                "private": private,
                "auto_init": auto_init,
                "default_branch": default_branch,
            },
        )
        repo = GiteaRepo.model_validate(data)
        await self._repo_changed((repo.owner_login, repo.name))
        return repo

    async def transfer_repo(self, owner: str, name: str, *, new_owner: str, token: str) -> None:
        """把仓库转到另一个名下。用 admin token 时立即生效（不用对方确认），id 不变。"""
        await self._request(
            "POST",
            f"/repos/{_q(owner)}/{_q(name)}/transfer",
            token=token,
            json_body={"new_owner": new_owner},
            expect_json=False,
        )
        await self._repo_changed((owner, name), (new_owner, name))

    async def update_repo(
        self,
        owner: str,
        name: str,
        *,
        token: str,
        website: str | None = None,
        description: str | None = None,
        private: bool | None = None,
        new_name: str | None = None,
    ) -> GiteaRepo:
        """PATCH repo 元数据。只传非 None 的字段。new_name：改仓库名。

        skill 分类挪用 `website` 字段（见 docs §12.1）；owner 才有写权限，
        非 owner Gitea 返回 403。
        """
        body: dict[str, Any] = {}
        if website is not None:
            body["website"] = website
        if description is not None:
            body["description"] = description
        if private is not None:
            body["private"] = private
        if new_name is not None:
            body["name"] = new_name
        data = await self._request(
            "PATCH", f"/repos/{_q(owner)}/{_q(name)}", token=token, json_body=body
        )
        repo = GiteaRepo.model_validate(data)
        await self._repo_changed((owner, name), (repo.owner_login, repo.name))
        return repo

    async def create_user_repo(
        self,
        name: str,
        *,
        token: str,
        description: str = "",
        private: bool = False,
        auto_init: bool = False,
        default_branch: str = "main",
    ) -> GiteaRepo:
        """在 token 持有者自己的 namespace 下建 repo（POST /user/repos）。"""
        data = await self._request(
            "POST",
            "/user/repos",
            token=token,
            json_body={
                "name": name,
                "description": description,
                "private": private,
                "auto_init": auto_init,
                "default_branch": default_branch,
            },
        )
        repo = GiteaRepo.model_validate(data)
        await self._repo_changed((repo.owner_login, repo.name))
        return repo

    async def get_repo_topics(self, owner: str, name: str, *, token: str) -> list[str]:
        try:
            data = await self._request(
                "GET", f"/repos/{_q(owner)}/{_q(name)}/topics", token=token
            )
        except GiteaNotFound:
            return []
        return list((data or {}).get("topics") or [])

    async def add_repo_topic(self, owner: str, name: str, topic: str, *, token: str) -> None:
        """单个 topic 的追加——Gitea 原子端点，不与别人的整份替换互相覆盖。"""
        await self._request(
            "PUT", f"/repos/{_q(owner)}/{_q(name)}/topics/{_q(topic)}",
            token=token, expect_json=False,
        )
        await self._repo_changed((owner, name))

    async def remove_repo_topic(self, owner: str, name: str, topic: str, *, token: str) -> None:
        """单个 topic 的移除（原子端点）；topic 本就不在时 Gitea 回 404，由调用方决定是否忽略。"""
        await self._request(
            "DELETE", f"/repos/{_q(owner)}/{_q(name)}/topics/{_q(topic)}",
            token=token, expect_json=False,
        )
        await self._repo_changed((owner, name))

    async def replace_repo_topics(
        self,
        owner: str,
        name: str,
        topics: list[str],
        *,
        token: str,
    ) -> None:
        """整份替换 topics。只走 admin token：bootstrap 铺预置 repo、管理员开关预装。"""
        await self._request(
            "PUT",
            f"/repos/{_q(owner)}/{_q(name)}/topics",
            token=token,
            json_body={"topics": topics},
            expect_json=False,
        )
        await self._repo_changed((owner, name))

    # ---- Contents ----------------------------------------------------------

    async def list_dir(
        self,
        owner: str,
        repo: str,
        path: str = "",
        *,
        ref: str | None = None,
        token: str,
    ) -> list[GiteaContent]:
        params = {"ref": ref} if ref else None
        try:
            data = await self._request(
                "GET",
                f"/repos/{_q(owner)}/{_q(repo)}/contents/{_qp(path)}",
                token=token,
                params=params,
            )
        except GiteaNotFound:
            return []
        if isinstance(data, list):
            return [GiteaContent.model_validate(item) for item in data]
        # Gitea 在 path 指向单文件时返回对象而非 list
        return [GiteaContent.model_validate(data)] if data else []

    async def get_file(
        self,
        owner: str,
        repo: str,
        path: str,
        *,
        ref: str | None = None,
        token: str,
    ) -> GiteaContent | None:
        params = {"ref": ref} if ref else None
        try:
            data = await self._request(
                "GET",
                f"/repos/{_q(owner)}/{_q(repo)}/contents/{_qp(path)}",
                token=token,
                params=params,
            )
        except GiteaNotFound:
            return None
        if isinstance(data, list):
            return None  # 路径是目录
        return GiteaContent.model_validate(data) if data else None

    async def put_file(
        self,
        owner: str,
        repo: str,
        path: str,
        *,
        content_b64: str,
        message: str,
        branch: str = "main",
        sha: str | None = None,
        token: str,
    ) -> None:
        """新建或更新单个文件。sha 缺省 = 新建；sha 提供 = 更新已有文件。

        path 走 `_qp` segment-encode，跟 list_dir/get_file 一致——含空格/`#`/
        中文等字符的文件名能正确路由。空段/`.`/`..` 由调用方负责拒绝。
        """
        body: dict[str, Any] = {
            "content": content_b64,
            "message": message,
            "branch": branch,
        }
        if sha is not None:
            body["sha"] = sha
        await self._request(
            "POST" if sha is None else "PUT",
            f"/repos/{_q(owner)}/{_q(repo)}/contents/{_qp(path)}",
            token=token,
            json_body=body,
            expect_json=False,
        )
        await self._repo_changed((owner, repo))

    async def batch_contents(
        self,
        owner: str,
        repo: str,
        *,
        files: list[dict[str, Any]],
        message: str,
        branch: str = "main",
        token: str,
    ) -> dict[str, Any]:
        """一次 commit 多文件操作。每个 file: {operation: create|update|delete,
        path, content?(base64), sha?(update/delete 需要)}。返回响应（含 commit.sha，
        供调用方对刚写入的精确 commit 打 tag，而不是对会被并发改动的 main 打）。"""
        data = await self._request(
            "POST",
            f"/repos/{_q(owner)}/{_q(repo)}/contents",
            token=token,
            json_body={"branch": branch, "message": message, "files": files},
        )
        await self._repo_changed((owner, repo))
        return dict(data or {})

    async def get_branch_sha(
        self, owner: str, repo: str, branch: str, *, token: str
    ) -> str | None:
        """分支 HEAD 的 commit sha；分支不存在返回 None。用于判定哪个 tag 是最新
        上传（= 指向默认分支 HEAD 的那个 tag）——Gitea tags 端点按名字排序，不能靠
        顺序猜最新。"""
        try:
            data = await self._request(
                "GET",
                f"/repos/{_q(owner)}/{_q(repo)}/branches/{_q(branch)}",
                token=token,
            )
        except GiteaNotFound:
            return None
        return ((data or {}).get("commit") or {}).get("id")

    async def list_tags(
        self, owner: str, repo: str, *, token: str, page: int = 1, limit: int = 100
    ) -> list[dict[str, Any]]:
        """列 tag。返回 [{name, id, commit:{sha,created}, ...}]。"""
        try:
            data = await self._request(
                "GET",
                f"/repos/{_q(owner)}/{_q(repo)}/tags",
                token=token,
                params={"page": page, "limit": limit},
            )
        except GiteaNotFound:
            return []
        return list(data or [])

    async def create_tag(
        self, owner: str, repo: str, *, tag_name: str, target: str, token: str
    ) -> None:
        await self._request(
            "POST",
            f"/repos/{_q(owner)}/{_q(repo)}/tags",
            token=token,
            json_body={"tag_name": tag_name, "target": target},
            expect_json=False,
        )
        await self._repo_changed((owner, repo))

    async def create_release(
        self,
        owner: str,
        repo: str,
        *,
        tag_name: str,
        name: str = "",
        body: str = "",
        prerelease: bool = False,
        token: str,
    ) -> GiteaRelease:
        data = await self._request(
            "POST",
            f"/repos/{_q(owner)}/{_q(repo)}/releases",
            token=token,
            json_body={
                "tag_name": tag_name,
                "name": name or tag_name,
                "body": body,
                "prerelease": prerelease,
            },
        )
        await self._repo_changed((owner, repo))
        return GiteaRelease.model_validate(data)

    async def get_tree(
        self, owner: str, repo: str, ref: str, *, token: str
    ) -> list[dict[str, Any]]:
        """recursive 列出 ref 下**全部**条目（翻页拉完）。返回 [{path, type, sha, size}]。

        必须翻页：单页上限 1000，而 recursive 结果里连目录条目一起算——几百个文件
        分散在若干层目录下就可能超。调用方（比如按文件树判断素材是否存在）拿到截断
        的结果会把后面的路径当成「不存在」，静默裁掉真实存在的素材。

        ref 不存在（404）或空 repo 尚无该分支（Gitea 返回 400 "sha not found"）
        都视为空 tree 返回 []——新建 repo 首次上传时 main 还不存在。
        """
        out: list[dict[str, Any]] = []
        page = 1
        while page <= _MAX_TREE_PAGES:
            try:
                data = await self._request(
                    "GET",
                    f"/repos/{_q(owner)}/{_q(repo)}/git/trees/{_q(ref)}",
                    token=token,
                    params={"recursive": "true", "page": page, "limit": _TREE_PAGE_SIZE},
                )
            except GiteaNotFound:
                return []
            except GiteaError as exc:
                if exc.status_code == 400 and "sha not found" in str(exc).lower():
                    return []
                raise
            chunk = list((data or {}).get("tree") or [])
            out.extend(chunk)
            if len(chunk) < _TREE_PAGE_SIZE:
                return out
            page += 1
        logger.warning(
            "仓库 %s/%s 的文件树超过 %d 条，已截断", owner, repo, len(out)
        )
        return out

    def archive_url(self, owner: str, repo: str, ref: str, *, fmt: str = "zip") -> str:
        """构造下载归档的 URL——前端可直接 302 跳转过去。"""
        suffix = "zip" if fmt == "zip" else "tar.gz"
        return f"{self.base_url}/api/v1/repos/{_q(owner)}/{_q(repo)}/archive/{_q(ref)}.{suffix}"

    def media_url(self, owner: str, repo: str, path: str, *, ref: str | None = None) -> str:
        """repo 内单个文件的原始字节 URL（Gitea `/media/` 端点，支持 Range 请求）。

        用于服务图片 / 视频等二进制素材——比 Contents API 的 base64 内联更省内存、
        且能 206 断点续传（视频可拖动）。调用方自行带 `Authorization: token`。
        """
        base = f"{self.base_url}/api/v1/repos/{_q(owner)}/{_q(repo)}/media/{_qp(path)}"
        return f"{base}?ref={_q(ref)}" if ref else base

    # ---- Releases ----------------------------------------------------------

    async def list_releases(
        self,
        owner: str,
        repo: str,
        *,
        token: str,
        page: int = 1,
        limit: int = 50,
    ) -> list[GiteaRelease]:
        try:
            data = await self._request(
                "GET",
                f"/repos/{_q(owner)}/{_q(repo)}/releases",
                token=token,
                params={"page": page, "limit": limit},
            )
        except GiteaNotFound:
            return []
        return [GiteaRelease.model_validate(item) for item in (data or [])]

    async def get_latest_release(
        self, owner: str, repo: str, *, token: str
    ) -> GiteaRelease | None:
        """非 prerelease、非 draft 的最新一条；没有则返回 None。"""
        try:
            data = await self._request(
                "GET",
                f"/repos/{_q(owner)}/{_q(repo)}/releases/latest",
                token=token,
            )
        except GiteaNotFound:
            return None
        return GiteaRelease.model_validate(data) if data else None

    # ---- User --------------------------------------------------------------

    async def get_authenticated_user(self, *, token: str) -> GiteaUser:
        data = await self._request("GET", "/user", token=token)
        return GiteaUser.model_validate(data)

    async def get_user(self, username: str, *, token: str) -> GiteaUser | None:
        try:
            data = await self._request("GET", f"/users/{_q(username)}", token=token)
        except GiteaNotFound:
            return None
        return GiteaUser.model_validate(data)

    async def admin_create_user(
        self,
        *,
        admin_token: str,
        username: str,
        email: str,
        password: str,
        full_name: str = "",
        must_change_password: bool = False,
    ) -> GiteaUser:
        data = await self._request(
            "POST",
            "/admin/users",
            token=admin_token,
            json_body={
                "username": username,
                "email": email,
                "password": password,
                "full_name": full_name,
                "must_change_password": must_change_password,
            },
        )
        return GiteaUser.model_validate(data)

    async def admin_set_user_password(
        self,
        username: str,
        *,
        admin_token: str,
        password: str,
    ) -> None:
        """给已存在用户重置密码——用于 PAT 签发前重置回 known random_password
        以便 BasicAuth；之后该密码立即作废（不落库）。"""
        await self._request(
            "PATCH",
            f"/admin/users/{_q(username)}",
            token=admin_token,
            json_body={
                "password": password,
                "source_id": 0,
                "login_name": username,
            },
            expect_json=False,
        )

    async def create_access_token_for_user(
        self,
        username: str,
        *,
        password: str,
        name: str,
        scopes: list[str],
    ) -> str:
        """用 BasicAuth 给用户签 PAT 并返回明文 sha1。

        Gitea 的 `/users/{username}/tokens` 是 special endpoint，必须 BasicAuth，
        admin token / Sudo 都不接受。明文 sha1 只在创建时返回一次。
        """
        data = await self._request(
            "POST",
            f"/users/{_q(username)}/tokens",
            basic_auth=(username, password),
            json_body={"name": name, "scopes": scopes},
        )
        return data["sha1"]

    async def delete_access_token(
        self, username: str, *, password: str, name: str
    ) -> None:
        """按名字删 PAT（BasicAuth）。不存在则静默——用于重签前清掉同名旧 token，
        让重签幂等、不累积。"""
        try:
            await self._request(
                "DELETE",
                f"/users/{_q(username)}/tokens/{_q(name)}",
                basic_auth=(username, password),
                expect_json=False,
            )
        except GiteaNotFound:
            return

    # ---- Stars -------------------------------------------------------------

    async def list_starred(
        self,
        *,
        token: str,
        page: int = 1,
        limit: int = 50,
    ) -> list[GiteaRepo]:
        data, _ = await self._repo_page("/user/starred", token, page, limit)
        return [GiteaRepo.model_validate(item) for item in (data or [])]

    async def list_catalog_starred(self, *, token: str, page: int) -> tuple[list[GiteaRepo], bool]:
        """Gitea may filter unreadable stars after SQL pagination, leaving short pages."""
        data, headers = await self._repo_page("/user/starred", token, page, 50)
        total = headers.get("x-total-count", "")
        more = page * 50 < int(total) if total.isdecimal() else len(data) >= 50
        return [GiteaRepo.model_validate(item) for item in data], more

    async def search_starred_skills(self, *, token: str, user_id: int, page: int) -> list[GiteaRepo]:
        data = await self._request(
            "GET", "/repos/search", token=token,
            params={"starredBy": user_id, "q": "skill--", "private": "true",
                    "sort": "id", "order": "asc", "page": page, "limit": 50},
        )
        return [GiteaRepo.model_validate(item) for item in data["data"]]

    async def list_stargazers(
        self, owner: str, repo: str, *, token: str, page: int = 1, limit: int = 50,
    ) -> list[GiteaUser]:
        """列出 star 了该 repo 的用户（= 安装了该 solution 的人）。上线/下线 fan-out 用。"""
        data = await self._request(
            "GET",
            f"/repos/{_q(owner)}/{_q(repo)}/stargazers",
            token=token,
            params={"page": page, "limit": limit},
        )
        return [GiteaUser.model_validate(item) for item in (data or [])]

    async def is_starred(self, owner: str, repo: str, *, token: str) -> bool:
        try:
            await self._request(
                "GET",
                f"/user/starred/{_q(owner)}/{_q(repo)}",
                token=token,
                expect_json=False,
            )
            return True
        except GiteaNotFound:
            return False

    async def star_repo(self, owner: str, repo: str, *, token: str) -> None:
        await self._request(
            "PUT",
            f"/user/starred/{_q(owner)}/{_q(repo)}",
            token=token,
            expect_json=False,
        )
        await self._repo_changed((owner, repo))

    async def unstar_repo(self, owner: str, repo: str, *, token: str, sudo: str | None = None) -> None:
        """sudo：用站点管理员 token 替这个用户取消 star（清理读不到的 star 时用）。"""
        await self._request(
            "DELETE",
            f"/user/starred/{_q(owner)}/{_q(repo)}",
            token=token,
            expect_json=False,
            sudo=sudo,
        )
        await self._repo_changed((owner, repo))

    # ---- 协作者（点对点分享：给被分享方 read 权）--------------------------

    async def is_collaborator(
        self, owner: str, repo: str, username: str, *, token: str
    ) -> bool:
        """username 是否已是 repo 的直接协作者。用于分享前判断，避免覆盖/降级
        既有协作者权限。"""
        try:
            await self._request(
                "GET",
                f"/repos/{_q(owner)}/{_q(repo)}/collaborators/{_q(username)}",
                token=token,
                expect_json=False,
            )
            return True
        except GiteaNotFound:
            return False

    async def list_collaborators(self, owner: str, repo: str, *, token: str) -> list[GiteaUser]:
        """仓库的直接协作者（不含经团队拿到权限的）。"""
        out: list[GiteaUser] = []
        page = 1
        while True:
            data = await self._request(
                "GET", f"/repos/{_q(owner)}/{_q(repo)}/collaborators", token=token,
                params={"page": page, "limit": 50},
            )
            batch = [GiteaUser.model_validate(u) for u in (data or [])]
            out += batch
            if len(batch) < 50:
                return out
            page += 1

    async def collaborator_permission(self, owner: str, repo: str, username: str, *, token: str) -> str:
        """某人在仓库上的权限档：admin / write / read / none。"""
        data = await self._request(
            "GET", f"/repos/{_q(owner)}/{_q(repo)}/collaborators/{_q(username)}/permission", token=token
        )
        return str((data or {}).get("permission") or "none")

    async def add_collaborator(
        self,
        owner: str,
        repo: str,
        username: str,
        *,
        permission: str = "read",
        token: str,
    ) -> None:
        """把 username 加为 repo 直接协作者（点对点分享）。permission:
        read / write / admin。需调用者对 repo 有 admin 权限。幂等：重复 PUT
        覆盖为新权限。"""
        await self._request(
            "PUT",
            f"/repos/{_q(owner)}/{_q(repo)}/collaborators/{_q(username)}",
            token=token,
            json_body={"permission": permission},
            expect_json=False,
        )
        if self._on_acl_change is not None:
            await self._on_acl_change(self, owner, repo, collaborator=username)

    async def remove_collaborator(
        self, owner: str, repo: str, username: str, *, token: str
    ) -> None:
        """移除 repo 直接协作者（撤销分享）。目标本就不是协作者时 Gitea 返回
        204，天然幂等。"""
        await self._request(
            "DELETE",
            f"/repos/{_q(owner)}/{_q(repo)}/collaborators/{_q(username)}",
            token=token,
            expect_json=False,
        )
        if self._on_acl_change is not None:
            await self._on_acl_change(self, owner, repo, collaborator=username)

    # ---- 健康检查 ----------------------------------------------------------

    async def ping(self) -> bool:
        """无需 token 的可达性探测。"""
        try:
            resp = await self._http.get("/version", timeout=5.0)
            return resp.status_code == 200
        except httpx.HTTPError:
            return False
