"""资料权威性与时效性评估打分引擎。

为全网搜索结果、校内通知、官方网页、解析文档给出可解释的结构化评分：
  · authority_score (0–100) & authority_tier (S / A / B / C) & authority_reason
  · freshness_score (0–100) & freshness_label（最新 / 半年内 / 一年内 / 较早 / 可能已过期 / 已过期 / 日期未知）
  · trust_score     (0–100) = 0.62 * authority_score + 0.38 * freshness_score

同时提供 `match_authority_sources(query)`，当用户搜索 iGEM、iGEM-SCAU、生命科学竞赛、
挑战杯、国创大赛等主题时，直接返回对应的权威官网与战队官网入口，支持 Agent 定向检索。
"""
from __future__ import annotations

import datetime
import json
import re
import urllib.parse
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from ..core.config import ROOT

AUTHORITY_FILE = ROOT / "seed" / "authority_sources.json"

_DATE_FULL_RE = re.compile(r"(20\d{2})\s*[-/年.]\s*(\d{1,2})\s*[-/月.]\s*(\d{1,2})")
_DATE_YM_RE = re.compile(r"(20\d{2})\s*[-/年.]\s*(\d{1,2})(?:\s*月)?")
_URL_YMD_RE = re.compile(r"/(20\d{2})/(\d{2})(\d{2})/")
_URL_YEAR_RE = re.compile(r"(?:^|[/.\-_])(20[12]\d)(?:[/.\-_]|$)")
_YEAR_RE = re.compile(r"(20[12]\d)\s*(?:年|届)?")


@dataclass(frozen=True)
class SourceScore:
    authority_score: int
    authority_tier: str       # S | A | B | C
    authority_reason: str
    freshness_score: int
    freshness_label: str
    extracted_date: str       # YYYY-MM-DD 或 YYYY 或 ""
    trust_score: float        # 0–100 综合分
    stale: bool

    def badge_text(self) -> str:
        return (
            f"综合 {self.trust_score:.1f}分"
            f"（权威 {self.authority_tier}·{self.authority_score}｜"
            f"时效 {self.freshness_score}·{self.freshness_label}）"
        )

    def as_dict(self) -> dict:
        return {
            "authority_score": self.authority_score,
            "authority_tier": self.authority_tier,
            "authority_reason": self.authority_reason,
            "freshness_score": self.freshness_score,
            "freshness_label": self.freshness_label,
            "extracted_date": self.extracted_date,
            "trust_score": self.trust_score,
            "stale": self.stale,
        }


@lru_cache(maxsize=4)
def load_authority_config(path: str | Path | None = None) -> dict:
    p = Path(path) if path else AUTHORITY_FILE
    if not p.is_file():
        return {"sources": [], "domain_rules": {}}
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception:
        return {"sources": [], "domain_rules": {}}


def _host_matches(host: str, domain: str) -> bool:
    h = (host or "").lower().split(":")[0]
    d = (domain or "").lower().lstrip(".")
    return h == d or h.endswith("." + d)


def match_authority_sources(query: str, *, limit: int = 5) -> list[dict]:
    """根据用户查询匹配对应的全网权威官网（如搜 iGEM → iGEM 官网 + iGEM-SCAU 战队官网）。"""
    q = (query or "").strip().lower()
    if not q:
        return []
    cfg = load_authority_config()
    scored: list[tuple[float, dict]] = []
    for src in cfg.get("sources") or []:
        score = 0.0
        name_l = str(src.get("name") or "").lower()
        desc_l = str(src.get("can_find") or "").lower()
        kws = [str(k).lower() for k in (src.get("keywords") or [])]
        for kw in kws:
            if kw and kw in q:
                score += 6.0 if len(kw) >= 4 else 4.0
            elif kw and q in kw:
                score += 3.0
        for tok in re.split(r"[\s,，、；;]+", q):
            if len(tok) < 2:
                continue
            if tok in name_l:
                score += 3.0
            if tok in desc_l:
                score += 1.0
        if score > 0:
            scored.append((score, src))
    scored.sort(key=lambda x: (-x[0], -int(x[1].get("score") or 0)))
    return [s for _, s in scored[:limit]]


def extract_date(pub_date: str = "", url: str = "", title: str = "", snippet: str = "") -> tuple[datetime.date | None, str]:
    """尽力从发布日期、URL、标题、摘要中提取日期（优先明确日期，其次年份）。"""
    today = datetime.date.today()

    def try_date(y: int, m: int, d: int) -> datetime.date | None:
        if not (2005 <= y <= today.year + 1):
            return None
        try:
            return datetime.date(y, m, d)
        except ValueError:
            return None

    # 1. 显式 pub_date
    if pub_date:
        m = _DATE_FULL_RE.search(pub_date)
        if m:
            dt = try_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            if dt:
                return dt, dt.isoformat()
        m = _DATE_YM_RE.search(pub_date)
        if m:
            dt = try_date(int(m.group(1)), int(m.group(2)), 15)
            if dt:
                return dt, f"{dt.year:04d}-{dt.month:02d}"

    # 2. URL 中的日期（如 /2026/1124/ 或 2025.igem.wiki）
    if url:
        m = _URL_YMD_RE.search(url)
        if m:
            dt = try_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            if dt:
                return dt, dt.isoformat()
        m = _URL_YEAR_RE.search(url)
        if m:
            y = int(m.group(1))
            if 2010 <= y <= today.year + 1:
                # 仅年份：按年中估算，若是今年则不超过今天
                dt = min(datetime.date(y, 7, 1), today) if y <= today.year else datetime.date(y, 1, 1)
                return dt, str(y)

    # 3. 标题或摘要里的明确日期
    blob = f"{title} {snippet}"
    m = _DATE_FULL_RE.search(blob)
    if m:
        dt = try_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if dt:
            return dt, dt.isoformat()

    # 4. 标题里的年份（取最新合理年份，如“2026年挑战杯”）
    years = [int(y) for y in _YEAR_RE.findall(title or "") if 2010 <= int(y) <= today.year + 1]
    if years:
        y = max(years)
        dt = min(datetime.date(y, 7, 1), today) if y <= today.year else datetime.date(y, 1, 1)
        return dt, str(y)

    return None, ""


def score_authority(url: str, title: str = "", snippet: str = "", source: str = "web") -> tuple[int, str, str]:
    """计算资料权威性分（0–100）、等级（S/A/B/C）与中文理由。"""
    if source == "upload":
        return 90, "S", "用户上传的一手文档"

    u = (url or "").strip()
    p = urllib.parse.urlsplit(u)
    host = (p.hostname or "").lower()
    low_u = u.lower()
    blob = f"{title} {snippet}".lower()
    cfg = load_authority_config()
    rules = cfg.get("domain_rules") or {}

    # 0. 低质/营销降权信号
    low_kws = rules.get("low_trust_keywords") or []
    if any(k in blob for k in low_kws):
        return 32, "C", "包含营销/非官方商业特征词"

    # 1. 华南农业大学官方域
    if host == "scau.edu.cn" or host.endswith(".scau.edu.cn"):
        return 96, "S", "华南农业大学官方网站"

    # 2. 权威源清单精确匹配（如 iGEM 官网、iGEM-SCAU 战队 Wiki、CULSC 等）
    for src in cfg.get("sources") or []:
        domains = src.get("domains") or []
        if any(_host_matches(host, d) for d in domains):
            pats = src.get("url_patterns") or []
            if pats:
                if any(pat.lower() in low_u for pat in pats):
                    return int(src.get("score") or 94), str(src.get("tier") or "S"), str(src.get("name") or "权威官方站点")
                # 同域其他队伍 Wiki（如其他高校 *.igem.wiki）
                if host.endswith("igem.wiki"):
                    return 86, "A", "iGEM 官方托管战队 Wiki"
                continue
            return int(src.get("score") or 95), str(src.get("tier") or "S"), str(src.get("name") or "权威官方站点")

    # 3. 通用域名层级规则
    for suf in rules.get("tier_s_suffixes") or []:
        if _host_matches(host, suf):
            return 95, "S", "政府/官方机构网站"
    for dom in rules.get("tier_s_exact") or []:
        if _host_matches(host, dom):
            return 93, "S", "权威赛事/学术官方网站"

    for suf in rules.get("tier_a_suffixes") or []:
        if _host_matches(host, suf):
            return 86, "A", "高校或科研院所官方网站"
    for dom in rules.get("tier_a_exact") or []:
        if _host_matches(host, dom):
            return 82, "A", "权威赛事平台或主流学术/教育媒体"

    for dom in rules.get("tier_b_domains") or []:
        if _host_matches(host, dom):
            if host == "mp.weixin.qq.com" and any(k in blob for k in ("华南农业大学", "生命科学学院", "scau", "校团委", "本科生院")):
                return 74, "B", "微信公众号（含华农校内官方信号）"
            if host == "github.com":
                return 70, "B", "开源项目/代码仓库"
            return 60, "B", "社区/自媒体/综合资讯平台"

    if host.endswith(".org") or host.endswith(".org.cn"):
        return 76, "A", "行业学会/非营利组织官网"

    return 52, "C", "一般公网来源（建议与官网交叉核实）"


def score_freshness(
    pub_date: str = "",
    url: str = "",
    title: str = "",
    snippet: str = "",
    *,
    today: datetime.date | None = None,
) -> tuple[int, str, str, bool]:
    """计算时效性分（0–100）、标签、提取日期、是否可能过期（>18个月）。"""
    ref = today or datetime.date.today()
    dt, extracted = extract_date(pub_date, url, title, snippet)
    if dt is None:
        return 50, "日期未知", "", False

    days = (ref - dt).days
    if days <= 0:
        return 100, "最新", extracted, False
    if days <= 90:
        return 96, "最新", extracted, False
    if days <= 180:
        return 88, "半年内", extracted, False
    if days <= 365:
        return 78, "一年内", extracted, False
    if days <= 548:
        return 64, "1–1.5年", extracted, False
    if days <= 1095:
        return 42, "可能已过期", extracted, True
    return 22, "已过期", extracted, True


def evaluate_source(
    *,
    url: str,
    title: str = "",
    snippet: str = "",
    pub_date: str = "",
    source: str = "web",
    today: datetime.date | None = None,
) -> SourceScore:
    """综合评估一条资料的权威性与时效性。"""
    auth_score, auth_tier, auth_reason = score_authority(url, title, snippet, source=source)
    fresh_score, fresh_label, extracted, stale = score_freshness(
        pub_date, url, title, snippet, today=today
    )
    trust = round(0.62 * auth_score + 0.38 * fresh_score, 1)
    return SourceScore(
        authority_score=auth_score,
        authority_tier=auth_tier,
        authority_reason=auth_reason,
        freshness_score=fresh_score,
        freshness_label=fresh_label,
        extracted_date=extracted,
        trust_score=trust,
        stale=stale,
    )
