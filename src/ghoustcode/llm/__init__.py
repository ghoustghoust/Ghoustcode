"""LLM 协议层：统一类型导出与 Provider 工厂。"""

from ghoustcode.config import ProviderConfig
from ghoustcode.llm.base import (
    ROLE_TOOL,
    ErrorKind,
    Message,
    Provider,
    ProviderError,
    StreamDone,
    StreamError,
    StreamEvent,
    TextDelta,
    ThinkingDelta,
    ToolCall,
    ToolCallEvent,
    ToolDefinition,
    ToolResult,
)

__all__ = [
    "ROLE_TOOL",
    "ErrorKind",
    "Message",
    "Provider",
    "ProviderError",
    "StreamDone",
    "StreamError",
    "StreamEvent",
    "TextDelta",
    "ThinkingDelta",
    "ToolCall",
    "ToolCallEvent",
    "ToolDefinition",
    "ToolResult",
    "make_provider",
]


def make_provider(cfg: ProviderConfig) -> Provider:
    """按 protocol 分派构造对应适配器。"""
    if cfg.protocol == "anthropic":
        from ghoustcode.llm.anthropic import AnthropicProvider

        return AnthropicProvider(cfg)
    if cfg.protocol == "openai":
        from ghoustcode.llm.openai import OpenAIProvider

        return OpenAIProvider(cfg)
    raise ValueError(f"未知协议：{cfg.protocol}")
