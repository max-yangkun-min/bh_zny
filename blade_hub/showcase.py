"""技能仓库展示资料的结构与路径约束。"""
from pydantic import BaseModel, ConfigDict, field_validator


def validate_showcase_path(path: str) -> str:
    parts = path.split("/")
    if (len(parts) < 2 or parts[0] != "showcase"
            or any(p in ("", ".", "..") for p in parts)
            or "\\" in path or any(ord(c) < 32 or ord(c) == 127 for c in path)):
        raise ValueError("image must be a file under showcase/")
    return path


class ShowcaseCase(BaseModel):
    model_config = ConfigDict(strict=True)
    title: str
    prompt: str
    description: str | None = None
    image: str | None = None

    @field_validator("image")
    @classmethod
    def image_path(cls, value: str | None) -> str | None:
        return validate_showcase_path(value) if value is not None else None


class SkillShowcase(BaseModel):
    model_config = ConfigDict(strict=True)
    tries: list[str]
    cases: list[ShowcaseCase]
