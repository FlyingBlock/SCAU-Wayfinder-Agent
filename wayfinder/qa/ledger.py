"""证据账本与文档缓存：Agent 循环期间统一登记每份外部事实并分配 [n] 引用号。

职责：
  1. 维护 `Evidence` 列表（按归一化 URL 去重、保序分配稳定编号 1..N），
     工具层把网页、校内通知、解析后的文档写入账本，立即拿到 `[n]` 交给 LLM 引用；
  2. 循环结束后直接导出 `citations` 与 `evidence` 给 `cards.build_cards()`，
     保证右侧「引用来源」栏与底部确定性「活动/附件/时间」卡片继续零幻觉工作；
  3. 缓存本次对话解析过的远程/本地长文档正文，支持分片读取与文内关键词搜索，
     避免重复下载或撑爆模型上下文窗口。
"""
from __future__ import annotations

import datetime
import hashlib
import re
import threading
from dataclasses import dataclass, field

from ..core.urls import normalize_url
from .scoring import evaluate_source


@dataclass
class Evidence:
    n: int
    title: str
    url: str
    pub_date: str = ""
    snippet: str = ""
    source: str = "site"          # site | web | upload
    article_id: int = 0
    topic: str = ""
    college: str = ""
    site_name: str = ""
    score: float = 0.0
    body: str = ""
    stale: bool = False
    #: 权威性与时效性评分（由 scoring.evaluate_source 自动填充）
    authority_score: int = 0
    authority_tier: str = ""
    authority_reason: str = ""
    freshness_score: int = 0
    freshness_label: str = ""
    trust_score: float = 0.0
    #: 命中的附件（附件正文参与检索时记录，卡片层据此展示「这条信息来自哪个附件」）
    attach_hits: list[dict] = field(default_factory=list)

    @property
    def age_days(self) -> int | None:
        if not self.pub_date:
            return None
        try:
            d = datetime.date.fromisoformat(self.pub_date[:10])
        except ValueError:
            return None
        return (datetime.date.today() - d).days


@dataclass
class CachedDocument:
    """一份已解析的文档（远程附件 / 网页文档 / 用户上传文件）。"""

    doc_id: str
    name: str
    kind: str
    source_url: str = ""
    parser: str = ""
    text: str = ""
    pages: int = 0
    tables: int = 0
    images: int = 0
    ocr_used: int = 0
    note: str = ""
    error: str = ""
    bytes: int = 0
    evidence_n: int = 0

    def outline(self) -> dict:
        headings: list[str] = []
        for line in self.text.splitlines():
            s = line.strip()
            if not s:
                continue
            if (
                s.startswith("===== ")
                or re.match(r"^[一二三四五六七八九十]+[、.．]", s)
                or re.match(r"^第[一二三四五六七八九十\d]+[章条页节]", s)
                or re.match(r"^\d+\.\s*\S+", s)
            ):
                headings.append(s[:80])
                if len(headings) >= 24:
                    break
        return {
            "doc_id": self.doc_id,
            "name": self.name,
            "kind": self.kind,
            "parser": self.parser,
            "chars": len(self.text),
            "pages": self.pages,
            "tables": self.tables,
            "images": self.images,
            "ocr_used": self.ocr_used,
            "note": self.note,
            "error": self.error,
            "evidence_n": self.evidence_n,
            "headings": headings,
        }

    def read_chunk(self, offset: int = 0, max_chars: int = 3500) -> dict:
        total = len(self.text)
        start = max(0, min(int(offset or 0), total))
        limit = max(300, min(int(max_chars or 3500), 12000))
        chunk = self.text[start : start + limit]
        return {
            "doc_id": self.doc_id,
            "name": self.name,
            "offset": start,
            "end": start + len(chunk),
            "total_chars": total,
            "has_more": (start + len(chunk)) < total,
            "text": chunk,
        }

    def search(self, query: str, *, max_hits: int = 6, window: int = 240) -> list[dict]:
        q = (query or "").strip()
        if not q or not self.text:
            return []
        terms = [t for t in re.split(r"[\s,，、；;]+", q) if t]
        if not terms:
            return []
        text = self.text
        low = text.lower()
        hits: list[dict] = []
        used_ranges: list[tuple[int, int]] = []

        # 优先精确匹配完整短语，再按关键词分别扫描
        patterns = [q.lower()] + [t.lower() for t in terms if t.lower() != q.lower()]
        for pat in patterns:
            pos = 0
            while len(hits) < max_hits:
                idx = low.find(pat, pos)
                if idx < 0:
                    break
                pos = idx + max(len(pat), 1)
                s = max(0, idx - window // 2)
                e = min(len(text), idx + len(pat) + window)
                if any(not (e < us or s > ue) for us, ue in used_ranges):
                    continue
                used_ranges.append((s, e))
                snippet = text[s:e].strip()
                if s > 0:
                    snippet = "…" + snippet
                if e < len(text):
                    snippet = snippet + "…"
                hits.append({"offset": s, "match": pat, "snippet": snippet})
            if len(hits) >= max_hits:
                break
        return hits


class EvidenceLedger:
    """线程安全的会话级证据账本与文档缓存。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._items: list[Evidence] = []
        self._by_key: dict[str, Evidence] = {}
        self._docs: dict[str, CachedDocument] = {}

    @staticmethod
    def _key(url: str, fallback: str = "") -> str:
        u = (url or "").strip()
        if u.startswith(("http://", "https://")):
            try:
                return normalize_url(u)
            except Exception:
                return u
        return u or fallback

    def add(
        self,
        *,
        title: str,
        url: str,
        source: str = "web",
        pub_date: str = "",
        snippet: str = "",
        body: str = "",
        article_id: int = 0,
        topic: str = "",
        college: str = "",
        site_name: str = "",
        score: float = 1.0,
        attach_hits: list[dict] | None = None,
    ) -> Evidence:
        key = self._key(url, fallback=f"{source}:{title}")
        with self._lock:
            existing = self._by_key.get(key)
            if existing is not None:
                if title and (not existing.title or len(title) > len(existing.title)):
                    existing.title = title
                if pub_date and not existing.pub_date:
                    existing.pub_date = pub_date
                if body and len(body) > len(existing.body):
                    existing.body = body
                if snippet and len(snippet) > len(existing.snippet):
                    existing.snippet = snippet
                if article_id and not existing.article_id:
                    existing.article_id = article_id
                if college and not existing.college:
                    existing.college = college
                if site_name and not existing.site_name:
                    existing.site_name = site_name
                if topic and not existing.topic:
                    existing.topic = topic
                if attach_hits:
                    existing.attach_hits.extend(attach_hits)
                existing.score = max(existing.score, score)
                sc = evaluate_source(
                    url=existing.url,
                    title=existing.title,
                    snippet=existing.snippet or existing.body[:400],
                    pub_date=existing.pub_date,
                    source=existing.source,
                )
                if not existing.pub_date and sc.extracted_date:
                    existing.pub_date = sc.extracted_date
                existing.authority_score = sc.authority_score
                existing.authority_tier = sc.authority_tier
                existing.authority_reason = sc.authority_reason
                existing.freshness_score = sc.freshness_score
                existing.freshness_label = sc.freshness_label
                existing.trust_score = sc.trust_score
                existing.stale = sc.stale or bool(
                    existing.age_days is not None and existing.age_days > 548
                )
                return existing

            sc = evaluate_source(
                url=(url or "").strip(),
                title=(title or "").strip(),
                snippet=(snippet or body[:400] or "").strip(),
                pub_date=(pub_date or "").strip(),
                source=source,
            )
            eff_date = (pub_date or "").strip() or sc.extracted_date
            ev = Evidence(
                n=len(self._items) + 1,
                title=(title or url or "未命名来源").strip(),
                url=(url or "").strip(),
                pub_date=eff_date,
                snippet=(snippet or body[:600] or "").strip(),
                source=source,
                article_id=int(article_id or 0),
                topic=(topic or "").strip(),
                college=(college or "").strip(),
                site_name=(site_name or "").strip(),
                score=float(score),
                body=(body or "").strip(),
                stale=sc.stale,
                authority_score=sc.authority_score,
                authority_tier=sc.authority_tier,
                authority_reason=sc.authority_reason,
                freshness_score=sc.freshness_score,
                freshness_label=sc.freshness_label,
                trust_score=sc.trust_score,
                attach_hits=list(attach_hits or []),
            )
            self._items.append(ev)
            self._by_key[key] = ev
            return ev

    def items(self) -> list[Evidence]:
        with self._lock:
            return list(self._items)

    def count(self) -> int:
        with self._lock:
            return len(self._items)

    def put_document(self, doc: CachedDocument) -> CachedDocument:
        with self._lock:
            self._docs[doc.doc_id] = doc
            return doc

    def get_document(self, doc_id: str) -> CachedDocument | None:
        with self._lock:
            return self._docs.get((doc_id or "").strip())

    def list_documents(self) -> list[CachedDocument]:
        with self._lock:
            return list(self._docs.values())

    @staticmethod
    def make_doc_id(prefix: str, key: str) -> str:
        digest = hashlib.sha1((key or "").encode("utf-8", "ignore")).hexdigest()[:10]
        return f"{prefix}:{digest}"
