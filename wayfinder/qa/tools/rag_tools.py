"""会话级 RAG 检索工具：跨网页、附件、上传文档与本地语料精准定位原文片段。

短上下文窗口模型（4K/8K）无法把整篇 PDF/网页全部留在对话历史中；
所有抓取的网页、解析的文档和读取的校内通知都会自动切块入库到 `ctx.rag`（`SessionRAGIndex`），
模型只需调用 `rag_search` 即可按 BM25 + 权威/时效融合分取回带 `[n]` 编号的原文摘录，
既保证数据真实可溯源，又极大节省上下文 Token。
"""
from __future__ import annotations

from typing import Any

from .base import ToolContext, ToolOutput, ToolSpec


def _hydrate_from_local_store(ctx: ToolContext, query: str) -> int:
    """当本地语料库有数据且会话 RAG 命中偏少时，自动拉取 Top-3 校内文章补入 RAG 索引。"""
    if ctx.store is None or ctx.rag is None:
        return 0
    try:
        if ctx.store.count_articles() == 0:
            return 0
        hits = ctx.store.search(query, top_k=3, prefer_bio=True)
    except Exception:
        return 0

    added = 0
    for h in hits:
        try:
            art = ctx.store.get_article(h.article_id, max_chars=8000)
        except Exception:
            art = None
        body = str((art or {}).get("body") or h.snippet or "").strip()
        if not body:
            continue
        ev = ctx.ledger.add(
            title=str((art or {}).get("title") or h.title),
            url=str((art or {}).get("url") or h.url),
            source="site",
            pub_date=str((art or {}).get("pub_date") or h.pub_date),
            body=body,
            snippet=body[:600],
            article_id=h.article_id,
            topic=h.topic,
            college=h.college,
            site_name=h.site_name,
            score=h.score,
        )
        added += ctx.rag.ingest(ev, body)
    return added


def _handle_rag_search(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
    query = str(args.get("query") or "").strip()
    if not query:
        return ToolOutput(text="RAG 检索关键词不能为空。", summary="空关键词", ok=False)
    if ctx.rag is None:
        return ToolOutput(text="当前会话未启用 RAG 索引。", summary="未启用 RAG", ok=False)

    top_k = max(1, min(int(args.get("top_k") or 5), 10))
    raw_ev = args.get("evidence_n")
    ev_filter = int(raw_ev) if raw_ev not in (None, "", 0) else None

    tok_budget = (
        max(450, int(ctx.budget.rag_pack_tokens * 0.65))
        if ctx.budget is not None
        else 1800
    )

    hits = ctx.rag.retrieve(
        query,
        top_k=top_k,
        max_tokens=tok_budget,
        evidence_n=ev_filter,
    )

    # 若当前会话尚未入库足够片段且本地语料非空，自动从本地语料补充入库再检索一次
    hydrated = 0
    if ev_filter is None and len(hits) < min(2, top_k):
        hydrated = _hydrate_from_local_store(ctx, query)
        if hydrated > 0:
            hits = ctx.rag.retrieve(
                query,
                top_k=top_k,
                max_tokens=tok_budget,
                evidence_n=ev_filter,
            )

    if not hits:
        return ToolOutput(
            text=(
                f"会话 RAG 知识库中暂未检索到与「{query}」直接相关的原文片段"
                f"（当前已索引 {ctx.rag.count()} 段 / {ctx.rag.source_count()} 个来源）。\n"
                "请先用 `list_official_channels` / `browse_official_list` / `web_search` / "
                "`fetch_webpage` / `fetch_and_parse_document` 抓取官方原页或附件入库后再检索。"
            ),
            summary=f"RAG 未命中：{query[:14]}",
            ok=True,
            data={"hits": 0, "chunks_indexed": ctx.rag.count()},
        )

    formatted = ctx.rag.format_context(hits, max_tokens=tok_budget)
    note = f"（含自动从本地校内语料补入 {hydrated} 段）" if hydrated else ""
    header = (
        f"RAG 精准检索「{query}」命中 {len(hits)} 段原文"
        f"（已索引共 {ctx.rag.count()} 段 / {ctx.rag.source_count()} 个来源{note}，"
        "已按相关性 × 权威/时效加权排序）：\n\n"
    )
    footer = "\n\n要求：请严格依据以上原文片段作答，每条具体数据后标注对应的 `[n]` 编号。"
    return ToolOutput(
        text=header + formatted + footer,
        summary=f"RAG 命中 {len(hits)} 段原文（共索引 {ctx.rag.count()} 段）",
        data={
            "hits": len(hits),
            "chunks_indexed": ctx.rag.count(),
            "hydrated": hydrated,
            "query": query,
            "evidence_ids": sorted({h.chunk.evidence_n for h in hits}),
        },
    )


def build_rag_tools() -> list[ToolSpec]:
    return [
        ToolSpec(
            name="rag_search",
            label="RAG 精准检索原文",
            description=(
                "在当前会话已抓取的所有网页、解析过的 Word/Excel/PPT/PDF/TXT 文档、用户上传文件"
                "以及本地校内语料的 RAG 原文块索引中，按相关性与权威/时效加权检索最精确的原文摘录（带 `[n]` 引用与章节/页码定位）。"
                "当需要核对具体截止日期、名额、加分细则、报名条件，或较早轮次的长文档已被压缩时，优先调用此工具。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "要核实的具体事实或问题关键词，如：报名截止时间 组队人数 学分认定",
                    },
                    "top_k": {
                        "type": "integer",
                        "description": "返回最相关的原文块数量，默认 5，最大 10",
                    },
                    "evidence_n": {
                        "type": "integer",
                        "description": "可选：只限定在某一条已登记证据 [n] 内部检索",
                    },
                },
                "required": ["query"],
            },
            handler=_handle_rag_search,
        ),
    ]
