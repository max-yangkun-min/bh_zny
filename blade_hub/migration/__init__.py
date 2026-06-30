"""旧版（数据架构 V1）数据迁移 + 数据架构代(generation)机制。

设计见 docs/legacy-data-migration-and-generation.md。
"""

from . import generation, ledger, scanner

__all__ = ["generation", "ledger", "scanner"]
