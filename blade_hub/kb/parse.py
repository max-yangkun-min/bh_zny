"""文件字节 → 文本页列表 [(page_no|None, text)]。

标题层级统一写成 markdown 的 `#` 行（docx 的 Heading 样式、html 的 h1-h6、xlsx 的 sheet 名），
切片（chunk.py）按这些行分节。页：pdf 一页、pptx 一张幻灯片、xlsx 一个 sheet。

文本格式用 stdlib，Office XML 用 defusedxml，PDF 用 pypdf。
# ponytail: 不上 markitdown（拖 36 个包含 onnxruntime/pandas，离线盒子装不起）；
无文字层的 PDF 页用本地 Poppler + Tesseract OCR；运行时不下载模型。
"""

from __future__ import annotations

import html
import io
import json
import os
import posixpath
import re
import subprocess
import tempfile
import zipfile
from contextlib import ExitStack
from pathlib import Path, PurePosixPath
from typing import Callable, Iterator
from xml.etree.ElementTree import Element

from defusedxml.ElementTree import ParseError, iterparse
from defusedxml.common import DefusedXmlException

Page = tuple[int | None, str]
Progress = Callable[[str, int, int], None]

TEXT_EXT = {".txt", ".md", ".markdown", ".csv", ".tsv", ".log", ".yaml", ".yml", ".toml", ".ini", ".rst"}
CODE_EXT = {".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".go", ".rs", ".c", ".cpp", ".h", ".sh", ".sql", ".xml"}
SUPPORTED_EXT = TEXT_EXT | CODE_EXT | {".json", ".html", ".htm", ".docx", ".pptx", ".xlsx", ".pdf"}

_TAG_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.S | re.I)
_H_OPEN_RE = re.compile(r"<h([1-6])[^>]*>", re.I)
_H_CLOSE_RE = re.compile(r"</h[1-6]\s*>", re.I)
_HTML_RE = re.compile(r"<[^>]+>")
_HEADING_STYLE_RE = re.compile(r"heading\s*([1-6])|^标题\s*([1-6])$", re.I)

_NS_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_NS_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_NS_S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_NS_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


class UnsupportedFile(ValueError):
    pass


class IndexingCancelled(Exception):
    """源文档已被更新或删除，丢弃旧任务。"""


def _decode(data: bytes) -> str:
    for enc in ("utf-8", "utf-8-sig", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


_TRAIL_WS_RE = re.compile(r"[ \t\r\f\v]+$", re.M)
# 行内空白：空格串压成一个空格，制表符串压成一个制表符（tsv 的列分隔要留着，切片靠它认出表格行）
_INNER_WS_RE = re.compile(r"(?<=\S)[ \r\f\v]+(?!\t)")
_INNER_TAB_RE = re.compile(r"(?<=\S)[ \t\r\f\v]*\t[ \t\r\f\v]*")


def _clean(text: str) -> str:
    """去 NUL、行尾空白，行内连续空白压成一个；**行首缩进保留**——代码、YAML、Markdown 列表
    的层级全靠它，压掉就变成 `def f():\nreturn 1`。"""
    text = text.replace("\x00", "")
    text = _TRAIL_WS_RE.sub("", text)
    text = _INNER_TAB_RE.sub("\t", text)
    text = _INNER_WS_RE.sub(" ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _html_to_text(raw: str) -> str:
    raw = _TAG_RE.sub(" ", raw)
    raw = _H_OPEN_RE.sub(lambda m: "\n" + "#" * int(m.group(1)) + " ", raw)
    raw = _H_CLOSE_RE.sub("\n", raw)
    raw = re.sub(r"<(br|p|div|li|tr)[^>]*>", "\n", raw, flags=re.I)
    return html.unescape(_HTML_RE.sub(" ", raw))


# 单个 xml 条目解压上限：office 文档正文 xml 超过这个数已经不是「文档」而是攻击。
_MAX_XML_BYTES = 50 * 1024 * 1024
# 整个压缩包累计解压上限：pptx 几百张幻灯片 / xlsx 几十个 sheet 每个都不超单条上限，加起来
# 照样能把进程撑爆，所以再按包记一笔总账（挂在 ZipFile 实例上，随包销毁）。
_MAX_ARCHIVE_BYTES = 200 * 1024 * 1024
# xlsx 渲染文本总量上限：几十万个小单元格引用同一条 100KB 的共享字符串，xml 和解压预算都不超，
# 拼出来的文本却能到几十 GB。解压预算管不住这种放大，按渲染出来的字符数另记一笔。
_MAX_XLSX_TEXT_CHARS = 20_000_000
_ZIP_READ_CHUNK = 1024 * 1024


def _read_zip_entry_bounded(z: zipfile.ZipFile, name: str, limit: int) -> bytes:
    """流式解压 zip 条目，边读边计数，一超过上限立刻中断——不能只信 ZipInfo.file_size
    就直接 z.read() 整个 entry：这个字段是压缩包自己声明的，可以撒谎；体积很小但解压
    后巨大的 zip bomb 或损坏文档都能靠一次性 read() 把进程内存撑爆。"""
    info = z.getinfo(name)
    budget = getattr(z, "_kb_budget", None)
    if budget is not None:
        limit = min(limit, budget)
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
    if budget is not None:
        z._kb_budget = budget - len(buf)  # type: ignore[attr-defined]
    return bytes(buf)


# 压缩包中央目录上限：ZipFile() 构造时会为中央目录里每条记录建一个 ZipInfo，几十万条空记录
# 就能把 CPU 和内存吃光，而且发生在任何字节/节点预算之前。
# 判据用 EOCD 里的**中央目录字节数**而不是条目计数：ZipFile 自己就是按这个字节数读取并逐条
# 解析的（读满就停），所以它能建的 ZipInfo 数 ≤ 字节数 / 46（单条记录最小长度），造假的
# 计数字段骗不过去。真实 office 文档的中央目录几 KB 到几十 KB。
_MAX_ZIP_CD_BYTES = 2 * 1024 * 1024
_MAX_ZIP_MEMBERS = 10_000
_EOCD_SIG = b"PK\x05\x06"


def _zip_central_dir_size(data: bytes) -> int:
    """从尾部的 End-of-Central-Directory 记录读中央目录大小。找不到记录、或是 zip64
    （大小 0xFFFFFFFF / 计数 0xFFFF）的都按超限处理。"""
    tail = data[-(22 + 65535):]
    pos = tail.rfind(_EOCD_SIG)
    if pos < 0 or pos + 16 > len(tail):
        return _MAX_ZIP_CD_BYTES + 1
    count = int.from_bytes(tail[pos + 10:pos + 12], "little")
    size = int.from_bytes(tail[pos + 12:pos + 16], "little")
    if count == 0xFFFF or size == 0xFFFFFFFF or count > _MAX_ZIP_MEMBERS:
        return _MAX_ZIP_CD_BYTES + 1
    return size


def _resolve_part(base_dir: str, target: str) -> str:
    """OOXML 关系里的 Target → 包内路径：绝对的（"/xl/…"）去掉开头斜杠，相对的（"./slides/…"、
    "../x"）相对于所属 part 的目录解析，再 normpath 掉 "." / ".."，否则和 zip 条目名对不上。"""
    t = target.strip()
    path = t.lstrip("/") if t.startswith("/") else f"{base_dir}/{t}"
    return posixpath.normpath(path)


def _open_office_zip(data: bytes) -> zipfile.ZipFile:
    if _zip_central_dir_size(data) > _MAX_ZIP_CD_BYTES:
        raise UnsupportedFile("压缩包条目过多")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise UnsupportedFile("不是有效的 Office 文档") from exc
    z._kb_budget = _MAX_ARCHIVE_BYTES  # type: ignore[attr-defined]
    return z


# 一个 xml part 里**全部**元素的上限：字节预算管不住"几百万个极小元素"这种高压缩结构。
# 按所有元素计数而不是只数目标元素——一行 <row> 里塞几百万个 <c> 的话，目标元素才 1 个，
# 但整棵子树在它 end 之前就已经建出来了。
_MAX_XML_NODES = 2_000_000


def _iter_xml(z: zipfile.ZipFile, name: str, tag: str) -> Iterator[Element]:
    """流式迭代 part 里所有 `tag` 元素：不把整棵树建在内存里，每个元素用完就清空。

    子树在 yield 时是完整的（"end" 事件），调用方可以在它上面继续 `.iter()`。
    """
    try:
        data = _read_zip_entry_bounded(z, name, _MAX_XML_BYTES)
    except KeyError as exc:
        raise UnsupportedFile(f"文档缺少 {name}") from exc
    seen = 0
    # 打开元素栈：end 时栈顶是自己、下一个是父元素。用完的元素要从父元素上**摘掉**——只
    # clear() 的话空壳还挂在树上，190 万个空 <row> 也是上百 MB。目标元素的子树在它结束前
    # 必须完整，所以只摘"不在任何目标元素里面"的元素。
    stack: list[Element] = []
    inside_target = 0
    try:
        for event, elem in iterparse(io.BytesIO(data), events=("start", "end"), forbid_dtd=True):
            if event == "start":
                stack.append(elem)
                if elem.tag == tag:
                    inside_target += 1
                continue
            stack.pop()
            seen += 1
            if seen > _MAX_XML_NODES:
                raise UnsupportedFile(f"{name} 元素过多")
            if elem.tag == tag:
                inside_target -= 1
                yield elem
            elif inside_target:
                continue  # 目标元素的子孙，随目标一起清
            elem.clear()
            if stack:
                stack[-1].remove(elem)
    except (ParseError, DefusedXmlException) as exc:
        raise UnsupportedFile(f"{name} 不是有效的 xml") from exc


# ---------------------------------------------------------------- docx
def _docx_heading_styles(z: zipfile.ZipFile) -> dict[str, int]:
    """styleId → 标题级别。中文 Word 的标题样式 id 常是 "1"/"2"，只能靠 name 判。"""
    if "word/styles.xml" not in z.namelist():
        return {}
    levels: dict[str, int] = {}
    for st in _iter_xml(z, "word/styles.xml", f"{_NS_W}style"):
        sid = st.get(f"{_NS_W}styleId") or ""
        name_el = st.find(f"{_NS_W}name")
        name = (name_el.get(f"{_NS_W}val") if name_el is not None else "") or ""
        m = _HEADING_STYLE_RE.search(name) or _HEADING_STYLE_RE.search(sid)
        if m and sid:
            levels[sid] = int(m.group(1) or m.group(2))
    return levels


def _docx_to_text(data: bytes) -> str:
    lines: list[str] = []
    with _open_office_zip(data) as z:
        levels = _docx_heading_styles(z)
        for p in _iter_xml(z, "word/document.xml", f"{_NS_W}p"):
            # 按文档顺序走：<w:t> 取文本，<w:br/> / <w:cr/> 是换行、<w:tab/> 是制表符，
            # 不加分隔会把 "Revenue<w:br/>Costs" 粘成一个词
            pieces: list[str] = []
            for node in p.iter():
                if node.tag == f"{_NS_W}t":
                    pieces.append(node.text or "")
                elif node.tag in (f"{_NS_W}br", f"{_NS_W}cr"):
                    pieces.append("\n")
                elif node.tag == f"{_NS_W}tab":
                    pieces.append("\t")
            txt = "".join(pieces).strip()
            if not txt:
                continue
            style = p.find(f"{_NS_W}pPr/{_NS_W}pStyle")
            level = levels.get(style.get(f"{_NS_W}val") or "", 0) if style is not None else 0
            lines.append(("#" * level + " " + txt) if level else txt)
    return "\n\n".join(lines)


# ---------------------------------------------------------------- pptx
_SLIDE_RE = re.compile(r"^ppt/slides/slide(\d+)\.xml$")
_NS_P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
_NS_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"


def _pptx_slide_order(z: zipfile.ZipFile) -> list[tuple[int, str]]:
    """按 presentation.xml 里 sldIdLst 声明的顺序（= 用户看到的页码）；被重排过的 deck，
    slideN.xml 的编号是创建顺序而不是展示顺序。没有清单就退回按文件编号排。"""
    names = set(z.namelist())
    if "ppt/presentation.xml" in names and "ppt/_rels/presentation.xml.rels" in names:
        rels = {
            r.get("Id"): _resolve_part("ppt", r.get("Target") or "")
            for r in _iter_xml(z, "ppt/_rels/presentation.xml.rels", f"{_NS_REL}Relationship")
        }
        ordered = [
            rels.get(sld.get(f"{_NS_R}id") or "", "")
            for sld in _iter_xml(z, "ppt/presentation.xml", f"{_NS_P}sldId")
        ]
        ordered = [n for n in ordered if n in names]
        if ordered:
            return list(enumerate(ordered, start=1))
    by_file = sorted((int(m.group(1)), n) for n in names if (m := _SLIDE_RE.match(n)))
    return [(i, n) for i, (_, n) in enumerate(by_file, start=1)]


def _pptx_to_pages(data: bytes) -> list[Page]:
    pages: list[Page] = []
    with _open_office_zip(data) as z:
        for no, name in _pptx_slide_order(z):
            paras: list[str] = []
            for p in _iter_xml(z, name, f"{_NS_A}p"):
                # 按文档顺序走：<a:t> 取文本，<a:br/> 是软换行，不加分隔会把 "Revenue<a:br/>Costs"
                # 粘成一个词
                pieces: list[str] = []
                for node in p.iter():
                    if node.tag == f"{_NS_A}t":
                        pieces.append(node.text or "")
                    elif node.tag == f"{_NS_A}br":
                        pieces.append("\n")
                txt = "".join(pieces).strip()
                if txt:
                    paras.append(txt)
            text = _clean("\n".join(paras))
            if text:
                pages.append((no, text))
    return pages


# ---------------------------------------------------------------- xlsx
_XLSX_MAX_COLS = 16384  # XFD，Excel 的列上限


def _col_letter(idx: int) -> str:
    """0 → A，26 → AA。"""
    n = idx + 1
    out = ""
    while n > 0:
        n, r = divmod(n - 1, 26)
        out = chr(ord("A") + r) + out
    return out


def _col_index(ref: str) -> int | None:
    """"C2" → 2（0 基列号）；没有字母部分、或超出 Excel 列上限（畸形/恶意引用）返回 None，
    调用方按出现顺序接在后面，不会为一个 "ZZZZZZZ1" 去铺几十亿个占位。"""
    letters = ref.rstrip("0123456789").upper()
    if not letters or not letters.isalpha() or len(letters) > 3:
        return None
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - ord("A") + 1)
    return n - 1 if n <= _XLSX_MAX_COLS else None


def _xlsx_to_pages(data: bytes) -> list[Page]:
    pages: list[Page] = []
    with _open_office_zip(data) as z:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in _iter_xml(z, "xl/sharedStrings.xml", f"{_NS_S}si"):
                shared.append("".join(t.text or "" for t in si.iter(f"{_NS_S}t")))
        # sheet 名在 workbook.xml，文件路径要经 rels 映射；两者都缺就按 sheetN 顺序兜底
        names: list[tuple[str, str]] = []  # (sheet name, part path)
        if "xl/workbook.xml" in z.namelist() and "xl/_rels/workbook.xml.rels" in z.namelist():
            rels = {
                r.get("Id"): r.get("Target") or ""
                for r in _iter_xml(z, "xl/_rels/workbook.xml.rels", "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship")
            }
            for sh in _iter_xml(z, "xl/workbook.xml", f"{_NS_S}sheet"):
                target = rels.get(sh.get(f"{_NS_R}id") or "", "")
                if target:
                    names.append((sh.get("name") or "", _resolve_part("xl", target)))
        if not names:
            names = [
                ("", n)
                for n in sorted(z.namelist())
                if re.match(r"^xl/worksheets/sheet\d+\.xml$", n)
            ]
        rendered = 0
        for idx, (sheet_name, path) in enumerate(names, start=1):
            if path not in z.namelist():
                continue
            rows: list[str] = []
            for row in _iter_xml(z, path, f"{_NS_S}row"):
                # 按单元格坐标（r="C2" → 第 3 列）落位，空列留占位，值才不会挤到前面的列、
                # 跟表头错位。没有 r 属性的按出现顺序接在后面。
                cells: dict[int, str] = {}
                for c in row.iter(f"{_NS_S}c"):
                    v = c.find(f"{_NS_S}v")
                    val = ""
                    if c.get("t") == "s" and v is not None and v.text is not None:
                        try:
                            val = shared[int(v.text)]
                        except (ValueError, IndexError):
                            val = ""
                    elif c.get("t") == "inlineStr":
                        val = "".join(t.text or "" for t in c.iter(f"{_NS_S}t"))
                    elif v is not None and v.text:
                        val = v.text
                    col = _col_index(c.get("r") or "")
                    if col is None:
                        col = (max(cells) + 1) if cells else 0
                    cells[col] = val.strip()
                    rendered += len(val)
                    if rendered > _MAX_XLSX_TEXT_CHARS:
                        raise UnsupportedFile("表格内容过大（超过渲染文本上限）")
                present = sorted(k for k, v in cells.items() if v)
                if not present:
                    continue
                # 稀疏编码：不把缺的列一个个铺出来（一行 XFD1 合法引用铺满是 16384 个字段，
                # 千行就是几十 MB）。紧挨着的单元格直接排；隔着空列的带上列名 "D=值"，
                # 列身份不丢、输出只跟单元格数成正比。
                parts: list[str] = []
                prev = -1
                for k in present:
                    parts.append(cells[k] if k == prev + 1 else f"{_col_letter(k)}={cells[k]}")
                    prev = k
                rows.append(" | ".join(parts))
            if not rows:
                continue
            head = f"# {sheet_name}\n\n" if sheet_name else ""
            pages.append((idx, _clean(head + "\n".join(rows))))
    return pages


# ---------------------------------------------------------------- pdf
_PDF_OCR_STEP_TIMEOUT = 60


def _ocr_pdf_page(source: Path, page: int) -> str:
    """在 parse_bytes 的工作线程中逐页识别，临时图片复用，限制像素与子进程耗时。"""
    image = source.parent / "page"
    commands = [
        ["pdftoppm", "-f", str(page), "-l", str(page), "-singlefile", "-scale-to", "3500",
         "-gray", "-png", str(source), str(image)],
        ["tesseract", str(image.with_suffix(".png")), "stdout", "-l", "chi_sim+eng"],
    ]
    for command in commands:
        try:
            result = subprocess.run(
                command, capture_output=True, check=True,
                timeout=_PDF_OCR_STEP_TIMEOUT,
                env={**os.environ, "OMP_THREAD_LIMIT": "1"},
            )
        except FileNotFoundError as exc:
            raise UnsupportedFile("扫描版 PDF 需要本地文字识别组件，请联系管理员安装 Poppler、Tesseract 和中英文识别数据") from exc
        except subprocess.TimeoutExpired as exc:
            raise UnsupportedFile(f"PDF 第 {page} 页文字识别超时，请拆分文件后重试") from exc
        except (subprocess.CalledProcessError, OSError) as exc:
            raise UnsupportedFile(f"PDF 第 {page} 页文字识别失败，请检查文件及本地中英文识别组件") from exc
    return result.stdout.decode("utf-8", errors="replace")


def _pdf_to_pages(data: bytes, progress: Progress | None = None) -> list[Page]:
    try:
        from pypdf import PdfReader  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise UnsupportedFile("pdf 解析需要 pypdf") from exc
    reader = PdfReader(io.BytesIO(data))
    pages: list[Page] = []
    total = len(reader.pages)
    # 纯文字 PDF 不创建临时文件、不启动 OCR；混合文档只识别没有文字层的页。
    with ExitStack() as stack:
        source = None
        for i, page in enumerate(reader.pages, start=1):
            try:
                txt = _clean(page.extract_text() or "")
            except Exception:
                txt = ""
            stage = "parsing" if txt else "ocr"
            if progress:
                progress(stage, i - 1, total)
            if not txt:
                if source is None:
                    directory = stack.enter_context(tempfile.TemporaryDirectory(prefix="bh-pdf-ocr-"))
                    source = Path(directory) / "source.pdf"
                    source.write_bytes(data)
                txt = _clean(_ocr_pdf_page(source, i))
            if txt:
                pages.append((i, txt))
            if progress:
                progress(stage, i, total)
    if not pages:
        raise UnsupportedFile("PDF 未识别到可检索文字，请检查扫描清晰度及文件内容")
    return pages


def parse_bytes(filename: str, data: bytes, *, progress: Progress | None = None) -> list[Page]:
    ext = PurePosixPath(filename).suffix.lower()
    if ext == ".pdf":
        return _pdf_to_pages(data, progress)
    if ext == ".docx":
        return [(None, _clean(_docx_to_text(data)))]
    if ext == ".pptx":
        return _pptx_to_pages(data)
    if ext == ".xlsx":
        return _xlsx_to_pages(data)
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
