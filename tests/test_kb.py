"""知识库子系统：store 单元 + /api/kb 端到端（mock auth、fake embedding、同步驱动索引）。"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import sqlite3
from pathlib import Path

import httpx
import pytest
from fastapi import HTTPException
from httpx import ASGITransport

from blade_hub.config import settings
from blade_hub.kb import embedding as emb_mod
from blade_hub.kb import pipeline
from blade_hub.kb.chunk import chunk_pages
from blade_hub.kb import parse as parse_mod
from blade_hub.kb.parse import UnsupportedFile, parse_bytes
from blade_hub.kb import router as router_mod
from blade_hub.kb.router import _read_bounded
from blade_hub.kb.store import ChunkIn, KBStore, fts_query, tokenize
from tests.auth_helpers import install_mock_auth


class HashEmbedder:
    """确定性 8 维假向量：同词相近。够验证向量路径通不通。"""

    name = "hash-8"

    async def embed(self, texts):
        out = []
        for t in texts:
            v = [0.0] * 8
            for tok in tokenize(t).split():
                h = int(hashlib.md5(tok.encode()).hexdigest(), 16)
                v[h % 8] += 1.0
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / n for x in v])
        return out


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
    src = s.add_source(kb["id"], type="bos_file", root_path="docs", subscription_id="sub1")
    doc_id, changed = s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="docs/a.md", title="a.md", mtime=1, size=1)
    assert changed
    assert s.ensure_vec_dim(4)
    s.replace_chunks(doc_id, kb["id"], [ChunkIn(0, "毛利率下降 原材料涨价"), ChunkIn(1, "技能注册流程")], [[1, 0, 0, 0], [0, 1, 0, 0]])
    # search 只返回 ready 文档的切片（真实流水线里 claim→replace_chunks→mark_ready 才转 ready）
    assert s.search(kb_ids=[kb["id"]], query="毛利率", query_vec=[1, 0, 0, 0]) == []
    assert s.claim(doc_id) is not None
    s.mark_ready(doc_id, "hash1")
    hits = s.search(kb_ids=[kb["id"]], query="毛利率", query_vec=[1, 0, 0, 0])
    assert hits[0].text.startswith("毛利率")
    # 幂等：同 mtime/size 不重排
    assert s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="docs/a.md", title="a.md", mtime=1, size=1)[1] is False
    # 覆盖：mtime 变 → pending
    assert s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="docs/a.md", title="a.md", mtime=2, size=1)[1] is True
    # 可见性
    assert s.visible_kb_ids("u2") == []
    s.add_shares(kb["id"], ["u2"], "u1")
    assert s.visible_kb_ids("u2") == [kb["id"]]
    assert s.lookup_paths("u1", ["docs/x.pdf", "other/y"]) == {"docs/x.pdf": [{"kb_id": kb["id"], "kb_name": "库", "source_id": src["id"]}]}
    # 目录删除
    assert s.delete_document_by_path(src["id"], "docs")
    assert s.search(kb_ids=[kb["id"]], query="毛利率", query_vec=None, mode="bm25") == []
    assert s.delete_collection(kb["id"]) == ["sub1"]
    s.close()


def test_store_like_escape_and_cas(tmp_path):
    s = KBStore(tmp_path / "kb.db")
    kb = s.create_collection(owner_user_id="u", name="K")
    src = s.add_source(kb["id"], type="bos_file", root_path="docs", subscription_id="x")
    a, _ = s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="docs/100%/a.md", title="a", mtime=1, size=1)
    b, _ = s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="docs/100x/b.md", title="b", mtime=1, size=1)
    assert s.delete_document_by_path(src["id"], "docs/100%")
    assert s.get_document(a) is None and s.get_document(b) is not None
    # CAS：索引期间来了新事件（mtime 变、回到 pending）→ 旧结果放弃
    snap = s.claim(b)
    assert snap and snap["status"] == "indexing"
    s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="docs/100x/b.md", title="b", mtime=2, size=1)
    assert s.replace_chunks(b, kb["id"], [ChunkIn(0, "旧内容")], None, snapshot=snap) is False
    assert s.get_document(b)["status"] == "pending"
    # 正常路径写入 + ready
    snap = s.claim(b)
    assert s.replace_chunks(b, kb["id"], [ChunkIn(0, "新内容")], None, snapshot=snap) is True
    s.mark_ready(b, "h")
    assert s.get_document(b)["status"] == "ready"
    # 分享全撤 → shared 回 private
    s.update_collection(kb["id"], visibility="shared")
    s.add_shares(kb["id"], ["v"], "u")
    s.remove_share(kb["id"], "v")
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
    s.replace_chunks(stale_id, kb["id"], [ChunkIn(0, "毛利率 毛利率 毛利率")], None)
    s.mark_ready(stale_id, "h1")
    # 后续刷新失败：ready → pending(新事件) → indexing(claim) → failed，旧切片全程没清
    # （这就是要挡的场景：kb_chunks 里还留着这份文档 ready 时代的切片）
    s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="stale.md", title="stale", mtime=2, size=1)
    s.claim(stale_id)
    s.set_document_status(stale_id, "failed", "boom", only_if_indexing=True)
    fresh_id, _ = s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="fresh.md", title="fresh", mtime=1, size=1)
    s.claim(fresh_id)
    s.replace_chunks(fresh_id, kb["id"], [ChunkIn(0, "毛利率 变化")], None)
    s.mark_ready(fresh_id, "h2")
    # candidates=1：如果 failed 文档的切片没在 LIMIT 前被挡掉，稳赢 bm25 排名会独占唯一候选名额
    hits = s.search(kb_ids=[kb["id"]], query="毛利率", query_vec=None, mode="bm25", candidates=1)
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
    s.upsert_document(
        kb_id=kb["id"], source_id=src["id"], path="f.bin", title="f.bin", mtime=1, size=4, local_path=str(local)
    )
    assert local.exists()
    assert s.delete_document_by_path(src["id"], "f.bin") is True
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


def test_rename_document_directory_prefix(tmp_path):
    """bos 目录重命名事件传的是目录路径，不会精确等于任何一份文档的 path；要退化成对旧
    前缀批量替换所有子孙路径，而不是静默不生效（codex 三轮 review）。"""
    s = KBStore(tmp_path / "kb.db")
    kb = s.create_collection(owner_user_id="u1", name="库")
    src = s.add_source(kb["id"], type="bos_file", root_path="docs", subscription_id="x")
    a, _ = s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="docs/old/a.md", title="a", mtime=1, size=1)
    b, _ = s.upsert_document(
        kb_id=kb["id"], source_id=src["id"], path="docs/old/sub/b.md", title="b", mtime=1, size=1
    )
    # 目录本身不是任何文档的 path：精确匹配必然落空，要走前缀替换分支
    assert s.rename_document(src["id"], "docs/old", "docs/new") is True
    assert s.get_document(a)["path"] == "docs/new/a.md"
    assert s.get_document(b)["path"] == "docs/new/sub/b.md"
    # 文件重命名走精确匹配那条老路径，不受影响
    c, _ = s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="docs/new/a.md.bak", title="", mtime=1, size=1)
    assert s.rename_document(src["id"], "docs/new/a.md.bak", "docs/new/a.md.old") is True
    assert s.get_document(c)["path"] == "docs/new/a.md.old"
    # 完全不存在的路径：既不精确匹配也没有子孙，返回 False
    assert s.rename_document(src["id"], "docs/nope", "docs/whatever") is False
    s.close()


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
    assert s.delete_collection(kb["id"]) == []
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
        s.replace_chunks(doc_id, kb["id"], [ChunkIn(0, "毛利率 毛利率 毛利率 毛利率")], None)
        s.mark_ready(doc_id, f"h{i}")
    target_id, _ = s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="target.md", title="", mtime=1, size=1)
    s.claim(target_id)
    s.replace_chunks(target_id, kb["id"], [ChunkIn(0, "毛利率")], None)
    s.mark_ready(target_id, "ht")
    hits = s.search(kb_ids=[kb["id"]], query="毛利率", query_vec=None, mode="bm25", doc_ids=[target_id])
    assert len(hits) == 1
    assert hits[0].doc_id == target_id
    s.close()


def test_delete_source_cleans_pending_upload_files(tmp_path):
    """通用 source 删除接口删一个包含 pending 文档的 upload source 时，要把还没被 indexer
    认领的本地源文件一起清掉，和 delete_document_by_path/delete_collection 同一类问题
    （codex 四轮 review）。"""
    s = KBStore(tmp_path / "kb.db")
    kb = s.create_collection(owner_user_id="u1", name="库")
    src = s.add_source(kb["id"], type="upload")
    local = tmp_path / "pending.bin"
    local.write_bytes(b"data")
    s.upsert_document(
        kb_id=kb["id"], source_id=src["id"], path="f.bin", title="f.bin", mtime=1, size=4, local_path=str(local)
    )
    assert local.exists()
    s.delete_source(src["id"])
    assert not local.exists()
    s.close()


def test_rename_document_updates_source_root_path(tmp_path):
    """bos 目录重命名事件重命名的正好是某个 source 自己的 root_path 时，root_path 要跟着
    改，否则 /sources/lookup 拿新路径比对过时的旧 root 会判定不属于这个库
    （codex 四轮 review）。"""
    s = KBStore(tmp_path / "kb.db")
    kb = s.create_collection(owner_user_id="u1", name="库")
    src = s.add_source(kb["id"], type="bos_file", root_path="docs/old", subscription_id="x")
    s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="docs/old/a.md", title="a", mtime=1, size=1)
    assert s.rename_document(src["id"], "docs/old", "docs/new") is True
    assert s.get_source(src["id"])["root_path"] == "docs/new"
    # 空根目录（还没有任何文档）改名也要同步 root_path
    src2 = s.add_source(kb["id"], type="bos_file", root_path="empty/old", subscription_id="y")
    assert s.rename_document(src2["id"], "empty/old", "empty/new") is True
    assert s.get_source(src2["id"])["root_path"] == "empty/new"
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
        s.replace_chunks(doc_id, kb["id"], [ChunkIn(0, "毛利率")], None)
        s.mark_ready(doc_id, f"h{i}")
    hits = s.search(kb_ids=[kb["id"]], query="毛利率", query_vec=None, mode="bm25", top_k=50)
    assert len(hits) == 50
    s.close()


def test_rename_single_file_source_root_updates(tmp_path):
    """单文件 BOS 订阅场景下，被订阅文件本身既是文档又是 source 的 root_path；重命名走
    精确匹配分支，不能在 root_path 同步之前提前 return 漏掉（codex 五轮 review）。"""
    s = KBStore(tmp_path / "kb.db")
    kb = s.create_collection(owner_user_id="u1", name="库")
    src = s.add_source(kb["id"], type="bos_file", root_path="docs/report.md", subscription_id="x")
    s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="docs/report.md", title="report", mtime=1, size=1)
    assert s.rename_document(src["id"], "docs/report.md", "docs/report-v2.md") is True
    assert s.get_source(src["id"])["root_path"] == "docs/report-v2.md"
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


def test_private_visibility_revokes_share_access(tmp_path):
    """把已分享的库改回 private 后，历史被分享者必须立刻看不见——share 行还留着
    （改回 shared 名单还在，可逆），但 visible_kb_ids 只在 shared 时认它们
    （codex 六轮 review：P1 权限失效）。"""
    s = KBStore(tmp_path / "kb.db")
    kb = s.create_collection(owner_user_id="u1", name="库")
    s.add_shares(kb["id"], ["u2"], "u1")
    assert s.get_collection(kb["id"])["visibility"] == "shared"  # add_shares 自己翻的
    assert s.visible_kb_ids("u2") == [kb["id"]]
    s.update_collection(kb["id"], visibility="private")
    assert s.visible_kb_ids("u2") == []
    # 可逆：改回 shared，名单还在，访问恢复
    s.update_collection(kb["id"], visibility="shared")
    assert s.visible_kb_ids("u2") == [kb["id"]]
    s.close()


def test_prefix_predicates_are_case_sensitive(tmp_path):
    """SQLite LIKE 默认对 ASCII 大小写不敏感；大小写敏感的 bos 文件系统上同时存在
    foo/ 和 Foo/ 时，删 foo 不能连 Foo 下的文档一起删（codex 六轮 review）。"""
    s = KBStore(tmp_path / "kb.db")
    kb = s.create_collection(owner_user_id="u1", name="库")
    src = s.add_source(kb["id"], type="bos_file", root_path="", subscription_id="x")
    lower, _ = s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="foo/a.md", title="a", mtime=1, size=1)
    upper, _ = s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="Foo/b.md", title="b", mtime=1, size=1)
    assert s.delete_document_by_path(src["id"], "foo") is True
    assert s.get_document(lower) is None
    assert s.get_document(upper) is not None  # 大小写不同的另一棵树不能被误删
    # rename 的前缀分支同理
    other, _ = s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="bar/c.md", title="c", mtime=1, size=1)
    keep, _ = s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="Bar/d.md", title="d", mtime=1, size=1)
    assert s.rename_document(src["id"], "bar", "baz") is True
    assert s.get_document(other)["path"] == "baz/c.md"
    assert s.get_document(keep)["path"] == "Bar/d.md"
    s.close()


def test_bos_source_creation_is_atomically_idempotent(tmp_path):
    """同 (kb_id, subscription_id) 只能有一条 source：靠唯一约束 + ON CONFLICT，
    而不是"先查后插"（并发重试会双双查到不存在然后各插一条，codex 六轮 review）。"""
    s = KBStore(tmp_path / "kb.db")
    kb = s.create_collection(owner_user_id="u1", name="库")
    a = s.add_bos_source_idempotent(kb["id"], root_path="docs", subscription_id="sub-1")
    b = s.add_bos_source_idempotent(kb["id"], root_path="docs", subscription_id="sub-1")
    assert a["id"] == b["id"]
    assert len(s.list_sources(kb["id"])) == 1
    # 绕过幂等入口直接插重复行也必须被库拦下
    with pytest.raises(sqlite3.IntegrityError):
        s.add_source(kb["id"], type="bos_file", root_path="docs", subscription_id="sub-1")
    # upload source 每个库也只能有一条（bos 那个部分索引管不到它，另有一个 type='upload'
    # 的部分索引）——并发上传各建一条会让同名文件落成两份内容冲突的文档，而不是覆盖。
    up1 = s.get_or_create_upload_source(kb["id"])
    up2 = s.get_or_create_upload_source(kb["id"])
    assert up1["id"] == up2["id"]
    with pytest.raises(sqlite3.IntegrityError):
        s.add_source(kb["id"], type="upload")
    # 两个索引互不干扰：bos source 和 upload source 在同一个库里可以共存
    assert {r["type"] for r in s.list_sources(kb["id"])} == {"bos_file", "upload"}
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


def test_rename_over_existing_destination(tmp_path):
    """bos 的 rename 覆盖已有文件是合法操作：目标位置已有文档时要在同一个事务里先腾位置，
    否则撞 UNIQUE(source_id,path) 让 events 直接 500、两边还留脏行（codex 十轮 review）。"""
    s = KBStore(tmp_path / "kb.db")
    kb = s.create_collection(owner_user_id="u1", name="库")
    src = s.add_source(kb["id"], type="bos_file", root_path="", subscription_id="x")
    victim, _ = s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="b.md", title="b", mtime=1, size=1)
    s.claim(victim)
    s.replace_chunks(victim, kb["id"], [ChunkIn(0, "旧目标内容")], None)
    s.mark_ready(victim, "h")
    mover, _ = s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="a.md", title="a", mtime=1, size=1)

    assert s.rename_document(src["id"], "a.md", "b.md") is True
    assert s.get_document(victim) is None          # 目标那份被替换掉
    assert s.get_document(mover)["path"] == "b.md"  # 源那份搬过去了
    assert len(s.list_documents(kb["id"])) == 1     # 不留脏行
    # 被替换文档的切片也要一起清掉，否则会被搜出来（内容已经不存在了）
    assert s.search(kb_ids=[kb["id"]], query="旧目标内容", query_vec=None, mode="bm25") == []

    # 目录移动时子孙撞上目标下已有文件，同样要能处理
    m1, _ = s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="src/x.md", title="x", mtime=1, size=1)
    dst_hit, _ = s.upsert_document(kb_id=kb["id"], source_id=src["id"], path="dst/x.md", title="x", mtime=1, size=1)
    assert s.rename_document(src["id"], "src", "dst") is True
    assert s.get_document(dst_hit) is None
    assert s.get_document(m1)["path"] == "dst/x.md"
    # 改成自己现在的名字不应该把自己删掉
    assert s.rename_document(src["id"], "b.md", "b.md") is True
    assert s.get_document(mover) is not None
    s.close()


def test_startup_dedupe_with_vectors_enabled(tmp_path):
    """启动期的重复 source 清理会调 _delete_doc_index()，那里要读 vector_enabled →
    self._vec_dim。向量元数据必须在清理之前就绪，否则"装了 sqlite-vec + 库里真有重复
    source"这个组合（正是这段迁移要修的状态）会在启动时 AttributeError，服务起不来。

    必须同时具备**向量启用**和**真实重复数据**才测得出来，只测干净启动是测不到的
    （codex 十一轮 review：P1，且是上一轮我自己引入的回归）。"""
    db = tmp_path / "kb.db"
    s = KBStore(db)
    assert s.ensure_vec_dim(4), "这条用例的前提就是 sqlite-vec 可用"
    assert s.vector_enabled
    kb = s.create_collection(owner_user_id="u1", name="库")
    keep = s.get_or_create_upload_source(kb["id"])
    doc_a, _ = s.upsert_document(kb_id=kb["id"], source_id=keep["id"], path="dup.md", title="a", mtime=1, size=1)
    s.claim(doc_a)
    s.replace_chunks(doc_a, kb["id"], [ChunkIn(0, "苹果")], [[1, 0, 0, 0]])
    s.mark_ready(doc_a, "h1")

    # 造出"迁移之前"的脏状态：去掉唯一索引，插一条重复的 upload source，并让它带一份
    # 同路径文档 + 带向量的切片（这样合并时才会走到 _delete_doc_index 的冲突分支）
    s._w.execute("DROP INDEX IF EXISTS uq_kb_sources_kb_upload")
    s._w.execute("DROP INDEX IF EXISTS uq_kb_sources_kb_sub")
    cur = s._w.execute(
        "INSERT INTO kb_sources(kb_id,type,root_path,bos_subscription_id,created_at) VALUES(?,'upload','','',?)",
        (kb["id"], "2026-01-01T00:00:00+00:00"),
    )
    dup_src = int(cur.lastrowid)
    doc_b, _ = s.upsert_document(kb_id=kb["id"], source_id=dup_src, path="dup.md", title="b", mtime=1, size=1)
    s.claim(doc_b)
    s.replace_chunks(doc_b, kb["id"], [ChunkIn(0, "香蕉")], [[0, 1, 0, 0]])
    s.mark_ready(doc_b, "h2")
    assert len([r for r in s.list_sources(kb["id"]) if r["type"] == "upload"]) == 2
    s.close()

    # 重开 = 走启动迁移。修复前这里直接 AttributeError: _vec_dim
    s2 = KBStore(db)
    assert s2.vector_enabled
    assert len([r for r in s2.list_sources(kb["id"]) if r["type"] == "upload"]) == 1
    # 冲突那份被丢掉，保留侧完好；被删那份的切片不能留在索引里
    assert s2.get_document(doc_a) is not None
    assert s2.get_document(doc_b) is None
    assert s2.search(kb_ids=[kb["id"]], query="香蕉", query_vec=None, mode="bm25") == []
    assert s2.search(kb_ids=[kb["id"]], query="苹果", query_vec=None, mode="bm25")
    s2.close()


def test_startup_dedupe_cleans_vectors_and_staged_files(tmp_path):
    """启动迁移丢弃 source/文档时，必须一并清掉 kb_chunks_vec 和 local_path 源文件。

    kb_chunks_vec 是 vec0 虚表，没有外键也没有删除触发器——**不受级联保护**：只删
    kb_sources 的话文档和切片被级联带走，embedding 却永久留下，之后每次 KNN 都要扫这些
    再也匹配不到文档的死行。源文件同理：启动阶段没有任何 worker 会来接手清理
    （codex 十二轮 review）。"""
    db = tmp_path / "kb.db"
    s = KBStore(db)
    assert s.ensure_vec_dim(4) and s.vector_enabled
    kb = s.create_collection(owner_user_id="u1", name="库")

    def vec_rows() -> int:
        return int(s._w.execute("SELECT COUNT(*) AS n FROM kb_chunks_vec").fetchone()["n"])

    keep = s.add_source(kb["id"], type="bos_file", root_path="d", subscription_id="sub-1")
    kept_doc, _ = s.upsert_document(kb_id=kb["id"], source_id=keep["id"], path="d/keep.md", title="k", mtime=1, size=1)
    s.claim(kept_doc)
    s.replace_chunks(kept_doc, kb["id"], [ChunkIn(0, "苹果")], [[1, 0, 0, 0]])
    s.mark_ready(kept_doc, "h")

    # 造"迁移之前"的脏状态：去掉唯一索引，插一条重复 bos source，带一份**向量化**文档
    s._w.execute("DROP INDEX IF EXISTS uq_kb_sources_kb_sub")
    s._w.execute("DROP INDEX IF EXISTS uq_kb_sources_kb_upload")
    dup = s.add_source(kb["id"], type="bos_file", root_path="d", subscription_id="sub-1")
    dup_doc, _ = s.upsert_document(kb_id=kb["id"], source_id=dup["id"], path="d/dup.md", title="x", mtime=1, size=1)
    s.claim(dup_doc)
    s.replace_chunks(dup_doc, kb["id"], [ChunkIn(0, "香蕉")], [[0, 1, 0, 0]])
    s.mark_ready(dup_doc, "h2")

    # 再造一条重复 upload source，带一份撞路径、且还挂着源文件的 pending 文档
    up_keep = s.add_source(kb["id"], type="upload")
    s.upsert_document(kb_id=kb["id"], source_id=up_keep["id"], path="same.md", title="s", mtime=1, size=1)
    up_dup = s.add_source(kb["id"], type="upload")
    staged = tmp_path / "staged.bin"
    staged.write_bytes(b"x")
    s.upsert_document(
        kb_id=kb["id"], source_id=up_dup["id"], path="same.md", title="s",
        mtime=1, size=1, local_path=str(staged),
    )
    assert vec_rows() == 2 and staged.exists()
    s.close()

    s2 = KBStore(db)  # 重开 = 跑启动迁移
    assert [r["id"] for r in s2.list_sources(kb["id"]) if r["type"] == "bos_file"] == [keep["id"]]
    assert s2.get_document(dup_doc) is None
    # 被丢弃文档的 embedding 不能留在 vec 虚表里（级联管不到它）
    assert int(s2._w.execute("SELECT COUNT(*) AS n FROM kb_chunks_vec").fetchone()["n"]) == 1
    assert s2.search(kb_ids=[kb["id"]], query="香蕉", query_vec=None, mode="bm25") == []
    assert s2.search(kb_ids=[kb["id"]], query="苹果", query_vec=None, mode="bm25")
    # 被丢弃的 upload 文档的源文件也要删掉（启动阶段没有 worker 会来兜底）
    assert not staged.exists()
    s2.close()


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
    monkeypatch.setattr(settings, "rerank_enabled", False)
    # 内部/公开两套地址**故意不同**：内部 bos.internal（后端拉 content_url、比对
    # origin 用），公开 bos.test（preview_url 用）。任何一边错用另一边都会被断言抓到。
    monkeypatch.setenv("BLADE_SERVICE_OS_URL", "http://bos.internal")
    endpoints_file = tmp_path / "endpoints.json"
    endpoints_file.write_text(json.dumps({"services": {"os": "http://bos.test"}}), encoding="utf-8")
    monkeypatch.setenv("BLADE_ENDPOINTS_FILE", str(endpoints_file))
    configure_user_db(tmp_path / "auth.db")
    store = pipeline.configure_store(str(tmp_path / "kb.db"))
    pipeline.reset_indexer()
    emb_mod.set_embedder(HashEmbedder())
    emb_mod.set_reranker(None)
    _, header_for = install_mock_auth(monkeypatch)
    udb = get_user_db()
    alice = udb.ensure_local_user_from_claims("alice-sub", "alice", None)
    bob = udb.ensure_local_user_from_claims("bob-sub", "bob", None)

    import blade_hub.auth.deps as deps_module

    # 服务票：sub=client:blade-os
    svc_auth = deps_module.get_auth()
    svc_auth._verifier.register("svc-token", {"sub": "client:blade-os"})
    svc_auth._verifier.register("svc-bad", {"sub": "client:evil"})

    async def drain():
        idx = pipeline.Indexer(store)
        while (doc := store.next_pending()) is not None:
            await idx.process(doc)

    client = httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://t")
    yield {
        "c": client,
        "alice": header_for(alice),
        "bob": header_for(bob),
        "svc": {"Authorization": "Bearer svc-token"},
        "svc_bad": {"Authorization": "Bearer svc-bad"},
        "store": store,
        "drain": drain,
        "alice_id": alice.id,
    }
    emb_mod.set_embedder(None)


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
    assert st["documents"]["ready"] == 2 and st["vector_enabled"] is True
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
    assert hits and hits[0]["title"] == "q2.md" and hits[0]["preview_url"] is None  # upload 来源无 bos 预览
    # 跨库搜（不指定 kb）
    r = await c.post("/api/kb/search", json={"q": "技能 注册"}, headers=api["alice"])
    assert r.json()["hits"][0]["title"] == "skill.txt"
    # bob 无权搜到
    assert (await c.post("/api/kb/search", json={"q": "毛利率"}, headers=api["bob"])).json()["hits"] == []
    # 分享给 bob 后可见可搜、不可改
    r = await c.post(f"/api/kb/{kb_id}/shares", json={"recipients": ["bob"]}, headers=api["alice"])
    assert r.status_code == 204
    detail = (await c.get(f"/api/kb/{kb_id}", headers=api["bob"])).json()
    # 被分享者能看到库、但看不到分享名单（否则被分享者之间可互相枚举）；owner 才看得到
    assert detail["visibility"] == "shared" and detail["shares"] == []
    owner_detail = (await c.get(f"/api/kb/{kb_id}", headers=api["alice"])).json()
    assert owner_detail["shares"] == ["bob"]
    assert (await c.post(f"/api/kb/{kb_id}/shares", json={"recipients": ["nobody"]}, headers=api["alice"])).status_code == 404
    assert (await c.post("/api/kb/search", json={"q": "毛利率"}, headers=api["bob"])).json()["hits"]
    assert (await c.patch(f"/api/kb/{kb_id}", json={"name": "x"}, headers=api["bob"])).status_code == 403
    assert (await c.delete(f"/api/kb/{kb_id}", headers=api["bob"])).status_code == 403
    # 删库
    assert (await c.delete(f"/api/kb/{kb_id}", headers=api["alice"])).status_code == 204
    assert (await c.get("/api/kb", headers=api["alice"])).json() == []


async def test_bos_source_maps_casdoor_sub_to_internal_id(api):
    """回归：bos 服务票带 casdoor sub（≠ bh 内部 user_id），bh 须映射后判归属，不能 404。
    真实 box 部署里 bh 内部 id 是生成的短 id，casdoor sub 存在 oauth_accounts。"""
    from blade_hub.auth.db import OAuthUserInfo, get_user_db

    c = api["c"]
    udb = get_user_db()
    # 造一个 sub≠id 的用户：内部 id=api["alice_id"]，casdoor sub 是另一个 UUID
    sub = "7504123c-7dab-4cfb-9bda-2a6c910c0885"
    udb.link_oauth(api["alice_id"], "casdoor", OAuthUserInfo(provider_user_id=sub, username="alice"))
    kb_id = (await c.post("/api/kb", json={"name": "映射库"}, headers=api["alice"])).json()["id"]
    body = {"type": "bos_file", "root_path": "简历", "subscription_id": "sub-map", "owner_user_id": sub}
    r = await c.post(f"/api/kb/{kb_id}/sources", json=body, headers=api["svc"])
    assert r.status_code == 201, r.text
    # 未登录过的陌生 sub → 404（不是内部 id、也没 oauth 映射）
    body2 = {**body, "subscription_id": "sub-x", "owner_user_id": "nonexistent-sub-999"}
    assert (await c.post(f"/api/kb/{kb_id}/sources", json=body2, headers=api["svc"])).status_code == 404


async def test_bos_events_flow(api, monkeypatch):
    c = api["c"]
    kb_id = (await c.post("/api/kb", json={"name": "周报库"}, headers=api["alice"])).json()["id"]
    # 服务票建 bos_file 来源（需 owner_user_id）
    body = {"type": "bos_file", "root_path": "文档/周报", "subscription_id": "sub-1"}
    assert (await c.post(f"/api/kb/{kb_id}/sources", json=body, headers=api["svc"])).status_code == 422
    body["owner_user_id"] = "bob-sub"
    assert (await c.post(f"/api/kb/{kb_id}/sources", json=body, headers=api["svc"])).status_code == 404  # bob 看不见
    body["owner_user_id"] = api["alice_id"]
    r = await c.post(f"/api/kb/{kb_id}/sources", json=body, headers=api["svc"])
    assert r.status_code == 201, r.text
    # 幂等
    assert (await c.post(f"/api/kb/{kb_id}/sources", json=body, headers=api["svc"])).status_code == 201
    # 不受信服务 / 用户票不能推事件
    ev = {"subscription_id": "sub-1", "events": [{"op": "upsert", "path": "文档/周报/w1.md", "mtime": 10, "size": 3, "content_url": "http://bos.internal/dl?token=t1"}]}
    assert (await c.post(f"/api/kb/{kb_id}/events", json=ev, headers=api["svc_bad"])).status_code == 403
    assert (await c.post(f"/api/kb/{kb_id}/events", json=ev, headers=api["alice"])).status_code == 403
    assert (await c.post(f"/api/kb/{kb_id}/events", json={**ev, "subscription_id": "nope"}, headers=api["svc"])).status_code == 404
    r = await c.post(f"/api/kb/{kb_id}/events", json=ev, headers=api["svc"])
    assert r.status_code == 202 and r.json() == {"accepted": 1, "queued": 1}
    # 重复推同 mtime → 不重排
    assert (await c.post(f"/api/kb/{kb_id}/events", json=ev, headers=api["svc"])).json()["queued"] == 0
    # 图片跳过
    ev_img = {"subscription_id": "sub-1", "events": [{"op": "upsert", "path": "文档/周报/p.png", "mtime": 1, "size": 1}]}
    assert (await c.post(f"/api/kb/{kb_id}/events", json=ev_img, headers=api["svc"])).json()["accepted"] == 0

    # 索引：mock 掉 content_url 拉取
    async def fake_fetch(self, doc):
        assert doc["content_url"].endswith("t1")
        return "本周完成知识库设计评审。".encode()

    monkeypatch.setattr(pipeline.Indexer, "_fetch", fake_fetch)
    await api["drain"]()
    r = await c.post(f"/api/kb/{kb_id}/search", json={"q": "设计评审"}, headers=api["alice"])
    hit = r.json()["hits"][0]
    assert hit["path"] == "文档/周报/w1.md"
    assert hit["preview_url"].startswith("http://bos.test/#open-app?id=file-preview&path=")
    # lookup 角标
    r = await c.get("/api/kb/sources/lookup", params=[("paths", "文档/周报/w1.md"), ("paths", "别的/x")], headers=api["alice"])
    assert list(r.json()) == ["文档/周报/w1.md"]
    # rename + delete
    ev2 = {"subscription_id": "sub-1", "events": [{"op": "rename", "old_path": "文档/周报/w1.md", "path": "文档/周报/w1-final.md"}]}
    assert (await c.post(f"/api/kb/{kb_id}/events", json=ev2, headers=api["svc"])).json()["accepted"] == 1
    assert (await c.post(f"/api/kb/{kb_id}/search", json={"q": "设计评审"}, headers=api["alice"])).json()["hits"][0]["path"] == "文档/周报/w1-final.md"
    ev3 = {"subscription_id": "sub-1", "events": [{"op": "delete", "path": "文档/周报/w1-final.md"}]}
    assert (await c.post(f"/api/kb/{kb_id}/events", json=ev3, headers=api["svc"])).json()["accepted"] == 1
    assert (await c.post(f"/api/kb/{kb_id}/search", json={"q": "设计评审"}, headers=api["alice"])).json()["hits"] == []
    # 服务票不能走通用 delete_source（只能按自己的 subscription 解绑）
    sid = (await c.get(f"/api/kb/{kb_id}", headers=api["alice"])).json()["sources"][0]["id"]
    assert (await c.delete(f"/api/kb/{kb_id}/sources/{sid}", headers=api["svc"])).status_code in (401, 403, 404)
    # bos 撤订阅 → 服务票按 subscription_id 解绑（幂等）
    assert (await c.delete(f"/api/kb/{kb_id}/sources/by-subscription/sub-1", headers=api["alice"])).status_code == 403
    assert (await c.delete(f"/api/kb/{kb_id}/sources/by-subscription/sub-1", headers=api["svc"])).status_code == 204
    assert (await c.delete(f"/api/kb/{kb_id}/sources/by-subscription/sub-1", headers=api["svc"])).status_code == 204
    assert (await c.get(f"/api/kb/{kb_id}", headers=api["alice"])).json()["sources"] == []
    # 重新建来源以测删库通知
    assert (await c.post(f"/api/kb/{kb_id}/sources", json=body, headers=api["svc"])).status_code == 201
    # 删库通知 bos（记录调用）
    called = []

    async def fake_notify(ids):
        called.extend(ids)

    monkeypatch.setattr("blade_hub.kb.router.notify_bos_unsubscribe", fake_notify)
    assert (await c.delete(f"/api/kb/{kb_id}", headers=api["alice"])).status_code == 204
    assert called == ["sub-1"]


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


async def test_content_url_must_match_bos_origin(api):
    """content_url 只校验 scheme 不够：调用方能拿到 subscription_id 后入队任意内网
    地址，抓回的正文会进索引再被搜出去（SSRF + 数据外泄）。origin 必须精确等于配置的
    bos，且不能被同前缀域名绕过（codex 六轮 review：P1）。"""
    c = api["c"]
    kb_id = (await c.post("/api/kb", json={"name": "库"}, headers=api["alice"])).json()["id"]
    body = {"type": "bos_file", "root_path": "d", "subscription_id": "s1", "owner_user_id": api["alice_id"]}
    assert (await c.post(f"/api/kb/{kb_id}/sources", json=body, headers=api["svc"])).status_code == 201

    async def push(url):
        ev = {"subscription_id": "s1", "events": [
            {"op": "upsert", "path": "d/x.md", "mtime": 1, "size": 1, "content_url": url}
        ]}
        return await c.post(f"/api/kb/{kb_id}/events", json=ev, headers=api["svc"])

    # 内网直连、同前缀域名、别的端口、非 http scheme —— 一律拒
    for bad in (
        "http://169.254.169.254/latest/meta-data/",
        "http://localhost:8010/api/kb",
        "http://bos.internal.evil.tld/dl",
        "http://bos.internal:9999/dl",
        "file:///etc/passwd",
    ):
        assert (await push(bad)).status_code == 422, bad
    # 配置的 bos origin 放行（fixture 里内部投影 = http://bos.internal）
    assert (await push("http://bos.internal/dl?token=t")).status_code == 202
    # 索引器侧的硬门独立于入口校验：直接喂给 _fetch 也必须拒
    idx = pipeline.Indexer(api["store"])
    with pytest.raises(RuntimeError, match="bos origin"):
        await idx._fetch({"content_url": "http://169.254.169.254/"})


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


async def test_event_batch_validated_before_any_mutation(api):
    """混合批次里靠后的 upsert 带非法 content_url 时，前面的事件不能已经提交生效
    ——整批先校验再应用，否则发送方会看到未定义的部分生效状态（codex 八轮 review）。"""
    c = api["c"]
    kb_id = (await c.post("/api/kb", json={"name": "库"}, headers=api["alice"])).json()["id"]
    body = {"type": "bos_file", "root_path": "d", "subscription_id": "s1", "owner_user_id": api["alice_id"]}
    assert (await c.post(f"/api/kb/{kb_id}/sources", json=body, headers=api["svc"])).status_code == 201
    # 先放一份进去，用来验证批次里的 delete 也不会被提前执行
    seed = {"subscription_id": "s1", "events": [
        {"op": "upsert", "path": "d/keep.md", "mtime": 1, "size": 1, "content_url": "http://bos.internal/a"}
    ]}
    assert (await c.post(f"/api/kb/{kb_id}/events", json=seed, headers=api["svc"])).status_code == 202

    mixed = {"subscription_id": "s1", "events": [
        {"op": "upsert", "path": "d/new.md", "mtime": 1, "size": 1, "content_url": "http://bos.internal/b"},
        {"op": "delete", "path": "d/keep.md"},
        {"op": "upsert", "path": "d/bad.md", "mtime": 1, "size": 1, "content_url": "http://169.254.169.254/"},
    ]}
    r = await c.post(f"/api/kb/{kb_id}/events", json=mixed, headers=api["svc"])
    assert r.status_code == 422
    paths = {d["path"] for d in (await c.get(f"/api/kb/{kb_id}/documents", headers=api["alice"])).json()}
    assert paths == {"d/keep.md"}  # 前面的 upsert 没生效，delete 也没执行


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
    sources = (await c.get(f"/api/kb/{kb_id}", headers=api["alice"])).json()["sources"]
    assert len([s for s in sources if s["type"] == "upload"]) == 1
    # 同名文件是覆盖语义，只该有一份文档
    docs = (await c.get(f"/api/kb/{kb_id}/documents", headers=api["alice"])).json()
    assert len([d for d in docs if d["path"] == "same.md"]) == 1


async def test_lookup_paths_with_commas(api):
    """路径里合法地可以带逗号；用逗号分隔多路径的话会被切成两个不相干的路径，真实文件
    反而标不出「已入库」。改成重复传参后要能正确命中（codex 十一轮 review）。"""
    c = api["c"]
    kb_id = (await c.post("/api/kb", json={"name": "库"}, headers=api["alice"])).json()["id"]
    body = {"type": "bos_file", "root_path": "docs/Q1,Q2", "subscription_id": "s1", "owner_user_id": api["alice_id"]}
    assert (await c.post(f"/api/kb/{kb_id}/sources", json=body, headers=api["svc"])).status_code == 201

    tricky = "docs/Q1,Q2/report.pdf"
    r = await c.get("/api/kb/sources/lookup", params=[("paths", tricky)], headers=api["alice"])
    assert r.status_code == 200
    # 带逗号的整条路径必须原样匹配到这个库，而不是被切成 "docs/Q1" 和 "Q2/report.pdf"
    assert list(r.json()) == [tricky]
    assert r.json()[tricky][0]["kb_id"] == kb_id
    # 多个路径靠重复传参，互不干扰
    r = await c.get(
        "/api/kb/sources/lookup",
        params=[("paths", tricky), ("paths", "别的/x")],
        headers=api["alice"],
    )
    assert list(r.json()) == [tricky]


async def test_upsert_event_requires_content_url(api):
    """upsert 事件缺 content_url 时必须当场 422：放行的话事件被算作已接受、返回 202 并
    入队，然后 _fetch() 必然因为没有内容源把文档标成 failed——畸形批次拿到成功响应，
    却在库里留下注定失败的文档（codex 十三轮 review）。"""
    c = api["c"]
    kb_id = (await c.post("/api/kb", json={"name": "库"}, headers=api["alice"])).json()["id"]
    body = {"type": "bos_file", "root_path": "d", "subscription_id": "s1", "owner_user_id": api["alice_id"]}
    assert (await c.post(f"/api/kb/{kb_id}/sources", json=body, headers=api["svc"])).status_code == 201

    async def push(events):
        return await c.post(f"/api/kb/{kb_id}/events", json={"subscription_id": "s1", "events": events}, headers=api["svc"])

    # 缺字段 / 空串都要拒，且整批不生效
    for bad in ({"op": "upsert", "path": "d/a.md", "mtime": 1, "size": 1},
                {"op": "upsert", "path": "d/a.md", "mtime": 1, "size": 1, "content_url": ""}):
        r = await push([bad])
        # 断言必须落到"缺少 content_url"这句话上：空串也会被 origin 校验拒掉并返回
        # 另一句同样含 content_url 的错误，只查子串的话两种实现都能过，测不出区别。
        assert r.status_code == 422 and "缺少 content_url" in r.text, r.text
    assert (await c.get(f"/api/kb/{kb_id}/documents", headers=api["alice"])).json() == []

    # 不支持的扩展名照旧是"跳过"而不是报错——预校验必须和应用循环的判定保持一致，
    # 否则 bos 推一张没有 content_url 的图片就会把整批打成 422
    r = await push([{"op": "upsert", "path": "d/pic.png", "mtime": 1, "size": 1}])
    assert r.status_code == 202 and r.json()["accepted"] == 0

    # 正常事件仍然放行
    r = await push([{"op": "upsert", "path": "d/ok.md", "mtime": 1, "size": 1, "content_url": "http://bos.internal/x"}])
    assert r.status_code == 202 and r.json()["accepted"] == 1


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
