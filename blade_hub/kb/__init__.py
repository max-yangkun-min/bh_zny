"""知识库子系统（docs/knowledge-base-design.md）。

bh serving：库 / 来源 / 文档 / 切片 / 索引 / 检索。SQLite 原生（FTS5 + sqlite-vec），
单文件 ``kb.db``，单 writer；bos 订阅推送事件进来、ba 同步检索出去。
"""
