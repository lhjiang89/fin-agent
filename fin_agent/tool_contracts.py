"""Model-facing tool schemas and application-controlled execution context."""

from datetime import date
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from fin_agent.tools import get_filings, get_prices


class ToolArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    symbol: Literal["HK.00700"] = Field(description="股票代码；当前仅支持腾讯 HK.00700")


class SearchFilingsArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    query: str = Field(min_length=3, max_length=1000, description="公告检索问题，包含需要查找的指标和报告期间")
    symbol: Literal["HK.00700", "HK.01698"] = Field(
        description="股票代码；公告快照支持腾讯 HK.00700 和腾讯音乐 HK.01698"
    )


TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": ToolArguments.model_json_schema(),
        },
    }
    for name, description in (
        ("get_prices", "查询指定股票的历史日线 OHLCV。此工具不提供实时现价、历史成交记录或估值指标。截止日期由应用控制。"),
        ("get_filings", "搜索指定股票的公告标题、日期和来源链接；搜索结果可能不完整。截止日期由应用控制。"),
    )
] + [
    {
        "type": "function",
        "function": {
            "name": "search_filings",
            "description": (
                "在已归档公告正文中检索与问题最相关的证据段落和表格；结果含公告 ID、页码和原文片段。"
                "用于回答公告内容问题；报告截止日期和检索模式由应用控制。"
            ),
            "parameters": SearchFilingsArguments.model_json_schema(),
        },
    }
]


def execute_read_only_tool(
    name: str,
    arguments: dict,
    cutoff: str,
    retrieval_mode: str = "hybrid_rerank",
) -> Any:
    """Validate model arguments and inject the user-selected cutoff."""
    if not isinstance(cutoff, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", cutoff):
        raise ValueError("cutoff must be YYYY-MM-DD")
    date.fromisoformat(cutoff)
    tools = {"get_prices": get_prices, "get_filings": get_filings}
    if name not in tools:
        if name == "search_filings":
            validated = SearchFilingsArguments.model_validate(arguments)
            from fin_agent.filing_search import search_filings

            return search_filings(
                query=validated.query,
                symbol=validated.symbol,
                as_of=cutoff,
                mode=retrieval_mode,
            )
        raise ValueError(f"unknown tool: {name}")
    validated = ToolArguments.model_validate(arguments)
    return tools[name](symbol=validated.symbol, as_of=cutoff)
