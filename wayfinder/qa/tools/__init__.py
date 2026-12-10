"""Agent 工具箱组装入口。"""
from __future__ import annotations

from .base import DEFAULT_UPLOAD_DIR, ToolContext, ToolOutput, ToolRegistry, ToolSpec, validate_url
from .calc_tools import build_calc_tools
from .corpus_tools import build_corpus_tools
from .doc_tools import build_doc_tools, load_uploaded_document
from .rag_tools import build_rag_tools
from .web_tools import build_web_tools


def build_default_registry() -> ToolRegistry:
    reg = ToolRegistry()
    for group in (
        build_web_tools(),
        build_doc_tools(),
        build_corpus_tools(),
        build_rag_tools(),
        build_calc_tools(),
    ):
        for spec in group:
            reg.register(spec)
    return reg


__all__ = [
    "DEFAULT_UPLOAD_DIR",
    "ToolContext",
    "ToolOutput",
    "ToolRegistry",
    "ToolSpec",
    "build_default_registry",
    "load_uploaded_document",
    "validate_url",
]
