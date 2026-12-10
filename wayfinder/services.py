"""进程级服务容器：只负责按配置提供领域依赖。

由 :func:`wayfinder.app.build_services` 构造，API 层通过它取得 Store、
Calculator、Searcher、LLM、Agent、附件目录与赛事刷新用例，而不是各自
import 全局 ``SETTINGS``。OCR/登录配置在 ``Settings.ocr`` / ``Settings.auth``。

Store 仍然按请求创建：SQLite 连接不能跨线程共享，且采集写入后下一次请求
应立即看到新数据。其余对象默认是轻量工厂，测试可以替换成假实现。
"""
from __future__ import annotations

from typing import Callable

from .calc import Calculator
from .core.config import LLMSettings, Settings
from .corpus.store import Store
from .qa.agent import Agent
from .qa.llm import LLM
from .qa.websearch import WebSearcher

StoreFactory = Callable[[], Store]
CalculatorFactory = Callable[[], Calculator]
SearcherFactory = Callable[[], WebSearcher]
LLMFactory = Callable[[LLMSettings | None], LLM]
AgentFactory = Callable[[Store], Agent]


class Services:
    """一次进程运行所需的全部依赖入口。

    ``settings`` 是唯一配置源；API 层不应再 import ``core.config.SETTINGS``。
    工厂参数用于测试或多实例部署，默认工厂只依赖传入的 ``settings``。
    """

    def __init__(
        self,
        settings: Settings,
        *,
        store_factory: StoreFactory | None = None,
        calculator_factory: CalculatorFactory | None = None,
        searcher_factory: SearcherFactory | None = None,
        llm_factory: LLMFactory | None = None,
        agent_factory: AgentFactory | None = None,
    ) -> None:
        self.settings = settings
        self._store_factory = store_factory or (lambda: Store(settings.crawl.db_path))
        self._calculator_factory = calculator_factory or Calculator
        self._searcher_factory = searcher_factory or (
            lambda: WebSearcher(settings.search)
        )
        self._llm_factory = llm_factory or (
            lambda override=None: LLM(override or settings.llm)
        )
        self._agent_factory = agent_factory

    def store(self) -> Store:
        """每个请求新建连接：SQLite 连接不跨线程共享。"""
        return self._store_factory()

    def calculator(self) -> Calculator:
        """计算器构造很便宜（只读 JSON），改数据后下一次请求即生效。"""
        return self._calculator_factory()

    def searcher(self) -> WebSearcher:
        return self._searcher_factory()

    def llm_client(self, settings: LLMSettings | None = None) -> LLM:
        """LLM 客户端。可传入临时配置用于「测试连接」，不影响当前设置。"""
        return self._llm_factory(settings)

    def llm(self) -> LLM:
        return self.llm_client()

    def agent(self, store: Store) -> Agent:
        if self._agent_factory is not None:
            return self._agent_factory(store)
        try:
            calc = self.calculator()
        except Exception:
            calc = None
        return Agent(store, self.llm(), self.searcher(), self.settings, calculator=calc)

    def attachment_dir(self):
        """附件落盘目录；API 只通过容器取路径，不直接 import documents。"""
        from .documents.attachments import ATTACH_DIR

        return ATTACH_DIR

    def upload_dir(self):
        """对话上传文档的暂存目录（按 crawl.data_dir 隔离，测试不污染真实数据）。"""
        d = self.settings.crawl.data_dir / "uploads"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def save_upload(self, name: str, data: bytes, *, max_bytes: int = 25_000_000) -> dict:
        """校验、落盘并解析一份用户上传的文档（Word/Excel/PPT/PDF/TXT/图片/ZIP）。"""
        import hashlib
        import json
        import time

        from .documents import docparse
        from .documents.attachments import safe_stem

        if not data:
            return {"ok": False, "error": "文件内容为空"}
        if len(data) > max_bytes:
            return {"ok": False, "error": f"文件过大（上限 {max_bytes // 1_000_000} MB）"}

        clean_name = safe_stem(name or "document.txt")
        digest = hashlib.sha1(data).hexdigest()[:12]
        fid = f"{int(time.time())}_{digest}"
        up_dir = self.upload_dir()
        stored_name = f"{fid}_{clean_name}"
        bin_path = up_dir / stored_name
        bin_path.write_bytes(data)

        parsed = docparse.parse_bytes(data, clean_name, use_ocr=self.settings.ocr.configured)
        meta = {
            "file_id": fid,
            "doc_id": f"upload:{fid}",
            "name": name or clean_name,
            "stored": stored_name,
            "kind": parsed.kind or docparse.ext_of(clean_name),
            "bytes": len(data),
            "chars": len(parsed.text),
            "pages": parsed.pages,
            "tables": len(parsed.tables),
            "images": len(parsed.images),
            "ocr_used": parsed.ocr_used,
            "parser": parsed.parser,
            "note": parsed.note,
            "error": parsed.error,
            "text": parsed.text,
        }
        (up_dir / f"{fid}.json").write_text(
            json.dumps(meta, ensure_ascii=False), encoding="utf-8"
        )
        return {
            "ok": not bool(parsed.error),
            "file_id": fid,
            "doc_id": f"upload:{fid}",
            "name": meta["name"],
            "kind": meta["kind"],
            "bytes": meta["bytes"],
            "chars": meta["chars"],
            "pages": meta["pages"],
            "tables": meta["tables"],
            "images": meta["images"],
            "ocr_used": meta["ocr_used"],
            "parser": meta["parser"],
            "note": meta["note"],
            "error": meta["error"],
            "preview": (parsed.text or "")[:240],
        }

    def official_channels(
        self,
        query: str = "",
        *,
        category: str = "",
        unit: str = "",
        scope: str = "",
        limit: int = 100,
    ) -> list[dict]:
        """查询华南农业大学官方通知/竞赛/活动列表页存档。"""
        from .qa import channels as ch_mod

        hits = ch_mod.find_channels(
            query, category=category, unit=unit, scope=scope, limit=limit
        )
        return [c.as_dict() for c in hits]

    def refresh_competitions(self, *, timeout: int = 12) -> dict:
        """联网刷新赛事名录，并让问答卡片缓存失效。"""
        from .integrations import competitions

        res = competitions.refresh(timeout=timeout)
        from .qa import cards

        cards.reset_cache()
        return res
