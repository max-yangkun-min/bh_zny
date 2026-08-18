"""切片：按标题/段落聚合到 ~target 字符，超长段落硬切，相邻块带 overlap。

按字符不按 token（中文一字≈一 token，英文偏保守），够用。
# ponytail: 语义切片/表格识别等要时再加。
"""

from __future__ import annotations

import re

from .parse import Page
from .store import ChunkIn

_HEADING_RE = re.compile(r"^(#{1,6}\s+.+|第[一二三四五六七八九十百\d]+[章节条]\s*.*|\d+(\.\d+)*\s+\S.*)$")


def _split_paragraphs(text: str) -> list[str]:
    parts = [p.strip() for p in re.split(r"\n\s*\n|\n(?=#{1,6}\s)", text)]
    return [p for p in parts if p]


def _hard_split(text: str, size: int, overlap: int) -> list[str]:
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        j = min(n, i + size)
        # 尽量在句号/换行处断
        if j < n:
            cut = max(text.rfind(c, i + size // 2, j) for c in ("。", "\n", "！", "？", ". "))
            if cut > i:
                j = cut + 1
        out.append(text[i:j].strip())
        if j >= n:
            break
        i = max(j - overlap, i + 1)
    return [o for o in out if o]


def chunk_pages(pages: list[Page], *, target: int = 500, overlap: int = 60) -> list[ChunkIn]:
    chunks: list[ChunkIn] = []
    ord_ = 0
    for page_no, text in pages:
        heading = ""
        buf = ""
        buf_heading = ""

        def flush():
            nonlocal buf, ord_, buf_heading
            if buf.strip():
                meta = {}
                if page_no is not None:
                    meta["page"] = page_no
                if buf_heading:
                    meta["heading"] = buf_heading[:120]
                chunks.append(ChunkIn(ord_, buf.strip(), meta))
                ord_ += 1
            buf = ""

        for para in _split_paragraphs(text):
            first_line = para.split("\n", 1)[0].strip()
            if _HEADING_RE.match(first_line) and len(first_line) < 80:
                heading = first_line.lstrip("#").strip()
            if len(para) > target * 1.5:
                flush()
                for piece in _hard_split(para, target, overlap):
                    buf, buf_heading = piece, heading
                    flush()
                continue
            if buf and len(buf) + len(para) + 1 > target:
                flush()
            if not buf:
                buf_heading = heading
            buf = (buf + "\n" + para) if buf else para
        flush()
    return chunks
