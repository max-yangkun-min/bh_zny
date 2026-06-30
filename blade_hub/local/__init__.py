"""本地模式：Gitea 未配置时的 fallback 后端。

布局（扁平，单一伪 org "local"）：
    <local_data_path>/skills/<skill-id>/SKILL.md       (+ 任意附件 / tools.py)
    <local_data_path>/solutions/<solution-id>/solution.yaml  (+ roles/, skills/builtin/)

约束：无版本 / 无鉴权 / 无 star / 无 team / 无 release / 无 diff / 无 fork。
列表加 5s TTL 缓存，详情/文件读直接走 fs（小规模够快）。
"""

LOCAL_ORG = "local"
LOCAL_ORG_DISPLAY = "本地"
