"""软件工厂模板中心（gitea-native，只读）。

「软件工厂模板」是另一种 repo：结构上和 skill / solution 一样是一个 gitea repo，只不过
repo 里有一部分文件（manifest.json + 演示素材）用于指导展示。当前只做**只读展示 + 下载**，
不涉及权限 / 组织之外的鉴权。

存储：模板作为 gitea repo 存在专用 org（默认 `software-factory`）下，repo 名加前缀
`template--<slug>`（前缀只在 gitea 侧，不暴露给前端 / id）。预热(bootstrap)时由
`seed_templates()` 从种子目录 commit 进去；读取走 admin token，所有用户只读可见。

仅 gitea 模式提供；本地模式只保留 skill / solution。
"""

TEMPLATE_REPO_PREFIX = "template--"
MANIFEST_FILENAME = "manifest.json"
ORG_DISPLAY_NAME = "软件工厂模板"


def to_gitea_template_repo(slug: str) -> str:
    return f"{TEMPLATE_REPO_PREFIX}{slug}"


def from_gitea_template_repo(repo_name: str) -> str:
    if repo_name.startswith(TEMPLATE_REPO_PREFIX):
        return repo_name[len(TEMPLATE_REPO_PREFIX):]
    return repo_name


def is_template_repo(repo_name: str) -> bool:
    return repo_name.startswith(TEMPLATE_REPO_PREFIX)
