"""知识库子系统：store 单元 + /api/kb 端到端（mock auth、同步驱动索引）。"""

from __future__ import annotations

import asyncio
import sqlite3
import json
from pathlib import Path

import httpx
import pytest
from fastapi import HTTPException
from httpx import ASGITransport

from blade_hub.config import settings
from blade_hub.kb import pipeline
from blade_hub.kb.chunk import chunk_pages
from blade_hub.kb import parse as parse_mod
from blade_hub.kb.parse import UnsupportedFile, parse_bytes
from blade_hub.kb import router as router_mod
from blade_hub.kb.router import _read_bounded
from blade_hub.kb.store import dict_words, SCHEMA_VERSION, ChunkIn, KBStore, fts_query, tokenize
from tests.auth_helpers import install_mock_auth


# ------------------------------------------------------------------ 纯函数
def test_tokenize_and_fts_query_chinese():
    q = fts_query("Q2 毛利率为什么下降")
    assert '"毛利率"' in q and " OR " in q
    assert tokenize("Hello World") == "hello world"


def test_parse_and_chunk_markdown_pages():
    """一节一块：标题行分节，节内不再按固定字数聚合；超长节才硬切。"""
    text = "# 标题一\n\n" + "第一段。" * 30 + "\n\n## 小节\n\n" + "第二段。" * 200
    pages = parse_bytes("a.md", text.encode())
    chunks = chunk_pages(pages, max_chars=300, overlap=30)
    assert chunks[0].meta.get("heading") == "标题一"
    assert chunks[0].text.startswith("# 标题一")
    assert all(c.meta.get("heading") == "小节" for c in chunks[1:])
    assert len(chunks) >= 3  # 第二节 800 字，按 300 硬切
    assert all(len(c.text) <= 330 for c in chunks)


def test_chunk_one_section_per_chunk_and_tiny_sections_merge():
    text = "# 目录\n\n" + "## 一\n\n" + "内容一。" * 60 + "\n\n## 二\n\n" + "内容二。" * 60 + "\n\n## 附\n\n尾注"
    chunks = chunk_pages([(3, text)])
    # 「目录」只有标题、并进「一」（标题取「一」）；「附」太短、并进「二」
    assert [c.meta["heading"] for c in chunks] == ["一", "二"]
    assert chunks[0].text.startswith("# 目录")
    assert all(c.meta["page"] == 3 for c in chunks)
    assert "尾注" in chunks[-1].text


def test_chunk_year_line_is_not_heading():
    chunks = chunk_pages([(None, "## 营收\n\n" + "2024 年营收增长。" * 20 + "\n\n3.2 成本\n\n" + "成本上升。" * 30)])
    assert [c.meta["heading"] for c in chunks] == ["营收", "3.2 成本"]  # 2024 不算标题，3.2 算
    assert "page" not in chunks[0].meta


def test_chunk_table_rows_with_numeric_ids_are_not_headings():
    """xlsx 渲染出来的 "12 | Alice" 不能当编号标题，否则每行都成一节。"""
    text = "# 名单\n\n" + "\n".join(f"{i} | 用户{i} | 部门" for i in range(1, 40))
    chunks = chunk_pages([(1, text)])
    assert [c.meta["heading"] for c in chunks] == ["名单"]


def test_chunk_indented_heading_like_lines_are_not_headings():
    code = "# 说明\n\ndef f():\n    # prepare data\n    x = 1\n    return x\n" + "\n".join(f"    y{i} = {i}" for i in range(60))
    chunks = chunk_pages([(None, code)])
    assert [c.meta.get("heading") for c in chunks] == ["说明"]
    assert "    # prepare data" in chunks[0].text  # 缩进原样保留


def test_chunk_page_without_headings_is_one_chunk():
    chunks = chunk_pages([(1, "整页没有标题。" * 50), (2, "第二页。" * 10)])
    assert [(c.meta["page"], c.meta.get("heading")) for c in chunks] == [(1, None), (2, None)]


def _office_zip(tmp_path, name: str, entries: dict[str, str]):
    import zipfile

    p = tmp_path / name
    with zipfile.ZipFile(p, "w") as z:
        for k, v in entries.items():
            z.writestr(k, v)
    return p.read_bytes()


def test_parse_docx_headings_from_styles(tmp_path):
    """中文 Word 的标题样式 id 是 "1"/"2"，靠 styles.xml 的 name 判级别。"""
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    data = _office_zip(
        tmp_path,
        "h.docx",
        {
            "word/styles.xml": f'<w:styles xmlns:w="{w}"><w:style w:styleId="1"><w:name w:val="heading 1"/></w:style>'
            f'<w:style w:styleId="Heading2"><w:name w:val="heading 2"/></w:style></w:styles>',
            "word/document.xml": f'<w:document xmlns:w="{w}"><w:body>'
            '<w:p><w:pPr><w:pStyle w:val="1"/></w:pPr><w:r><w:t>总则</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>正文一</w:t></w:r></w:p>'
            '<w:p><w:pPr><w:pStyle w:val="Heading2"/></w:pPr><w:r><w:t>范围</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>正文二</w:t></w:r></w:p>'
            "</w:body></w:document>",
        },
    )
    assert parse_bytes("h.docx", data) == [(None, "# 总则\n\n正文一\n\n## 范围\n\n正文二")]


def test_parse_docx_breaks_between_runs(tmp_path):
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    data = _office_zip(
        tmp_path, "br.docx",
        {"word/document.xml": f'<w:document xmlns:w="{w}"><w:body><w:p><w:r><w:t>Revenue</w:t><w:br/><w:t>Costs</w:t><w:tab/><w:t>2024</w:t></w:r></w:p></w:body></w:document>'},
    )
    assert parse_bytes("br.docx", data) == [(None, "Revenue\nCosts\t2024")]


def test_parse_pptx_one_slide_per_page(tmp_path):
    a = "http://schemas.openxmlformats.org/drawingml/2006/main"

    def slide(t: str) -> str:
        return f'<p:sld xmlns:p="x" xmlns:a="{a}"><a:p><a:r><a:t>{t}</a:t></a:r></a:p></p:sld>'

    data = _office_zip(
        tmp_path, "s.pptx", {"ppt/slides/slide10.xml": slide("第十页"), "ppt/slides/slide2.xml": slide("第二页")}
    )
    assert parse_bytes("s.pptx", data) == [(1, "第二页"), (2, "第十页")]  # 没有清单：按文件编号，页码是位置


def test_office_relationship_targets_normalized():
    assert parse_mod._resolve_part("ppt", "./slides/slide2.xml") == "ppt/slides/slide2.xml"
    assert parse_mod._resolve_part("ppt", "slides/../slides/slide1.xml") == "ppt/slides/slide1.xml"
    assert parse_mod._resolve_part("xl", "/xl/worksheets/sheet1.xml") == "xl/worksheets/sheet1.xml"
    assert parse_mod._resolve_part("xl", "worksheets/sheet1.xml") == "xl/worksheets/sheet1.xml"


def test_parse_pptx_soft_line_break(tmp_path):
    a = "http://schemas.openxmlformats.org/drawingml/2006/main"
    data = _office_zip(
        tmp_path, "br.pptx",
        {"ppt/slides/slide1.xml": f'<p:sld xmlns:p="x" xmlns:a="{a}"><a:p><a:r><a:t>Revenue</a:t></a:r><a:br/><a:r><a:t>Costs</a:t></a:r></a:p></p:sld>'},
    )
    assert parse_bytes("br.pptx", data) == [(1, "Revenue\nCosts")]


def test_office_zip_central_directory_capped(tmp_path, monkeypatch):
    """几十万条中央目录记录在 ZipFile() 构造时就会把内存吃光，得在构造前按 EOCD 的中央目录
    大小拦——条目计数字段可以造假（改成 1 也拦得住），字节数是 ZipFile 真正读取的量。"""
    monkeypatch.setattr(parse_mod, "_MAX_ZIP_CD_BYTES", 1000)
    data = _office_zip(tmp_path, "many.docx", {f"junk/{i}": "" for i in range(100)})
    with pytest.raises(UnsupportedFile):
        parse_bytes("many.docx", data)
    # 把 EOCD 里的两个条目计数都改成 1：仍然按目录字节数拦住
    pos = data.rfind(b"PK\x05\x06")
    faked = data[: pos + 8] + (1).to_bytes(2, "little") * 2 + data[pos + 12 :]
    with pytest.raises(UnsupportedFile):
        parse_bytes("many.docx", faked)
    assert parse_mod._zip_central_dir_size(b"not a zip at all") > parse_mod._MAX_ZIP_CD_BYTES
    # 正常小文档不受影响
    monkeypatch.setattr(parse_mod, "_MAX_ZIP_CD_BYTES", 2 * 1024 * 1024)
    assert parse_bytes("x.docx", _office_zip(tmp_path, "ok.docx", {"word/document.xml": "<a/>"})) == [(None, "")]


def test_parse_pptx_follows_presentation_slide_order(tmp_path):
    """被重排过的 deck：slideN.xml 的编号是创建顺序，页码要按 presentation.xml 的 sldIdLst。"""
    a = "http://schemas.openxmlformats.org/drawingml/2006/main"
    p_ns = "http://schemas.openxmlformats.org/presentationml/2006/main"
    r_ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

    def slide(t: str) -> str:
        return f'<p:sld xmlns:p="{p_ns}" xmlns:a="{a}"><a:p><a:r><a:t>{t}</a:t></a:r></a:p></p:sld>'

    data = _office_zip(
        tmp_path,
        "r.pptx",
        {
            "ppt/presentation.xml": f'<p:presentation xmlns:p="{p_ns}" xmlns:r="{r_ns}"><p:sldIdLst>'
            '<p:sldId id="257" r:id="rId3"/><p:sldId id="256" r:id="rId2"/></p:sldIdLst></p:presentation>',
            "ppt/_rels/presentation.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId2" Target="slides/slide1.xml"/><Relationship Id="rId3" Target="./slides/slide2.xml"/></Relationships>',
            "ppt/slides/slide1.xml": slide("创建在前，现在是第二页"),
            "ppt/slides/slide2.xml": slide("创建在后，现在是第一页"),
        },
    )
    assert parse_bytes("r.pptx", data) == [(1, "创建在后，现在是第一页"), (2, "创建在前，现在是第二页")]


def test_parse_xlsx_one_sheet_per_page_with_sheet_name_heading(tmp_path):
    s = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    r = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    data = _office_zip(
        tmp_path,
        "t.xlsx",
        {
            "xl/sharedStrings.xml": f'<sst xmlns="{s}"><si><t>名称</t></si><si><t>毛利率</t></si></sst>',
            "xl/workbook.xml": f'<workbook xmlns="{s}" xmlns:r="{r}"><sheets><sheet name="Q2" sheetId="1" r:id="rId1"/></sheets></workbook>',
            "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
            "xl/worksheets/sheet1.xml": f'<worksheet xmlns="{s}"><sheetData>'
            '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c><c r="C1" t="inlineStr"><is><t>备注</t></is></c></row>'
            '<row r="2"><c r="A2" t="inlineStr"><is><t>华东</t></is></c><c r="B2"><v>0.23</v></c></row>'
            '<row r="3"><c r="C3" t="inlineStr"><is><t>只有备注</t></is></c></row>'
            "</sheetData></worksheet>",
        },
    )
    # 稀疏编码：隔着空列的单元格带列名，C3 的值不会挤到第一列去对上「名称」，也不逐列铺占位
    assert parse_bytes("t.xlsx", data) == [(1, "# Q2\n\n名称 | 毛利率 | 备注\n华东 | 0.23\nC=只有备注")]


def test_office_archive_total_decompression_capped(tmp_path, monkeypatch):
    """每个条目都不超单条上限、但加起来能撑爆内存的 pptx（很多张高压缩幻灯片）要被整包上限拦住。"""
    a = "http://schemas.openxmlformats.org/drawingml/2006/main"
    monkeypatch.setattr(parse_mod, "_MAX_ARCHIVE_BYTES", 30_000)
    big = f'<p:sld xmlns:p="x" xmlns:a="{a}"><a:p><a:r><a:t>{"毛" * 5000}</a:t></a:r></a:p></p:sld>'
    data = _office_zip(tmp_path, "many.pptx", {f"ppt/slides/slide{i}.xml": big for i in range(1, 6)})
    with pytest.raises(UnsupportedFile):
        parse_bytes("many.pptx", data)
    # xlsx 也一样：sheet 数多到累计超限
    s = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    sheet = f'<worksheet xmlns="{s}"><sheetData><row><c t="inlineStr"><is><t>{"x" * 5000}</t></is></c></row></sheetData></worksheet>'
    data = _office_zip(tmp_path, "many.xlsx", {f"xl/worksheets/sheet{i}.xml": sheet for i in range(1, 10)})
    with pytest.raises(UnsupportedFile):
        parse_bytes("many.xlsx", data)


def test_parse_xlsx_hostile_column_reference_does_not_explode(tmp_path):
    s = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    data = _office_zip(
        tmp_path,
        "bad.xlsx",
        {
            "xl/worksheets/sheet1.xml": f'<worksheet xmlns="{s}"><sheetData>'
            '<row><c r="A1" t="inlineStr"><is><t>a</t></is></c><c r="ZZZZZZZ1" t="inlineStr"><is><t>b</t></is></c></row>'
            "</sheetData></worksheet>",
        },
    )
    assert parse_bytes("bad.xlsx", data) == [(1, "a | b")]  # 畸形引用按出现顺序接在后面，不铺占位


def test_clean_keeps_indentation():
    assert parse_mod._clean("def f():\n    return 1   \n\n\n\n- a\n  - b\r\n") == "def f():\n    return 1\n\n- a\n  - b"
    assert parse_mod._clean("a   b\t\tc") == "a b\tc"  # 制表符保留（tsv 列分隔），只压成一个


def test_chunk_tsv_numeric_rows_are_not_headings():
    pages = parse_bytes("u.tsv", ("id\tname\n" + "\n".join(f"{i}\t用户{i}" for i in range(1, 40))).encode())
    chunks = chunk_pages(pages)
    assert len(chunks) == 1 and "heading" not in chunks[0].meta


def test_parse_xlsx_shared_string_amplification_capped(tmp_path, monkeypatch):
    """几十万个小单元格引用同一条大共享字符串：xml 和解压预算都不超，渲染出来却是几十 GB。"""
    monkeypatch.setattr(parse_mod, "_MAX_XLSX_TEXT_CHARS", 50_000)
    s = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    cells = "".join(f'<row r="{i}"><c r="A{i}" t="s"><v>0</v></c></row>' for i in range(1, 200))
    data = _office_zip(
        tmp_path,
        "amp.xlsx",
        {
            "xl/sharedStrings.xml": f'<sst xmlns="{s}"><si><t>{"毛" * 1000}</t></si></sst>',
            "xl/worksheets/sheet1.xml": f'<worksheet xmlns="{s}"><sheetData>{cells}</sheetData></worksheet>',
        },
    )
    with pytest.raises(UnsupportedFile):
        parse_bytes("amp.xlsx", data)


def test_office_xml_node_budget(tmp_path, monkeypatch):
    """xml 字节数不大、元素数极多的 part（高压缩的几百万个小元素）要被元素上限拦住，而不是先建整棵树。"""
    monkeypatch.setattr(parse_mod, "_MAX_XML_NODES", 100)
    s = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rows = "".join(f'<row r="{i}"><c r="A{i}"><v>{i}</v></c></row>' for i in range(1, 500))
    data = _office_zip(tmp_path, "nodes.xlsx", {"xl/worksheets/sheet1.xml": f'<worksheet xmlns="{s}"><sheetData>{rows}</sheetData></worksheet>'})
    with pytest.raises(UnsupportedFile):
        parse_bytes("nodes.xlsx", data)
    # 只有 1 个目标元素（一行）、里面塞了几百个单元格：按全部元素计数照样拦住
    cells = "".join(f'<c r="A1"><v>{i}</v></c>' for i in range(500))
    data = _office_zip(tmp_path, "onerow.xlsx", {"xl/worksheets/sheet1.xml": f'<worksheet xmlns="{s}"><sheetData><row r="1">{cells}</row></sheetData></worksheet>'})
    with pytest.raises(UnsupportedFile):
        parse_bytes("onerow.xlsx", data)


def test_iter_xml_detaches_processed_elements(tmp_path):
    """处理完的元素要从父元素上摘掉，不能只 clear()：否则几十万个空壳仍挂在树上。"""
    import zipfile as _zf

    s = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rows = "".join(f'<row r="{i}"/>' for i in range(1, 30001))
    data = _office_zip(tmp_path, "shells.xlsx", {"xl/worksheets/sheet1.xml": f'<worksheet xmlns="{s}"><sheetData>{rows}</sheetData></worksheet>'})
    with _zf.ZipFile(__import__("io").BytesIO(data)) as z:
        z._kb_budget = parse_mod._MAX_ARCHIVE_BYTES
        gen = parse_mod._iter_xml(z, "xl/worksheets/sheet1.xml", f"{{{s}}}row")
        first = next(gen)

        def attached() -> int:  # 生成器内部栈顶就是 sheetData，看它现在挂着几个子元素
            return len(list(gen.gi_frame.f_locals["stack"][-1]))

        for _ in range(5000):
            next(gen)
        at_5k = attached()
        for _ in range(20000):
            next(gen)
        at_25k = attached()
        # iterparse 会预读一段（十几 KB，一千多个空 row），挂着的数量是这个读缓冲的量级，
        # 但**不随已处理的行数增长**；不摘的话这里会是 25000+
        assert at_25k <= at_5k + 50 and at_25k < 5000
        assert first.tag.endswith("row") and len(first) == 0


def test_parse_xlsx_sparse_rows_do_not_expand(tmp_path):
    """1000 行、每行只在合法的最后一列 XFD 有值：不能每行铺 16384 个字段。"""
    import time

    s = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rows = "".join(f'<row r="{i}"><c r="XFD{i}" t="inlineStr"><is><t>v{i}</t></is></c></row>' for i in range(1, 1001))
    data = _office_zip(tmp_path, "sparse.xlsx", {"xl/worksheets/sheet1.xml": f'<worksheet xmlns="{s}"><sheetData>{rows}</sheetData></worksheet>'})
    t0 = time.perf_counter()
    pages = parse_bytes("sparse.xlsx", data)
    assert time.perf_counter() - t0 < 2
    assert len(pages[0][1]) < 20_000 and pages[0][1].splitlines()[0] == "XFD=v1"


def test_parse_html_headings_become_markdown():
    pages = parse_bytes("a.html", b"<h1>Title</h1><p>body</p><h2>Sub</h2><p>more</p>")
    assert pages == [(None, "# Title\n\nbody\n## Sub\n\nmore")]


def test_parse_bad_office_zip_is_unsupported():
    with pytest.raises(UnsupportedFile):
        parse_bytes("x.docx", b"not a zip")


def test_parse_docx_via_zip(tmp_path):
    import zipfile

    p = tmp_path / "x.docx"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>你好</w:t></w:r><w:r><w:t>世界</w:t></w:r></w:p></w:body></w:document>",
        )
    assert parse_bytes("x.docx", p.read_bytes()) == [(None, "你好世界")]


@pytest.mark.parametrize(("extension", "part"), [
    ("docx", "word/document.xml"),
    ("pptx", "ppt/slides/slide1.xml"),
    ("xlsx", "xl/worksheets/sheet1.xml"),
])
def test_office_xml_rejects_dtd(tmp_path, extension, part):
    import zipfile

    file = tmp_path / f"document.{extension}"
    with zipfile.ZipFile(file, "w") as archive:
        archive.writestr(part, "<!DOCTYPE document><document/>")

    with pytest.raises(UnsupportedFile, match="不是有效的 xml"):
        parse_bytes(file.name, file.read_bytes())


def test_docx_zip_bomb_rejected(tmp_path, monkeypatch):
    """体积很小但解压后巨大的 zip（zip bomb）不能靠 z.read() 一次性读进内存再判断长度；
    解压后大小超过上限要在流式读取途中就中断（codex 五轮 review：P1 内存耗尽风险）。"""
    import zipfile

    monkeypatch.setattr(parse_mod, "_MAX_XML_BYTES", 1024)
    p = tmp_path / "bomb.docx"
    huge_xml = (
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>" + "毛" * 2_000_000 + "</w:t></w:r></w:p></w:body></w:document>"
    )
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", huge_xml)
    # 压缩后体积远小于解压后大小（典型 zip bomb 特征），验证不是靠压缩包大小卡住的
    assert p.stat().st_size < 1024 * 50
    with pytest.raises(UnsupportedFile):
        parse_bytes("bomb.docx", p.read_bytes())


# ------------------------------------------------------------------ store
def test_store_replace_search_delete(tmp_path):
    s = KBStore(tmp_path / "kb.db")
    kb = s.create_collection(owner_user_id="u1", name="库")
    src = s.add_source(kb["id"])
    doc_id, changed = s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="docs/a.md", title="a.md", mtime=1, size=1)
    assert changed
    s.replace_chunks(doc_id, kb["id"], [ChunkIn(0, "毛利率下降 原材料涨价"), ChunkIn(1, "技能注册流程")])
    # search 只返回 ready 文档的切片（真实流水线里 claim→replace_chunks→mark_ready 才转 ready）
    assert s.search(kb_ids=[kb["id"]], query="毛利率") == []
    assert s.claim(doc_id) is not None
    s.mark_ready(doc_id, "hash1")
    hits = s.search(kb_ids=[kb["id"]], query="毛利率")
    assert hits[0].text.startswith("毛利率")
    # 幂等：同 mtime/size 不重排
    assert s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="docs/a.md", title="a.md", mtime=1, size=1)[1] is False
    # 覆盖：mtime 变 → pending
    assert s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="docs/a.md", title="a.md", mtime=2, size=1)[1] is True
    # 可见性：私有 → 审核中别人看不见 → 上架后可见；安装后才进默认检索范围
    assert s.visible_kb_ids("u2") == []
    assert s.set_visibility(kb["id"], "pending", only_from=("private",))
    assert s.visible_kb_ids("u2") == []
    assert s.set_visibility(kb["id"], "public", only_from=("pending",), reviewed_by="admin")
    assert s.visible_kb_ids("u2") == [kb["id"]]
    assert s.default_scope_kb_ids("u2") == []
    assert s.install(kb["id"], "u2") and s.default_scope_kb_ids("u2") == [kb["id"]]
    assert s.delete_document(doc_id) is True
    assert s.search(kb_ids=[kb["id"]], query="毛利率") == []
    s.delete_collection(kb["id"])
    assert s.get_collection(kb["id"]) is None
    s.close()


def test_store_like_escape_and_cas(tmp_path):
    s = KBStore(tmp_path / "kb.db")
    kb = s.create_collection(owner_user_id="u", name="K")
    src = s.add_source(kb["id"])
    a, _ = s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="docs/100%/a.md", title="a", mtime=1, size=1)
    b, _ = s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="docs/100x/b.md", title="b", mtime=1, size=1)
    assert s.delete_document(a)
    assert s.get_document(a) is None and s.get_document(b) is not None
    # CAS：索引期间来了新事件（mtime 变、回到 pending）→ 旧结果放弃
    snap = s.claim(b)
    assert snap and snap["status"] == "indexing"
    s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="docs/100x/b.md", title="b", mtime=2, size=1)
    assert s.replace_chunks(b, kb["id"], [ChunkIn(0, "旧内容")], snapshot=snap) is False
    assert s.get_document(b)["status"] == "pending"
    # 正常路径写入 + ready
    snap = s.claim(b)
    assert s.replace_chunks(b, kb["id"], [ChunkIn(0, "新内容")], snapshot=snap) is True
    s.mark_ready(b, "h")
    assert s.get_document(b)["status"] == "ready"
    # 状态机前置条件：私有库不能直接下架/通过
    assert s.set_visibility(kb["id"], "public", only_from=("pending",)) is False
    assert s.get_collection(kb["id"])["visibility"] == "private"
    s.close()


def test_search_candidate_limit_prefilters_ready(tmp_path):
    """候选池按 status='ready' 预过滤，不是查完 LIMIT 再筛：一份 failed 文档如果留着旧切片、
    且排名比新文档靠前，不能把 candidates 配额占满导致新文档搜不到（codex 二轮 review）。"""
    s = KBStore(tmp_path / "kb.db")
    kb = s.create_collection(owner_user_id="u1", name="库")
    src = s.add_source(kb["id"], type="upload")
    stale_id, _ = s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="stale.md", title="stale", mtime=1, size=1)
    s.claim(stale_id)
    s.replace_chunks(stale_id, kb["id"], [ChunkIn(0, "毛利率 毛利率 毛利率")])
    s.mark_ready(stale_id, "h1")
    # 后续刷新失败：ready → pending(新事件) → indexing(claim) → failed，旧切片全程没清
    # （这就是要挡的场景：kb_chunks 里还留着这份文档 ready 时代的切片）
    s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="stale.md", title="stale", mtime=2, size=1)
    s.claim(stale_id)
    s.set_document_status(stale_id, "failed", "boom", only_if_indexing=True)
    fresh_id, _ = s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="fresh.md", title="fresh", mtime=1, size=1)
    s.claim(fresh_id)
    s.replace_chunks(fresh_id, kb["id"], [ChunkIn(0, "毛利率 变化")])
    s.mark_ready(fresh_id, "h2")
    # candidates=1：如果 failed 文档的切片没在 LIMIT 前被挡掉，稳赢 bm25 排名会独占唯一候选名额
    hits = s.search(kb_ids=[kb["id"]], query="毛利率", candidates=1)
    assert len(hits) == 1
    assert hits[0].doc_id == fresh_id
    s.close()


def test_delete_pending_upload_removes_local_file(tmp_path):
    """删一份还没被 indexer 认领（pending）的上传文档要把本地源文件一起清掉，否则 worker
    永远认领不到这份已经不存在的任务，文件永久残留（codex 二轮 review）。"""
    s = KBStore(tmp_path / "kb.db")
    kb = s.create_collection(owner_user_id="u1", name="库")
    src = s.add_source(kb["id"], type="upload")
    local = tmp_path / "pending_upload.bin"
    local.write_bytes(b"data")
    doc_id, _ = s.upsert_document(
        kb_id=kb["id"], source_id=src["id"], path="f.bin", title="f.bin", mtime=1, size=4, local_path=str(local)
    )
    assert local.exists()
    assert s.delete_document(doc_id) is True
    assert not local.exists()
    s.close()


async def test_indexer_cancel_keeps_indexing_file_for_retry(tmp_path, monkeypatch):
    """索引中途被 cancel（应用关闭/重启）不能删本地文件：文档还停在 indexing，重启会被
    reset_stuck_indexing 拉回 pending 重试，这时候文件必须还在，否则永久 failed（codex 二轮 review）。"""
    s = KBStore(tmp_path / "kb.db")
    kb = s.create_collection(owner_user_id="u1", name="库")
    src = s.add_source(kb["id"], type="upload")
    local = tmp_path / "in_flight.bin"
    local.write_bytes(b"data")
    doc_id, _ = s.upsert_document(
        kb_id=kb["id"], source_id=src["id"], path="f.bin", title="f.bin", mtime=1, size=4, local_path=str(local)
    )
    idx = pipeline.Indexer(s)
    doc = s.next_pending()
    started = asyncio.Event()

    async def hang_fetch(self, snap):
        started.set()
        await asyncio.sleep(10)

    monkeypatch.setattr(pipeline.Indexer, "_fetch", hang_fetch)
    task = asyncio.create_task(idx.process(doc))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert local.exists()
    assert s.get_document(doc_id)["status"] == "indexing"
    s.close()


async def test_read_bounded_stops_before_reading_whole_file():
    """超限时要在读到超限的那个 chunk 就中断，不能先把整份文件读进内存再判断长度
    （codex 三轮 review：没有上游请求体限制时可被超大/并发上传撑爆内存）。"""

    class FakeUpload:
        def __init__(self, total: int):
            self.total = total
            self.sent = 0

        async def read(self, size: int) -> bytes:
            if self.sent >= self.total:
                return b""
            n = min(size, self.total - self.sent)
            self.sent += n
            return b"x" * n

    big = FakeUpload(total=10 * 1024 * 1024)
    with pytest.raises(HTTPException) as exc_info:
        await _read_bounded(big, limit=1024, name="big.txt")
    assert exc_info.value.status_code == 413
    # 中断时只多读了一个 chunk（1MiB），远没有把 10MiB 的"文件"读完
    assert big.sent < big.total

    small = FakeUpload(total=30)
    data = await _read_bounded(small, limit=1024, name="ok.txt")
    assert data == b"x" * 30


def test_delete_collection_cleans_pending_upload_files(tmp_path):
    """删 collection 级联删文档行时，还没被 indexer 认领的本地源文件要一起清掉，
    否则 worker 永远认领不到已经不存在的任务，文件永久残留（codex 三轮 review）。"""
    s = KBStore(tmp_path / "kb.db")
    kb = s.create_collection(owner_user_id="u1", name="库")
    src = s.add_source(kb["id"], type="upload")
    local = tmp_path / "pending.bin"
    local.write_bytes(b"data")
    s.upsert_document(
        kb_id=kb["id"], source_id=src["id"], path="f.bin", title="f.bin", mtime=1, size=4, local_path=str(local)
    )
    assert local.exists()
    s.delete_collection(kb["id"])
    assert not local.exists()
    s.close()


def test_search_filters_pushed_before_candidate_limit(tmp_path):
    """doc_ids/path_prefix 过滤要下推到候选 LIMIT 之前：排名更靠前但不在过滤范围内的
    候选如果先占满候选池，会把真正匹配过滤条件的 chunk 整体挤掉（codex 三轮 review）。"""
    s = KBStore(tmp_path / "kb.db")
    kb = s.create_collection(owner_user_id="u1", name="库")
    src = s.add_source(kb["id"], type="upload")
    # 300 份不相关但排名更高的文档（塞满旧的固定候选池），外加 1 份真正想要的目标文档
    for i in range(300):
        doc_id, _ = s.upsert_document(
            kb_id=kb["id"], source_id=src["id"], path=f"noise{i}.md", title="", mtime=1, size=1
        )
        s.claim(doc_id)
        s.replace_chunks(doc_id, kb["id"], [ChunkIn(0, "毛利率 毛利率 毛利率 毛利率")])
        s.mark_ready(doc_id, f"h{i}")
    target_id, _ = s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="target.md", title="", mtime=1, size=1)
    s.claim(target_id)
    s.replace_chunks(target_id, kb["id"], [ChunkIn(0, "毛利率")])
    s.mark_ready(target_id, "ht")
    hits = s.search(kb_ids=[kb["id"]], query="毛利率", doc_ids=[target_id])
    assert len(hits) == 1
    assert hits[0].doc_id == target_id
    s.close()


def test_search_candidates_scale_with_top_k(tmp_path):
    """候选池大小不能是写死的常量：默认不传 candidates 时要跟着 top_k 走，否则不管调用
    方要多少条，BM25-only 永远出不了超过固定候选数的结果（codex 五轮 review）。"""
    s = KBStore(tmp_path / "kb.db")
    kb = s.create_collection(owner_user_id="u1", name="库")
    src = s.add_source(kb["id"], type="upload")
    for i in range(50):
        doc_id, _ = s.upsert_document(kb_id=kb["id"], source_id=src["id"], path=f"d{i}.md", title="", mtime=1, size=1)
        s.claim(doc_id)
        s.replace_chunks(doc_id, kb["id"], [ChunkIn(0, "毛利率")])
        s.mark_ready(doc_id, f"h{i}")
    hits = s.search(kb_ids=[kb["id"]], query="毛利率", top_k=50)
    assert len(hits) == 50
    s.close()


async def test_indexer_kick_during_empty_query_not_lost(tmp_path):
    """kick() 如果正好落在 next_pending() 查完发现没有行、协程还没恢复的窗口，旧实现是查完
    才 clear，会把这次并发唤醒直接吞掉，新入队的文档要等 idle_poll 超时才会被处理；
    clear 提前到查询之前就不会丢（codex 五轮 review）。"""
    s = KBStore(tmp_path / "kb.db")
    idx = pipeline.Indexer(s, idle_poll=5.0)
    calls = 0
    second_call_done = asyncio.Event()

    def fake_next_pending(exclude=()):
        nonlocal calls
        calls += 1
        if calls == 1:
            idx.kick()  # 模拟并发 kick 落在"查完没有行、协程还没恢复"这个窗口
        else:
            second_call_done.set()
        return None

    s.next_pending = fake_next_pending
    task = asyncio.create_task(idx._loop())
    try:
        # 没修之前这次 kick 会被吞掉，只能等 5s idle_poll；修好之后应该几乎立刻重新查询
        await asyncio.wait_for(second_call_done.wait(), timeout=2.0)
    finally:
        idx._stop = True
        idx._wake.set()
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass
    assert calls >= 2
    s.close()


def test_takedown_revokes_installed_access(tmp_path):
    """下架 / 撤回 → 安装记录清空，已安装者立刻不在默认范围里也看不见。私有库不能安装。"""
    s = KBStore(tmp_path / "kb.db")
    kb = s.create_collection(owner_user_id="u1", name="库")
    assert s.install(kb["id"], "u2") is False
    assert s.set_visibility(kb["id"], "public")
    assert s.install(kb["id"], "u2") and s.default_scope_kb_ids("u2") == [kb["id"]]
    assert s.set_visibility(kb["id"], "private", only_from=("public",), reject_reason="不合规")
    assert s.visible_kb_ids("u2") == [] and s.default_scope_kb_ids("u2") == []
    assert s.get_collection(kb["id"])["reject_reason"] == "不合规"
    assert s.list_collections("u2", scope="installed") == []
    s.close()


async def test_cancel_deletes_superseded_file_but_keeps_current(tmp_path, monkeypatch):
    """「替换」和「关机」两个各自正确的行为叠加出的泄漏：索引中的文件被同名重传替换时，
    upsert_document 有意把旧文件留给当前 worker；worker 又在被 cancel 时有意跳过清理。
    重启后行只指向新文件，旧文件两头没人管、永久泄漏（codex 九轮 review）。"""
    s = KBStore(tmp_path / "kb.db")
    kb = s.create_collection(owner_user_id="u1", name="库")
    src = s.add_source(kb["id"], type="upload")
    old_file = tmp_path / "old.bin"
    old_file.write_bytes(b"old")
    doc_id, _ = s.upsert_document(
        kb_id=kb["id"], source_id=src["id"], path="f.bin", title="f.bin",
        mtime=1, size=3, local_path=str(old_file),
    )
    idx = pipeline.Indexer(s)
    doc = s.next_pending()
    started = asyncio.Event()

    async def hang_fetch(self, snap):
        started.set()
        await asyncio.sleep(10)

    monkeypatch.setattr(pipeline.Indexer, "_fetch", hang_fetch)
    task = asyncio.create_task(idx.process(doc))
    await started.wait()
    assert s.get_document(doc_id)["status"] == "indexing"

    # 索引期间同名文件被重新上传：行换成新文件，旧文件按约定留给当前 worker
    new_file = tmp_path / "new.bin"
    new_file.write_bytes(b"new")
    s.upsert_document(
        kb_id=kb["id"], source_id=src["id"], path="f.bin", title="f.bin",
        mtime=2, size=3, local_path=str(new_file), force=True,
    )
    assert old_file.exists()  # 还没删——正等着 worker 处理

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    # 行已经不指向旧文件了 → 取消时必须把它删掉，否则永久泄漏
    assert not old_file.exists()
    # 新文件是重启后重试的唯一内容来源，绝不能被误删
    assert new_file.exists()
    s.close()


def test_store_round_robin_owner(tmp_path):
    s = KBStore(tmp_path / "kb.db")
    a = s.create_collection(owner_user_id="a", name="A")
    b = s.create_collection(owner_user_id="b", name="B")
    sa = s.add_source(a["id"], type="upload")
    sb = s.add_source(b["id"], type="upload")
    for i in range(3):
        s.upsert_document(kb_id=a["id"], source_id=sa["id"], path=f"a{i}", title="", mtime=1, size=1)
    s.upsert_document(kb_id=b["id"], source_id=sb["id"], path="b0", title="", mtime=1, size=1)
    first = s.next_pending()
    assert first["owner_user_id"] == "a"
    assert s.next_pending(["a"])["owner_user_id"] == "b"
    s.close()


# ------------------------------------------------------------------ API
@pytest.fixture
def api(tmp_path, monkeypatch):
    from blade_hub.auth.db import configure_user_db, get_user_db
    from blade_hub.main import app

    # 服务地址走新的两投影查表（blade_hub.endpoints）：内部投影用 env，公开投影
    # 走 endpoints.json 文件，两者独立、不互相回退（线上部署方案 RFC v2.1 阶段一）。
    monkeypatch.setenv("BLADE_SERVICE_GITEA_URL", "http://gitea.test")  # gitea 模式才开 auth
    monkeypatch.setattr(type(settings), "auth_enabled", lambda self: True)
    monkeypatch.setattr(settings, "kb_files_dir", str(tmp_path / "up"))
    # 内部投影里的 bos 地址：网盘弱同步用（respx 在用例里 mock）。公开投影走 endpoints.json（preview_url）。
    monkeypatch.setenv("BLADE_SERVICE_OS_URL", "http://bos.internal")
    endpoints_file = tmp_path / "endpoints.json"
    endpoints_file.write_text(json.dumps({"services": {"hub": "http://hub.test"}}), encoding="utf-8")
    monkeypatch.setenv("BLADE_ENDPOINTS_FILE", str(endpoints_file))
    configure_user_db(tmp_path / "auth.db")
    store = pipeline.configure_store(str(tmp_path / "kb.db"))
    pipeline.reset_indexer()
    auth, header_for = install_mock_auth(monkeypatch)
    udb = get_user_db()
    alice = udb.ensure_local_user_from_claims("alice-sub", "alice", None)
    bob = udb.ensure_local_user_from_claims("bob-sub", "bob", None)
    admin = udb.ensure_local_user_from_claims("admin-sub", "admin", None)
    auth._verifier.register("admin-token", {"sub": admin.id, "preferred_username": "admin", "is_admin": True})

    async def drain():
        idx = pipeline.Indexer(store)
        while (doc := store.next_pending()) is not None:
            await idx.process(doc)
        for _ in range(20):  # 外部引擎：传完还要巡检到 ready / failed
            if not store.list_external_indexing(1):
                break
            await idx.sweep_external()

    client = httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://t")
    yield {
        "c": client,
        "alice": header_for(alice),
        "bob": header_for(bob),
        "admin": {"Authorization": "Bearer admin-token"},
        "store": store,
        "drain": drain,
        "alice_id": alice.id,
    }


async def test_upload_index_search_and_permissions(api):
    c = api["c"]
    r = await c.post("/api/kb", json={"name": "季度报告库"}, headers=api["alice"])
    assert r.status_code == 201, r.text
    kb_id = r.json()["id"]
    # 同名冲突
    assert (await c.post("/api/kb", json={"name": "季度报告库"}, headers=api["alice"])).status_code == 409
    # 开了鉴权：匿名 401（不能看全部）
    assert (await c.get("/api/kb")).status_code == 401
    assert (await c.post("/api/kb/search", json={"q": "x"})).status_code == 401
    # bob 看不见
    assert (await c.get(f"/api/kb/{kb_id}", headers=api["bob"])).status_code == 404
    assert (await c.get("/api/kb", headers=api["bob"])).json() == []
    # 上传两份
    files = [
        ("files", ("q2.md", "# Q2 经营分析\n\n毛利率环比下降 2.3 个百分点，主因原材料涨价。".encode(), "text/markdown")),
        ("files", ("skill.txt", "技能注册流程分为四步：编写清单、本地自测、提交审核、灰度上架。".encode(), "text/plain")),
    ]
    r = await c.post(f"/api/kb/{kb_id}/upload", files=files, headers=api["alice"])
    assert r.status_code == 202, r.text
    assert {d["status"] for d in r.json()} == {"pending"}
    await api["drain"]()
    st = (await c.get(f"/api/kb/{kb_id}/status", headers=api["alice"])).json()
    assert st["documents"]["ready"] == 2
    # 同名再传（同大小同秒）也覆盖
    files2 = [("files", ("skill.txt", "技能注册流程分为四步：编写清单、本地自测、提交审核、灰度上架。审核在两个工作日内完成。".encode(), "text/plain"))]
    r = await c.post(f"/api/kb/{kb_id}/upload", files=files2, headers=api["alice"])
    assert r.status_code == 202 and r.json()[0]["status"] == "pending"
    await api["drain"]()
    docs = (await c.get(f"/api/kb/{kb_id}/documents", headers=api["alice"])).json()
    assert len(docs) == 2 and all(d["status"] == "ready" and d["reindexable"] is True for d in docs)
    # 上传件保留源文件，随时可重建索引
    assert (await c.post(f"/api/kb/{kb_id}/documents/{docs[0]['id']}/reindex", headers=api["alice"])).status_code == 202
    await api["drain"]()
    # 检索
    r = await c.post(f"/api/kb/{kb_id}/search", json={"q": "毛利率为什么下降", "top_k": 3}, headers=api["alice"])
    assert r.status_code == 200, r.text
    hits = r.json()["hits"]
    assert hits and hits[0]["title"] == "q2.md"
    assert hits[0]["preview_url"] == f"http://hub.test/kb/{kb_id}/docs/{hits[0]['doc_id']}/preview"
    # 跨库搜（不指定 kb）
    r = await c.post("/api/kb/search", json={"q": "技能 注册"}, headers=api["alice"])
    assert r.json()["hits"][0]["title"] == "skill.txt"
    # bob 无权搜到
    assert (await c.post("/api/kb/search", json={"q": "毛利率"}, headers=api["bob"])).json()["hits"] == []
    # 申请上架 → 审核中 bob 仍看不见；非管理员进不了待审；管理员通过 → 市场可见可搜
    assert (await c.post(f"/api/kb/{kb_id}/publish", headers=api["alice"])).status_code == 204
    assert (await c.get(f"/api/kb/{kb_id}", headers=api["bob"])).status_code == 404
    assert (await c.get("/api/kb/admin/pending", headers=api["bob"])).status_code == 403
    assert [k["id"] for k in (await c.get("/api/kb/admin/pending", headers=api["admin"])).json()] == [kb_id]
    # 管理员能看待审库的名称，但文档目录和正文只给创建者，超管不绕过
    assert (await c.get(f"/api/kb/{kb_id}", headers=api["admin"])).json()["visibility"] == "pending"
    assert (await c.get(f"/api/kb/{kb_id}/documents", headers=api["admin"])).status_code == 404
    assert (await c.get(f"/api/kb/{kb_id}/documents/{docs[0]['id']}/chunks", headers=api["admin"])).status_code == 404
    assert (await c.post(f"/api/kb/{kb_id}/search", json={"q": "毛利率"}, headers=api["admin"])).json()["hits"]
    assert (await c.get(f"/api/kb/{kb_id}/documents", headers=api["bob"])).status_code == 404
    # 但管理员不是主人：写路径没放宽，和普通人一样 404
    assert (await c.patch(f"/api/kb/{kb_id}", json={"name": "x"}, headers=api["admin"])).status_code == 404
    assert (await c.post(f"/api/kb/admin/{kb_id}/approve", headers=api["admin"])).status_code == 204
    detail = (await c.get(f"/api/kb/{kb_id}", headers=api["bob"])).json()
    assert detail["visibility"] == "public" and detail["installed"] is False and detail["owner_name"] == "alice"
    # 库已经公开，卡片还在；文档目录、源文件和切片正文仍只有 alice
    assert (await c.get(f"/api/kb/{kb_id}/documents", headers=api["bob"])).status_code == 403
    assert (await c.get(f"/api/kb/{kb_id}/documents/{docs[0]['id']}", headers=api["bob"])).status_code == 403
    assert (await c.get(f"/api/kb/{kb_id}/documents/{docs[0]['id']}/file", headers=api["bob"])).status_code == 403
    assert (await c.get(f"/api/kb/{kb_id}/documents/{docs[0]['id']}/chunks", headers=api["bob"])).status_code == 403
    assert (await c.get(f"/api/kb/{kb_id}/documents", headers=api["admin"])).status_code == 403
    assert len((await c.get(f"/api/kb/{kb_id}/documents", headers=api["alice"])).json()) == 2
    # 显式 kb_ids 能搜；不指定时没安装就不在默认范围
    assert (await c.post("/api/kb/search", json={"q": "毛利率", "kb_ids": [kb_id]}, headers=api["bob"])).json()["hits"]
    assert (await c.post("/api/kb/search", json={"q": "毛利率"}, headers=api["bob"])).json()["hits"] == []
    assert (await c.post(f"/api/kb/{kb_id}/install", headers=api["bob"])).status_code == 204
    assert (await c.post("/api/kb/search", json={"q": "毛利率"}, headers=api["bob"])).json()["hits"]
    assert (await c.patch(f"/api/kb/{kb_id}", json={"name": "x"}, headers=api["bob"])).status_code == 403  # 可见但非主人
    assert [k["id"] for k in (await c.get("/api/kb", headers=api["bob"])).json()] == [kb_id]  # default = 自己的 + 已安装
    assert (await c.get("/api/kb?scope=market", headers=api["bob"])).json()[0]["installed"] is True
    assert (await c.get("/api/kb?scope=mine", headers=api["bob"])).json() == []
    # 管理员下架 → bob 立刻失权，主人看到原因
    assert (await c.post(f"/api/kb/admin/{kb_id}/takedown", json={"reason": "不合规"}, headers=api["admin"])).status_code == 204
    assert (await c.post("/api/kb/search", json={"q": "毛利率"}, headers=api["bob"])).json()["hits"] == []
    assert (await c.get(f"/api/kb/{kb_id}", headers=api["bob"])).status_code == 404
    assert (await c.get(f"/api/kb/{kb_id}", headers=api["alice"])).json()["reject_reason"] == "不合规"
    # 再申请 → 驳回 → 仍私有
    assert (await c.post(f"/api/kb/{kb_id}/publish", headers=api["alice"])).status_code == 204
    assert (await c.post(f"/api/kb/admin/{kb_id}/reject", json={"reason": "先补描述"}, headers=api["admin"])).status_code == 204
    assert (await c.get(f"/api/kb/{kb_id}", headers=api["alice"])).json()["visibility"] == "private"
    assert (await c.post(f"/api/kb/{kb_id}/publish", headers=api["bob"])).status_code == 404  # 不可见更不可申请
    # 已回到私有：bob 连看都看不见 → 404（可见但非主人才是 403，见上面 install 之后的分支）
    assert (await c.patch(f"/api/kb/{kb_id}", json={"name": "x"}, headers=api["bob"])).status_code == 404
    assert (await c.delete(f"/api/kb/{kb_id}", headers=api["bob"])).status_code == 404
    # 删库
    assert (await c.delete(f"/api/kb/{kb_id}", headers=api["alice"])).status_code == 204
    assert (await c.get("/api/kb", headers=api["alice"])).json() == []


async def test_reindex_rejects_active_indexing_document(api):
    """对正在 indexing 的上传文档发起 reindex 会把行改回 pending，但活跃 worker 随后 CAS
    校验失败、把这次当终态失败删掉 local_path——而这份文件正是新排队重试唯一的内容来源，
    重试必然失败。indexing 中直接拒绝（codex 四轮 review）。"""
    c = api["c"]
    kb_id = (await c.post("/api/kb", json={"name": "库"}, headers=api["alice"])).json()["id"]
    files = {"files": ("a.md", b"hello", "text/markdown")}
    r = await c.post(f"/api/kb/{kb_id}/upload", files=files, headers=api["alice"])
    doc_id = r.json()[0]["id"]
    store = api["store"]
    snap = await asyncio.to_thread(store.claim, doc_id)
    assert snap and snap["status"] == "indexing"
    r = await c.post(f"/api/kb/{kb_id}/documents/{doc_id}/reindex", headers=api["alice"])
    assert r.status_code == 409
    assert (await asyncio.to_thread(store.get_document, doc_id))["status"] == "indexing"


async def test_upload_batch_is_all_or_nothing(api):
    """一批里有非法文件时整批不落地：否则调用方收到 415/413、拿不到任何 document id，
    但前面的文件已经入库并会被索引（codex 六轮 review）。"""
    c = api["c"]
    kb_id = (await c.post("/api/kb", json={"name": "库"}, headers=api["alice"])).json()["id"]
    files = [
        ("files", ("ok.md", b"hello", "text/markdown")),
        ("files", ("bad.exe", b"binary", "application/octet-stream")),
    ]
    r = await c.post(f"/api/kb/{kb_id}/upload", files=files, headers=api["alice"])
    assert r.status_code == 415
    # 合法的那个也不能留下：既没有文档行，也没有源文件
    assert (await c.get(f"/api/kb/{kb_id}/documents", headers=api["alice"])).json() == []
    updir = Path(settings.kb_files_dir)
    assert not [f for f in updir.rglob("*") if f.is_file()]


async def test_rename_to_existing_name_returns_409(api):
    """改名撞上自己已有的同名库要返回 409（可操作），不是唯一索引冒出来的 500
    （codex 七轮 review）。"""
    c = api["c"]
    a = (await c.post("/api/kb", json={"name": "甲"}, headers=api["alice"])).json()["id"]
    assert (await c.post("/api/kb", json={"name": "乙"}, headers=api["alice"])).status_code == 201
    r = await c.patch(f"/api/kb/{a}", json={"name": "乙"}, headers=api["alice"])
    assert r.status_code == 409
    # 改成没被占用的名字仍然正常
    assert (await c.patch(f"/api/kb/{a}", json={"name": "丙"}, headers=api["alice"])).status_code == 200


async def test_documents_pagination(api):
    """文档列表要能翻页：没有 limit/offset 时超出默认 200 的文档在 UI 和 API 上都够不着
    （失败状态/重建索引/删除入口全都摸不到，codex 七轮 review）。"""
    c = api["c"]
    kb_id = (await c.post("/api/kb", json={"name": "库"}, headers=api["alice"])).json()["id"]
    store = api["store"]
    src = await asyncio.to_thread(store.add_source, kb_id, type="upload")
    for i in range(7):
        await asyncio.to_thread(
            store.upsert_document,
            kb_id=kb_id, source_id=src["id"], path=f"d{i}.md", title=f"d{i}", mtime=1 + i, size=1,
        )

    async def page(**kw):
        r = await c.get(f"/api/kb/{kb_id}/documents", params=kw, headers=api["alice"])
        assert r.status_code == 200, r.text
        return r

    first = await page(limit=3, offset=0)
    assert first.headers["X-Total-Count"] == "7"  # 总数走响应头，翻页时前端才知道还有多少
    second = await page(limit=3, offset=3)
    rest = await page(limit=3, offset=6)
    ids = [d["id"] for d in first.json()] + [d["id"] for d in second.json()] + [d["id"] for d in rest.json()]
    # 分页必须无重、无漏（updated_at 大量并列，靠 id 做次级排序键才稳定）
    assert len(ids) == 7 and len(set(ids)) == 7
    assert set(ids) == {d["id"] for d in (await page(limit=100)).json()}


async def test_upload_batch_aggregate_caps(api, monkeypatch):
    """单文件 50MB 上限挡不住"很多个各自合规的文件"——整批还要有件数和总字节上限，
    否则一个 multipart 请求就能把数据卷写满（codex 八轮 review：P1）。"""
    c = api["c"]
    kb_id = (await c.post("/api/kb", json={"name": "库"}, headers=api["alice"])).json()["id"]
    updir = Path(settings.kb_files_dir)

    monkeypatch.setattr(router_mod, "_MAX_UPLOAD_FILES", 3)
    files = [("files", (f"f{i}.md", b"x", "text/markdown")) for i in range(4)]
    r = await c.post(f"/api/kb/{kb_id}/upload", files=files, headers=api["alice"])
    assert r.status_code == 413 and "最多上传" in r.text
    # 件数超限是在读取任何文件之前就拒绝的，不该留下任何源文件
    assert not [f for f in updir.rglob("*") if f.is_file()]

    # 总字节上限：每个文件都合规，但加起来超了
    monkeypatch.setattr(router_mod, "_MAX_UPLOAD_BATCH_BYTES", 10)
    files = [("files", (f"g{i}.md", b"xxxx", "text/markdown")) for i in range(3)]  # 4+4+4 > 10
    r = await c.post(f"/api/kb/{kb_id}/upload", files=files, headers=api["alice"])
    assert r.status_code == 413 and "整批" in r.text
    # 整批失败 → 已暂存的也要清干净、且一份文档行都不能留
    assert not [f for f in updir.rglob("*") if f.is_file()]
    assert (await c.get(f"/api/kb/{kb_id}/documents", headers=api["alice"])).json() == []

    # 刚好在上限内仍然正常
    files = [("files", ("h.md", b"xxxx", "text/markdown"))]
    assert (await c.post(f"/api/kb/{kb_id}/upload", files=files, headers=api["alice"])).status_code == 202


async def test_collection_name_normalized_on_update(api):
    """建库存的是 strip 后的名字，改名也必须一致：否则 " foo " 能绕过 (owner,name)
    唯一索引落出肉眼重复的名字；纯空白名字也要拒（codex 八轮 review）。"""
    c = api["c"]
    assert (await c.post("/api/kb", json={"name": "foo"}, headers=api["alice"])).status_code == 201
    bar = (await c.post("/api/kb", json={"name": "bar"}, headers=api["alice"])).json()["id"]
    # 带空白的重名要被唯一索引挡住（归一化后 == "foo"），不能悄悄建出第二个 foo
    r = await c.patch(f"/api/kb/{bar}", json={"name": "  foo  "}, headers=api["alice"])
    assert r.status_code == 409
    # 纯空白名字直接 422
    assert (await c.patch(f"/api/kb/{bar}", json={"name": "   "}, headers=api["alice"])).status_code == 422
    assert (await c.post("/api/kb", json={"name": "   "}, headers=api["alice"])).status_code == 422
    # 正常改名：两边空白被 strip 掉后落库
    r = await c.patch(f"/api/kb/{bar}", json={"name": "  baz  "}, headers=api["alice"])
    assert r.status_code == 200 and r.json()["name"] == "baz"


async def test_upload_source_created_once_under_concurrency(api):
    """并发上传打到同一个还没有 upload source 的库时，只能建出一条 source——各建一条
    的话同名文件会落成两份内容冲突的文档而不是覆盖（codex 十轮 review）。"""
    c = api["c"]
    kb_id = (await c.post("/api/kb", json={"name": "库"}, headers=api["alice"])).json()["id"]

    async def up(tag: bytes):
        return await c.post(
            f"/api/kb/{kb_id}/upload",
            files={"files": ("same.md", tag, "text/markdown")},
            headers=api["alice"],
        )

    rs = await asyncio.gather(up(b"aaa"), up(b"bbb"), up(b"ccc"))
    assert all(r.status_code == 202 for r in rs)
    n = api["store"]._w.execute("SELECT COUNT(*) AS n FROM kb_sources WHERE kb_id=?", (kb_id,)).fetchone()["n"]
    assert n == 1
    # 同名文件是覆盖语义，只该有一份文档
    docs = (await c.get(f"/api/kb/{kb_id}/documents", headers=api["alice"])).json()
    assert len([d for d in docs if d["path"] == "same.md"]) == 1


async def test_unsupported_upload_and_failed_doc(api):
    c = api["c"]
    kb_id = (await c.post("/api/kb", json={"name": "k"}, headers=api["alice"])).json()["id"]
    r = await c.post(f"/api/kb/{kb_id}/upload", files=[("files", ("a.exe", b"\x00\x01", "application/octet-stream"))], headers=api["alice"])
    assert r.status_code == 415
    # 无扩展名的二进制 → 索引失败但不炸
    r = await c.post(f"/api/kb/{kb_id}/upload", files=[("files", ("blob", b"\x00\x01\x02" * 100, "application/octet-stream"))], headers=api["alice"])
    assert r.status_code == 202
    await api["drain"]()
    docs = (await c.get(f"/api/kb/{kb_id}/documents", headers=api["alice"])).json()
    assert docs[0]["status"] == "failed" and "不支持" in docs[0]["error"]
    # 失败也保留源文件：修好解析器之后可以直接 reindex，不用重传
    assert len([f for f in Path(settings.kb_files_dir).rglob("*") if f.is_file()]) == 1
    assert docs[0]["reindexable"] is True


async def test_upload_keeps_source_file_and_can_reindex(api):
    """上传件索引完保留源文件（预览 / 重建索引靠它）；删文档时才删文件。"""
    c = api["c"]
    kb_id = (await c.post("/api/kb", json={"name": "k"}, headers=api["alice"])).json()["id"]
    r = await c.post(f"/api/kb/{kb_id}/upload", files=[("files", ("a.md", "# 标题\n\n毛利率下降".encode(), "text/markdown"))], headers=api["alice"])
    assert r.status_code == 202 and r.json()[0]["reindexable"] is True
    await api["drain"]()
    files = [f for f in Path(settings.kb_files_dir).rglob("*") if f.is_file()]
    assert len(files) == 1 and files[0].parent.name == str(kb_id)
    docs = (await c.get(f"/api/kb/{kb_id}/documents", headers=api["alice"])).json()
    assert docs[0]["status"] == "ready" and docs[0]["reindexable"] is True
    r = await c.post(f"/api/kb/{kb_id}/documents/{docs[0]['id']}/reindex", headers=api["alice"])
    assert r.status_code == 202
    await api["drain"]()
    docs = (await c.get(f"/api/kb/{kb_id}/documents", headers=api["alice"])).json()
    assert docs[0]["status"] == "ready"
    assert files[0].exists()
    r = await c.delete(f"/api/kb/{kb_id}/documents/{docs[0]['id']}", headers=api["alice"])
    assert r.status_code == 204
    assert not files[0].exists()


async def test_reupload_same_name_replaces_source_file(api):
    c = api["c"]
    kb_id = (await c.post("/api/kb", json={"name": "k"}, headers=api["alice"])).json()["id"]
    await c.post(f"/api/kb/{kb_id}/upload", files=[("files", ("a.md", b"v1", "text/markdown"))], headers=api["alice"])
    await api["drain"]()
    old = [f for f in Path(settings.kb_files_dir).rglob("*") if f.is_file()]
    await c.post(f"/api/kb/{kb_id}/upload", files=[("files", ("a.md", b"v2", "text/markdown"))], headers=api["alice"])
    await api["drain"]()
    now = [f for f in Path(settings.kb_files_dir).rglob("*") if f.is_file()]
    assert len(old) == 1 and len(now) == 1 and old[0] != now[0]
    assert now[0].read_bytes() == b"v2" and not old[0].exists()


async def test_document_file_and_chunks_endpoints(api):
    """预览页靠这两个接口：源文件字节（pdf 内联）、切片文本（其他类型）。鉴权 = 库可见。"""
    c = api["c"]
    kb_id = (await c.post("/api/kb", json={"name": "k"}, headers=api["alice"])).json()["id"]
    body = "# 总则\n\n毛利率下降。".encode()
    doc = (await c.post(f"/api/kb/{kb_id}/upload", files=[("files", ("a.md", body, "text/markdown"))], headers=api["alice"])).json()[0]
    await api["drain"]()
    r = await c.get(f"/api/kb/{kb_id}/documents/{doc['id']}", headers=api["alice"])
    assert r.status_code == 200 and r.json()["status"] == "ready"
    r = await c.get(f"/api/kb/{kb_id}/documents/{doc['id']}/file", headers=api["alice"])
    assert r.status_code == 200 and r.content == body
    assert r.headers["content-disposition"].startswith("attachment")  # 只有 pdf 才 inline
    r = await c.get(f"/api/kb/{kb_id}/documents/{doc['id']}/chunks", headers=api["alice"])
    assert r.status_code == 200 and r.json()[0]["meta"]["heading"] == "总则" and "毛利率" in r.json()[0]["text"]
    assert r.headers["x-total-count"] == "1"
    # 分页：limit/offset + 总数；page 过滤在 SQL 里
    r = await c.get(f"/api/kb/{kb_id}/documents/{doc['id']}/chunks?limit=1&offset=1", headers=api["alice"])
    assert r.status_code == 200 and r.json() == [] and r.headers["x-total-count"] == "1"
    assert (await c.get(f"/api/kb/{kb_id}/documents/{doc['id']}/chunks?page=2", headers=api["alice"])).json() == []
    # 同名重传 → 行回 pending：旧切片不再对外给（/file 已是新字节，切片却是旧版本）
    await c.post(f"/api/kb/{kb_id}/upload", files=[("files", ("a.md", b"# v2", "text/markdown"))], headers=api["alice"])
    r = await c.get(f"/api/kb/{kb_id}/documents/{doc['id']}/chunks", headers=api["alice"])
    assert r.status_code == 200 and r.json() == [] and r.headers["x-total-count"] == "0"
    await api["drain"]()
    assert (await c.get(f"/api/kb/{kb_id}/documents/{doc['id']}/chunks", headers=api["alice"])).json()[0]["text"] == "# v2"
    # bob 看不见这个库 → 404，不泄露文件
    assert (await c.get(f"/api/kb/{kb_id}/documents/{doc['id']}/file", headers=api["bob"])).status_code == 404
    assert (await c.get(f"/api/kb/{kb_id}/documents/{doc['id']}/chunks", headers=api["bob"])).status_code == 404


@pytest.fixture
def bos(api):
    """mock Blade OS 网盘：一个可变的 {path: (bytes, mtime)} 字典。stat/download/list 都从它出。"""
    import respx

    files: dict[str, tuple[bytes, int]] = {}
    dirs: set[str] = set()
    seen_auth: list[str] = []

    def _stat(request):
        seen_auth.append(request.headers.get("authorization", ""))
        p = request.url.params.get("path", "")
        if p in dirs:
            return httpx.Response(200, json={"name": p.rsplit("/", 1)[-1], "path": p, "is_dir": True, "size": 0, "modified": 0, "created": 0})
        if p not in files:
            return httpx.Response(404, json={"detail": "not found"})
        data, mtime = files[p]
        return httpx.Response(200, json={"name": p.rsplit("/", 1)[-1], "path": p, "is_dir": False, "size": len(data), "modified": mtime, "created": mtime})

    def _download(request):
        p = request.url.params.get("path", "")
        if p not in files:
            return httpx.Response(404)
        return httpx.Response(200, content=files[p][0])

    def _list(request):
        p = request.url.params.get("path", "").strip("/")
        def parent(k: str) -> str:
            return k.rsplit("/", 1)[0] if "/" in k else ""

        items = [
            {"name": k.rsplit("/", 1)[-1], "path": k, "is_dir": False, "size": len(v[0]), "modified": v[1]}
            for k, v in files.items() if parent(k) == p
        ] + [
            {"name": d.rsplit("/", 1)[-1], "path": d, "is_dir": True, "size": None, "modified": 0}
            for d in dirs if parent(d) == p
        ]
        return httpx.Response(200, json={"path": p, "items": items})

    with respx.mock(assert_all_called=False) as m:
        m.get("http://bos.internal/api/v1/files/stat").mock(side_effect=_stat)
        m.get("http://bos.internal/api/v1/files/download").mock(side_effect=_download)
        m.get("http://bos.internal/api/v1/files/list").mock(side_effect=_list)
        yield {"files": files, "dirs": dirs, "auth": seen_auth}


async def test_bos_source_pull_refresh_and_missing(api, bos):
    """网盘弱同步：从网盘选择 → 复制进库并索引；刷新按 mtime+size 判变化；网盘删了标 source_missing。"""
    c = api["c"]
    kb_id = (await c.post("/api/kb", json={"name": "k"}, headers=api["alice"])).json()["id"]
    bos["files"]["docs/q2.md"] = ("# Q2\n\n毛利率下降".encode(), 100)
    bos["files"]["docs/pic.png"] = (b"\x89PNG", 100)
    # 目录列表代理：带的是用户自己的令牌
    r = await c.get("/api/kb/bos/files?path=docs", headers=api["alice"])
    assert r.status_code == 200 and {i["name"] for i in r.json()["items"]} == {"q2.md", "pic.png"}
    r = await c.post(f"/api/kb/{kb_id}/documents/from-bos", json={"paths": ["docs/q2.md", "docs/pic.png", "docs/nope.md"]}, headers=api["alice"])
    assert r.status_code == 202, r.text
    body = r.json()
    assert [d["source_path"] for d in body["documents"]] == ["docs/q2.md"]
    assert {e["path"]: e["error"] for e in body["errors"]}.keys() == {"docs/pic.png", "docs/nope.md"}
    assert all(a.startswith("Bearer ") for a in bos["auth"])
    doc = body["documents"][0]
    assert doc["source_type"] == "bos" and doc["reindexable"] is True
    await api["drain"]()
    hits = (await c.post(f"/api/kb/{kb_id}/search", json={"q": "毛利率"}, headers=api["alice"])).json()["hits"]
    assert hits and hits[0]["title"] == "q2.md"
    # 没变 → unchanged
    r = await c.post(f"/api/kb/{kb_id}/documents/{doc['id']}/refresh", headers=api["alice"])
    assert r.status_code == 200 and r.json()["status"] == "unchanged"
    # 网盘上改了 → queued，重新索引后搜到新内容
    bos["files"]["docs/q2.md"] = ("# Q2\n\n原材料成本上升".encode(), 200)
    r = await c.post(f"/api/kb/{kb_id}/refresh", headers=api["alice"])
    assert r.status_code == 200 and r.json()["queued"] == 1
    await api["drain"]()
    assert (await c.post(f"/api/kb/{kb_id}/search", json={"q": "毛利率"}, headers=api["alice"])).json()["hits"] == []
    assert (await c.post(f"/api/kb/{kb_id}/search", json={"q": "原材料"}, headers=api["alice"])).json()["hits"]
    files = [f for f in Path(settings.kb_files_dir).rglob("*") if f.is_file()]
    assert len(files) == 1  # 旧副本被替换，不攒文件
    # 网盘里删了 → source_missing，文档还在、不再进检索
    del bos["files"]["docs/q2.md"]
    r = await c.post(f"/api/kb/{kb_id}/documents/{doc['id']}/refresh", headers=api["alice"])
    assert r.json()["status"] == "source_missing"
    st = (await c.get(f"/api/kb/{kb_id}/status", headers=api["alice"])).json()["documents"]
    assert st["source_missing"] == 1
    assert (await c.post(f"/api/kb/{kb_id}/search", json={"q": "原材料"}, headers=api["alice"])).json()["hits"] == []
    # 网盘里没了的不能本地重建（否则已删内容又能搜到）：单篇 409、全量重建跳过、UI 不给按钮
    assert (await c.post(f"/api/kb/{kb_id}/documents/{doc['id']}/reindex", headers=api["alice"])).status_code == 409
    assert (await c.post("/api/kb/admin/reindex-all", headers=api["admin"])).json()["queued"] == 0
    assert (await c.get(f"/api/kb/{kb_id}/documents/{doc['id']}", headers=api["alice"])).json()["reindexable"] is False
    # 手动上传的文档没有网盘来源
    up = (await c.post(f"/api/kb/{kb_id}/upload", files=[("files", ("a.md", b"x", "text/markdown"))], headers=api["alice"])).json()[0]
    assert (await c.post(f"/api/kb/{kb_id}/documents/{up['id']}/refresh", headers=api["alice"])).status_code == 409
    # bob 不是主人：403
    assert (await c.post(f"/api/kb/{kb_id}/refresh", headers=api["bob"])).status_code == 404


async def test_bos_source_unavailable_when_os_not_configured(api, monkeypatch):
    c = api["c"]
    monkeypatch.delenv("BLADE_SERVICE_OS_URL")
    kb_id = (await c.post("/api/kb", json={"name": "k"}, headers=api["alice"])).json()["id"]
    assert (await c.get("/api/kb/bos/files", headers=api["alice"])).status_code == 503
    assert (await c.post(f"/api/kb/{kb_id}/documents/from-bos", json={"paths": ["a.md"]}, headers=api["alice"])).status_code == 503


async def test_bos_source_does_not_collide_with_uploads(api, bos):
    """根目录的网盘文件和同名手动上传件是两份文档：网盘来源单独一个 source 行。"""
    c = api["c"]
    kb_id = (await c.post("/api/kb", json={"name": "k"}, headers=api["alice"])).json()["id"]
    up = (await c.post(f"/api/kb/{kb_id}/upload", files=[("files", ("a.md", b"upload", "text/markdown"))], headers=api["alice"])).json()[0]
    bos["files"]["a.md"] = (b"bos", 1)
    r = await c.post(f"/api/kb/{kb_id}/documents/from-bos", json={"paths": ["a.md"]}, headers=api["alice"])
    assert r.status_code == 202 and not r.json()["errors"]
    docs = (await c.get(f"/api/kb/{kb_id}/documents", headers=api["alice"])).json()
    assert {(d["source_type"], d["path"]) for d in docs} == {("upload", "a.md"), ("bos", "a.md")}
    # 再上传同名，只覆盖上传件，网盘关联还在
    await c.post(f"/api/kb/{kb_id}/upload", files=[("files", ("a.md", b"upload2", "text/markdown"))], headers=api["alice"])
    docs = (await c.get(f"/api/kb/{kb_id}/documents", headers=api["alice"])).json()
    assert len(docs) == 2 and any(d["source_type"] == "bos" for d in docs)
    assert (await c.get(f"/api/kb/{kb_id}/documents/{up['id']}", headers=api["alice"])).json()["size"] == 7


async def test_bos_import_batch_size_cap(api, bos, monkeypatch):
    """一次 from-bos 的整批字节上限和 multipart 上传一致，超出的路径按错误列出，不再下载。"""
    c = api["c"]
    monkeypatch.setattr(router_mod, "_MAX_UPLOAD_BATCH_BYTES", 10)
    kb_id = (await c.post("/api/kb", json={"name": "k"}, headers=api["alice"])).json()["id"]
    bos["files"]["a.md"] = (b"123456", 1)
    bos["files"]["b.md"] = (b"123456", 1)
    r = await c.post(f"/api/kb/{kb_id}/documents/from-bos", json={"paths": ["a.md", "b.md"]}, headers=api["alice"])
    assert r.status_code == 202
    assert [d["path"] for d in r.json()["documents"]] == ["a.md"]
    assert r.json()["errors"][0]["path"] == "b.md" and "上限" in r.json()["errors"][0]["error"]


def test_old_schema_db_is_rebuilt_by_replacing_file(tmp_path):
    """v1 库升级：不逐表 DROP（kb_chunks_vec 是 vec0 虚表，没装 sqlite-vec 连 DROP 都会炸），
    直接换文件；留在盘上的源文件先清掉，否则行没了就永远找不到它们。"""
    import sqlite3 as _sq

    db = tmp_path / "kb.db"
    staged = tmp_path / "old_upload.bin"
    staged.write_bytes(b"x")
    conn = _sq.connect(db)
    conn.executescript(
        "CREATE TABLE kb_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);"
        "INSERT INTO kb_meta VALUES('schema_version','1');"
        "CREATE TABLE kb_documents(id INTEGER PRIMARY KEY, local_path TEXT NOT NULL DEFAULT '');"
        f"INSERT INTO kb_documents(local_path) VALUES('{staged}');"
        # 模拟没有模块也打不开的虚表：sqlite 允许建 vec0 声明但没模块时任何操作都报错
    )
    conn.commit()
    conn.close()
    s = KBStore(db)
    assert s._get_meta("schema_version") == str(SCHEMA_VERSION)
    assert not staged.exists()
    kb = s.create_collection(owner_user_id="u", name="新库")
    assert s.get_collection(kb["id"])["name"] == "新库"
    s.close()


async def test_refresh_all_batch_cap_and_indexing_skipped(api, bos, monkeypatch):
    """全部刷新：整批字节上限同 from-bos；正在索引的文档如实报 skipped 而不是 unchanged。"""
    c = api["c"]
    kb_id = (await c.post("/api/kb", json={"name": "k"}, headers=api["alice"])).json()["id"]
    bos["files"]["a.md"] = (b"1", 1)
    bos["files"]["b.md"] = (b"1", 1)
    bos["files"]["c.md"] = (b"1", 1)
    r = await c.post(f"/api/kb/{kb_id}/documents/from-bos", json={"paths": ["a.md", "b.md", "c.md"]}, headers=api["alice"])
    docs = {d["path"]: d for d in r.json()["documents"]}
    await api["drain"]()
    # 三个都在网盘上变大；预算只够拉一个
    for p in ("a.md", "b.md", "c.md"):
        bos["files"][p] = (b"123456", 2)
    monkeypatch.setattr(router_mod, "_MAX_UPLOAD_BATCH_BYTES", 10)
    # c 正在索引（先打回 pending 再 claim）
    api["store"].set_document_status(docs["c.md"]["id"], "pending")
    assert api["store"].claim(docs["c.md"]["id"]) is not None
    r = (await c.post(f"/api/kb/{kb_id}/refresh", headers=api["alice"])).json()
    assert r["queued"] == 1 and r["skipped"] == 1 and len(r["errors"]) == 1 and "上限" in r["errors"][0]["error"]


async def test_bos_pull_edge_cases(api, bos, monkeypatch):
    """三个竞态：stat 后被删 → source_missing；upsert 真失败 → 文件清掉；stat 报的大小比实际小 → 按实际字节封顶。"""
    from blade_hub.kb import bos_source as bs_mod

    c = api["c"]
    kb_id = (await c.post("/api/kb", json={"name": "k"}, headers=api["alice"])).json()["id"]
    bos["files"]["a.md"] = (b"v1", 1)
    doc = (await c.post(f"/api/kb/{kb_id}/documents/from-bos", json={"paths": ["a.md"]}, headers=api["alice"])).json()["documents"][0]
    await api["drain"]()

    # 1) 网盘上变了，但 download 时已经被删
    bos["files"]["a.md"] = (b"v2-longer", 2)
    orig_download = bs_mod.BosFiles.download

    async def gone(self, client, path, **kw):
        raise bs_mod.BosSourceError("网盘里已不存在", status_code=404)

    monkeypatch.setattr(bs_mod.BosFiles, "download", gone)
    r = await c.post(f"/api/kb/{kb_id}/documents/{doc['id']}/refresh", headers=api["alice"])
    assert r.status_code == 200 and r.json()["status"] == "source_missing"
    monkeypatch.setattr(bs_mod.BosFiles, "download", orig_download)
    files_before = {f for f in Path(settings.kb_files_dir).rglob("*") if f.is_file()}

    # 2) upsert 抛真异常：文件不能留
    def boom(*a, **k):
        raise RuntimeError("disk full")

    orig_upsert = api["store"].upsert_document
    monkeypatch.setattr(api["store"], "upsert_document", boom)
    bos["files"]["b.md"] = (b"bbb", 1)
    with pytest.raises(RuntimeError):
        await c.post(f"/api/kb/{kb_id}/documents/from-bos", json={"paths": ["b.md"]}, headers=api["alice"])
    await asyncio.sleep(0.05)  # 清理挂在写盘任务的回调上
    assert {f for f in Path(settings.kb_files_dir).rglob("*") if f.is_file()} == files_before
    monkeypatch.setattr(api["store"], "upsert_document", orig_upsert)

    # 3) stat 说 1 字节、实际 6 字节，预算 5：按实际字节拒，且不落盘
    monkeypatch.setattr(router_mod, "_MAX_UPLOAD_BATCH_BYTES", 5)
    orig_stat = bs_mod.BosFiles.stat

    async def small_stat(self, client, path):
        st = await orig_stat(self, client, path)
        st.size = 1
        return st

    monkeypatch.setattr(bs_mod.BosFiles, "stat", small_stat)
    bos["files"]["c.md"] = (b"123456", 1)
    r = (await c.post(f"/api/kb/{kb_id}/documents/from-bos", json={"paths": ["c.md"]}, headers=api["alice"])).json()
    assert r["documents"] == [] and "上限" in r["errors"][0]["error"]
    assert {f for f in Path(settings.kb_files_dir).rglob("*") if f.is_file()} == files_before


async def test_refresh_does_not_resurrect_deleted_document(api, bos, monkeypatch):
    """刷新下载期间用户把文档删了：下载丢弃、不按 path 新建一行让它复活；单篇 404、全量算 skipped。"""
    from blade_hub.kb import bos_source as bs_mod

    c = api["c"]
    kb_id = (await c.post("/api/kb", json={"name": "k"}, headers=api["alice"])).json()["id"]
    bos["files"]["a.md"] = (b"v1", 1)
    doc = (await c.post(f"/api/kb/{kb_id}/documents/from-bos", json={"paths": ["a.md"]}, headers=api["alice"])).json()["documents"][0]
    await api["drain"]()
    bos["files"]["a.md"] = (b"v2-longer", 2)
    orig_download = bs_mod.BosFiles.download

    async def delete_then_download(self, client, path, **kw):
        api["store"].delete_document(doc["id"])
        return await orig_download(self, client, path, **kw)

    monkeypatch.setattr(bs_mod.BosFiles, "download", delete_then_download)
    r = await c.post(f"/api/kb/{kb_id}/documents/{doc['id']}/refresh", headers=api["alice"])
    assert r.status_code == 404
    assert (await c.get(f"/api/kb/{kb_id}/documents", headers=api["alice"])).json() == []
    await asyncio.sleep(0.05)
    assert not [f for f in Path(settings.kb_files_dir).rglob("*") if f.is_file()]
    # 全量刷新走同一条路
    bos["files"]["b.md"] = (b"b1", 1)
    doc_b = (await c.post(f"/api/kb/{kb_id}/documents/from-bos", json={"paths": ["b.md"]}, headers=api["alice"])).json()["documents"][0]
    await api["drain"]()
    bos["files"]["b.md"] = (b"b2-longer", 2)

    async def delete_b_then_download(self, client, path, **kw):
        api["store"].delete_document(doc_b["id"])
        return await orig_download(self, client, path, **kw)

    monkeypatch.setattr(bs_mod.BosFiles, "download", delete_b_then_download)
    r = (await c.post(f"/api/kb/{kb_id}/refresh", headers=api["alice"])).json()
    assert r["skipped"] == 1 and r["queued"] == 0
    assert (await c.get(f"/api/kb/{kb_id}/documents", headers=api["alice"])).json() == []


async def test_overlapping_refresh_does_not_overwrite_newer_copy(api, bos, monkeypatch):
    """两次刷新重叠：先开始、后完成的那次不能用旧字节盖掉新的（按刷新开始时的 mtime/size 条件更新）。"""
    from blade_hub.kb import bos_source as bs_mod

    c = api["c"]
    kb_id = (await c.post("/api/kb", json={"name": "k"}, headers=api["alice"])).json()["id"]
    bos["files"]["a.md"] = (b"v1", 1)
    doc = (await c.post(f"/api/kb/{kb_id}/documents/from-bos", json={"paths": ["a.md"]}, headers=api["alice"])).json()["documents"][0]
    await api["drain"]()
    bos["files"]["a.md"] = (b"v2-older", 2)
    orig_download = bs_mod.BosFiles.download

    async def newer_refresh_wins(self, client, path, **kw):
        # 这次（旧）刷新下载期间，另一次更新的刷新已经把 v3 写进去了
        api["store"].replace_document_source(
            doc["id"], expect={"source_path": "a.md", "mtime": 1, "size": 2}, title="a.md", mtime=3, size=9,
            local_path=str(Path(settings.kb_files_dir) / str(kb_id) / "v3_a.md"),
        )
        return await orig_download(self, client, path, **kw)

    monkeypatch.setattr(bs_mod.BosFiles, "download", newer_refresh_wins)
    r = (await c.post(f"/api/kb/{kb_id}/refresh", headers=api["alice"])).json()
    assert r["skipped"] == 1 and r["queued"] == 0
    d = (await c.get(f"/api/kb/{kb_id}/documents/{doc['id']}", headers=api["alice"])).json()
    assert d["mtime"] == 3 and d["size"] == 9  # 新的没被旧字节盖掉
    # 旧刷新看到的 404 也不能把新写进去的行打成 source_missing
    stale = {"source_path": "a.md", "mtime": 1, "size": 2}
    assert api["store"].mark_source_missing(doc["id"], expect=stale) is False
    assert (await c.get(f"/api/kb/{kb_id}/documents/{doc['id']}", headers=api["alice"])).json()["status"] == "pending"
    # 反过来：这次拉到的是更新的 v4，下载期间一次更旧的提交（v3 已在库里）——更新的仍然能写进去
    bos["files"]["a.md"] = (b"v4-newest!", 4)
    monkeypatch.setattr(bs_mod.BosFiles, "download", orig_download)
    r = (await c.post(f"/api/kb/{kb_id}/refresh", headers=api["alice"])).json()
    assert r["queued"] == 1
    d = (await c.get(f"/api/kb/{kb_id}/documents/{doc['id']}", headers=api["alice"])).json()
    assert d["mtime"] == 4 and d["size"] == 10


async def test_bos_import_long_basename(api, bos):
    """接近 255 字节的合法文件名也能落盘：本地名是 uuid + 后缀，原名只进 title/path。"""
    c = api["c"]
    kb_id = (await c.post("/api/kb", json={"name": "k"}, headers=api["alice"])).json()["id"]
    name = "长" * 80 + ".md"  # 80×3 字节 + 3 = 243 字节，加 uuid 前缀就超 255
    bos["files"][name] = (b"x", 1)
    r = await c.post(f"/api/kb/{kb_id}/documents/from-bos", json={"paths": [name]}, headers=api["alice"])
    assert r.status_code == 202 and not r.json()["errors"], r.text
    assert r.json()["documents"][0]["title"] == name
    up = await c.post(f"/api/kb/{kb_id}/upload", files=[("files", (name, b"y", "text/markdown"))], headers=api["alice"])
    assert up.status_code == 202


async def test_bos_path_whitespace_preserved(api, bos):
    """网盘里合法的文件名可以带首尾空格，服务端不能 strip 掉。"""
    c = api["c"]
    kb_id = (await c.post("/api/kb", json={"name": "k"}, headers=api["alice"])).json()["id"]
    bos["files"][" report.md"] = (b"x", 1)
    r = (await c.post(f"/api/kb/{kb_id}/documents/from-bos", json={"paths": ["/ report.md"]}, headers=api["alice"])).json()
    assert not r["errors"] and r["documents"][0]["source_path"] == " report.md"


def test_source_missing_beats_indexing_claim(tmp_path):
    """文档被 worker 认领后网盘里没了：source_missing 照写，worker 收尾的 CAS 失败、不会标 ready。"""
    s = KBStore(tmp_path / "kb.db")
    kb = s.create_collection(owner_user_id="u", name="k")
    src = s.get_or_create_source(kb["id"], "bos")
    doc_id, _ = s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="a.md", title="a.md", mtime=1, size=1,
                                  source_type="bos", source_path="a.md")
    snap = s.claim(doc_id)
    assert s.mark_source_missing(doc_id, expect={"source_path": "a.md", "mtime": 1, "size": 1}) is True
    assert s.replace_chunks(doc_id, kb["id"], [ChunkIn(0, "旧内容")], snapshot=snap) is False
    s.mark_ready(doc_id, "h")  # 只对 indexing 生效
    assert s.get_document(doc_id)["status"] == "source_missing"
    s.close()


async def test_bos_lock_entries_are_evicted(api, bos):
    """失败的导入不能把用户给的路径永久留在锁表里。"""
    c = api["c"]
    kb_id = (await c.post("/api/kb", json={"name": "k"}, headers=api["alice"])).json()["id"]
    await c.post(f"/api/kb/{kb_id}/documents/from-bos", json={"paths": ["nope-1.md", "nope-2.md"]}, headers=api["alice"])
    assert router_mod._bos_locks == {}


async def test_storage_quota_per_owner(api, monkeypatch):
    """配额按上传者名下所有库累计：普通用户 KB_USER_QUOTA_MB，管理员 KB_ADMIN_QUOTA_MB；0 不限。"""
    c = api["c"]
    monkeypatch.setattr(settings, "kb_user_quota_mb", 1)
    monkeypatch.setattr(settings, "kb_admin_quota_mb", 3)
    kb_a = (await c.post("/api/kb", json={"name": "a"}, headers=api["alice"])).json()["id"]
    kb_b = (await c.post("/api/kb", json={"name": "b"}, headers=api["alice"])).json()["id"]
    half = b"x" * (600 * 1024)
    assert (await c.post(f"/api/kb/{kb_a}/upload", files=[("files", ("1.txt", half, "text/plain"))], headers=api["alice"])).status_code == 202
    # 跨库累计：第二个库再传 600KB 就超 1MB
    r = await c.post(f"/api/kb/{kb_b}/upload", files=[("files", ("2.txt", half, "text/plain"))], headers=api["alice"])
    assert r.status_code == 413 and "配额" in r.json()["detail"] and "上限 1 MB" in r.json()["detail"]
    assert (await c.get(f"/api/kb/{kb_b}/documents", headers=api["alice"])).json() == []  # 没落任何一行
    # 管理员另一档：2MB 一次放行
    kb_adm = (await c.post("/api/kb", json={"name": "adm"}, headers=api["admin"])).json()["id"]
    r = await c.post(f"/api/kb/{kb_adm}/upload", files=[("files", ("big.txt", b"y" * (2 * 1024 * 1024), "text/plain"))], headers=api["admin"])
    assert r.status_code == 202, r.text
    # 0 = 不限
    monkeypatch.setattr(settings, "kb_user_quota_mb", 0)
    assert (await c.post(f"/api/kb/{kb_b}/upload", files=[("files", ("2.txt", half, "text/plain"))], headers=api["alice"])).status_code == 202


async def test_storage_quota_applies_to_bos_import(api, bos, monkeypatch):
    c = api["c"]
    monkeypatch.setattr(settings, "kb_user_quota_mb", 1)
    kb_id = (await c.post("/api/kb", json={"name": "k"}, headers=api["alice"])).json()["id"]
    bos["files"]["small.md"] = (b"a" * 100, 1)
    bos["files"]["big.md"] = (b"b" * (1024 * 1024 + 1), 1)
    r = await c.post(f"/api/kb/{kb_id}/documents/from-bos", json={"paths": ["big.md", "small.md"]}, headers=api["alice"])
    body = r.json()
    assert [d["path"] for d in body["documents"]] == ["small.md"]
    assert body["errors"][0]["path"] == "big.md" and "配额" in body["errors"][0]["error"]


def test_newer_schema_refuses_to_start(tmp_path):
    db = tmp_path / "kb.db"
    s = KBStore(db)
    s._set_meta("schema_version", "999")
    s._w.commit()
    s.close()
    with pytest.raises(RuntimeError, match="比本版本"):
        KBStore(db)
    assert db.exists()  # 没被删


async def test_quota_replacement_counts_only_delta(api, monkeypatch):
    """满配额时同名重传等大或更小的版本要能过：旧文件会被替换，只算差额。"""
    c = api["c"]
    monkeypatch.setattr(settings, "kb_user_quota_mb", 1)
    kb_id = (await c.post("/api/kb", json={"name": "k"}, headers=api["alice"])).json()["id"]
    big = b"x" * (1024 * 1024)
    assert (await c.post(f"/api/kb/{kb_id}/upload", files=[("files", ("a.txt", big, "text/plain"))], headers=api["alice"])).status_code == 202
    assert (await c.post(f"/api/kb/{kb_id}/upload", files=[("files", ("b.txt", b"y", "text/plain"))], headers=api["alice"])).status_code == 413
    assert (await c.post(f"/api/kb/{kb_id}/upload", files=[("files", ("a.txt", big[:-10], "text/plain"))], headers=api["alice"])).status_code == 202
    assert (await c.post(f"/api/kb/{kb_id}/upload", files=[("files", ("a.txt", big + b"z", "text/plain"))], headers=api["alice"])).status_code == 413


async def test_quota_duplicate_names_in_batch_count_once(api, monkeypatch):
    """批内重名只留最后一份：50 个同名小文件加一个大的，不能靠重复加回旧大小绕过配额。"""
    c = api["c"]
    monkeypatch.setattr(settings, "kb_user_quota_mb", 1)
    kb_id = (await c.post("/api/kb", json={"name": "k"}, headers=api["alice"])).json()["id"]
    assert (await c.post(f"/api/kb/{kb_id}/upload", files=[("files", ("a.txt", b"x" * (900 * 1024), "text/plain"))], headers=api["alice"])).status_code == 202
    files = [("files", ("a.txt", b"s", "text/plain"))] * 5 + [("files", ("a.txt", b"y" * (1024 * 1024 + 1), "text/plain"))]
    r = await c.post(f"/api/kb/{kb_id}/upload", files=files, headers=api["alice"])
    assert r.status_code == 413 and "已用 1 MB" in r.json()["detail"]  # 报的是未调整的用量


def test_user_dict_keeps_domain_terms_whole():
    words = dict_words("# 注释\n智能作战筹划\n\n智能作战筹划\n毛利率预警\nfoo\"bar\nBlade Hub")
    assert words == ("智能作战筹划", "毛利率预警")  # 带引号 / 空格的条目丢弃，不能进 MATCH
    assert tokenize("毛利率预警和智能作战筹划", words).split()[-2:] == ["毛利率预警", "智能作战筹划"]
    # 重叠的词各自命中，不被长词吃掉
    ov = dict_words("ProjectABC\nABC123")
    assert {"projectabc", "abc123"} <= set(tokenize("ProjectABC123", ov).split())
    assert "智能作战筹划" in tokenize("智能作战筹划系统上线", words).split()
    assert "智能作战筹划" not in tokenize("智能作战筹划系统上线").split()
    # 跨库查询串：整词和碎词都带上
    q = fts_query("智能作战筹划", words)
    assert '"智能作战筹划"' in q and '"作战"' in q


def test_chunk_fixed_mode_ignores_headings():
    text = "# 标题\n\n" + "内容。" * 300
    fixed = chunk_pages([(1, text)], mode="fixed", max_chars=300)
    assert len(fixed) >= 3 and all("heading" not in c.meta and c.meta["page"] == 1 for c in fixed)
    section = chunk_pages([(1, text)], max_chars=300)
    assert section[0].meta["heading"] == "标题"


def test_schema_v5_to_v6_migrates_in_place(tmp_path):
    """v5 → v6 只加列：库不重建、数据保留（52 这种已经在跑 v5 的环境靠它）。"""
    db = tmp_path / "kb.db"
    s = KBStore(db)
    kb = s.create_collection(owner_user_id="u", name="留着")
    _downgrade_to_v6(s)
    for col in ("auto_search", "agent_hint", "chunk_mode", "user_dict"):
        s._w.execute(f"ALTER TABLE kb_collections DROP COLUMN {col}")
    s._set_meta("schema_version", "5")
    s._w.commit()
    s.close()
    s2 = KBStore(db)
    row = s2.get_collection(kb["id"])
    assert row and row["name"] == "留着" and row["auto_search"] == 1 and row["chunk_mode"] == "section"
    assert row["engine"] == "local" and row["external_kb_id"] == ""
    assert s2._get_meta("schema_version") == str(SCHEMA_VERSION)
    s2.close()


def _mk_doc(s: KBStore, kb_id: int) -> int:
    src = s.get_or_create_source(kb_id)
    return s.upsert_document(kb_id=kb_id, source_id=src["id"], path="a.md", title="a.md", mtime=1, size=1)[0]


def _downgrade_to_v6(s: KBStore) -> None:
    for col in ("index_stage", "processed_pages", "total_pages"):
        s._w.execute(f"ALTER TABLE kb_documents DROP COLUMN {col}")
    for col in ("engine", "platform_id", "external_kb_id", "user_key", "retrieval_mode", "keyword_weight_percent", "semantic_rerank"):
        s._w.execute(f"ALTER TABLE kb_collections DROP COLUMN {col}")
    s._w.execute("ALTER TABLE kb_documents DROP COLUMN external_doc_id")
    s._w.execute("DROP TABLE kb_platforms")
    s._set_meta("schema_version", "6")


def test_schema_v6_to_v7_migrates_in_place(tmp_path):
    """v6 → v7：加引擎/平台列 + kb_platforms 表，老库和老文档原地变 local。"""
    db = tmp_path / "kb.db"
    s = KBStore(db)
    kb = s.create_collection(owner_user_id="u", name="老库")
    doc_id = _mk_doc(s, kb["id"])
    _downgrade_to_v6(s)
    s._w.commit()
    s.close()
    s2 = KBStore(db)
    assert s2._get_meta("schema_version") == str(SCHEMA_VERSION)
    assert s2.get_collection(kb["id"])["engine"] == "local"
    assert s2.get_document(doc_id)["external_doc_id"] == ""
    assert s2.list_platforms() == []
    s2.close()


def test_platform_crud_and_encrypted_config(tmp_path, monkeypatch):
    from blade_hub.config import settings
    from blade_hub.kb.platform_config import dump_config, load_config, masked_config, merge_config

    monkeypatch.setattr(settings, "pat_encryption_key", "eDm8N0mXjJ2y0Dj0fR8T1iM4c2m8w1q3Yf6Xx7GtVw0=")
    cfg = dump_config({"base_url": "http://wk:8080", "api_key": "sk-secret"})
    assert "sk-secret" not in cfg and '"enc:' in cfg
    assert load_config(cfg) == {"base_url": "http://wk:8080", "api_key": "sk-secret"}
    assert masked_config(cfg) == {"base_url": "http://wk:8080", "api_key": "***"}
    # PATCH 时 key 传 *** 表示保留原值
    assert load_config(merge_config(cfg, {"base_url": "http://wk2", "api_key": "***"})) == {"base_url": "http://wk2", "api_key": "sk-secret"}
    # 有库引用后身份字段冻结；同值 / 改非身份字段仍可
    with pytest.raises(ValueError):
        merge_config(cfg, {"api_key": "sk-new"}, frozen=True)
    with pytest.raises(ValueError):
        merge_config(cfg, {"base_url": "http://other"}, frozen=True)
    assert load_config(merge_config(cfg, {"base_url": "http://wk:8080", "timeout": 30}, frozen=True))["timeout"] == 30
    with pytest.raises(ValueError):  # 嵌套的 key 管不到，拒收
        dump_config({"headers": {"Authorization": "Bearer x"}})
    with pytest.raises(ValueError):  # 数字密钥没法加密，拒收
        dump_config({"api_key": 123456})
    # 非密钥字段的字面 enc: 前缀不能被当密文解
    assert load_config(dump_config({"label": "enc:custom", "api_key": ""})) == {"label": "enc:custom", "api_key": ""}

    s = KBStore(tmp_path / "kb.db")
    with pytest.raises(ValueError):
        s.create_platform(engine="weknora", name="  ", config_json=cfg, created_by="admin")
    p = s.create_platform(engine="weknora", name="公司WeKnora", config_json=cfg, created_by="admin")
    assert p["id"] and p["probe_ok"] == 0 and p["kb_count"] == 0
    assert s.update_platform(p["id"], probe_ok=True, probe_version="0.8.1")["probe_ok"] == 1
    assert s.update_platform(p["id"], only_if_unreferenced=True, probe_error="x")["probe_error"] == "x"
    assert s.update_platform(p["id"], name="  改名 ")["name"] == "改名"
    with pytest.raises(ValueError):
        s.update_platform(p["id"], name="   ")
    assert s.list_platforms()[0]["kb_count"] == 0
    with pytest.raises(sqlite3.IntegrityError):  # platform_id 是外键，不存在的平台插不进去
        s.create_collection(owner_user_id="u", name="孤儿", engine="weknora", platform_id=p["id"] + 99)
    kb = s.create_collection(owner_user_id="u", name="外部库", engine="weknora", platform_id=p["id"], external_kb_id="kb-remote-1")
    assert kb["engine"] == "weknora" and kb["platform_id"] == p["id"]
    assert s.list_platforms()[0]["kb_count"] == 1 and s.get_platform(p["id"])["kb_count"] == 1
    assert s.platform_kb_count(p["id"]) == 1
    assert s.update_platform(p["id"], only_if_unreferenced=True, probe_error="y") is None  # 有引用，不写
    assert s.get_platform(p["id"])["probe_error"] == "x"
    assert s.delete_platform(p["id"]) is False  # 有库引用，拒绝
    doc_id = _mk_doc(s, kb["id"])
    pending_snap = s.get_document(doc_id)
    assert s.set_external_doc_id("rd-x", snapshot=pending_snap) is False  # 还是 pending，不该写
    snap = s.claim(doc_id)
    assert s.list_external_indexing() == []  # 还没远端 id：worker 在传，不归巡检
    assert s.set_external_doc_id("rd-1", snapshot=snap, status="indexing", content_hash="h1") is True
    d = s.get_document(doc_id)
    assert d["external_doc_id"] == "rd-1" and d["status"] == "indexing" and d["content_hash"] == "h1"
    # 同名重传换内容：hash 清空 → 旧远端 id 不再归巡检；上传期间被换掉的回填 CAS 失败
    src = s.get_or_create_source(kb["id"])
    assert s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="a.md", title="a.md", mtime=2, size=2)[0] == doc_id
    assert s.get_document(doc_id)["content_hash"] == ""
    assert s.set_external_doc_id("rd-late", snapshot=snap, status="indexing", content_hash="h1") is False
    snap = s.claim(doc_id)
    # 同 mtime/size 的行被重新 claim（updated_at 变了）：旧快照也写不进去
    stale = dict(snap, updated_at="2000-01-01T00:00:00+00:00")
    assert s.set_external_doc_id("rd-stale", snapshot=stale, status="indexing", content_hash="hx") is False
    assert s.list_external_indexing() == []
    assert s.set_external_doc_id("rd-1", snapshot=snap, status="indexing", content_hash="h2") is True
    assert s.reset_stuck_indexing() == 0  # 已在平台侧的不算卡住
    assert [r["id"] for r in s.ready_external_docs([kb["id"]])] == []
    s.mark_ready(doc_id, "h2")
    assert [r["external_doc_id"] for r in s.ready_external_docs([kb["id"]])] == ["rd-1"]
    assert s.ready_external_docs([kb["id"]], path_prefix="zz") == []
    # 换内容后 hash 清空、旧 id 还在：重启要把它重排（worker 去删旧传新），巡检结果按 (id, hash) CAS
    s.claim(doc_id)
    s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="a.md", title="a.md", mtime=3, size=3)
    s.claim(doc_id)
    assert s.finish_external(doc_id, "ready", "", external_doc_id="rd-1", content_hash="h2") is False
    assert s.get_document(doc_id)["status"] == "indexing"
    assert s.reset_stuck_indexing() == 1 and s.get_document(doc_id)["status"] == "pending"
    snap = s.claim(doc_id)
    s.set_external_doc_id("rd-9", snapshot=snap, status="indexing", content_hash="h3")
    assert s.finish_external(doc_id, "ready", "", external_doc_id="rd-9", content_hash="h3") is True
    assert s.get_document(doc_id)["status"] == "ready"
    assert s.reset_for_reindex(doc_id, expect=dict(s.get_document(doc_id), mtime=-1)) is False  # 版本对不上
    assert s.reset_for_reindex(doc_id, expect=dict(s.get_document(doc_id), status="source_missing")) is False  # 状态变了
    assert s.reset_for_reindex(doc_id, expect=s.get_document(doc_id)) is True
    d = s.get_document(doc_id)
    assert d["external_doc_id"] == "" and d["status"] == "pending"
    snap = s.claim(doc_id)
    s.set_external_doc_id("rd-1", snapshot=snap, content_hash="h2")
    assert s.find_document_by_external_id(kb["id"], "rd-1")["id"] == doc_id
    s._w.execute("UPDATE kb_documents SET content_hash='' WHERE id=?", (doc_id,))  # 换内容后旧映射不作数
    assert s.find_document_by_external_id(kb["id"], "rd-1") is None
    s._w.execute("UPDATE kb_documents SET content_hash='h1' WHERE id=?", (doc_id,))
    assert [r["id"] for r in s.list_external_indexing()] == [doc_id]
    # 每个平台各取 limit 份：另一个平台积压再多也挤不掉这一份
    p2 = s.create_platform(engine="weknora", name="第二个", config_json=cfg, created_by="admin")
    kb2 = s.create_collection(owner_user_id="u", name="外部库2", engine="weknora", platform_id=p2["id"], external_kb_id="kb-remote-2")
    src2 = s.get_or_create_source(kb2["id"])
    for i in range(3):
        did = s.upsert_document(kb_id=kb2["id"], source_id=src2["id"], path=f"{i}.md", title="x", mtime=1, size=1)[0]
        s.set_external_doc_id(f"r2-{i}", snapshot=s.claim(did), status="indexing", content_hash="h")
    rows = s.list_external_indexing(limit=2)
    assert sorted(r["platform_id"] for r in rows) == sorted([p["id"], p2["id"], p2["id"]])
    s.delete_collection(kb2["id"])
    s.delete_platform(p2["id"])
    # 回滚预留：预留期间不许认领同一个远端 id；有引用时预留失败
    from blade_hub.kb.store import RemoteRollingBack

    assert s.reserve_remote_rollback(p["id"], "rk-rb") is True
    with pytest.raises(RemoteRollingBack):
        s.create_collection(owner_user_id="u", name="抢认领", engine="weknora", platform_id=p["id"], external_kb_id="rk-rb")
    s.release_remote_rollback(p["id"], "rk-rb")
    s.delete_collection(s.create_collection(owner_user_id="u", name="抢认领", engine="weknora", platform_id=p["id"], external_kb_id="rk-rb")["id"])
    assert s.reserve_remote_rollback(p["id"], kb["external_kb_id"]) is False  # 已被引用
    # 插行时平台快照对不上：拒绝
    from blade_hub.kb.store import PlatformChanged

    with pytest.raises(PlatformChanged):
        s.create_collection(owner_user_id="u", name="晚到", engine="weknora", platform_id=p["id"], external_kb_id="x", platform_snapshot=("{}", "1999"))
    cur = s.get_platform(p["id"])
    s.delete_collection(s.create_collection(owner_user_id="u", name="准时", engine="weknora", platform_id=p["id"], external_kb_id="x", platform_snapshot=(cur["config_json"], cur["created_at"]))["id"])
    s.delete_collection(kb["id"])
    assert s.delete_platform(p["id"], expect_created_at="1999") is False  # 不是读到的那一代
    assert s.delete_platform(p["id"], expect_created_at=s.get_platform(p["id"])["created_at"]) is True
    s.close()


async def test_kb_settings_roundtrip_and_reindex(api):
    """建库带设置；改切片方式 / 词典会把库里文档打回重建；auto_search=false 不进默认检索但 @ 能搜。"""
    c = api["c"]
    r = await c.post("/api/kb", json={"name": "k", "auto_search": False, "agent_hint": "问合同条款来这", "chunk_mode": "fixed", "user_dict": "智能作战筹划"}, headers=api["alice"])
    assert r.status_code == 201, r.text
    kb = r.json()
    assert kb["auto_search"] is False and kb["agent_hint"] == "问合同条款来这" and kb["chunk_mode"] == "fixed" and kb["user_dict"] == "智能作战筹划"
    kb_id = kb["id"]
    await c.post(f"/api/kb/{kb_id}/upload", files=[("files", ("a.md", "# 标题\n\n智能作战筹划系统的毛利率".encode(), "text/markdown"))], headers=api["alice"])
    await api["drain"]()
    # fixed 模式：切片没有 heading
    chunks = (await c.get(f"/api/kb/{kb_id}/documents/{(await c.get(f'/api/kb/{kb_id}/documents', headers=api['alice'])).json()[0]['id']}/chunks", headers=api["alice"])).json()
    assert chunks and "heading" not in chunks[0]["meta"]
    # 不进默认范围；列表里仍然有；显式 kb_ids 能搜
    assert (await c.post("/api/kb/search", json={"q": "智能作战筹划"}, headers=api["alice"])).json()["hits"] == []
    assert [k["id"] for k in (await c.get("/api/kb", headers=api["alice"])).json()] == [kb_id]
    assert (await c.post("/api/kb/search", json={"q": "智能作战筹划", "kb_ids": [kb_id]}, headers=api["alice"])).json()["hits"]
    # 打开 auto_search → 进默认范围
    assert (await c.patch(f"/api/kb/{kb_id}", json={"auto_search": True}, headers=api["alice"])).status_code == 200
    assert (await c.post("/api/kb/search", json={"q": "智能作战筹划"}, headers=api["alice"])).json()["hits"]
    # 改切片方式 → 文档回 pending，重建后有 heading
    r = await c.patch(f"/api/kb/{kb_id}", json={"chunk_mode": "section"}, headers=api["alice"])
    assert r.status_code == 200 and r.json()["chunk_mode"] == "section"
    st = (await c.get(f"/api/kb/{kb_id}/status", headers=api["alice"])).json()["documents"]
    assert st["pending"] == 1
    await api["drain"]()
    docs = (await c.get(f"/api/kb/{kb_id}/documents", headers=api["alice"])).json()
    chunks = (await c.get(f"/api/kb/{kb_id}/documents/{docs[0]['id']}/chunks", headers=api["alice"])).json()
    assert chunks[0]["meta"].get("heading") == "标题"
    # 只改描述不重建
    await c.patch(f"/api/kb/{kb_id}", json={"description": "x"}, headers=api["alice"])
    assert (await c.get(f"/api/kb/{kb_id}/status", headers=api["alice"])).json()["documents"]["pending"] == 0


def test_reindex_kb_requeues_indexing_documents(tmp_path):
    """改设置时正在索引的文档也要打回，否则 worker 按旧设置切完的结果会永久留下。"""
    s = KBStore(tmp_path / "kb.db")
    kb = s.create_collection(owner_user_id="u", name="k")
    src = s.add_source(kb["id"])
    f = tmp_path / "a.md"
    f.write_text("x")
    doc_id, _ = s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="a.md", title="a", mtime=1, size=1, local_path=str(f))
    snap = s.claim(doc_id)
    assert snap and snap["status"] == "indexing"
    assert s.reindex_kb(kb["id"]) == 1
    assert s.get_document(doc_id)["status"] == "pending"
    assert s.replace_chunks(doc_id, kb["id"], [ChunkIn(0, "旧结果")], snapshot=snap) is False  # CAS 丢弃旧结果
    assert f.exists()
    s.close()


async def test_user_dict_only_in_detail_not_list(api):
    c = api["c"]
    kb = (await c.post("/api/kb", json={"name": "k", "user_dict": "智能作战筹划"}, headers=api["alice"])).json()
    assert kb["user_dict"] == "智能作战筹划"
    assert (await c.get("/api/kb", headers=api["alice"])).json()[0]["user_dict"] is None
    assert (await c.get(f"/api/kb/{kb['id']}", headers=api["alice"])).json()["user_dict"] == "智能作战筹划"


async def test_from_bos_expands_folders(api, bos):
    c = api["c"]
    kb_id = (await c.post("/api/kb", json={"name": "k"}, headers=api["alice"])).json()["id"]
    bos["files"]["docs/a.md"] = (b"a", 1)
    bos["files"]["docs/sub/b.md"] = (b"b", 1)
    bos["files"]["docs/sub/pic.png"] = (b"p", 1)
    bos["files"]["other.md"] = (b"o", 1)
    bos["dirs"].update({"docs", "docs/sub"})
    r = await c.post(f"/api/kb/{kb_id}/documents/from-bos", json={"paths": ["docs", "other.md"]}, headers=api["alice"])
    assert r.status_code == 202, r.text
    body = r.json()
    assert sorted(d["source_path"] for d in body["documents"]) == ["docs/a.md", "docs/sub/b.md", "other.md"]
    assert body["errors"] == []  # 目录展开时不支持的 png 直接跳过，不算错


async def test_from_bos_caps_are_reported_not_silent(api, bos, monkeypatch):
    """文件 / 目录预算耗尽后，后面的选择项要进 errors，不能悄悄漏掉；显式选的文件也受同一上限。"""
    import blade_hub.kb.router as router_mod

    monkeypatch.setattr(router_mod, "_BOS_EXPAND_MAX_FILES", 2)
    monkeypatch.setattr(router_mod, "_BOS_EXPAND_MAX_DIRS", 1)
    c = api["c"]
    kb_id = (await c.post("/api/kb", json={"name": "k"}, headers=api["alice"])).json()["id"]
    for i in range(3):
        bos["files"][f"d/{i}.md"] = (b"x", 1)
    bos["files"]["e/x.md"] = (b"x", 1)
    bos["files"]["solo.md"] = (b"x", 1)
    bos["dirs"].update({"d", "e"})
    body = (await c.post(f"/api/kb/{kb_id}/documents/from-bos", json={"paths": ["d", "e", "solo.md"]}, headers=api["alice"])).json()
    assert len(body["documents"]) == 2
    # 先勾子目录再勾父目录：子树只列一遍，不重复吃目录预算
    monkeypatch.setattr(router_mod, "_BOS_EXPAND_MAX_FILES", 200)
    monkeypatch.setattr(router_mod, "_BOS_EXPAND_MAX_DIRS", 2)
    kb2 = (await c.post("/api/kb", json={"name": "k2"}, headers=api["alice"])).json()["id"]
    body2 = (await c.post(f"/api/kb/{kb2}/documents/from-bos", json={"paths": ["d", "e", "d"]}, headers=api["alice"])).json()
    assert len(body2["documents"]) == 4 and body2["errors"] == []
    errs = {e["path"] for e in body["errors"]}
    assert errs == {"d", "e", "solo.md"}  # d 没导完、e 和 solo.md 没处理，全都有说明


# ------------------------------------------------------------------ engines
async def test_local_engine_is_registered_and_maps_hits(tmp_path):
    from blade_hub.kb.engines import engine_names, get_engine

    assert "local" in engine_names()
    store = pipeline.configure_store(str(tmp_path / "kb.db"))
    eng = get_engine("local")
    kb = store.create_collection(owner_user_id="u", name="k")
    src = store.add_source(kb["id"])
    f = tmp_path / "a.md"
    f.write_text("# 标题\n\n毛利率下降")
    doc_id, _ = store.upsert_document(kb_id=kb["id"], source_id=src["id"], path="a.md", title="a.md", mtime=1, size=1, local_path=str(f))
    snap = store.claim(doc_id)
    r = await eng.ingest({"store": store}, kb, snap, f.read_bytes())
    assert r.status == "ready" and r.written and r.chunks == 1
    store.mark_ready(doc_id, "h")
    hits = await eng.search({"store": store}, [str(kb["id"])], "毛利率", 5)
    assert hits and hits[0].external_doc_id == str(doc_id) and hits[0].heading == "标题" and hits[0].title == "a.md"
    assert hits[0].chunk_id.isdigit()
    assert await eng.search({"store": store}, [str(kb["id"])], "毛利率", 5, external_doc_ids=["999"]) == []
    # 不支持的文件 → failed，不抛
    store.set_document_status(doc_id, "pending")
    snap2 = dict(store.claim(doc_id), path="x.bin")
    r2 = await eng.ingest({"store": store}, kb, snap2, b"\x00\x01")
    assert r2.status == "failed" and "不支持" in r2.error


def test_get_engine_unknown():
    from blade_hub.kb.engines import get_engine

    with pytest.raises(KeyError):
        get_engine("nope")


# ------------------------------------------------------------------ platforms（管理员登记 + 探测）
class _FakeEngine:
    """假外部引擎：记录调用，探测能走完全链路；fail_at 让某一步炸，验证临时库一定被删。"""

    name = "fake"

    def __init__(self):
        from blade_hub.kb.engines import Capabilities

        self.caps = Capabilities(min_version="1.0.0", doc_filter=True)
        self.calls: list[str] = []
        self.fail_at: str | None = None
        self.kbs: set[str] = set()

    def _step(self, name):
        self.calls.append(name)
        if self.fail_at == name:
            raise RuntimeError(f"boom@{name}")

    async def probe(self, cfg):
        from blade_hub.kb.engines import ProbeResult

        self._step("probe")
        assert cfg["api_key"] == "sk-1"  # 必须拿到解密后的 key
        return ProbeResult(ok=True, version="1.2.0", detail={"embedding": "bge-m3"})

    async def create_kb(self, cfg, name, description):
        self._step("create_kb")
        self.names = getattr(self, "names", {})
        rid = f"rk-{len(self.names) + 1}"
        self.kbs.add(rid)
        self.names[name] = rid
        return rid

    async def find_kb(self, cfg, name):
        self._step("find_kb")
        return getattr(self, "names", {}).get(name)

    async def delete_kb(self, cfg, ext):
        self.calls.append("delete_kb")
        self.kbs.discard(ext)
        self.names = {k: v for k, v in getattr(self, "names", {}).items() if v != ext}

    async def ingest(self, cfg, kb, doc, data):
        from blade_hub.kb.engines import IngestResult

        self._step("ingest")
        assert kb["external_kb_id"] in self.kbs
        self.text = data.decode()
        return IngestResult(status="indexing", external_doc_id="rd-1")

    async def doc_status(self, cfg, ext_kb, ext_doc):
        from blade_hub.kb.engines import DocStatus

        self._step("doc_status")
        return DocStatus(status="ready")

    async def delete_doc(self, cfg, ext_kb, ext_doc):
        pass

    async def search(self, cfg, ids, query, top_k, external_doc_ids=None):
        from blade_hub.kb.engines import EngineHit

        self._step("search")
        return [EngineHit(external_kb_id=ids[0], external_doc_id="rd-1", chunk_id="fake:rd-1:0", text=self.text)]


@pytest.fixture
def fake_engine(monkeypatch):
    from blade_hub.kb import engines

    eng = _FakeEngine()
    monkeypatch.setitem(engines._REGISTRY, "fake", eng)
    _real_sleep = asyncio.sleep

    async def _fast_sleep(*_):
        await _real_sleep(0)

    monkeypatch.setattr("blade_hub.kb.engines.probe.asyncio.sleep", _fast_sleep)
    from blade_hub.config import settings

    monkeypatch.setattr(settings, "pat_encryption_key", "eDm8N0mXjJ2y0Dj0fR8T1iM4c2m8w1q3Yf6Xx7GtVw0=")
    return eng


async def test_admin_platform_crud_probe_and_freeze(api, fake_engine):
    c = api["c"]
    cfg = {"engine": "fake", "name": "公司WK", "config": {"base_url": "http://wk:8080", "api_key": "sk-1"}}
    assert (await c.post("/api/kb/admin/platforms", json=cfg, headers=api["bob"])).status_code == 403
    assert (await c.post("/api/kb/admin/platforms", json={**cfg, "engine": "local"}, headers=api["admin"])).status_code == 400
    assert (await c.post("/api/kb/admin/platforms", json={**cfg, "engine": "nope"}, headers=api["admin"])).status_code == 400
    assert (await c.post("/api/kb/admin/platforms", json={**cfg, "config": {"base_url": "ftp://x"}}, headers=api["admin"])).status_code == 400
    assert (await c.post("/api/kb/admin/platforms", json={**cfg, "config": {"base_url": "http://x", "headers": {"a": 1}}}, headers=api["admin"])).status_code == 400
    r = await c.post("/api/kb/admin/platforms", json=cfg, headers=api["admin"])
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["config"] == {"base_url": "http://wk:8080", "api_key": "***"} and p["probe_ok"] is False
    assert (await c.post("/api/kb/admin/platforms", json=cfg, headers=api["admin"])).status_code == 409  # 同名
    assert "fake" in [e["name"] for e in (await c.get("/api/kb/engines", headers=api["admin"])).json()]
    # 没探测通过前，普通用户列表看不到
    assert (await c.get("/api/kb/platforms", headers=api["bob"])).json() == []

    r = await c.post(f"/api/kb/admin/platforms/{p['id']}/probe", headers=api["admin"])
    assert r.status_code == 200, r.text
    assert r.json()["probe_ok"] is True, r.json()["probe_error"]
    assert r.json()["probe_version"] == "1.2.0"
    assert r.json()["config"]["probe_embedding"] == "bge-m3"
    assert fake_engine.calls == ["probe", "create_kb", "ingest", "doc_status", "search", "delete_kb"]
    assert fake_engine.kbs == set()
    assert (await c.get("/api/kb/platforms", headers=api["bob"])).json() == [{"id": p["id"], "engine": "fake", "name": "公司WK"}]
    # 管理员列表带脱敏配置，不带明文 key
    assert "sk-1" not in (await c.get("/api/kb/admin/platforms", headers=api["admin"])).text

    # 探测中途炸：临时库照样删，probe_ok 变 false
    fake_engine.calls.clear()
    fake_engine.fail_at = "search"
    r = await c.post(f"/api/kb/admin/platforms/{p['id']}/probe", headers=api["admin"])
    assert r.json()["probe_ok"] is False and "boom@search" in r.json()["probe_error"]
    assert fake_engine.calls[-1] == "delete_kb" and fake_engine.kbs == set()
    # 某一步挂住：总预算到了返回超时，临时库照样删
    orig_search = fake_engine.search

    async def hang(*a, **k):
        await asyncio.Event().wait()  # 永不返回（fixture 把 probe 里的 sleep 打成了 0，不能用 sleep 装挂）

    fake_engine.search = hang
    fake_engine.calls.clear()
    from blade_hub.kb.engines.probe import run_probe

    r0 = await run_probe(fake_engine, {"api_key": "sk-1"}, timeout=0.05, budget=0.3)
    assert not r0.ok and "无响应" in r0.error and fake_engine.calls[-1] == "delete_kb" and fake_engine.kbs == set()
    fake_engine.search = orig_search
    # create_kb 建成了但响应丢了（被取消）：清理按名反查到并删掉
    orig_create = fake_engine.create_kb

    async def create_then_hang(cfg, name, desc):
        await orig_create(cfg, name, desc)
        await asyncio.Event().wait()

    fake_engine.create_kb = create_then_hang
    fake_engine.calls.clear()
    r0 = await run_probe(fake_engine, {"api_key": "sk-1"}, timeout=0.05, budget=0.3)
    assert not r0.ok and fake_engine.calls[-2:] == ["find_kb", "delete_kb"] and fake_engine.kbs == set()
    fake_engine.create_kb = orig_create

    # 删临时库失败：走完了也不算通过
    orig_delete = fake_engine.delete_kb

    async def no_delete(cfg, ext):
        raise RuntimeError("no delete perm")

    fake_engine.fail_at = None
    fake_engine.delete_kb = no_delete
    r = await c.post(f"/api/kb/admin/platforms/{p['id']}/probe", headers=api["admin"])
    assert r.json()["probe_ok"] is False and "no delete perm" in r.json()["probe_error"]
    fake_engine.delete_kb = orig_delete
    r = await c.post(f"/api/kb/admin/platforms/{p['id']}/probe", headers=api["admin"])
    assert r.json()["probe_ok"] is True, r.json()["probe_error"]

    # PATCH：只传 *** / 同值不算改配置，探测结果保留
    r = await c.patch(f"/api/kb/admin/platforms/{p['id']}", json={"config": {"base_url": "http://wk:8080", "api_key": "***"}}, headers=api["admin"])
    assert r.status_code == 200 and r.json()["probe_ok"] is True
    # PATCH：key 传 *** 保留；改 base_url 后探测结果作废
    r = await c.patch(f"/api/kb/admin/platforms/{p['id']}", json={"name": "WK2", "config": {"base_url": "http://wk2", "api_key": "***"}}, headers=api["admin"])
    assert r.status_code == 200 and r.json()["name"] == "WK2" and r.json()["probe_ok"] is False
    assert r.json()["config"]["base_url"] == "http://wk2" and r.json()["config"]["api_key"] == "***"
    from blade_hub.kb.pipeline import get_store
    from blade_hub.kb.platform_config import load_config

    store = get_store()

    assert load_config(store.get_platform(p["id"])["config_json"])["api_key"] == "sk-1"

    # 有库引用后：身份字段冻结、不能删
    store.create_collection(owner_user_id="u", name="ext", engine="fake", platform_id=p["id"], external_kb_id="rk-9")
    r = await c.patch(f"/api/kb/admin/platforms/{p['id']}", json={"config": {"api_key": "sk-2"}}, headers=api["admin"])
    assert r.status_code == 409
    assert (await c.patch(f"/api/kb/admin/platforms/{p['id']}", json={"name": "WK3"}, headers=api["admin"])).status_code == 200
    assert (await c.delete(f"/api/kb/admin/platforms/{p['id']}", headers=api["admin"])).status_code == 409
    assert (await c.get("/api/kb/admin/platforms", headers=api["admin"])).json()[0]["kb_count"] == 1
    assert (await c.delete("/api/kb/admin/platforms/999", headers=api["admin"])).status_code == 404
    # 探测期间配置被改：结果不落库
    stale = store.get_platform(p["id"])["config_json"]
    store.update_platform(p["id"], config_json=stale.replace("http://wk2", "http://wk3"), probe_ok=False)
    assert store.update_platform(p["id"], only_if_config=stale, probe_ok=True) is None
    assert store.get_platform(p["id"])["probe_ok"] == 0
    cur = store.get_platform(p["id"])
    assert store.update_platform(p["id"], only_if_config=cur["config_json"], only_if_created_at="1999", probe_ok=True) is None
    assert store.update_platform(p["id"], only_if_config=cur["config_json"], only_if_created_at=cur["created_at"], probe_ok=True)["probe_ok"] == 1


class _FakeStore(_FakeEngine):
    """带状态的假引擎：文档先 indexing，被问过一次状态才 ready；检索命中所有已 ready 的文档。"""

    def __init__(self):
        super().__init__()
        self.docs: dict[str, dict] = {}  # ext_id → {"kb", "text", "polls"}
        self.seq = 0
        self.dup_of: str | None = None

    async def ingest(self, cfg, kb, doc, data):
        from blade_hub.kb.engines import IngestResult

        self._step("ingest")
        if self.dup_of:
            return IngestResult(status="indexing", external_doc_id=self.dup_of, error="duplicate")
        self.seq += 1
        ext = f"rd-{self.seq}"
        self.docs[ext] = {"kb": kb["external_kb_id"], "text": data.decode(), "polls": 0}
        return IngestResult(status="indexing", external_doc_id=ext)

    async def doc_status(self, cfg, ext_kb, ext_doc):
        from blade_hub.kb.engines import DocStatus

        self._step("doc_status")
        d = self.docs.get(ext_doc)
        if d is None:
            return DocStatus(status="failed", error="gone")
        d["polls"] += 1
        return DocStatus(status="ready" if d["polls"] >= 1 else "indexing")

    async def delete_doc(self, cfg, ext_kb, ext_doc):
        self.calls.append("delete_doc")
        self.docs.pop(ext_doc, None)

    async def delete_kb(self, cfg, ext):
        await super().delete_kb(cfg, ext)
        self.docs = {k: v for k, v in self.docs.items() if v["kb"] != ext}
        self.seq = 0

    async def search(self, cfg, ids, query, top_k, external_doc_ids=None):
        from blade_hub.kb.engines import EngineHit

        self._step("search")
        self.last_filter = external_doc_ids
        return [
            EngineHit(external_kb_id=d["kb"], external_doc_id=ext, chunk_id=f"fake:{ext}:0", text=d["text"], raw_score=0.01)
            for ext, d in self.docs.items() if d["kb"] in ids and query in d["text"]
        ]


@pytest.fixture
def fake_platform(api, fake_engine, monkeypatch):
    """登记 + 探测通过一个 fake 平台，换成带状态的假引擎。"""
    from blade_hub.kb import engines

    eng = _FakeStore()
    monkeypatch.setitem(engines._REGISTRY, "fake", eng)
    monkeypatch.setattr(settings, "kb_external_sweep_interval", 0.05)
    return eng


async def test_external_kb_end_to_end(api, fake_platform):
    c, eng = api["c"], fake_platform
    r = await c.post("/api/kb/admin/platforms", json={"engine": "fake", "name": "WK", "config": {"base_url": "http://wk", "api_key": "sk-1"}}, headers=api["admin"])
    pid = r.json()["id"]
    # 没探测通过不能选
    assert (await c.post("/api/kb", json={"name": "ext", "platform_id": pid}, headers=api["alice"])).status_code == 400
    assert (await c.post(f"/api/kb/admin/platforms/{pid}/probe", headers=api["admin"])).json()["probe_ok"] is True
    assert (await c.get("/api/kb/platforms", headers=api["alice"])).json()[0]["id"] == pid

    r = await c.post("/api/kb", json={"name": "ext", "platform_id": pid}, headers=api["alice"])
    assert r.status_code == 201, r.text
    kb = r.json()
    assert kb["engine"] == "fake" and kb["platform_id"] == pid and kb["platform_name"] == "WK"
    assert "external_kb_id" not in kb and "user_key" not in kb
    assert len(eng.kbs) == 1  # 探测的临时库已删，只剩这个库的
    # 同名：不会去远端再建一个
    eng.calls.clear()
    assert (await c.post("/api/kb", json={"name": "ext", "platform_id": pid}, headers=api["alice"])).status_code == 409
    assert "create_kb" not in eng.calls
    # 上次建远端成功但响应丢了（bh 没插行）：重试按名反查认领，不再 create_kb
    eng.calls.clear()
    eng.names["blade-kb-" + api["alice_id"] + "-lost"] = "rk-lost"
    eng.kbs.add("rk-lost")
    r = await c.post("/api/kb", json={"name": "lost", "platform_id": pid}, headers=api["alice"])
    assert r.status_code == 201 and eng.calls == ["find_kb"]
    lost_id = r.json()["id"]
    # 反查到的远端库已被本地库引用（rk-lost 现在归 lost）：另建一个同远端名的库不能共用，得重新 create_kb
    eng.calls.clear()
    eng.names["blade-kb-" + api["alice_id"] + "-lost2"] = "rk-lost"
    r2 = await c.post("/api/kb", json={"name": "lost2", "platform_id": pid}, headers=api["alice"])
    assert r2.status_code == 201 and eng.calls == ["find_kb", "create_kb"]
    # 同名 UNIQUE 冲突时只回滚本次新建的远端库；认领来的不删
    eng.calls.clear()
    assert (await c.post("/api/kb", json={"name": "lost", "platform_id": pid}, headers=api["alice"])).status_code == 409
    assert "delete_kb" not in eng.calls
    # 并发同名：我新建的远端库被对方按名反查认领并先插了行 → 我插行失败时不能删它
    orig_create_kb = eng.create_kb

    async def create_and_let_other_adopt(cfg, name, desc):
        rid = await orig_create_kb(cfg, name, desc)
        api["store"].create_collection(owner_user_id=api["alice_id"], name="race", engine="fake", platform_id=pid, external_kb_id=rid)
        return rid

    eng.create_kb = create_and_let_other_adopt
    eng.calls.clear()
    assert (await c.post("/api/kb", json={"name": "race", "platform_id": pid}, headers=api["alice"])).status_code == 409
    assert "delete_kb" not in eng.calls
    eng.create_kb = orig_create_kb
    race_id = [k["id"] for k in api["store"].list_collections(api["alice_id"], scope="mine") if k["name"] == "race"][0]
    assert (await c.delete(f"/api/kb/{race_id}", headers=api["alice"])).status_code == 204
    for i in (lost_id, r2.json()["id"]):
        assert (await c.delete(f"/api/kb/{i}", headers=api["alice"])).status_code == 204
    assert (await c.get(f"/api/kb/{kb['id']}", headers=api["alice"])).json()["platform_name"] == "WK"

    # 外部库不进市场（建库时承诺其他用户不可见）；就算之前混进了待审，审核也拒绝并退回私有
    assert (await c.post(f"/api/kb/{kb['id']}/publish", headers=api["alice"])).status_code == 409
    store = api["store"]
    store.set_visibility(kb["id"], "pending", only_from=("private",), reject_reason="")
    assert (await c.post(f"/api/kb/admin/{kb['id']}/approve", headers=api["admin"])).status_code == 409
    assert store.get_collection(kb["id"])["visibility"] == "private"

    # 上传：worker 传到平台后置 indexing，巡检问到 ready
    r = await c.post(f"/api/kb/{kb['id']}/upload", files=[("files", ("a.md", "毛利率为什么下降".encode(), "text/markdown"))], headers=api["alice"])
    assert r.status_code == 202, r.text
    doc = r.json()[0]
    await api["drain"]()
    d = (await c.get(f"/api/kb/{kb['id']}/documents/{doc['id']}", headers=api["alice"])).json()
    assert d["status"] == "ready", d
    assert eng.docs["rd-1"]["text"] == "毛利率为什么下降"
    # 扩展名按引擎能力表（fake 没声明 → 退回本地那套）；外部库没有「无扩展名按纯文本」的兜底
    assert (await c.post(f"/api/kb/{kb['id']}/upload", files=[("files", ("x.exe", b"1", "application/octet-stream"))], headers=api["alice"])).status_code == 415
    assert (await c.post(f"/api/kb/{kb['id']}/upload", files=[("files", ("README", b"plain", "text/plain"))], headers=api["alice"])).status_code == 415

    # 检索：外部命中映射回 bh 的 doc，chunk_id 是字符串；只搜 ready 的（白名单下推）
    r = await c.post(f"/api/kb/{kb['id']}/search", json={"q": "毛利率"}, headers=api["alice"])
    hits = r.json()["hits"]
    assert len(hits) == 1 and hits[0]["doc_id"] == doc["id"] and hits[0]["chunk_id"] == "fake:rd-1:0" and hits[0]["meta"]["engine"] == "fake"
    assert eng.last_filter == ["rd-1"]
    # 混合检索：本地库 + 外部库按名次交错
    r = await c.post("/api/kb", json={"name": "loc"}, headers=api["alice"])
    loc = r.json()
    await c.post(f"/api/kb/{loc['id']}/upload", files=[("files", ("b.md", "# 本地\n\n本地库的毛利率".encode(), "text/markdown"))], headers=api["alice"])
    await api["drain"]()
    r = await c.post("/api/kb/search", json={"q": "毛利率"}, headers=api["alice"])
    assert sorted(h["kb_id"] for h in r.json()["hits"]) == sorted([kb["id"], loc["id"]])
    # 平台挂了：外部这一路返回空，本地照常
    eng.fail_at = "search"
    r = await c.post("/api/kb/search", json={"q": "毛利率"}, headers=api["alice"])
    assert [h["kb_id"] for h in r.json()["hits"]] == [loc["id"]]
    eng.fail_at = None

    # 全量重建 / 改切片设置只重排本地库的文档，外部库的不动（远端切片和本地规则无关）
    eng.calls.clear()
    assert (await c.post("/api/kb/admin/reindex-all", headers=api["admin"])).json()["queued"] == 1
    await api["drain"]()
    assert "ingest" not in eng.calls and "delete_doc" not in eng.calls
    assert (await c.get(f"/api/kb/{kb['id']}/documents/{doc['id']}", headers=api["alice"])).json()["status"] == "ready"
    assert (await c.patch(f"/api/kb/{kb['id']}", json={"chunk_mode": "fixed"}, headers=api["alice"])).status_code == 200
    assert (await c.get(f"/api/kb/{kb['id']}/documents/{doc['id']}", headers=api["alice"])).json()["status"] == "ready"

    # 平台解析失败（如密钥解不开）：外部这一路返回空，本地照常，不 500
    from blade_hub.kb import external as _ext

    def bad_resolve(store, kb):
        raise RuntimeError("key rotated")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(_ext, "resolve", bad_resolve)
        r = await c.post("/api/kb/search", json={"q": "毛利率"}, headers=api["alice"])
    assert r.status_code == 200 and [h["kb_id"] for h in r.json()["hits"]] == [loc["id"]]

    # 去重：平台说「已有 rd-1」→ 另一行判 failed，不让两行指向同一个远端文档
    eng.dup_of = "rd-1"
    r = await c.post(f"/api/kb/{kb['id']}/upload", files=[("files", ("copy.md", "毛利率为什么下降".encode(), "text/markdown"))], headers=api["alice"])
    await api["drain"]()
    d2 = (await c.get(f"/api/kb/{kb['id']}/documents/{r.json()[0]['id']}", headers=api["alice"])).json()
    assert d2["status"] == "failed" and "a.md" in d2["error"]
    eng.dup_of = None

    # 同名重传换了内容：旧远端 id 作废（删旧传新），不会拿旧 id 去等
    eng.calls.clear()
    r = await c.post(f"/api/kb/{kb['id']}/upload", files=[("files", ("a.md", "毛利率换了内容".encode(), "text/markdown"))], headers=api["alice"])
    assert r.status_code == 202 and r.json()[0]["id"] == doc["id"]
    await api["drain"]()
    d = (await c.get(f"/api/kb/{kb['id']}/documents/{doc['id']}", headers=api["alice"])).json()
    assert d["status"] == "ready" and eng.calls[:2] == ["delete_doc", "ingest"]
    assert "rd-1" not in eng.docs and eng.docs["rd-2"]["text"] == "毛利率换了内容"
    # 再传一遍同样内容：mtime/size 没变 → 不重排（原有幂等）；即使排了也因 hash 相同不重传
    eng.calls.clear()
    store = api["store"]
    store.set_document_status(doc["id"], "pending")
    await api["drain"]()
    assert "ingest" not in eng.calls and store.get_document(doc["id"])["external_doc_id"] == "rd-2"

    # 重建索引：删远端 + 清 id + 重传
    eng.calls.clear()
    assert (await c.post(f"/api/kb/{kb['id']}/documents/{doc['id']}/reindex", headers=api["alice"])).status_code == 202
    await api["drain"]()
    d = (await c.get(f"/api/kb/{kb['id']}/documents/{doc['id']}", headers=api["alice"])).json()
    assert d["status"] == "ready" and eng.calls[0] == "delete_doc" and "rd-2" not in eng.docs and "rd-3" in eng.docs

    # 平台侧还在解析（行 indexing 但已有远端 id）时删文档：源文件不能留成孤儿，网盘刷新也不该被「正在索引」挡住
    r = await c.post(f"/api/kb/{kb['id']}/upload", files=[("files", ("polling.md", "毛利率 polling".encode(), "text/markdown"))], headers=api["alice"])
    pdoc = r.json()[0]["id"]
    store.set_external_doc_id("rd-polling", snapshot=store.claim(pdoc), status="indexing", content_hash="hp")
    ppath = store.get_document(pdoc)["local_path"]
    assert Path(ppath).exists()
    assert (await c.delete(f"/api/kb/{kb['id']}/documents/{pdoc}", headers=api["alice"])).status_code == 204
    assert not Path(ppath).exists()
    # 平台侧解析中被同名重传：旧源文件也不能留成孤儿
    r = await c.post(f"/api/kb/{kb['id']}/upload", files=[("files", ("polling2.md", "毛利率 v1".encode(), "text/markdown"))], headers=api["alice"])
    pdoc = r.json()[0]["id"]
    store.set_external_doc_id("rd-polling2", snapshot=store.claim(pdoc), status="indexing", content_hash="hp2")
    old_path = store.get_document(pdoc)["local_path"]
    r = await c.post(f"/api/kb/{kb['id']}/upload", files=[("files", ("polling2.md", "毛利率 v2 换了".encode(), "text/markdown"))], headers=api["alice"])
    assert r.json()[0]["id"] == pdoc and not Path(old_path).exists()
    await api["drain"]()
    assert (await c.delete(f"/api/kb/{kb['id']}/documents/{pdoc}", headers=api["alice"])).status_code == 204

    # 删文档：先删远端；删远端期间行被换成新远端 id → 不删行，409
    orig_delete_doc = eng.delete_doc

    async def swap_then_delete(cfg, ext_kb, ext_doc):
        await orig_delete_doc(cfg, ext_kb, ext_doc)
        # 模拟同名重传抢在删行之前换了内容（mtime/size 变、远端 id 还是旧的）
        store._w.execute("UPDATE kb_documents SET mtime=mtime+1, content_hash='' WHERE id=?", (doc["id"],))

    eng.delete_doc = swap_then_delete
    assert (await c.delete(f"/api/kb/{kb['id']}/documents/{doc['id']}", headers=api["alice"])).status_code == 409
    eng.delete_doc = orig_delete_doc
    assert store.get_document(doc["id"])["external_doc_id"] == "rd-3"
    assert (await c.delete(f"/api/kb/{kb['id']}/documents/{doc['id']}", headers=api["alice"])).status_code == 204
    assert "rd-3" not in eng.docs
    orig = eng.delete_kb

    async def boom(cfg, ext):
        raise RuntimeError("platform down")

    eng.delete_kb = boom
    r = await c.delete(f"/api/kb/{kb['id']}", headers=api["alice"])
    assert r.status_code == 502 and "platform down" in r.text
    assert (await c.get(f"/api/kb/{kb['id']}", headers=api["alice"])).status_code == 200
    eng.delete_kb = orig
    assert (await c.delete(f"/api/kb/{kb['id']}", headers=api["alice"])).status_code == 204
    assert eng.kbs == set()
    # 平台现在没引用了，可以删
    assert (await c.delete(f"/api/kb/admin/platforms/{pid}", headers=api["admin"])).status_code == 204


async def test_external_sweep_timeout_and_restart(api, fake_platform, monkeypatch):
    """平台侧一直不 ready：超过 KB_EXTERNAL_INDEX_TIMEOUT 标 failed；重启不会把已上传的打回 pending。"""
    from blade_hub.kb.pipeline import get_indexer, get_store

    c, eng = api["c"], fake_platform
    r = await c.post("/api/kb/admin/platforms", json={"engine": "fake", "name": "WK", "config": {"base_url": "http://wk", "api_key": "sk-1"}}, headers=api["admin"])
    pid = r.json()["id"]
    await c.post(f"/api/kb/admin/platforms/{pid}/probe", headers=api["admin"])
    kb = (await c.post("/api/kb", json={"name": "ext", "platform_id": pid}, headers=api["alice"])).json()

    async def never_ready(cfg, ext_kb, ext_doc):
        from blade_hub.kb.engines import DocStatus

        return DocStatus(status="indexing")

    eng.doc_status = never_ready
    r = await c.post(f"/api/kb/{kb['id']}/upload", files=[("files", ("a.md", b"x", "text/markdown"))], headers=api["alice"])
    doc_id = r.json()[0]["id"]
    store = get_store()
    idx = get_indexer()
    await idx.process(store.next_pending())
    d = store.get_document(doc_id)
    assert d["status"] == "indexing" and d["external_doc_id"] == "rd-1"
    assert await idx.sweep_external() == 0 and store.get_document(doc_id)["status"] == "indexing"
    assert store.reset_stuck_indexing() == 0  # 已在平台侧，重启不重排
    # 重启后 worker 再取到它（reindex-all 之类打回 pending）也不会重传
    store.set_document_status(doc_id, "pending")
    eng.calls.clear()
    await idx.process(store.next_pending())
    assert "ingest" not in eng.calls and store.get_document(doc_id)["external_doc_id"] == "rd-1"
    monkeypatch.setattr(settings, "kb_external_index_timeout", -1)
    # 超时也走 (远端 id, hash) CAS：先把行换成新内容（hash 清空）再巡检，不该被标失败
    src = store.get_or_create_source(kb["id"])
    lp = store.get_document(doc_id)["local_path"]
    store.upsert_document(kb_id=kb["id"], source_id=src["id"], path="a.md", title="a.md", mtime=9, size=9, local_path=lp)
    store.claim(doc_id)
    assert await idx.sweep_external() == 0 and store.get_document(doc_id)["status"] == "indexing"
    store.reset_stuck_indexing()
    await idx.process(store.next_pending())  # 重传后 (id, hash) 成对
    assert await idx.sweep_external() == 1
    assert store.get_document(doc_id)["status"] == "failed"
