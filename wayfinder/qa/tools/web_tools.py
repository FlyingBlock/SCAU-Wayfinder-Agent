"""网页与官方通知列表工具：官方栏目存档检索、列表实时浏览、公网搜索、网页全文抓取。"""
from __future__ import annotations

import html as htmlmod
import re
import urllib.parse
from typing import Any

from ...crawl.fetcher import Fetcher, is_scau
from ...crawl.parse import ANCHOR_RE, HREF_RE, html_to_text, parse_article, parse_list, strip_tags
from .. import channels as ch_mod
from ..scoring import evaluate_source, match_authority_sources
from .base import ToolContext, ToolOutput, ToolSpec, validate_url

_WEB_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0 Safari/537.36"
)
_DOC_EXT_RE = re.compile(
    r"\.(pdf|docx?|xlsx?|pptx?|txt|csv|zip|rar|png|jpe?g)(?:$|[?#])",
    re.I,
)


def _make_fetcher(ctx: ToolContext, *, use_auth: bool = False, url: str = "") -> Fetcher:
    auth = None
    if use_auth and (is_scau(url) or ctx.allow_local_urls):
        auth = ctx.get_auth_session()
    return Fetcher(
        user_agent=_WEB_UA,
        timeout=18,
        retries=1,
        delay=0.15,
        jitter=0.1,
        auth_session=auth,
    )


def _is_scau_or_local(url: str, ctx: ToolContext) -> bool:
    return is_scau(url) or ctx.allow_local_urls


def _next_list_url(list_url: str, page_no: int) -> str:
    """生成 Webplus 列表页第 N 页地址（兼容 list.htm / list1.psp / list1.htm）。"""
    if page_no <= 1:
        return list_url
    m = re.search(r"list\d*\.(htm|psp)$", list_url, re.I)
    if m:
        ext = m.group(1)
        return re.sub(r"list\d*\.(?:htm|psp)$", f"list{page_no}.{ext}", list_url, flags=re.I)
    if list_url.endswith("/"):
        return f"{list_url}list{page_no}.htm"
    return list_url


def _generic_list_links(html: str, page_url: str, limit: int = 30) -> list[dict]:
    """当目标页不是标准 Webplus `cXXaYY/page.htm` 结构（如就业网 / 通用列表页）时提取条目链接。"""
    out: list[dict] = []
    seen: set[str] = set()
    base_host = urllib.parse.urlsplit(page_url).netloc.lower()
    for m in ANCHOR_RE.finditer(html):
        attrs, inner = m.group(1), m.group(2)
        hm = HREF_RE.search(attrs)
        if not hm:
            continue
        href = htmlmod.unescape(hm.group(1).strip())
        if not href or href.startswith(("javascript:", "mailto:", "#", "tel:")):
            continue
        full = urllib.parse.urljoin(page_url, href)
        full = urllib.parse.urlsplit(full)._replace(fragment="").geturl()
        if full in seen or full == page_url:
            continue
        title = re.sub(r"\s+", " ", strip_tags(inner)).strip()
        if len(title) < 6 or len(title) > 140:
            continue
        # 优先保留同域链接
        if urllib.parse.urlsplit(full).netloc.lower() != base_host:
            continue
        seen.add(full)
        tail = html[m.end() : m.end() + 180]
        dm = re.search(r"\d{4}[-/年.]\d{1,2}[-/月.]\d{1,2}", tail)
        out.append({"title": title, "url": full, "pub_date": dm.group(0) if dm else ""})
        if len(out) >= limit:
            break
    return out


# --------------------------------------------------------------------------- #
# 1. list_official_channels
# --------------------------------------------------------------------------- #
def _handle_list_official_channels(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
    query = str(args.get("query") or "").strip()
    category = str(args.get("category") or "").strip()
    unit = str(args.get("unit") or "").strip()
    scope = str(args.get("scope") or "").strip()
    limit = max(1, min(int(args.get("limit") or 10), 25))

    hits = ch_mod.find_channels(
        query, category=category, unit=unit, scope=scope, limit=limit
    )
    if not hits:
        # 兜底返回高优先级校级入口
        hits = ch_mod.find_channels("", scope="university", limit=8)
        prefix = f"未精确匹配「{query or unit or category}」，以下是最常用的校级官方通知列表页：\n"
    else:
        prefix = f"找到 {len(hits)} 个华南农业大学官方通知/活动列表页存档：\n"

    lines = [prefix]
    for i, c in enumerate(hits, 1):
        alt = f"（备用：{', '.join(c.alt_urls[:2])}）" if c.alt_urls else ""
        vol = f"｜规模：{c.volume}" if c.volume else ""
        lines.append(
            f"{i}. [{c.id}] {c.unit} · {c.title}（{ch_mod.CATEGORY_LABELS.get(c.category, c.category)}{vol}）\n"
            f"   URL：{c.url}{alt}\n"
            f"   可搜内容：{c.can_find}"
        )

    # 同步匹配全网权威官网（如 iGEM 官网、iGEM-SCAU 战队官网、CULSC 等）
    auth_hits = match_authority_sources(query or unit, limit=4) if (query or unit) else []
    if auth_hits:
        lines.append("\n匹配到的全网权威官网/战队官网（可直接用 `web_search(site_domain=...)` 或 `fetch_webpage` 抓取）：")
        for s in auth_hits:
            doms = "、".join((s.get("domains") or [])[:3])
            urls_s = " ；".join((s.get("urls") or [])[:3])
            lines.append(
                f"  - [{s.get('tier','S')}级·{s.get('score',95)}分] {s.get('name')}（域名：{doms}）\n"
                f"    直达入口：{urls_s}\n"
                f"    可查内容：{s.get('can_find','')}"
            )

    lines.append("\n提示：华农列表页可用 `browse_official_list` 实时抓取；全网权威官网可用 `web_search`（支持 `site_domain` 定向）或 `fetch_webpage` 直接抓取。")
    return ToolOutput(
        text="\n".join(lines),
        summary=f"匹配 {len(hits)} 个校内列表 / {len(auth_hits)} 个权威官网",
        data={"count": len(hits), "authority_count": len(auth_hits), "ids": [c.id for c in hits]},
    )


# --------------------------------------------------------------------------- #
# 2. browse_official_list
# --------------------------------------------------------------------------- #
def _handle_browse_official_list(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
    ref = str(args.get("url_or_id") or args.get("url") or "").strip()
    keyword = str(args.get("keyword") or "").strip()
    pages = max(1, min(int(args.get("pages") or 2), 4))
    use_auth = bool(args.get("use_auth", False))

    if not ref:
        return ToolOutput(text="请提供官方列表页的 id（如 `jwc-notices`）或 URL。", summary="缺少参数", ok=False)

    ch = ch_mod.find_channel_by_url_or_id(ref)
    candidates: list[str] = []
    if ch is not None:
        candidates = [ch.url, *ch.alt_urls]
        unit_label = f"{ch.unit} · {ch.title}"
    else:
        candidates = [ref]
        unit_label = ref

    for u in candidates:
        ok, err = validate_url(u, allow_local=ctx.allow_local_urls)
        if not ok:
            return ToolOutput(text=f"URL 校验未通过：{err}", summary="URL 被拦截", ok=False)

    f = _make_fetcher(ctx, use_auth=use_auth, url=candidates[0])
    chosen_url = ""
    items: list[dict] = []
    max_page_seen = 1
    errors: list[str] = []

    for base_url in candidates:
        res = f.fetch(base_url, check_robots=False)
        if not res.ok or not res.text:
            errors.append(f"{base_url} -> {res.error or f'HTTP {res.status}'}")
            continue
        parsed = parse_list(res.text, res.final_url or base_url)
        page_items = [
            {
                "title": it.title,
                "url": it.url,
                "pub_date": it.pub_date.isoformat() if it.pub_date else it.date_text,
            }
            for it in parsed.items
        ]
        if not page_items:
            page_items = _generic_list_links(res.text, res.final_url or base_url)
        if page_items:
            chosen_url = res.final_url or base_url
            max_page_seen = max(parsed.max_page, 1)
            items.extend(page_items)
            # 翻页抓后续 1~(pages-1) 页
            for pno in range(2, min(pages, max_page_seen) + 1):
                if ctx.cancelled:
                    break
                nxt_url = _next_list_url(chosen_url, pno)
                if nxt_url == chosen_url:
                    break
                r2 = f.fetch(nxt_url, check_robots=False)
                if not r2.ok or not r2.text:
                    break
                p2 = parse_list(r2.text, r2.final_url or nxt_url)
                for it in p2.items:
                    items.append({
                        "title": it.title,
                        "url": it.url,
                        "pub_date": it.pub_date.isoformat() if it.pub_date else it.date_text,
                    })
            break
        errors.append(f"{base_url} -> 页面未提取到列表条目")

    if not items:
        return ToolOutput(
            text=f"未能从 {unit_label} 抓取到通知条目。\n尝试记录：\n- " + "\n- ".join(errors),
            summary="列表抓取为空",
            ok=False,
        )

    # 去重
    deduped: list[dict] = []
    seen_u: set[str] = set()
    for it in items:
        if it["url"] in seen_u:
            continue
        seen_u.add(it["url"])
        deduped.append(it)

    filtered = deduped
    kw_note = ""
    if keyword:
        terms = [t.lower() for t in re.split(r"[\s,，、；;]+", keyword) if t]
        matched = [
            it for it in deduped
            if any(t in (it["title"] or "").lower() for t in terms)
        ]
        if matched:
            filtered = matched
            kw_note = f"（按关键词「{keyword}」筛选命中 {len(matched)}/{len(deduped)} 条）"
        else:
            kw_note = f"（当前前 {pages} 页未匹配关键词「{keyword}」，已展示最新条目供判断或翻更多页）"

    # 把列表页本身及前几条高价值链接不强行占满证据，而是仅把列表页登记或由 fetch_webpage 登记正文
    lines = [
        f"官方列表：{unit_label}",
        f"抓取地址：{chosen_url}（共 {max_page_seen} 页，本次已读前 {min(pages, max_page_seen)} 页）{kw_note}",
        "",
    ]
    for i, it in enumerate(filtered[:30], 1):
        d = f"[{it['pub_date']}] " if it.get("pub_date") else ""
        lines.append(f"{i}. {d}{it['title']}\n   URL: {it['url']}")
    lines.append("\n提示：挑最相关的通知调用 `fetch_webpage` 读取完整正文与附件链接。")
    return ToolOutput(
        text="\n".join(lines),
        summary=f"实时抓取 {unit_label}：{len(filtered)} 条",
        data={"url": chosen_url, "count": len(filtered), "total_scanned": len(deduped)},
    )


# --------------------------------------------------------------------------- #
# 3. web_search
# --------------------------------------------------------------------------- #
def _handle_web_search(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
    query = str(args.get("query") or "").strip()
    site_domain = str(args.get("site_domain") or "").strip().lower()
    top_k = max(1, min(int(args.get("top_k") or 6), 10))
    if not query:
        return ToolOutput(text="搜索关键词不能为空。", summary="空关键词", ok=False)

    auth_matches = match_authority_sources(query, limit=4)
    effective_query = f"site:{site_domain} {query}" if (site_domain and "site:" not in query.lower()) else query

    if not ctx.searcher or not ctx.searcher.available:
        lines = ["公网搜索引擎当前已关闭（WEB_SEARCH_PROVIDER=none）。"]
        if auth_matches:
            lines.append("但已为你匹配到以下全网权威官网直达地址，可直接调用 `fetch_webpage` 获取最新一手资料：")
            for s in auth_matches:
                lines.append(f"  - [{s.get('tier','S')}级·{s.get('score',95)}分] {s.get('name')}：{' ；'.join((s.get('urls') or [])[:3])}")
        else:
            lines.append("请改用 `list_official_channels` + `browse_official_list` 或 `search_corpus`。")
        return ToolOutput(text="\n".join(lines), summary="公网搜索已关闭", ok=bool(auth_matches))

    results = ctx.searcher.search(effective_query, top_k=top_k)

    # 对每条结果按权威性 + 时效性打分并按综合分降序重排
    scored_rows = []
    for r in results:
        sc = evaluate_source(
            url=r.url,
            title=r.title,
            snippet=r.snippet,
            source="site" if is_scau(r.url) else "web",
        )
        scored_rows.append((sc.trust_score, sc, r))
    scored_rows.sort(key=lambda x: (-x[0], -x[1].authority_score, -x[1].freshness_score))

    lines: list[str] = []
    if auth_matches:
        lines.append("【匹配的权威官网/战队官网直达入口（建议优先 `fetch_webpage` 或 `site_domain` 定向核实）】")
        for s in auth_matches:
            urls_s = " ；".join((s.get("urls") or [])[:3])
            lines.append(
                f"  · [{s.get('tier','S')}级·{s.get('score',95)}分] {s.get('name')}｜{urls_s}\n"
                f"    说明：{s.get('can_find','')}"
            )
        lines.append("")

    if not scored_rows:
        lines.append(
            f"全网搜索「{effective_query}」未返回结果。可精简关键词、更换 `site_domain`（如 igem.org / igem.wiki），"
            "或直接对上方权威官网 URL 调用 `fetch_webpage`。"
        )
        return ToolOutput(
            text="\n".join(lines),
            summary=f"全网搜索无命中（匹配 {len(auth_matches)} 权威官网）",
            ok=True,
        )

    lines.append(
        f"全网搜索「{effective_query}」（provider={ctx.searcher.provider}，已按权威性×62% + 时效性×38% 综合排序），共 {len(scored_rows)} 条：\n"
    )
    for _, sc, r in scored_rows:
        ev = ctx.ledger.add(
            title=r.title,
            url=r.url,
            source="site" if is_scau(r.url) else "web",
            pub_date=sc.extracted_date,
            snippet=r.snippet,
            score=round(sc.trust_score / 20.0, 2),
        )
        if ctx.rag is not None and r.snippet:
            ctx.rag.ingest(ev, r.snippet)
        date_s = f"｜日期：{sc.extracted_date}" if sc.extracted_date else ""
        stale_s = " ⚠️可能已过期" if sc.stale else ""
        lines.append(
            f"[{ev.n}] {r.title}\n"
            f"    评分：{sc.badge_text()}｜来源性质：{sc.authority_reason}{date_s}{stale_s}\n"
            f"    URL: {r.url}\n"
            f"    摘要: {r.snippet or '（无摘要）'}"
        )
    lines.append("\n提示：优先挑选权威 S/A 级且时效分高的链接调用 `fetch_webpage` 核实全文与附件。")
    top_trust = scored_rows[0][0]
    return ToolOutput(
        text="\n".join(lines),
        summary=f"全网搜索命中 {len(scored_rows)} 条（最高综合分 {top_trust:.0f}）",
        data={"count": len(scored_rows), "top_trust": top_trust, "provider": ctx.searcher.provider},
    )


# --------------------------------------------------------------------------- #
# 4. fetch_webpage
# --------------------------------------------------------------------------- #
def _handle_fetch_webpage(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
    url = str(args.get("url") or "").strip()
    extract_links = bool(args.get("extract_links", True))
    use_auth = bool(args.get("use_auth", False))
    max_chars = max(500, min(int(args.get("max_chars") or 4200), 9000))

    ok, err = validate_url(url, allow_local=ctx.allow_local_urls)
    if not ok:
        return ToolOutput(text=f"URL 校验未通过：{err}", summary="URL 被拦截", ok=False)

    # 若目标是华农站点且用户已配置登录态，允许自动附带登录态
    f = _make_fetcher(ctx, use_auth=use_auth or is_scau(url), url=url)
    res = f.fetch(url, check_robots=False)
    if not res.ok:
        return ToolOutput(
            text=f"网页抓取失败（{url}）：{res.error or f'HTTP {res.status}'}",
            summary=f"抓取失败（HTTP {res.status or 'ERR'}）",
            ok=False,
        )

    final_url = res.final_url or url
    ctype = (res.content_type or "").lower()
    # 如果直接指向 PDF/Office 等文档，提示改用文档解析工具
    if any(t in ctype for t in ("application/pdf", "msword", "officedocument", "excel", "powerpoint", "zip")) or _DOC_EXT_RE.search(final_url):
        return ToolOutput(
            text=f"该地址是一个文档/附件文件（Content-Type: {res.content_type or '未知'}）：{final_url}\n请直接调用 `fetch_and_parse_document` 下载并解析其中的文字与表格。",
            summary="检测到文档链接，需文档解析",
            ok=True,
            data={"redirect_to_doc": final_url},
        )

    art = parse_article(res.text, final_url)
    body = art.body or html_to_text(res.text)
    title = art.title or urllib.parse.urlsplit(final_url).netloc
    pub_date = art.pub_date.isoformat() if art.pub_date else ""

    # 识别是否撞到统一身份认证登录墙
    if "cas.scau.edu.cn" in final_url.lower() or ("统一身份认证" in (title + body[:300]) and len(body) < 600):
        return ToolOutput(
            text=(
                f"该页面位于华农统一身份认证登录墙之后（{final_url}）。\n"
                "当前未持有有效登录会话；用户可在左侧「设置 → 账号与登录」中配置后重试。"
            ),
            summary="需要统一身份认证登录",
            ok=False,
        )

    # 提取文档附件链接与重要同站链接
    doc_links: list[tuple[str, str]] = []
    other_links: list[tuple[str, str]] = []
    if extract_links:
        seen_l: set[str] = set()
        for m in ANCHOR_RE.finditer(res.text):
            hm = HREF_RE.search(m.group(1))
            if not hm:
                continue
            href = htmlmod.unescape(hm.group(1).strip())
            if not href or href.startswith(("javascript:", "mailto:", "#", "tel:")):
                continue
            full = urllib.parse.urljoin(final_url, href)
            full = urllib.parse.urlsplit(full)._replace(fragment="").geturl()
            if full in seen_l or full == final_url:
                continue
            seen_l.add(full)
            label = re.sub(r"\s+", " ", strip_tags(m.group(2))).strip()[:80]
            if _DOC_EXT_RE.search(full):
                doc_links.append((label or full.rsplit("/", 1)[-1], full))
            elif len(label) >= 6 and len(other_links) < 10:
                other_links.append((label, full))

    ev = ctx.ledger.add(
        title=title,
        url=final_url,
        source="site" if _is_scau_or_local(final_url, ctx) else "web",
        pub_date=pub_date,
        body=body,
        snippet=body[:800],
        score=2.0 if is_scau(final_url) else 1.0,
    )
    rag_chunks = ctx.rag.ingest(ev, body) if ctx.rag is not None else 0

    eff_max = max_chars
    if ctx.budget is not None:
        eff_max = min(max_chars, max(600, int(ctx.budget.tool_output_chars * 0.72)))

    rag_mode_note = ""
    if len(body) > eff_max and ctx.rag is not None and ctx.user_question:
        focused = ctx.rag.retrieve(
            ctx.user_question,
            top_k=4 if (ctx.budget and ctx.budget.compact_mode) else 6,
            max_tokens=max(350, eff_max // 2),
            evidence_n=ev.n,
            max_per_evidence=6,
        )
        if focused:
            body_view = "\n\n---\n".join(
                (f"[{h.chunk.section}]\n" if h.chunk.section else "") + h.chunk.text
                for h in focused
            )[:eff_max]
            rag_mode_note = f"\n…（全文共 {len(body)} 字，已切分为 {rag_chunks} 段入 RAG 索引；以上为与当前问题最相关片段，可调 `rag_search(evidence_n={ev.n}, query=...)` 查其余细节）"
        else:
            body_view = body[:eff_max]
            rag_mode_note = f"\n…（正文共 {len(body)} 字符，已展示前 {len(body_view)} 字符，全文已入 RAG 索引）"
    else:
        body_view = body[:eff_max]
        rag_mode_note = (
            f"\n…（正文共 {len(body)} 字符，已展示前 {len(body_view)} 字符，已入 RAG 索引 {rag_chunks} 段）"
            if len(body) > eff_max
            else ""
        )

    lines = [
        f"证据编号：[{ev.n}]",
        f"标题：{ev.title}",
        f"URL：{ev.url}",
        f"权威与时效评分：综合 {ev.trust_score:.1f}分（权威 {ev.authority_tier}·{ev.authority_score}，{ev.authority_reason}｜时效 {ev.freshness_score}·{ev.freshness_label}）",
        f"发布日期：{ev.pub_date or '未标明'}" + (" ⚠️可能已过期" if ev.stale else ""),
        "",
        "正文：",
        body_view + rag_mode_note,
    ]
    if doc_links:
        lines.append("\n页面发现的附件/文档链接（可调用 `fetch_and_parse_document` 解析）：")
        for lbl, u in doc_links[:12]:
            lines.append(f"  - {lbl} | {u}")
    if other_links:
        lines.append("\n页面内相关链接：")
        for lbl, u in other_links[:6]:
            lines.append(f"  - {lbl} | {u}")

    return ToolOutput(
        text="\n".join(lines),
        summary=f"抓取网页 [{ev.n}] {ev.title[:22]}（{len(body)}字，{len(doc_links)}附件）",
        data={"evidence_n": ev.n, "chars": len(body), "attachments": len(doc_links)},
    )


def build_web_tools() -> list[ToolSpec]:
    return [
        ToolSpec(
            name="list_official_channels",
            label="查官方列表存档",
            description=(
                "查询内置的华南农业大学官方活动、竞赛、教务、学工、科研、就业及各学院通知发布列表页存档，"
                "返回每个列表页的 URL、备用地址及「能搜到什么」说明。本地语料为空或需要找最新官方通知时应优先调用。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "关键词，如：竞赛、挑战杯、保研、外国语学院、生化大赛、奖学金、讲座"},
                    "category": {
                        "type": "string",
                        "description": "可选类别：competition / academic / student_affairs / research / career / international / campus",
                    },
                    "unit": {"type": "string", "description": "可选学院或部门名，如：本科生院、生命科学学院、外国语学院、创新创业学院"},
                    "scope": {"type": "string", "description": "可选级别：university（校级）或 college（院级）"},
                    "limit": {"type": "integer", "description": "返回条数（默认 10，最多 25）"},
                },
            },
            handler=_handle_list_official_channels,
        ),
        ToolSpec(
            name="browse_official_list",
            label="浏览官方列表页",
            description=(
                "实时抓取华南农业大学官方通知/竞赛/活动列表页，解析最新通知的标题、日期与正文链接。"
                "可直接传入 `list_official_channels` 返回的 id（如 jwc-notices、sfs-student-notices）或任意官方列表 URL。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "url_or_id": {"type": "string", "description": "存档栏目 id（如 jwc-notices）或列表页 URL（如 https://jwc.scau.edu.cn/5113/list1.psp）"},
                    "keyword": {"type": "string", "description": "可选：按标题关键词过滤（空格分隔多个词）"},
                    "pages": {"type": "integer", "description": "抓取页数（默认 2，最多 4 页）"},
                    "use_auth": {"type": "boolean", "description": "是否附带已保存的华农统一身份认证会话（默认 false）"},
                },
                "required": ["url_or_id"],
            },
            handler=_handle_browse_official_list,
        ),
        ToolSpec(
            name="web_search",
            label="全网权威搜索",
            description=(
                "联网搜索全网公开与权威资料（如 iGEM 官网 igem.org、iGEM-SCAU 战队官网 *.igem.wiki/scau-china、"
                "全国大学生生命科学竞赛 culsc.cn、挑战杯、教育部政策等）。"
                "自动按权威性（S/A/B/C）与时效性打分排序，并附带匹配的权威官网直达入口。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "检索关键词（中英文皆可，如：iGEM SCAU-China 2025、生命科学竞赛规则）"},
                    "site_domain": {"type": "string", "description": "可选：限定搜索特定权威域名，如 igem.org、igem.wiki、scau.edu.cn、culsc.cn"},
                    "top_k": {"type": "integer", "description": "返回条数（默认 6，最多 10）"},
                },
                "required": ["query"],
            },
            handler=_handle_web_search,
        ),
        ToolSpec(
            name="fetch_webpage",
            label="抓取网页全文",
            description=(
                "获取指定网页的完整正文、发布日期，并自动提取页面中的附件下载链接（PDF/Word/Excel/PPT/ZIP）及相关子链接。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "目标网页完整 URL（http/https）"},
                    "extract_links": {"type": "boolean", "description": "是否提取页面附件与子链接（默认 true）"},
                    "use_auth": {"type": "boolean", "description": "访问华农登录墙页面时是否尝试携带登录会话"},
                    "max_chars": {"type": "integer", "description": "返回正文最大字符数（默认 4200）"},
                },
                "required": ["url"],
            },
            handler=_handle_fetch_webpage,
        ),
    ]
