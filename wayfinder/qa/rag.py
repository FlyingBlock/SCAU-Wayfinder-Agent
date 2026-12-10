"""RAG（检索增强生成）与短上下文窗口自适应管理模块。

核心能力：
  1. 真实性与有据可依：
     - Parent-Child（父子块）结构化切分 + 前导头：
       将抓取到的网页、本地语料、上传/下载解析的 Word/Excel/PPT/PDF/TXT 按页码/工作表/章节
       切分为「父块（完整语境）」与「子块（高精度检索单元）」，检索时按子块精确命中，
       返回时自动取回对应完整父块并去重，解决跨段指代（“上述人员/按前款标准”）割裂问题；
     - 确定性校园/高教同义词查询扩展：
       零 LLM 成本自动桥接口语与官方公文术语（如 保研↔推免/推荐免试、大创↔大学生创新创业训练计划、
       互联网+↔国创赛、综测↔综合素质测评、生科赛↔全国大学生生命科学竞赛等）；
     - 混合打分：BM25（原词 + 降权同义词）+ 精确短语/数字加权 + 权威/时效因子融合 + 单源多样性上限；
     - 声明级忠实度核验（`audit_grounding`）：
       不仅核对 `[n]` 编号是否真实存在，还自动抽取带 `[n]` 句子中的具体日期与带单位数值（分值/学分/
       百分比/名额/金额），与对应 `[n]` 证据原文做标准化对齐，拦截“引用真来源却写错数字/日期”的幻觉。
  2. 短上下文窗口模型自适应（如 4K / 8K / 16K 本机或轻量化模型）：
     - 基于 `ContextBudget` 保守估算中英文 Token 数，动态缩放 system prompt、单次工具返回字数、
       历史轮次、父子块尺寸与 RAG 证据包预算；
     - 每轮调用 LLM 前执行 `compact_conversation()`：将较早轮次的冗长工具原始输出压缩为
       「已归档至会话 RAG 知识库，保留引用 [n]」的短摘要（原文块仍在 `SessionRAGIndex` 中
       可随时由 `rag_search` 精查），确保多步 Agent 循环在 4K/8K 窗口下绝不溢出。
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import threading
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from ..core.config import LLMSettings
from .ledger import Evidence

# --------------------------------------------------------------------------- #
# 1. 中英混合 Token 保守估算与上下文预算
# --------------------------------------------------------------------------- #
_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]")
_WORD_RE = re.compile(r"[A-Za-z0-9_.\-%+]+")
_SECTION_RE = re.compile(
    r"^(?:={3,}\s*.+?\s*={3,}|#{1,4}\s+.+|第[一二三四五六七八九十\d]+[章条节页部分].*|"
    r"[一二三四五六七八九十]+[、.．]\s*.+|\d+[、.．]\s*\S.+)$"
)
_CITE_NUM_RE = re.compile(r"\[\^?(\d+)\]")
_FACT_NUMBER_RE = re.compile(
    r"(?:20\d{2}\s*[-/年.]\s*\d{1,2}(?:\s*[-/月.]\s*\d{1,2}\s*日?)?|\d+(?:\.\d+)?\s*(?:分|学分|%|元|万元|人|名|项|门|小时))"
)
_FULL_DATE_RE = re.compile(r"(20\d{2})\s*[-/年.]\s*(\d{1,2})(?:\s*[-/月.]\s*(\d{1,2})\s*日?)?")
_UNIT_NUM_RE = re.compile(r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)\s*(分|学分|%|元|万元|人|名|项|门|小时)")
_RAW_NUM_RE = re.compile(r"(?<![A-Za-z0-9.])(\d+(?:\.\d+)?)")

# 确定性校园/高教领域同义词组：零 LLM 延迟解决口语与官方公文用语鸿沟
_SYNONYM_GROUPS: tuple[tuple[str, ...], ...] = (
    ("保研", "推免", "推荐免试", "免试攻读研究生", "免试生"),
    ("大创", "大学生创新创业训练计划", "创新训练", "创业训练", "攀登计划"),
    ("互联网+", "国创赛", "国际大学生创新大赛", "创新大赛"),
    ("挑战杯", "课外学术科技作品", "创业计划竞赛", "大挑", "小挑"),
    ("生科赛", "全国大学生生命科学竞赛", "生命科学竞赛", "culsc"),
    ("igem", "国际基因工程机器大赛", "合成生物学", "scau-china"),
    ("综测", "综合素质测评", "综合测评", "德育", "智育"),
    ("绩点", "gpa", "平均学分绩点", "学分绩点", "重修"),
    ("国奖", "国家奖学金", "国家励志奖学金", "奖学金"),
    ("生科院", "生命科学学院", "生物科学", "生物技术", "理科基地班"),
    ("外研社", "国才杯", "理解当代中国", "neccs", "全国大学生英语竞赛"),
    ("数模", "数学建模", "全国大学生数学建模竞赛", "美赛"),
    ("转专业", "专业分流", "辅修", "微专业", "双学位"),
    ("培养方案", "培养计划", "毕业学分", "选修课", "必修课"),
    ("截止", "报名时间", "提交时间", "截止日期", "deadline", "时间节点"),
    ("加分", "奖励", "认定", "学分认定", "创新能力", "发展素养"),
)


def estimate_tokens(text: str) -> int:
    """保守估算文本 Token 数（中英混合，略偏高以防短窗口溢出）。"""
    if not text:
        return 0
    cjk = len(_CJK_RE.findall(text))
    other = len(text) - cjk
    return max(1, int(math.ceil(cjk * 0.78 + other * 0.34)))


def estimate_messages_tokens(messages: list[dict[str, Any]]) -> int:
    """估算 OpenAI chat messages 列表的总输入 Token 数。"""
    total = 16
    for m in messages:
        total += 6
        content = m.get("content")
        if isinstance(content, str):
            total += estimate_tokens(content)
        elif isinstance(content, list):
            total += estimate_tokens(json.dumps(content, ensure_ascii=False))
        tcs = m.get("tool_calls")
        if tcs:
            total += estimate_tokens(json.dumps(tcs, ensure_ascii=False))
    return total


@dataclass(frozen=True)
class ContextBudget:
    """根据模型上下文窗口动态计算的各环节预算。"""

    context_window: int
    output_tokens: int
    input_budget: int
    compact_mode: bool
    tool_output_chars: int
    rag_pack_tokens: int
    chunk_chars: int
    history_turns: int
    channels_lines: int

    @classmethod
    def from_settings(cls, llm: LLMSettings | None = None) -> "ContextBudget":
        ctx_win = max(2048, int(getattr(llm, "context_window", 32768) or 32768))
        req_out = max(512, int(getattr(llm, "max_tokens", 8192) or 8192))
        compact = ctx_win <= 12288

        max_safe_out = max(512, min(req_out, int(ctx_win * 0.32)))
        if ctx_win >= 32768:
            output_tokens = min(max(req_out, 4096), int(ctx_win * 0.45))
        elif ctx_win >= 16384:
            output_tokens = min(max(req_out, 2048), int(ctx_win * 0.35))
        else:
            output_tokens = max_safe_out

        safety = max(256, int(ctx_win * 0.08))
        input_budget = max(1024, ctx_win - output_tokens - safety)

        if ctx_win <= 5120:
            tool_chars, rag_tokens, chunk_chars, turns, ch_lines = 1300, 900, 340, 3, 6
        elif ctx_win <= 12288:
            tool_chars, rag_tokens, chunk_chars, turns, ch_lines = 2400, 1800, 420, 4, 10
        elif ctx_win <= 20480:
            tool_chars, rag_tokens, chunk_chars, turns, ch_lines = 4500, 3200, 500, 6, 16
        else:
            tool_chars, rag_tokens, chunk_chars, turns, ch_lines = 8000, 5200, 580, 10, 24

        return cls(
            context_window=ctx_win,
            output_tokens=output_tokens,
            input_budget=input_budget,
            compact_mode=compact,
            tool_output_chars=tool_chars,
            rag_pack_tokens=rag_tokens,
            chunk_chars=chunk_chars,
            history_turns=turns,
            channels_lines=ch_lines,
        )


# --------------------------------------------------------------------------- #
# 2. 结构感知分块（Parent-Child Chunking）
# --------------------------------------------------------------------------- #
def _split_long_paragraph(para: str, limit: int, overlap: int) -> list[str]:
    """将超长段落尽量按句号/换行边界切分，并保留少量上下文重叠。"""
    if len(para) <= limit:
        return [para]
    sents = re.split(r"(?<=[。！？；.!?\n])", para)
    parts: list[str] = []
    buf = ""
    for s in sents:
        if not s:
            continue
        if len(buf) + len(s) <= limit:
            buf += s
            continue
        if buf.strip():
            parts.append(buf.strip())
        if len(s) <= limit:
            tail = buf[-overlap:] if overlap > 0 and buf else ""
            buf = (tail + s) if len(tail) + len(s) <= limit else s
        else:
            step = max(80, limit - overlap)
            for i in range(0, len(s), step):
                seg = s[i : i + limit].strip()
                if seg:
                    parts.append(seg)
            buf = ""
    if buf.strip():
        parts.append(buf.strip())
    return parts


def chunk_text(
    text: str,
    *,
    target_chars: int = 480,
    overlap: int = 60,
    max_chunks: int = 160,
) -> list[tuple[str, str]]:
    """按文档结构（页码/工作表/标题/段落/句子）切分为 `(section, chunk_text)` 列表。"""
    raw = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not raw:
        return []

    target = max(140, int(target_chars))
    ov = max(0, min(int(overlap), target // 3))
    lines = [ln.rstrip() for ln in raw.split("\n")]

    chunks: list[tuple[str, str]] = []
    cur_section = ""
    buf_lines: list[str] = []
    buf_len = 0

    def flush() -> None:
        nonlocal buf_lines, buf_len
        if not buf_lines:
            return
        joined = "\n".join(buf_lines).strip()
        if joined:
            for sub in _split_long_paragraph(joined, target, ov):
                if sub:
                    chunks.append((cur_section, sub))
                    if len(chunks) >= max_chunks:
                        break
        buf_lines = []
        buf_len = 0

    for ln in lines:
        if len(chunks) >= max_chunks:
            break
        s = ln.strip()
        if not s:
            if buf_len >= target * 0.55:
                flush()
            continue
        if len(s) <= 72 and _SECTION_RE.match(s):
            if buf_len >= 80:
                flush()
            cur_section = s.strip("= #")[:60]
            buf_lines.append(s)
            buf_len += len(s) + 1
            continue
        if buf_len + len(s) + 1 > target and buf_lines:
            prev_tail = buf_lines[-1][-ov:] if ov > 0 and buf_lines else ""
            flush()
            if len(chunks) >= max_chunks:
                break
            if prev_tail and len(prev_tail) + len(s) < target:
                buf_lines.append(prev_tail)
                buf_len = len(prev_tail)
        buf_lines.append(s)
        buf_len += len(s) + 1

    if len(chunks) < max_chunks:
        flush()
    return chunks[:max_chunks]


def _split_children(parent_text: str, child_chars: int = 200, overlap: int = 35) -> list[str]:
    """把一个父块细分为若干子块（短父块直接作为单子块，不重复切分）。"""
    if len(parent_text) <= child_chars + 45:
        return [parent_text]
    return _split_long_paragraph(parent_text, child_chars, overlap)


# --------------------------------------------------------------------------- #
# 3. 分词、确定性同义词扩展与 Parent-Child 混合检索
# --------------------------------------------------------------------------- #
def _tokenize(text: str) -> list[str]:
    """中英混合分词：中文连续串拆 2-gram（短词保留单字），英文/数字保留完整词元。"""
    if not text:
        return []
    low = text.lower()
    tokens: list[str] = []
    for m in _WORD_RE.finditer(low):
        tok = m.group(0).strip(".-")
        if len(tok) >= 2 or tok.isdigit():
            tokens.append(tok)
    for seg in re.findall(r"[\u4e00-\u9fff]+", low):
        n = len(seg)
        if n == 1:
            tokens.append(seg)
        else:
            for i in range(n - 1):
                tokens.append(seg[i : i + 2])
            if n <= 4:
                tokens.append(seg)
    return tokens


def expand_query_terms(query: str) -> tuple[list[str], list[str], list[str]]:
    """对学生提问执行确定性校园/高教同义词扩展。

    返回 `(base_tokens, synonym_tokens, synonym_phrases)`：
      - `base_tokens`：原查询词元（权重 1.0）；
      - `synonym_tokens`：命中同义词组后补齐的官方/等价术语词元（权重 0.55，不喧宾夺主）；
      - `synonym_phrases`：命中的等价短语（用于短语加分）。
    """
    q = (query or "").strip()
    low_q = q.lower()
    base_tokens = _tokenize(q)
    base_set = set(base_tokens)
    syn_tokens: list[str] = []
    syn_seen: set[str] = set()
    syn_phrases: list[str] = []

    for group in _SYNONYM_GROUPS:
        if any(term.lower() in low_q for term in group):
            for term in group:
                t_low = term.lower()
                if t_low in low_q:
                    continue
                if len(t_low) >= 2:
                    syn_phrases.append(t_low)
                for tok in _tokenize(term):
                    if tok not in base_set and tok not in syn_seen:
                        syn_seen.add(tok)
                        syn_tokens.append(tok)

    return base_tokens, syn_tokens, syn_phrases


@dataclass
class RAGChunk:
    chunk_id: str
    evidence_n: int
    title: str
    url: str
    section: str
    text: str                    # 展示/送入模型的完整父块文本（保证上下文完整）
    match_text: str = ""         # 实际参与子块检索的精细片段
    parent_id: str = ""          # 所属父块 ID（用于父子块归并去重）
    pub_date: str = ""
    source: str = "site"
    doc_id: str = ""
    authority_tier: str = ""
    authority_score: int = 0
    freshness_label: str = ""
    freshness_score: int = 0
    trust_score: float = 0.0
    stale: bool = False
    chunk_index: int = 0
    tokens: Counter = field(default_factory=Counter, repr=False)
    token_len: int = 0
    est_tokens: int = 0          # 按父块文本估算的送入模型 Token 消耗


@dataclass
class RAGHit:
    chunk: RAGChunk
    score: float
    bm25_score: float
    trust_factor: float


class SessionRAGIndex:
    """单次会话的内存 Parent-Child RAG 检索器：自动承接网页、文档、本地语料的原文块。"""

    def __init__(self, *, compact: bool = False, chunk_chars: int | None = None) -> None:
        self._lock = threading.Lock()
        self.compact = bool(compact)
        self.chunk_chars = int(chunk_chars or (380 if compact else 560))
        self.child_chars = max(140, min(220, self.chunk_chars // 2))
        self._chunks: list[RAGChunk] = []
        self._seen_parents: set[str] = set()
        self._df: Counter = Counter()
        self._total_len: int = 0
        self._ingested_evidence: set[int] = set()
        self._parent_count: int = 0

    def count(self) -> int:
        with self._lock:
            return len(self._chunks)

    def parent_count(self) -> int:
        with self._lock:
            return self._parent_count

    def source_count(self) -> int:
        with self._lock:
            return len(self._ingested_evidence)

    def ingest(
        self,
        evidence: Evidence,
        text: str,
        *,
        doc_id: str = "",
        section_prefix: str = "",
    ) -> int:
        """将某条已登记 Evidence 的原文切分为 Parent-Child 块并入库，返回新增子块数。"""
        body = (text or "").strip()
        if not body:
            return 0
        raw_parents = chunk_text(body, target_chars=self.chunk_chars, overlap=55)
        if not raw_parents:
            return 0

        added = 0
        with self._lock:
            self._ingested_evidence.add(evidence.n)
            for p_idx, (sec, parent_text) in enumerate(raw_parents):
                if len(parent_text) < 12 and len(raw_parents) > 1:
                    continue
                p_sig = hashlib.sha1(f"{evidence.n}|{parent_text[:260]}".encode("utf-8", "ignore")).hexdigest()[:14]
                if p_sig in self._seen_parents:
                    continue
                self._seen_parents.add(p_sig)
                self._parent_count += 1

                parent_id = f"p{evidence.n}_{p_idx}_{p_sig[:6]}"
                full_sec = f"{section_prefix} · {sec}".strip(" ·") if section_prefix else sec
                parent_est_toks = estimate_tokens(parent_text)
                children = _split_children(parent_text, child_chars=self.child_chars, overlap=35)

                for c_idx, child_text in enumerate(children):
                    # 结构化前导头（Contextual Header）：把文档标题 + 章节/页码注入子块分词，避免脱节
                    contextual_blob = f"{evidence.title} {full_sec} {child_text}"
                    toks = _tokenize(contextual_blob)
                    tf = Counter(toks)
                    tlen = sum(tf.values())
                    for term in tf:
                        self._df[term] += 1
                    self._total_len += tlen
                    self._chunks.append(
                        RAGChunk(
                            chunk_id=f"{parent_id}_s{c_idx}",
                            evidence_n=evidence.n,
                            title=evidence.title,
                            url=evidence.url,
                            section=full_sec,
                            text=parent_text,
                            match_text=child_text,
                            parent_id=parent_id,
                            pub_date=evidence.pub_date,
                            source=evidence.source,
                            doc_id=doc_id,
                            authority_tier=evidence.authority_tier,
                            authority_score=evidence.authority_score,
                            freshness_label=evidence.freshness_label,
                            freshness_score=evidence.freshness_score,
                            trust_score=evidence.trust_score,
                            stale=evidence.stale,
                            chunk_index=p_idx,
                            tokens=tf,
                            token_len=tlen,
                            est_tokens=parent_est_toks,
                        )
                    )
                    added += 1
        return added

    def retrieve(
        self,
        query: str,
        *,
        top_k: int = 6,
        max_tokens: int = 1800,
        evidence_n: int | None = None,
        max_per_evidence: int = 2,
    ) -> list[RAGHit]:
        """按子块高精度 BM25（含同义词扩展）× 权威/时效融合检索，并归并回完整父块输出。"""
        q = (query or "").strip()
        base_tokens, syn_tokens, syn_phrases = expand_query_terms(q)
        phrases = [p.lower() for p in re.split(r"[\s,，、；;？?！!]+", q) if len(p) >= 2]

        with self._lock:
            pool = [c for c in self._chunks if evidence_n is None or c.evidence_n == evidence_n]
            n_docs = len(self._chunks)
            if not pool or n_docs == 0:
                return []
            avgdl = max(1.0, self._total_len / n_docs)
            df_snap = dict(self._df)

        k1 = 1.4
        b = 0.65
        best_by_parent: dict[str, RAGHit] = {}

        for c in pool:
            bm25 = 0.0
            for term in base_tokens:
                tf = c.tokens.get(term, 0)
                if not tf:
                    continue
                df = df_snap.get(term, 1)
                idf = math.log((n_docs - df + 0.5) / (df + 0.5) + 1.0)
                denom = tf + k1 * (1.0 - b + b * (c.token_len / avgdl))
                bm25 += idf * (tf * (k1 + 1.0)) / max(denom, 1e-6)

            for term in syn_tokens:
                tf = c.tokens.get(term, 0)
                if not tf:
                    continue
                df = df_snap.get(term, 1)
                idf = math.log((n_docs - df + 0.5) / (df + 0.5) + 1.0)
                denom = tf + k1 * (1.0 - b + b * (c.token_len / avgdl))
                bm25 += 0.55 * idf * (tf * (k1 + 1.0)) / max(denom, 1e-6)

            low_child = f"{c.title} {c.section} {c.match_text or c.text}".lower()
            phrase_bonus = sum(1.3 for p in phrases if p in low_child)
            phrase_bonus += sum(0.75 for sp in syn_phrases if sp in low_child)
            if _FACT_NUMBER_RE.search(c.match_text or c.text):
                phrase_bonus += 0.35

            raw_rel = bm25 + phrase_bonus
            if raw_rel <= 0.0 and (base_tokens or syn_tokens):
                raw_rel = 0.05 / (1 + c.chunk_index * 0.25)

            trust = c.trust_score if c.trust_score > 0 else 65.0
            trust_factor = 0.72 + 0.38 * (min(max(trust, 0.0), 100.0) / 100.0)
            if c.stale:
                trust_factor *= 0.86

            final_score = raw_rel * trust_factor
            pid = c.parent_id or c.chunk_id
            prev = best_by_parent.get(pid)
            if prev is None or final_score > prev.score:
                best_by_parent[pid] = RAGHit(
                    chunk=c, score=final_score, bm25_score=bm25, trust_factor=trust_factor
                )

        scored = sorted(best_by_parent.values(), key=lambda h: (-h.score, h.chunk.chunk_index))

        picked: list[RAGHit] = []
        per_ev: Counter = Counter()
        used_tokens = 0
        limit_k = max(1, int(top_k))
        tok_cap = max(250, int(max_tokens))

        for hit in scored:
            if len(picked) >= limit_k:
                break
            ev_n = hit.chunk.evidence_n
            if evidence_n is None and per_ev[ev_n] >= max_per_evidence:
                continue
            cost = hit.chunk.est_tokens + 28
            if picked and used_tokens + cost > tok_cap:
                continue
            picked.append(hit)
            per_ev[ev_n] += 1
            used_tokens += cost

        return picked

    def chunks_for_evidence(self, evidence_n: int) -> list[str]:
        """返回某条证据已入库的全部父块原文（供声明级核验使用）。"""
        seen: set[str] = set()
        out: list[str] = []
        with self._lock:
            for c in self._chunks:
                if c.evidence_n == evidence_n:
                    pid = c.parent_id or c.chunk_id
                    if pid not in seen:
                        seen.add(pid)
                        out.append(c.text)
        return out

    def format_context(
        self,
        hits: list[RAGHit],
        *,
        max_tokens: int = 1800,
    ) -> str:
        """将检索命中的 RAG 父块格式化为严格可追溯的证据包。"""
        if not hits:
            return ""
        lines: list[str] = []
        used = 0
        for i, h in enumerate(hits, 1):
            c = h.chunk
            meta_bits: list[str] = []
            if c.section:
                meta_bits.append(f"定位:{c.section}")
            if c.pub_date:
                meta_bits.append(f"日期:{c.pub_date}")
            if c.authority_tier:
                meta_bits.append(f"权威:{c.authority_tier}·{c.authority_score}")
            if c.freshness_label:
                meta_bits.append(f"时效:{c.freshness_label}")
            if c.stale:
                meta_bits.append("⚠️可能已过期")
            meta_s = "｜".join(meta_bits)
            block = f"({i}) [{c.evidence_n}]《{c.title}》" + (f"（{meta_s}）" if meta_s else "") + f"\n{c.text}"
            cost = estimate_tokens(block)
            if lines and used + cost > max_tokens:
                break
            lines.append(block)
            used += cost
        return "\n\n".join(lines)


# --------------------------------------------------------------------------- #
# 4. 短上下文窗口对话压缩（防 4K/8K 模型多步循环溢出）
# --------------------------------------------------------------------------- #
def _summarize_tool_message(content: str, tool_name: str = "") -> str:
    """把较早轮次的冗长工具输出压成极短摘要，保留 [n] 引用与 RAG 检索提示。"""
    nums = sorted(set(_CITE_NUM_RE.findall(content or "")), key=lambda x: int(x))
    cite_s = "".join(f"[{n}]" for n in nums[:10])
    first_line = next((ln.strip() for ln in (content or "").splitlines() if ln.strip()), "")[:110]
    label = f"（{tool_name}）" if tool_name else ""
    if cite_s:
        return (
            f"[较早工具结果已压缩{label}：{first_line}｜原文已入会话 RAG 索引，关联引用 {cite_s}；"
            "如需核查精确条款请调用 rag_search]"
        )
    return f"[较早工具结果已压缩{label}：{first_line}]"


def compact_conversation(
    messages: list[dict[str, Any]],
    budget: ContextBudget,
) -> tuple[list[dict[str, Any]], bool]:
    """确保 `messages` 总估算 Token 严格控制在 `budget.input_budget` 内。"""
    est = estimate_messages_tokens(messages)
    if est <= budget.input_budget:
        return messages, False

    out = [dict(m) for m in messages]
    compacted = False

    last_user_idx = 0
    for idx in range(len(out) - 1, 0, -1):
        m = out[idx]
        if m.get("role") == "user" and not str(m.get("content") or "").startswith("工具执行结果如下"):
            last_user_idx = idx
            break

    protect_from = max(last_user_idx + 1, len(out) - 2)
    for idx in range(1, protect_from):
        m = out[idx]
        role = m.get("role")
        content = str(m.get("content") or "")
        if role == "tool" and len(content) > 260:
            m["content"] = _summarize_tool_message(content, str(m.get("name") or ""))
            compacted = True
        elif role == "user" and content.startswith("工具执行结果如下") and len(content) > 320:
            m["content"] = _summarize_tool_message(content, "ReAct观察")
            compacted = True

    if estimate_messages_tokens(out) <= budget.input_budget:
        return out, compacted

    if last_user_idx > 1:
        head = out[:1]
        tail = out[last_user_idx:]
        middle = out[1:last_user_idx]
        while middle and estimate_messages_tokens(head + middle + tail) > budget.input_budget:
            middle.pop(0)
            compacted = True
        out = head + middle + tail

    if estimate_messages_tokens(out) <= budget.input_budget:
        return out, compacted

    for idx in range(1, len(out)):
        if estimate_messages_tokens(out) <= budget.input_budget:
            break
        m = out[idx]
        if m.get("role") == "tool" or (
            m.get("role") == "user" and str(m.get("content") or "").startswith("工具执行结果如下")
        ):
            content = str(m.get("content") or "")
            if idx < len(out) - 1 and len(content) > 220:
                m["content"] = _summarize_tool_message(content, str(m.get("name") or ""))
                compacted = True
            elif len(content) > budget.tool_output_chars:
                m["content"] = (
                    content[: budget.tool_output_chars]
                    + "\n…（受短上下文窗口限制已截断，完整内容已入 RAG，可调 rag_search 精查）"
                )
                compacted = True

    if estimate_messages_tokens(out) > budget.input_budget and len(out) > 1:
        overflow = estimate_messages_tokens(out) - budget.input_budget
        last_m = out[-1]
        content = str(last_m.get("content") or "")
        keep_chars = max(300, len(content) - int(overflow * 1.4) - 120)
        if keep_chars < len(content):
            last_m["content"] = content[:keep_chars] + "\n…（上下文预算已满，已截断尾部）"
            compacted = True

    return out, compacted


# --------------------------------------------------------------------------- #
# 5. 声明级真实性/忠实度校验（编号 + 数值/日期对齐）
# --------------------------------------------------------------------------- #
def _norm_dates(text: str) -> set[str]:
    """抽取并标准化文本中的日期（2026年9月18日 / 2026-09-18 / 2026.9.18 → 2026-09-18）。"""
    out: set[str] = set()
    for m in _FULL_DATE_RE.finditer(text or ""):
        y, mo, d = int(m.group(1)), int(m.group(2)), m.group(3)
        if 1 <= mo <= 12:
            if d and 1 <= int(d) <= 31:
                out.add(f"{y:04d}-{mo:02d}-{int(d):02d}")
            else:
                out.add(f"{y:04d}-{mo:02d}")
    return out


def _norm_num_val(raw: str) -> str:
    try:
        val = float(raw)
        return str(int(val)) if val.is_integer() else f"{val:g}"
    except ValueError:
        return raw.strip()


def _extract_unit_claims(sentence: str) -> list[tuple[str, str, str]]:
    """从句子中抽取 `(标准化数值, 单位, 原始带单位表达)`，忽略引用编号 `[n]`。"""
    clean = _CITE_NUM_RE.sub("", sentence or "")
    claims: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for m in _UNIT_NUM_RE.finditer(clean):
        num_norm = _norm_num_val(m.group(1))
        unit = m.group(2)
        key = f"{num_norm}{unit}"
        if key not in seen:
            seen.add(key)
            claims.append((num_norm, unit, f"{m.group(1)}{unit}"))
    return claims


def _verify_claims_against_sources(
    answer_text: str,
    ev_map: dict[int, Evidence],
    rag: SessionRAGIndex | None,
) -> list[dict[str, Any]]:
    """逐句比对带 `[n]` 句子的具体日期与带单位数值（含单位对齐）是否在对应 `[n]` 证据原文中出现。"""
    if not answer_text or not ev_map:
        return []

    source_cache: dict[int, tuple[set[str], set[tuple[str, str]], set[str]]] = {}

    def get_source_facts(ev_n: int) -> tuple[set[str], set[tuple[str, str]], set[str]]:
        if ev_n in source_cache:
            return source_cache[ev_n]
        ev = ev_map[ev_n]
        parts = [ev.title, ev.pub_date, ev.body, ev.snippet]
        if rag is not None:
            parts.extend(rag.chunks_for_evidence(ev_n))
        blob = "\n".join(p for p in parts if p)
        dates = _norm_dates(blob)
        unit_nums = {(_norm_num_val(m.group(1)), m.group(2)) for m in _UNIT_NUM_RE.finditer(blob)}
        # 表格行（含 `|`）里的裸数字也纳入兜底（如 Excel/Markdown 表格表头写「分值」、单元格只写「3.0」）
        table_nums: set[str] = set()
        for ln in blob.splitlines():
            if "|" in ln:
                for m in _RAW_NUM_RE.finditer(ln):
                    table_nums.add(_norm_num_val(m.group(1)))
        source_cache[ev_n] = (dates, unit_nums, table_nums)
        return dates, unit_nums, table_nums

    unverified: list[dict[str, Any]] = []
    seen_keys: set[tuple[tuple[int, ...], str]] = set()

    for sent in re.split(r"[。！？\n；;]+", answer_text):
        s = sent.strip()
        if not s:
            continue
        cite_ids = sorted({int(x) for x in _CITE_NUM_RE.findall(s) if int(x) in ev_map})
        if not cite_ids:
            continue

        all_dates: set[str] = set()
        all_unit_nums: set[tuple[str, str]] = set()
        all_table_nums: set[str] = set()
        for cid in cite_ids:
            d_set, un_set, tn_set = get_source_facts(cid)
            all_dates |= d_set
            all_unit_nums |= un_set
            all_table_nums |= tn_set

        # 1) 校验具体日期（完整年月日或年月）
        for d_str in sorted(_norm_dates(s)):
            matched = d_str in all_dates or any(sd.startswith(d_str) or d_str.startswith(sd) for sd in all_dates)
            if not matched:
                key = (tuple(cite_ids), d_str)
                if key not in seen_keys:
                    seen_keys.add(key)
                    unverified.append({
                        "type": "date",
                        "claim": d_str,
                        "cite_ids": cite_ids,
                        "sentence": s[:90],
                    })

        # 2) 校验带单位数值（数值 + 单位必须共同对齐，避免 5% 误放行 5.0分）
        for num_norm, unit, raw_claim in _extract_unit_claims(s):
            if (num_norm, unit) not in all_unit_nums and num_norm not in all_table_nums:
                key = (tuple(cite_ids), raw_claim)
                if key not in seen_keys:
                    seen_keys.add(key)
                    unverified.append({
                        "type": "number",
                        "claim": raw_claim,
                        "cite_ids": cite_ids,
                        "sentence": s[:90],
                    })

        if len(unverified) >= 6:
            break

    return unverified[:6]


def audit_grounding(
    answer_text: str,
    evidence: list[Evidence],
    rag: SessionRAGIndex | None = None,
    budget: ContextBudget | None = None,
) -> dict[str, Any]:
    """核验回答中的 `[n]` 引用与具体日期/数值声明是否与证据原文一致。"""
    ev_map = {e.n: e for e in evidence}
    cited_raw = [int(x) for x in _CITE_NUM_RE.findall(answer_text or "")]
    cited_ids = sorted(set(cited_raw))
    valid_ids = [n for n in cited_ids if n in ev_map]
    invalid_ids = [n for n in cited_ids if n not in ev_map]

    stale_cited = [n for n in valid_ids if ev_map[n].stale]
    low_auth_cited = [n for n in valid_ids if ev_map[n].authority_tier == "C"]

    trust_vals = [ev_map[n].trust_score for n in valid_ids if ev_map[n].trust_score > 0]
    if not trust_vals:
        trust_vals = [e.trust_score for e in evidence if e.trust_score > 0]
    avg_trust = round(sum(trust_vals) / len(trust_vals), 1) if trust_vals else 0.0

    has_numbers = bool(_FACT_NUMBER_RE.search(answer_text or ""))
    uncited_warning = bool(has_numbers and evidence and not valid_ids)
    unverified_claims = _verify_claims_against_sources(answer_text, ev_map, rag)

    verified = (
        (not invalid_ids)
        and (not uncited_warning)
        and (not unverified_claims)
        and (bool(valid_ids) or not evidence)
    )
    return {
        "verified": verified,
        "rag_mode": "parent_child_synonym",
        "cited_ids": cited_ids,
        "valid_cited_ids": valid_ids,
        "invalid_cited_ids": invalid_ids,
        "unverified_claims": unverified_claims,
        "stale_cited_ids": stale_cited,
        "low_authority_cited_ids": low_auth_cited,
        "sources_count": len(evidence),
        "chunks_indexed": rag.count() if rag is not None else 0,
        "parents_indexed": rag.parent_count() if rag is not None else 0,
        "avg_trust_score": avg_trust,
        "uncited_warning": uncited_warning,
        "compact_mode": bool(budget.compact_mode) if budget is not None else False,
        "context_window": int(budget.context_window) if budget is not None else 32768,
    }
