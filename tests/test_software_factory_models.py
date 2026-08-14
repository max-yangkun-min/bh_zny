"""manifest 简写容错：usage_steps / agents / outputs 写成裸字符串数组也要能解析。

线上 22 个模板里有 8 个这么写（coa、bi-query、uav-recon 等），此前会让整个
TemplateDetail 校验失败、详情接口返回 None，前端静默退化成"没有任何素材"。
"""

from blade_hub.software_factory.manifest import TemplateDetail


def test_detail_accepts_plain_string_lists():
    detail = TemplateDetail.model_validate(
        {
            "title": "COA 翼级简报系统",
            "usage_steps": ["启动隔离 MySQL", "启动 Brief API"],
            "agents": ["COA 推演协作智能体"],
            "outputs": ["COA 阶段简报", "方案对比"],
        }
    )

    assert [s.title for s in detail.usage_steps] == ["启动隔离 MySQL", "启动 Brief API"]
    assert [a.name for a in detail.agents] == ["COA 推演协作智能体"]
    assert [o.name for o in detail.outputs] == ["COA 阶段简报", "方案对比"]


def test_detail_still_accepts_object_lists():
    detail = TemplateDetail.model_validate(
        {
            "title": "Common PLM",
            "usage_steps": [{"step": 1, "title": "描述需求", "description": "越具体越好"}],
            "outputs": [{"type": "doc", "name": "BOM 清单"}],
        }
    )

    assert detail.usage_steps[0].step == 1
    assert detail.usage_steps[0].description == "越具体越好"
    assert detail.outputs[0].type == "doc"
