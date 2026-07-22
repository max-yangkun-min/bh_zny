"""列表页取 topics 不该逐条回打 Gitea——repo 列表端点本来就带 topics。

回归的是耗时随条数线性上涨的问题（119 条 ~2.2s，每条 ~18ms 全花在这次白打的
往返上）。断言的是「有就不再请求」这个行为本身，不是墙钟时间。
"""

import pytest

from blade_hub.gitea import service as gitea_service
from blade_hub.gitea.errors import GiteaError
from blade_hub.gitea.models import GiteaRepo


class _CountingClient:
    """记账用的假 client：只关心 get_repo_topics 被打了几次。"""

    def __init__(self, topics=None, raises=False):
        self.calls = 0
        self._topics = topics or []
        self._raises = raises

    async def get_repo_topics(self, owner, name, *, token):
        self.calls += 1
        if self._raises:
            raise GiteaError(500, "gitea 挂了")
        return self._topics


def _repo(topics):
    return GiteaRepo(
        id=1,
        name="skill--demo",
        full_name="BladeAI/skill--demo",
        owner={"id": 2, "login": "BladeAI"},
        topics=topics,
    )


@pytest.mark.asyncio
async def test_列表响应带了_topics_就不再请求():
    client = _CountingClient(topics=["不该被用到"])
    repo = _repo(["has-tools", "preset"])

    topics = await gitea_service.topics_for_listing(client, repo, token="t")

    assert topics == ["has-tools", "preset"]
    assert client.calls == 0


@pytest.mark.asyncio
async def test_空_topics_也算带了_不触发回退():
    """[] 是「确实没有 topic」，不是「端点没返回」——不能再去捞一次。"""
    client = _CountingClient(topics=["不该被用到"])

    topics = await gitea_service.topics_for_listing(client, _repo([]), token="t")

    assert topics == []
    assert client.calls == 0


@pytest.mark.asyncio
async def test_端点没返回_topics_时回退去捞():
    client = _CountingClient(topics=["preset"])

    topics = await gitea_service.topics_for_listing(client, _repo(None), token="t")

    assert topics == ["preset"]
    assert client.calls == 1


@pytest.mark.asyncio
async def test_回退失败按无_topic_处理_不抛():
    """只读展示路径：缺 topic 顶多少个徽标，不该让整页 500。"""
    client = _CountingClient(raises=True)

    topics = await gitea_service.topics_for_listing(client, _repo(None), token="t")

    assert topics == []
    assert client.calls == 1


def test_repo_列表响应里的_topics_会被解析进模型():
    """真正的根因是 GiteaRepo 当初没声明 topics，pydantic 把它丢了。"""
    raw = {
        "id": 7,
        "name": "skill--demo",
        "full_name": "BladeAI/skill--demo",
        "owner": {"id": 2, "login": "BladeAI"},
        "topics": ["has-tools", "preset"],
    }
    assert GiteaRepo.model_validate(raw).topics == ["has-tools", "preset"]

    raw.pop("topics")
    assert GiteaRepo.model_validate(raw).topics is None
