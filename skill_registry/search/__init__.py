"""本地搜索（jieba 分词 + BM25）。

Gitea 架构下没有常驻全局索引——search 路由对一个有界的 candidate 集（用户 star
列表 / preset orgs 下的 skill）**按请求局部建索引**，量小、够快。详见 bm25.rank。
"""
