"""用于测试 MCP Tool Registry 的 mock MCP Server (Streamable HTTP)"""

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("Mock Calculator", instructions="一个简单的计算器 MCP Server", host="0.0.0.0", port=9200)


@mcp.tool()
def add(a: float, b: float) -> float:
    """两数相加"""
    return a + b


@mcp.tool()
def subtract(a: float, b: float) -> float:
    """两数相减"""
    return a - b


@mcp.tool()
def multiply(a: float, b: float) -> float:
    """两数相乘"""
    return a * b


@mcp.tool()
def divide(a: float, b: float) -> float:
    """两数相除，除数不能为零"""
    if b == 0:
        raise ValueError("除数不能为零")
    return a / b


@mcp.tool()
def fibonacci(n: int) -> list[int]:
    """生成斐波那契数列的前 n 项"""
    if n <= 0:
        return []
    seq = [0, 1]
    while len(seq) < n:
        seq.append(seq[-1] + seq[-2])
    return seq[:n]


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
