"""切片：一页 / 一节 = 一块。

parse.py 已把标题写成 markdown `#` 行；这里按标题行（也认「第X章」「1.2 xxx」这类）把每页
切成节，每节一块，带 heading 元数据。太短的节并进下一节，太长的节按 max_chars 硬切。
不再按固定 500 字聚合——那种切法把一段话切在句子中间、还把不相干的段落缝在一起，
引用页码和小标题也对不上。
# ponytail: 语义切片/表格识别等要时再加。
"""

from __future__ import annotations

import re

from .parse import Page
from .store import ChunkIn

# 数字编号标题限 1-2 位、最多四级（"3.2.1 成本"），否则「2024 年营收」这种以年份开头的正文行也会被当标题；
# 编号后面不能紧跟数字或 "|"、整行不能含 "|" 或制表符——xlsx 渲染出来的 "12 | Alice"、tsv 的
# "12\tAlice" 都是数据行，不是标题。
_HEADING_RE = re.compile(
    r"^(#{1,6}\s+.+|第[一二三四五六七八九十百\d]+[章节条]\s*.*|\d{1,2}(\.\d{1,2}){0,3} +(?![\d|\t])[^|\t]+)$"
)
# 比这短的节单独成块没意义（往往是只有标题的分隔页），并进下一节
_MIN_SECTION = 120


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


def _sections(text: str) -> list[tuple[str, str]]:
    """把一页文本按标题行切成 [(heading, body)]；标题行本身保留在 body 里（检索要命中它）。"""
    out: list[tuple[str, list[str]]] = []
    heading = ""
    buf: list[str] = []
    for line in text.split("\n"):
        stripped = line.strip()
        # 只认顶格的标题：代码里缩进的 `    # prepare data`、缩进的 Markdown 列表项都不是
        if stripped and line == line.lstrip() and len(stripped) < 80 and _HEADING_RE.match(stripped):
            if buf and any(ln.strip() for ln in buf):
                out.append((heading, buf))
            heading = stripped.lstrip("#").strip()
            buf = [stripped]
            continue
        buf.append(line)
    if buf and any(ln.strip() for ln in buf):
        out.append((heading, buf))
    return [(h, "\n".join(b).strip()) for h, b in out]


# 1200 对齐 ba 给模型看的单条上限（knowledge_base._HIT_TEXT_LIMIT）：再长的块前面 1200 字之外模型看不到
def chunk_pages(
    pages: list[Page], *, max_chars: int = 1200, overlap: int = 60, mode: str = "section"
) -> list[ChunkIn]:
    """mode=section：按页 / 按标题一节一块（默认）；fixed：不看标题，按 max_chars 固定长度切，
    给表格、FAQ、没有标题结构的资料用。"""
    chunks: list[ChunkIn] = []
    ord_ = 0

    def emit(page_no: int | None, heading: str, text: str) -> None:
        nonlocal ord_
        meta: dict = {}
        if page_no is not None:
            meta["page"] = page_no
        if heading:
            meta["heading"] = heading[:120]
        chunks.append(ChunkIn(ord_, text, meta))
        ord_ += 1

    if mode == "fixed":
        for page_no, text in pages:
            for piece in _hard_split(text, max_chars, overlap):
                emit(page_no, "", piece)
        return chunks

    for page_no, text in pages:
        secs = _sections(text)
        # 太短的节并进下一节；最后一节太短就并进上一节
        merged: list[tuple[str, str]] = []
        for h, body in secs:
            if merged and len(merged[-1][1]) < _MIN_SECTION:
                ph, pb = merged[-1]
                merged[-1] = (h or ph, pb + "\n\n" + body)  # 标题取内容多的那节
            else:
                merged.append((h, body))
        if len(merged) > 1 and len(merged[-1][1]) < _MIN_SECTION:
            h, body = merged.pop()
            ph, pb = merged[-1]
            merged[-1] = (ph, pb + "\n\n" + body)
        for h, body in merged:
            if len(body) <= max_chars:
                emit(page_no, h, body)
            else:
                for piece in _hard_split(body, max_chars, overlap):
                    emit(page_no, h, piece)
    return chunks
