"""jieba 分词 + BM25Okapi 的本地关键字检索。

旧架构（v0.2.x）用常驻全局 BM25 索引；Gitea 架构改成按请求对一个有界 candidate
集（用户 star 列表 / preset orgs 下的 skill）局部建索引——单次搜索的候选量都不大，
现建现搜足够快，省掉了索引常驻 + 失效维护。

打分 = BM25 得分 + token 命中 bonus + 子串 bonus：
  - **token 命中 bonus**：query 分词后每个词命中文档（不要求连续）+TOKEN_BONUS。
    BM25Okapi 在小语料/高频词下会给词都在但非连续的文档打 0 甚至负分（实测
    rank("天气 工具", ["天气查询工具"]) 在纯 BM25 下被过滤掉）——加这个 bonus 保证
    "词都在就召回"，对齐"多词/中文都能召回"的目标。
  - **子串 bonus**：query 是某文档原文连续子串时再 +SUBSTRING_BONUS，让精确片段
    （如"航母"命中"航母编队反潜警戒搜索"）排到非连续命中之前。
"""

from __future__ import annotations

import jieba
from rank_bm25 import BM25Okapi

# query 每个分词命中文档时的加权——保证"词都在即召回"，不被 BM25 的 IDF 归一化打 0。
TOKEN_BONUS = 1.0
# query 是文档原文连续子串时的额外加权——经验值，沿用旧实现。
SUBSTRING_BONUS = 5.0


def rank(query: str, docs: list[tuple[str, str]]) -> dict[str, float]:
    """对 ``docs`` 按 ``query`` 打分，返回 ``{doc_id: score}``（仅含 score>0 的项）。

    Args:
        query: 原始查询串（可中文、可多词空格分隔）。
        docs: ``(doc_id, index_text)`` 列表；index_text 是参与分词/匹配的文本。

    ASCII 大小写不敏感：query 与 index_text 统一小写后再分词/匹配（中文不受影响），
    否则 ``PPT`` 搜不到含 ``ppt`` 拼音 slug 的 skill。展示用的原文在调用方保留。
    """
    if not docs:
        return {}

    raw_texts = [text.lower() for _, text in docs]
    tokenized = [list(jieba.cut(text)) for text in raw_texts]
    bm25 = BM25Okapi(tokenized)

    query = query.lower()
    q_tokens = list(jieba.cut(query))
    q_set = {t for t in q_tokens if t.strip()}
    scores = bm25.get_scores(q_tokens)

    out: dict[str, float] = {}
    for i, (doc_id, _) in enumerate(docs):
        score = float(scores[i])
        if q_set:
            score += TOKEN_BONUS * len(q_set & set(tokenized[i]))
        if query and query in raw_texts[i]:
            score += SUBSTRING_BONUS
        if score > 0:
            out[doc_id] = score
    return out
