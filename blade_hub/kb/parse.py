"""文件字节 → 文本页列表 [(page_no|None, text)]。

尽量 stdlib：txt/md/csv/json/html/docx(zip+xml) 都不用第三方；pdf 用 pypdf。
其它扩展名当纯文本尝试解码，解不出就报不支持。
# ponytail: 不上 unstructured/markitdown（几十个依赖）；xlsx/pptx 等要时再单加。
"""

from __future__ import annotations

import html
import io
import json
import re
import zipfile
from pathlib import PurePosixPath
from xml.etree import ElementTree as ET

Page = tuple[int | None, str]

TEXT_EXT = {".txt", ".md", ".markdown", ".csv", ".tsv", ".log", ".yaml", ".yml", ".toml", ".ini", ".rst"}
CODE_EXT = {".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".go", ".rs", ".c", ".cpp", ".h", ".sh", ".sql", ".xml"}
SUPPORTED_EXT = TEXT_EXT | CODE_EXT | {".json", ".html", ".htm", ".docx", ".pdf"}

_TAG_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.S | re.I)
_HTML_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"[ \t\r\f\v]+")


class UnsupportedFile(ValueError):
    pass


def _decode(data: bytes) -> str:
    for enc in ("utf-8", "utf-8-sig", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _clean(text: str) -> str:
    text = text.replace("\x00", "")
    text = _WS_RE.sub(" ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _html_to_text(raw: str) -> str:
    raw = _TAG_RE.sub(" ", raw)
    raw = re.sub(r"<(br|p|div|li|h[1-6]|tr)[^>]*>", "\n", raw, flags=re.I)
    return html.unescape(_HTML_RE.sub(" ", raw))


_MAX_DOCX_XML_BYTES = 50 * 1024 * 1024
_ZIP_READ_CHUNK = 1024 * 1024


def _read_zip_entry_bounded(z: zipfile.ZipFile, name: str, limit: int) -> bytes:
    """流式解压 zip 条目，边读边计数，一超过上限立刻中断——不能只信 ZipInfo.file_size
    就直接 z.read() 整个 entry：这个字段是压缩包自己声明的，可以撒谎；体积很小但解压
    后巨大的 zip bomb 或损坏文档都能靠一次性 read() 把进程内存撑爆。"""
    info = z.getinfo(name)
    if info.file_size > limit:
        raise UnsupportedFile(f"{name} 解压后过大")
    buf = bytearray()
    with z.open(name) as entry:
        while True:
            chunk = entry.read(_ZIP_READ_CHUNK)
            if not chunk:
                break
            buf.extend(chunk)
            if len(buf) > limit:
                raise UnsupportedFile(f"{name} 解压后超过上限")
    return bytes(buf)


def _docx_to_text(data: bytes) -> str:
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        xml_bytes = _read_zip_entry_bounded(z, "word/document.xml", _MAX_DOCX_XML_BYTES)
        root = ET.fromstring(xml_bytes)
    paras: list[str] = []
    for p in root.iter(f"{ns}p"):
        txt = "".join(t.text or "" for t in p.iter(f"{ns}t"))
        if txt.strip():
            paras.append(txt)
    return "\n".join(paras)


def _pdf_to_pages(data: bytes) -> list[Page]:
    try:
        from pypdf import PdfReader  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise UnsupportedFile("pdf 解析需要 pypdf") from exc
    reader = PdfReader(io.BytesIO(data))
    pages: list[Page] = []
    for i, page in enumerate(reader.pages, start=1):
        try:
            txt = page.extract_text() or ""
        except Exception:
            txt = ""
        txt = _clean(txt)
        if txt:
            pages.append((i, txt))
    return pages


def parse_bytes(filename: str, data: bytes) -> list[Page]:
    ext = PurePosixPath(filename).suffix.lower()
    if ext == ".pdf":
        return _pdf_to_pages(data)
    if ext == ".docx":
        return [(None, _clean(_docx_to_text(data)))]
    if ext in (".html", ".htm"):
        return [(None, _clean(_html_to_text(_decode(data))))]
    if ext == ".json":
        try:
            obj = json.loads(_decode(data))
            return [(None, _clean(json.dumps(obj, ensure_ascii=False, indent=1)))]
        except Exception:
            return [(None, _clean(_decode(data)))]
    if ext in TEXT_EXT or ext in CODE_EXT:
        return [(None, _clean(_decode(data)))]
    # 无/未知扩展名：二进制味道重就拒，否则按文本
    if b"\x00" in data[:4096]:
        raise UnsupportedFile(f"不支持的文件类型: {ext or filename}")
    return [(None, _clean(_decode(data)))]
