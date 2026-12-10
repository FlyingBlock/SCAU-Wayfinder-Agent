"""华南农业大学官方通知与活动列表页目录（seed/scau_notice_lists.json）。

即使本地语料库（crawler.db）为空，Agent 也可以先查这张存档清单：
  · 知道每个列表页能搜到什么（竞赛、教务、保研、奖助、讲座、各学院通知等）；
  · 拿到官方列表 URL 与备用分页 URL；
  · 搭配 browse_official_list 工具实时抓取最新通知并进一步精读正文/附件。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Iterable

from ..core.config import ROOT

DEFAULT_ARCHIVE_PATH = ROOT / "seed" / "scau_notice_lists.json"

CATEGORY_LABELS: dict[str, str] = {
    "competition": "竞赛与创新创业",
    "academic": "教务与推免培养",
    "student_affairs": "学工、活动与奖助",
    "research": "学术讲座与科研/研究生",
    "career": "就业、招聘与实习",
    "international": "国际交流与留学",
    "campus": "校园综合服务",
}


@dataclass(frozen=True)
class OfficialChannel:
    id: str
    unit: str
    title: str
    url: str
    alt_urls: tuple[str, ...] = ()
    category: str = "academic"
    scope: str = "university"
    priority: int = 2
    volume: str = ""
    pagination: str = "list{n}.htm"
    can_find: str = ""
    keywords: tuple[str, ...] = ()
    login_required: bool = False

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "unit": self.unit,
            "title": self.title,
            "url": self.url,
            "alt_urls": list(self.alt_urls),
            "category": self.category,
            "category_label": CATEGORY_LABELS.get(self.category, self.category),
            "scope": self.scope,
            "priority": self.priority,
            "volume": self.volume,
            "pagination": self.pagination,
            "can_find": self.can_find,
            "keywords": list(self.keywords),
            "login_required": self.login_required,
        }


def _tokens(text: str) -> list[str]:
    """切出中英文搜索词（中文 2-gram + 原词 + 英文数字词）。"""
    raw = (text or "").strip().lower()
    if not raw:
        return []
    parts = re.split(r"[\s,，、；;。！？!?/|·\-—]+", raw)
    out: list[str] = []
    seen: set[str] = set()

    def add(tok: str) -> None:
        if tok and tok not in seen:
            seen.add(tok)
            out.append(tok)

    for p in parts:
        if not p:
            continue
        add(p)
        cjk = re.findall(r"[\u4e00-\u9fff]+", p)
        for seg in cjk:
            if len(seg) >= 2:
                add(seg)
                for i in range(len(seg) - 1):
                    add(seg[i : i + 2])
    return out


@lru_cache(maxsize=4)
def load_channels(path: str | Path | None = None) -> tuple[OfficialChannel, ...]:
    p = Path(path) if path else DEFAULT_ARCHIVE_PATH
    if not p.is_file():
        return ()
    data = json.loads(p.read_text(encoding="utf-8-sig"))
    items = data.get("channels") or []
    out: list[OfficialChannel] = []
    for raw in items:
        if not isinstance(raw, dict) or not raw.get("url"):
            continue
        out.append(
            OfficialChannel(
                id=str(raw.get("id") or ""),
                unit=str(raw.get("unit") or ""),
                title=str(raw.get("title") or ""),
                url=str(raw.get("url") or "").strip(),
                alt_urls=tuple(str(u).strip() for u in (raw.get("alt_urls") or []) if u),
                category=str(raw.get("category") or "academic"),
                scope=str(raw.get("scope") or "university"),
                priority=int(raw.get("priority") or 2),
                volume=str(raw.get("volume") or ""),
                pagination=str(raw.get("pagination") or "list{n}.htm"),
                can_find=str(raw.get("can_find") or ""),
                keywords=tuple(str(k).strip() for k in (raw.get("keywords") or []) if k),
                login_required=bool(raw.get("login_required", False)),
            )
        )
    return tuple(out)


def find_channels(
    query: str = "",
    *,
    category: str = "",
    unit: str = "",
    scope: str = "",
    limit: int = 12,
    path: str | Path | None = None,
) -> list[OfficialChannel]:
    """按关键词、类别、学院/部门、级别检索官方通知列表页存档。"""
    channels = list(load_channels(path))
    if category:
        cat = category.strip().lower()
        channels = [c for c in channels if c.category.lower() == cat]
    if scope:
        sc = scope.strip().lower()
        channels = [c for c in channels if c.scope.lower() == sc]
    if unit:
        u = unit.strip().lower()
        channels = [c for c in channels if u in c.unit.lower() or any(u in k.lower() for k in c.keywords)]

    q = (query or "").strip().lower()
    if not q:
        channels.sort(key=lambda c: (c.priority, 0 if c.scope == "university" else 1, c.id))
        return channels[: max(1, min(limit, 30))]

    toks = _tokens(q)
    scored: list[tuple[float, OfficialChannel]] = []
    for c in channels:
        unit_l = c.unit.lower()
        title_l = c.title.lower()
        kw_l = " ".join(c.keywords).lower()
        desc_l = c.can_find.lower()
        url_l = (c.url + " " + " ".join(c.alt_urls)).lower()

        score = 0.0
        if q in unit_l or q in title_l:
            score += 8.0
        if q in kw_l:
            score += 6.0
        if q in desc_l:
            score += 4.0
        if q in url_l:
            score += 6.0

        for t in toks:
            if len(t) < 2:
                continue
            if t in unit_l:
                score += 3.0
            if t in title_l:
                score += 2.5
            if t in kw_l:
                score += 2.5
            if t in desc_l:
                score += 1.2
            if t in url_l:
                score += 1.5

        if score > 0:
            # 校级核心栏目与高优先级小幅加权
            score += (4 - min(c.priority, 3)) * 0.35
            if c.scope == "university":
                score += 0.25
            scored.append((score, c))

    scored.sort(key=lambda pair: (-pair[0], pair[1].priority, pair[1].id))
    return [c for _, c in scored[: max(1, min(limit, 30))]]


def find_channel_by_url_or_id(ref: str, *, path: str | Path | None = None) -> OfficialChannel | None:
    """按 id 或 URL 精确反查存档条目（便于自动补齐备用地址与单位名）。"""
    needle = (ref or "").strip().lower()
    if not needle:
        return None
    for c in load_channels(path):
        if c.id.lower() == needle or c.url.lower() == needle:
            return c
        if any(u.lower() == needle for u in c.alt_urls):
            return c
    return None


def summary_for_prompt(
    channels: Iterable[OfficialChannel] | None = None,
    *,
    max_items: int = 10,
) -> str:
    """给系统提示词的紧凑官方入口索引（校级高频入口 + 总栏目数）。"""
    all_ch = list(channels if channels is not None else load_channels())
    cap = max(2, min(int(max_items or 10), 12))
    uni = [c for c in all_ch if c.scope == "university" and c.priority == 1][:cap]
    lines = [
        f"系统内置了华南农业大学 {len(all_ch)} 个官方活动/竞赛/教务/学工/各学院通知列表页存档（含各列表能搜到什么的说明）。",
        "高频校级入口示例：",
    ]
    for c in uni:
        lines.append(f"  · [{c.id}] {c.unit}·{c.title}：{c.url}（{c.can_find[:46]}…）")
    lines.append("查询具体学院或主题列表页请调用 `list_official_channels`，实时抓取列表请调用 `browse_official_list`。")
    return "\n".join(lines)
