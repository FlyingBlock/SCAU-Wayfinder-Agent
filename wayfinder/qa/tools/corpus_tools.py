"""本地校内语料库检索工具（无语料时优雅提示改走官方列表页实时抓取）。"""
from __future__ import annotations

import json
from typing import Any

from .base import ToolContext, ToolOutput, ToolSpec


def _empty_corpus_msg() -> ToolOutput:
    return ToolOutput(
        text=(
            "本地校内语料库当前为空（0 篇文章），这不影响正常检索！\n"
            "请立即改用：\n"
            "1) `list_official_channels` 查华南农业大学官方通知/竞赛/活动列表页存档；\n"
            "2) `browse_official_list` 实时抓取对应列表页的最新通知；\n"
            "3) `fetch_webpage` / `fetch_and_parse_document` 精读通知正文与附件；\n"
            "4) `web_search` 搜索公网与 site:scau.edu.cn 资料。"
        ),
        summary="本地语料库为空（请走实时检索）",
        ok=True,
        data={"empty_corpus": True},
    )


def _handle_search_corpus(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
    if ctx.store is None or ctx.store.count_articles() == 0:
        return _empty_corpus_msg()

    query = str(args.get("query") or "").strip()
    top_k = max(1, min(int(args.get("top_k") or 8), 15))
    if not query:
        return ToolOutput(text="检索关键词不能为空。", summary="空关键词", ok=False)

    hits = ctx.store.search(query, top_k=top_k, prefer_bio=True)
    att_hits = ctx.store.search_attachments(query, top_k=4)

    if not hits and not att_hits:
        return ToolOutput(
            text=(
                f"本地语料库中未命中「{query}」（库内共 {ctx.store.count_articles()} 篇）。\n"
                "建议换更短的关键词（2–6 字），或直接调用 `list_official_channels` + `browse_official_list` 去官网实时抓取最新通知。"
            ),
            summary=f"本地语料无命中：{query[:14]}",
            ok=True,
        )

    lines = [f"本地校内语料库检索「{query}」（命中通知 {len(hits)} 篇，附件 {len(att_hits)} 份）：\n"]
    for h in hits:
        ev = ctx.ledger.add(
            title=h.title,
            url=h.url,
            source="site",
            pub_date=h.pub_date,
            snippet=h.snippet,
            article_id=h.article_id,
            topic=h.topic,
            college=h.college,
            site_name=h.site_name,
            score=h.score,
        )
        if ctx.rag is not None and h.snippet:
            ctx.rag.ingest(ev, h.snippet)
        tag = h.college or h.site_name or "校内"
        stale = " ⚠️可能已过期" if ev.stale else ""
        lines.append(
            f"[{ev.n}] (article_id={h.article_id}) {h.title}（{h.pub_date or '无日期'} · {tag}{stale}）\n"
            f"    摘要：{h.snippet}"
        )

    if att_hits:
        lines.append("\n附件正文命中：")
        for a in att_hits:
            aid = int(a.get("article_id") or 0)
            ev = ctx.ledger.add(
                title=str(a.get("title") or a.get("filename") or "校内附件"),
                url=str(a.get("article_url") or ""),
                source="site",
                pub_date=str(a.get("pub_date") or ""),
                snippet=str(a.get("snippet") or ""),
                article_id=aid,
                college=str(a.get("college") or ""),
                topic=str(a.get("topic") or ""),
                score=2.0,
                attach_hits=[{
                    "attachment_id": int(a.get("attachment_id") or 0),
                    "filename": a.get("filename") or "",
                    "stored": a.get("stored") or "",
                    "kind": a.get("kind") or "",
                    "snippet": a.get("snippet") or "",
                }],
            )
            lines.append(
                f"  - attachment_id={a['attachment_id']}（所属通知 [{ev.n}] {a.get('title','')}）"
                f" 文件：{a.get('filename','')}｜片段：{a.get('snippet','')}"
            )

    lines.append("\n提示：如需看通知全文和附件列表，请调用 `read_article(article_id=...)`。")
    return ToolOutput(
        text="\n".join(lines),
        summary=f"本地语料命中 {len(hits)} 篇通知 / {len(att_hits)} 份附件",
        data={"articles": len(hits), "attachments": len(att_hits)},
    )


def _handle_read_article(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
    if ctx.store is None or ctx.store.count_articles() == 0:
        return _empty_corpus_msg()
    try:
        aid = int(args.get("article_id") or 0)
    except (TypeError, ValueError):
        aid = 0
    if aid <= 0:
        return ToolOutput(text="请提供有效的整数 `article_id`。", summary="参数无效", ok=False)

    art = ctx.store.get_article(aid, max_chars=8000)
    if not art:
        return ToolOutput(text=f"本地语料库未找到 article_id={aid}。", summary="文章不存在", ok=False)

    body = str(art.get("body") or "")
    ev = ctx.ledger.add(
        title=str(art.get("title") or ""),
        url=str(art.get("url") or ""),
        source="site",
        pub_date=str(art.get("pub_date") or ""),
        body=body,
        snippet=body[:800],
        article_id=aid,
        topic=str(art.get("topic") or ""),
        college=str(art.get("college") or ""),
        score=3.0,
    )
    if ctx.rag is not None and body:
        ctx.rag.ingest(ev, body)
    body_cap = min(4500, max(600, int(ctx.budget.tool_output_chars * 0.72))) if ctx.budget else 4500

    lines = [
        f"证据编号：[{ev.n}]",
        f"标题：{ev.title}",
        f"发布日期：{ev.pub_date or '未标明'}" + (" ⚠️可能已过期" if ev.stale else ""),
        f"学院/来源：{ev.college or art.get('site_host') or '校内'}",
        f"URL：{ev.url}",
        "",
        "正文：",
        body[:body_cap] + (f"\n…（正文共 {len(body)} 字，全文已入 RAG 索引，可调 rag_search 精查）" if len(body) > body_cap else ""),
    ]

    # 列出已入库附件与原文附件链接
    parsed_atts = ctx.store.get_attachments(aid)
    if parsed_atts:
        lines.append("\n已入库附件（可用 `read_attachment(attachment_id=...)` 精读）：")
        for a in parsed_atts:
            chars = len(a.get("text") or "")
            lines.append(
                f"  - attachment_id={a['id']} | {a.get('filename') or a.get('url')}（.{a.get('kind','')}，已解析 {chars} 字）"
            )

    raw_atts = art.get("attachments") or []
    if isinstance(raw_atts, str):
        try:
            raw_atts = json.loads(raw_atts)
        except Exception:
            raw_atts = []
    parsed_urls = {str(a.get("url") or "") for a in parsed_atts}
    unparsed = [u for u in raw_atts if isinstance(u, str) and u not in parsed_urls]
    if unparsed:
        lines.append("\n尚未入库的附件链接（可直接用 `fetch_and_parse_document` 下载解析）：")
        for u in unparsed[:10]:
            lines.append(f"  - {u}")

    return ToolOutput(
        text="\n".join(lines),
        summary=f"精读校内通知 [{ev.n}] {ev.title[:22]}",
        data={"evidence_n": ev.n, "article_id": aid},
    )


def _handle_read_attachment(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
    if ctx.store is None:
        return _empty_corpus_msg()
    try:
        att_id = int(args.get("attachment_id") or 0)
    except (TypeError, ValueError):
        att_id = 0
    if att_id <= 0:
        return ToolOutput(text="请提供有效的整数 `attachment_id`。", summary="参数无效", ok=False)

    att = ctx.store.get_attachment(att_id)
    if not att:
        return ToolOutput(text=f"未找到 attachment_id={att_id}。", summary="附件不存在", ok=False)

    text = str(att.get("text") or "")
    query = str(args.get("query") or "").strip()
    offset = max(0, int(args.get("offset") or 0))
    max_chars = max(500, min(int(args.get("max_chars") or 3800), 8000))

    ev = ctx.ledger.add(
        title=f"附件：{att.get('filename') or att.get('url')}",
        url=str(att.get("url") or ""),
        source="site",
        body=text[:6000],
        snippet=text[:600],
        article_id=int(att.get("article_id") or 0),
        score=2.5,
    )
    if ctx.rag is not None and text:
        ctx.rag.ingest(ev, text)
    if not text:
        return ToolOutput(
            text=f"附件 [{ev.n}] {att.get('filename')} 本地未提取到正文（note={att.get('note') or ''} error={att.get('error') or ''}）。可尝试用 `fetch_and_parse_document` 重新解析。",
            summary="附件无解析正文",
            ok=False,
        )

    if query:
        idx = text.lower().find(query.lower())
        if idx >= 0:
            s = max(0, idx - 300)
            e = min(len(text), idx + max_chars)
            return ToolOutput(
                text=f"证据编号：[{ev.n}] 附件：{att.get('filename')}（总 {len(text)} 字）\n关键词「{query}」定位片段（偏移 {s}–{e}）：\n{text[s:e]}",
                summary=f"定位附件 [{ev.n}] 片段",
            )

    chunk = text[offset : offset + max_chars]
    more = f"\n…（剩余 {len(text) - offset - len(chunk)} 字，可传 offset={offset + len(chunk)} 续读）" if (offset + len(chunk)) < len(text) else ""
    return ToolOutput(
        text=f"证据编号：[{ev.n}] 附件：{att.get('filename')}（.{att.get('kind','')}，总 {len(text)} 字）\n片段（{offset}–{offset + len(chunk)}）：\n{chunk}{more}",
        summary=f"精读附件 [{ev.n}] {str(att.get('filename') or '')[:18]}",
    )


def _handle_list_recent_notices(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
    if ctx.store is None or ctx.store.count_articles() == 0:
        return _empty_corpus_msg()
    limit = max(1, min(int(args.get("limit") or 12), 30))
    college = str(args.get("college") or "").strip()
    topic = str(args.get("topic") or "").strip()
    rows = ctx.store.recent_articles(limit=limit, college=college, topic=topic)
    if not rows:
        return ToolOutput(
            text="本地语料库中没有符合筛选条件的近期通知。建议用 `list_official_channels` + `browse_official_list` 去官网实时查看最新通知。",
            summary="本地近期通知无匹配",
        )
    lines = [f"本地语料库最新 {len(rows)} 条通知（如需最新实时公告请结合 `browse_official_list`）：\n"]
    for i, r in enumerate(rows, 1):
        lines.append(
            f"{i}. (article_id={r['id']}) [{r.get('pub_date') or '无日期'}] {r['title']} · {r.get('college') or r.get('site_name') or '校内'}"
        )
    return ToolOutput(text="\n".join(lines), summary=f"列出 {len(rows)} 条本地近期通知")


def build_corpus_tools() -> list[ToolSpec]:
    return [
        ToolSpec(
            name="search_corpus",
            label="检索本地校内库",
            description=(
                "检索已抓取到本地 SQLite 的华农校内通知与附件正文（速度快、不耗网络）。"
                "若返回本地语料库为空，请改用 `list_official_channels` + `browse_official_list` 实时抓取官网。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "中文关键词短语（2–12 字，不要整句问号）"},
                    "top_k": {"type": "integer", "description": "返回条数（默认 8，最多 15）"},
                },
                "required": ["query"],
            },
            handler=_handle_search_corpus,
        ),
        ToolSpec(
            name="read_article",
            label="精读本地通知",
            description="按 `article_id` 读取本地语料库中某篇校内通知的完整正文与附件列表。",
            parameters={
                "type": "object",
                "properties": {
                    "article_id": {"type": "integer", "description": "由 search_corpus 或 list_recent_notices 返回的 article_id"},
                },
                "required": ["article_id"],
            },
            handler=_handle_read_article,
        ),
        ToolSpec(
            name="read_attachment",
            label="精读本地附件",
            description="按 `attachment_id` 分片或按关键词读取本地已解析的校内通知附件正文。",
            parameters={
                "type": "object",
                "properties": {
                    "attachment_id": {"type": "integer", "description": "附件 ID"},
                    "query": {"type": "string", "description": "可选：关键词定位"},
                    "offset": {"type": "integer", "description": "可选：字符偏移（默认 0）"},
                    "max_chars": {"type": "integer", "description": "返回最大字符数（默认 3800）"},
                },
                "required": ["attachment_id"],
            },
            handler=_handle_read_attachment,
        ),
        ToolSpec(
            name="list_recent_notices",
            label="查本地近期通知",
            description="按发布日期倒序列出本地库中最新的校内通知，可按学院或主题过滤。",
            parameters={
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "description": "条数（默认 12，最多 30）"},
                    "college": {"type": "string", "description": "可选学院名关键词，如：生命科学学院"},
                    "topic": {"type": "string", "description": "可选主题：competition / academic / student_affairs / career / research"},
                },
            },
            handler=_handle_list_recent_notices,
        ),
    ]
