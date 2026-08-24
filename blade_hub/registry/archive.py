"""zip ⇄ 文件字典。解包按中央目录原始条目计数,重复归一化路径直接拒。"""

from __future__ import annotations

import io
import posixpath
import zipfile

from .limits import LIMITS
from .validate import ArtifactError


def unpack(raw: bytes) -> dict[str, bytes]:
    if len(raw) > LIMITS.upload_zip_bytes:
        raise ArtifactError(f"zip 超过上限 {LIMITS.upload_zip_bytes // 1024 // 1024} MB")
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as exc:
        raise ArtifactError(f"不是合法 zip: {exc}") from exc
    infos = [i for i in zf.infolist() if not i.is_dir()]
    if len(infos) > LIMITS.files_per_artifact:
        raise ArtifactError(f"文件数超过上限 {LIMITS.files_per_artifact}")
    if sum(i.file_size for i in infos) > LIMITS.unpacked_bytes:
        raise ArtifactError("解压后总大小超过上限")

    infos = [i for i in infos if not (i.filename.startswith("__MACOSX/") or i.filename.endswith("/.DS_Store") or i.filename == ".DS_Store")]
    root = _common_root([i.filename for i in infos])
    files: dict[str, bytes] = {}
    for info in infos:
        if (info.external_attr >> 16) & 0o170000 == 0o120000:
            raise ArtifactError(f"不接受符号链接: {info.filename}")
        rel = info.filename[len(root):] if root else info.filename
        norm = posixpath.normpath(rel)
        if norm.startswith(("../", "/")) or norm in (".", "..") or "\\" in norm:
            raise ArtifactError(f"非法路径: {info.filename}")
        if norm in files:
            raise ArtifactError(f"重复路径: {norm}")
        try:
            files[norm] = zf.read(info)
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError, ValueError, EOFError) as exc:
            raise ArtifactError(f"zip 条目损坏或不支持: {info.filename}({exc})") from exc
    return files


def _common_root(names: list[str]) -> str:
    """zip 若整体套了一层目录(GitHub 下载常见),剥掉。"""
    firsts = {n.split("/", 1)[0] for n in names if "/" in n}
    if len(firsts) == 1 and all("/" in n for n in names):
        root = next(iter(firsts))
        if root not in (".", "..") and root.strip():
            return root + "/"
    return ""


def pack(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(files):
            zf.writestr(path, files[path])
    return buf.getvalue()
