"""Agent 工具基础原语：协议、注册表、上下文与安全护栏（SSRF / 预算裁剪）。"""
from __future__ import annotations

import ipaddress
import socket
import threading
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ...calc import Calculator
from ...core.config import ROOT, Settings
from ...corpus.store import Store
from ..ledger import EvidenceLedger
from ..websearch import WebSearcher

DEFAULT_UPLOAD_DIR = ROOT / "data" / "uploads"
MAX_TOOL_OUTPUT_CHARS = 7000


@dataclass
class ToolOutput:
    """一次工具调用的返回值：text 送给模型，summary 给前端步骤条展示。"""

    text: str
    summary: str = ""
    ok: bool = True
    data: dict[str, Any] = field(default_factory=dict)


ToolHandler = Callable[["ToolContext", dict[str, Any]], ToolOutput]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    label: str
    description: str
    parameters: dict[str, Any]
    handler: ToolHandler

    def as_openai_tool(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


@dataclass
class ToolContext:
    store: Store | None
    searcher: WebSearcher | None
    calculator: Calculator | None
    settings: Settings
    ledger: EvidenceLedger
    upload_dir: Path = field(default_factory=lambda: DEFAULT_UPLOAD_DIR)
    calc_context: dict[str, Any] = field(default_factory=dict)
    cancel_event: threading.Event | None = None
    allow_local_urls: bool = False
    rag: Any = None
    budget: Any = None
    user_question: str = ""
    _auth_session: Any = field(default=None, repr=False)

    @property
    def cancelled(self) -> bool:
        return bool(self.cancel_event is not None and self.cancel_event.is_set())

    def get_auth_session(self):
        """按需懒加载统一身份认证会话（只读已有凭据/Cookie，永不泄露给 LLM）。"""
        if self._auth_session is not None:
            return self._auth_session
        try:
            from ...crawl.auth import AuthSession

            sess = AuthSession(settings=self.settings.auth)
            if sess.has_cookies() or sess.has_credentials():
                self._auth_session = sess
                return sess
        except Exception:
            return None
        return None


def validate_url(url: str, *, allow_local: bool = False) -> tuple[bool, str]:
    """基础 SSRF 防护：只允许 http/https，默认拦截本机与私网地址。"""
    u = (url or "").strip()
    if not u:
        return False, "URL 不能为空"
    p = urllib.parse.urlsplit(u)
    if p.scheme.lower() not in ("http", "https"):
        return False, f"仅支持 http/https 协议，拒绝：{p.scheme or '空协议'}"
    host = (p.hostname or "").strip().lower()
    if not host:
        return False, "URL 缺少主机名"
    if allow_local:
        return True, ""

    if host in ("localhost", "0.0.0.0") or host.endswith(".local") or host.endswith(".internal"):
        return False, f"安全限制：不允许访问本机或内网地址（{host}）"

    # 若 host 直接是 IP
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False, f"安全限制：不允许访问私网/环回地址（{host}）"
        return True, ""
    except ValueError:
        pass

    # 对域名做一次轻量 DNS 校验：拦截解析到本机环回或云元数据链路本地地址的域名，
    # 不拦截校园内网或本机代理/TUN 虚拟段（如 198.18.x.x / 校园网内网解析的 *.scau.edu.cn）。
    try:
        infos = socket.getaddrinfo(host, None)
        for info in infos[:4]:
            addr = info[4][0]
            ip = ipaddress.ip_address(addr)
            if ip.is_loopback or ip.is_link_local:
                return False, f"安全限制：域名 {host} 解析到本机或链路本地地址（{addr}）"
    except Exception:
        pass
    return True, ""


def truncate_output(text: str, limit: int = MAX_TOOL_OUTPUT_CHARS) -> str:
    if not text or len(text) <= limit:
        return text
    cut = text[:limit].rstrip()
    return f"{cut}\n\n…（输出过长，已截断至 {limit} 字符；如需查看后续内容请缩小范围或分页/分片读取）"


class ToolRegistry:
    """工具集合：生成 OpenAI schema 并负责安全分发执行。"""

    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return list(self._tools)

    def specs(self) -> list[ToolSpec]:
        return list(self._tools.values())

    def openai_schemas(self) -> list[dict[str, Any]]:
        return [s.as_openai_tool() for s in self._tools.values()]

    def execute(self, name: str, ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
        spec = self._tools.get(name)
        if spec is None:
            avail = "、".join(self._tools)
            return ToolOutput(
                text=f"错误：未知工具 `{name}`。可用工具：{avail}",
                summary=f"未知工具 {name}",
                ok=False,
            )
        if ctx.cancelled:
            return ToolOutput(text="任务已被用户取消。", summary="已取消", ok=False)
        try:
            out = spec.handler(ctx, args or {})
            out_limit = (
                int(ctx.budget.tool_output_chars)
                if ctx.budget is not None and getattr(ctx.budget, "tool_output_chars", 0)
                else MAX_TOOL_OUTPUT_CHARS
            )
            out.text = truncate_output(out.text, limit=out_limit)
            return out
        except Exception as e:  # noqa: BLE001 - 工具异常不击穿 Agent 主循环
            msg = f"工具 `{name}` 执行失败：{type(e).__name__}: {e}"
            return ToolOutput(text=msg, summary=f"执行失败（{type(e).__name__}）", ok=False)
