"""文档解析与阅读工具：支持 Word / Excel / PPT / PDF / TXT / CSV / ZIP / 图片（含 OCR）。

同时支持两类来源：
  1. 远程链接（`fetch_and_parse_document`）：下载校内附件或公网文档链接，调用 `docparse.parse_bytes` 解析并缓存；
  2. 已缓存或用户上传文档（`read_document`）：按大纲、偏移分片、或文内关键词检索，避免超长 PDF/Excel 撑爆上下文。
"""
from __future__ import annotations

import json
import re
import urllib.parse
from pathlib import Path
from typing import Any

from ...crawl.fetcher import Fetcher, is_scau
from ...documents import docparse
from ...documents.attachments import guess_filename
from ..ledger import CachedDocument, EvidenceLedger
from .base import ToolContext, ToolOutput, ToolSpec, validate_url

_WEB_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0 Safari/537.36"
)
_CDISP_FN_RE = re.compile(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', re.I)


def _filename_from_resp(url: str, cdisp: str = "") -> str:
    if cdisp:
        m = _CDISP_FN_RE.search(cdisp)
        if m:
            raw = urllib.parse.unquote(m.group(1).strip().strip('"'))
            if raw:
                return raw
    return guess_filename(url)


def load_uploaded_document(
    file_id: str,
    upload_dir: Path,
    ledger: EvidenceLedger,
    *,
    rag: Any = None,
) -> CachedDocument | None:
    """从受控上传目录加载用户上传的文档（并登记进账本与缓存）。"""
    fid = re.sub(r"[^A-Za-z0-9_\-]", "", (file_id or "").strip())
    if not fid:
        return None
    doc_key = f"upload:{fid}"
    cached = ledger.get_document(doc_key)
    if cached is not None:
        return cached

    meta_path = (upload_dir / f"{fid}.json").resolve()
    try:
        meta_path.relative_to(upload_dir.resolve())
    except ValueError:
        return None
    if not meta_path.is_file():
        return None
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    raw_name = str(meta.get("stored") or "")
    bin_path = (upload_dir / raw_name).resolve()
    try:
        bin_path.relative_to(upload_dir.resolve())
    except ValueError:
        return None

    text = str(meta.get("text") or "")
    if not text and bin_path.is_file():
        parsed = docparse.parse_bytes(bin_path.read_bytes(), str(meta.get("name") or bin_path.name))
        text = parsed.text
        meta.setdefault("parser", parsed.parser)
        meta.setdefault("pages", parsed.pages)
        meta.setdefault("tables", len(parsed.tables))
        meta.setdefault("images", len(parsed.images))
        meta.setdefault("ocr_used", parsed.ocr_used)
        meta.setdefault("note", parsed.note)
        meta.setdefault("error", parsed.error)

    name = str(meta.get("name") or fid)
    kind = str(meta.get("kind") or docparse.ext_of(name))
    ev = ledger.add(
        title=f"上传文档：{name}",
        url=f"upload://{fid}/{urllib.parse.quote(name)}",
        source="upload",
        body=text[:8000],
        snippet=text[:600],
        score=3.0,
    )
    doc = CachedDocument(
        doc_id=doc_key,
        name=name,
        kind=kind,
        source_url=ev.url,
        parser=str(meta.get("parser") or ""),
        text=text,
        pages=int(meta.get("pages") or 0),
        tables=int(meta.get("tables") or 0),
        images=int(meta.get("images") or 0),
        ocr_used=int(meta.get("ocr_used") or 0),
        note=str(meta.get("note") or ""),
        error=str(meta.get("error") or ""),
        bytes=int(meta.get("bytes") or 0),
        evidence_n=ev.n,
    )
    doc = ledger.put_document(doc)
    if rag is not None and text:
        rag.ingest(ev, text, doc_id=doc.doc_id)
    return doc


def _format_doc_view(
    doc: CachedDocument,
    *,
    query: str = "",
    offset: int = 0,
    max_chars: int = 3800,
) -> ToolOutput:
    ol = doc.outline()
    meta_bits = [f"类型：.{doc.kind or '未知'}", f"总字数：{len(doc.text)}"]
    if doc.pages:
        meta_bits.append(f"{doc.pages} 页")
    if doc.tables:
        meta_bits.append(f"{doc.tables} 张表")
    if doc.images:
        meta_bits.append(f"{doc.images} 张图")
    if doc.ocr_used:
        meta_bits.append(f"OCR {doc.ocr_used} 张")
    if doc.parser:
        meta_bits.append(f"解析器：{doc.parser}")

    lines = [
        f"证据编号：[{doc.evidence_n}]",
        f"文档 ID：{doc.doc_id}",
        f"文件名：{doc.name}",
        "｜".join(meta_bits),
    ]
    if doc.note:
        lines.append(f"解析说明：{doc.note}")
    if doc.error:
        lines.append(f"解析错误：{doc.error}")
        return ToolOutput(
            text="\n".join(lines),
            summary=f"文档解析失败：{doc.name[:18]}",
            ok=False,
            data=ol,
        )

    if query:
        hits = doc.search(query, max_hits=6)
        if hits:
            lines.append(f"\n文内搜索「{query}」命中 {len(hits)} 处：")
            for i, h in enumerate(hits, 1):
                lines.append(f"\n--- 片段 {i}（字符偏移 {h['offset']}）---\n{h['snippet']}")
            return ToolOutput(
                text="\n".join(lines),
                summary=f"文内检索「{query[:12]}」命中 {len(hits)} 处（{doc.name[:16]}）",
                data={"doc_id": doc.doc_id, "hits": len(hits)},
            )
        lines.append(f"\n文内未精确匹配「{query}」，改返回文档开头内容：")

    chunk = doc.read_chunk(offset=offset, max_chars=max_chars)
    if ol["headings"] and offset == 0:
        lines.append("大纲/工作表/页眉摘录：" + "；".join(ol["headings"][:10]))
    lines.append(
        f"\n正文片段（第 {chunk['offset']}–{chunk['end']} / {chunk['total_chars']} 字）：\n"
        + (chunk["text"] or "（未提取到可读文本）")
    )
    if chunk["has_more"]:
        lines.append(
            f"\n提示：文档还有剩余内容。如需续读请调用 `read_document(doc_id=\"{doc.doc_id}\", offset={chunk['end']})`，"
            f"或用 `read_document(doc_id=\"{doc.doc_id}\", query=\"关键词\")` 精准定位。"
        )
    return ToolOutput(
        text="\n".join(lines),
        summary=f"解析文档 [{doc.evidence_n}] {doc.name[:20]}（{len(doc.text)}字）",
        data={"doc_id": doc.doc_id, "chars": len(doc.text), "evidence_n": doc.evidence_n},
    )


# --------------------------------------------------------------------------- #
# 1. fetch_and_parse_document
# --------------------------------------------------------------------------- #
def _handle_fetch_and_parse_document(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
    url = str(args.get("url") or "").strip()
    query = str(args.get("query") or "").strip()
    offset = int(args.get("offset") or 0)
    max_chars = max(500, min(int(args.get("max_chars") or 3800), 8000))
    use_auth = bool(args.get("use_auth", False))

    ok, err = validate_url(url, allow_local=ctx.allow_local_urls)
    if not ok:
        return ToolOutput(text=f"URL 校验未通过：{err}", summary="URL 被拦截", ok=False)

    doc_id = EvidenceLedger.make_doc_id("doc", url)
    cached = ctx.ledger.get_document(doc_id)
    if cached is not None:
        return _format_doc_view(cached, query=query, offset=offset, max_chars=max_chars)

    # 先检查本地数据库是否已经下载并解析过同一附件 URL
    if ctx.store is not None:
        try:
            row = ctx.store.get_attachment_by_url(url)
            if row and (row.get("text") or "").strip():
                name = str(row.get("filename") or guess_filename(url))
                ev = ctx.ledger.add(
                    title=f"附件：{name}",
                    url=url,
                    source="site" if is_scau(url) else "web",
                    body=str(row.get("text") or "")[:6000],
                    snippet=str(row.get("text") or "")[:600],
                    article_id=int(row.get("article_id") or 0),
                    score=2.5,
                )
                doc = ctx.ledger.put_document(
                    CachedDocument(
                        doc_id=doc_id,
                        name=name,
                        kind=str(row.get("kind") or docparse.ext_of(name)),
                        source_url=url,
                        parser=str(row.get("parser") or "db-cache"),
                        text=str(row.get("text") or ""),
                        tables=int(row.get("tables") or 0),
                        images=int(row.get("images") or 0),
                        ocr_used=int(row.get("ocr_used") or 0),
                        note=str(row.get("note") or ""),
                        bytes=int(row.get("bytes") or 0),
                        evidence_n=ev.n,
                    )
                )
                if ctx.rag is not None and doc.text:
                    ctx.rag.ingest(ev, doc.text, doc_id=doc.doc_id)
                eff_max = min(max_chars, max(600, int(ctx.budget.tool_output_chars * 0.72))) if ctx.budget else max_chars
                return _format_doc_view(doc, query=query, offset=offset, max_chars=eff_max)
        except Exception:
            pass

    auth = ctx.get_auth_session() if (use_auth or is_scau(url) or ctx.allow_local_urls) else None
    f = Fetcher(
        user_agent=_WEB_UA,
        timeout=35,
        retries=1,
        delay=0.15,
        jitter=0.1,
        auth_session=auth,
    )
    res = f.fetch_bytes(
        url,
        max_bytes=25_000_000,
        check_robots=False,
        use_auth=bool(auth is not None and (use_auth or is_scau(url))),
    )
    if not res.get("ok") or not res.get("data"):
        err_detail = res.get("error") or f"HTTP {res.get('status')}"
        return ToolOutput(
            text=f"文档下载失败（{url}）：{err_detail}\n若是校内登录墙附件，请先在「设置 → 账号与登录」中配置。",
            summary="文档下载失败",
            ok=False,
        )

    final_url = str(res.get("final_url") or url)
    name = _filename_from_resp(final_url, str(res.get("content_disposition") or ""))
    data: bytes = res["data"]
    parsed = docparse.parse_bytes(data, name, use_ocr=ctx.settings.ocr.configured)

    ev = ctx.ledger.add(
        title=f"文档：{name}",
        url=final_url,
        source="site" if (is_scau(final_url) or ctx.allow_local_urls) else "web",
        body=parsed.text[:8000],
        snippet=parsed.text[:600],
        score=2.5,
    )
    doc = ctx.ledger.put_document(
        CachedDocument(
            doc_id=doc_id,
            name=name,
            kind=parsed.kind,
            source_url=final_url,
            parser=parsed.parser,
            text=parsed.text,
            pages=parsed.pages,
            tables=len(parsed.tables),
            images=len(parsed.images),
            ocr_used=parsed.ocr_used,
            note=parsed.note,
            error=parsed.error,
            bytes=len(data),
            evidence_n=ev.n,
        )
    )
    if ctx.rag is not None and doc.text:
        ctx.rag.ingest(ev, doc.text, doc_id=doc.doc_id)
    eff_max = min(max_chars, max(600, int(ctx.budget.tool_output_chars * 0.72))) if ctx.budget else max_chars
    eff_query = query or (ctx.user_question if (ctx.budget and ctx.budget.compact_mode and len(doc.text) > eff_max and offset == 0) else "")
    return _format_doc_view(doc, query=eff_query, offset=offset, max_chars=eff_max)


# --------------------------------------------------------------------------- #
# 2. read_document
# --------------------------------------------------------------------------- #
def _handle_read_document(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
    doc_id = str(args.get("doc_id") or "").strip()
    query = str(args.get("query") or "").strip()
    offset = int(args.get("offset") or 0)
    max_chars = max(500, min(int(args.get("max_chars") or 3800), 8000))

    if not doc_id:
        docs = ctx.ledger.list_documents()
        if not docs:
            return ToolOutput(
                text="当前会话尚无已解析或已上传的文档。请先调用 `fetch_and_parse_document` 下载解析远程文档。",
                summary="暂无缓存文档",
                ok=False,
            )
        lines = ["当前可用文档列表："]
        for d in docs:
            lines.append(f"  - doc_id=`{d.doc_id}` | {d.name}（.{d.kind}，{len(d.text)} 字，证据 [{d.evidence_n}]）")
        return ToolOutput(text="\n".join(lines), summary=f"列出 {len(docs)} 份文档")

    doc = ctx.ledger.get_document(doc_id)
    if doc is None and doc_id.startswith("upload:"):
        doc = load_uploaded_document(doc_id.split(":", 1)[1], ctx.upload_dir, ctx.ledger)
    if doc is None:
        # 兼容直接传裸 file_id
        doc = load_uploaded_document(doc_id, ctx.upload_dir, ctx.ledger)
    if doc is None:
        return ToolOutput(
            text=f"未找到文档 `{doc_id}`。请先用 `fetch_and_parse_document` 解析，或传空 `doc_id` 查看可用文档列表。",
            summary="未找到文档",
            ok=False,
        )
    return _format_doc_view(doc, query=query, offset=offset, max_chars=max_chars)


def build_doc_tools() -> list[ToolSpec]:
    return [
        ToolSpec(
            name="fetch_and_parse_document",
            label="下载并解析文档",
            description=(
                "下载并解析远程文档/附件（支持 Word .doc/.docx、Excel .xls/.xlsx/.csv、PPT .ppt/.pptx、"
                "PDF、TXT、ZIP 压缩包、图片 OCR），返回正文、表格与文档 ID。适合解析通知里的报名表、评审细则、日程表、加分表。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "文档/附件的完整下载 URL"},
                    "query": {"type": "string", "description": "可选：直接在文档内搜索该关键词并返回命中片段"},
                    "offset": {"type": "integer", "description": "可选：从第几个字符开始读取（默认 0）"},
                    "max_chars": {"type": "integer", "description": "本次返回的最大字符数（默认 3800）"},
                    "use_auth": {"type": "boolean", "description": "校内登录墙附件时是否使用已保存的统一身份认证会话"},
                },
                "required": ["url"],
            },
            handler=_handle_fetch_and_parse_document,
        ),
        ToolSpec(
            name="read_document",
            label="分片/检索文档",
            description=(
                "读取或检索用户上传的文档（doc_id 如 upload:xxx）或已解析的远程文档（doc_id 如 doc:xxx），"
                "支持按字符偏移续读大文档，或用 query 在长 PDF/Word/Excel/PPT/TXT 中精准定位片段。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "doc_id": {"type": "string", "description": "文档 ID（如 upload:xxx 或 doc:xxx；留空则列出当前会话全部文档）"},
                    "query": {"type": "string", "description": "可选：文内关键词搜索"},
                    "offset": {"type": "integer", "description": "可选：分段阅读起始字符偏移（默认 0）"},
                    "max_chars": {"type": "integer", "description": "本次返回的最大字符数（默认 3800）"},
                },
            },
            handler=_handle_read_document,
        ),
    ]
