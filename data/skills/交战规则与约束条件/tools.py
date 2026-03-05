import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.data.loader import load_fixture


@tool
async def query_roe(operation_id: str) -> dict:
    """查询指定作战行动的交战规则（ROE）和约束条件，包括政治约束、附带损伤限制。"""
    data = load_fixture("roe_rules")
    records = data.get("records", []) if isinstance(data, dict) else data
    # Return all ROE rules associated with this operation
    # Since fixture doesn't have operation_id field, return all rules as they
    # apply broadly; the operation_id is recorded for context.
    return {
        "operation_id": operation_id,
        "rules": records,
        "count": len(records),
    }
