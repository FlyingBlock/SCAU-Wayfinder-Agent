"""编排层：Query 分解 → 站内/公网检索 → 缺口检测 → 补检索 → 带引用生成（指南 §8）。

与「一次检索 + 一次生成」的区别就在这里：
  · 开放问题先被拆成 4-8 条可检索的子查询（site / web 分流）
  · 每条子查询独立检索，去重后汇总
  · 让 LLM 判断证据是否足够，不足则生成新查询再补一轮（默认最多 2 轮）
  · 生成时把所有证据编号，要求逐句标注来源；无来源的必须写成「推测」
"""
from __future__ import annotations

import concurrent.futures as cf
import datetime
import json
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

from . import channels as ch_mod
from . import prompts
from ..calc import Calculator
from ..core.config import SETTINGS, Settings, env_compat
from .ledger import Evidence, EvidenceLedger
from .llm import LLM, LLMError, ToolCall, ToolCallingUnsupported, TurnResult, extract_json
from .rag import (
    ContextBudget,
    SessionRAGIndex,
    audit_grounding,
    compact_conversation,
)
from ..corpus.store import Hit, Store
from .tools import (
    DEFAULT_UPLOAD_DIR,
    ToolContext,
    ToolRegistry,
    build_default_registry,
    load_uploaded_document,
)
from .websearch import WebResult, WebSearcher

TraceFn = Callable[[str, dict], None]

#: 流式增量回调：`on_delta(正文片段, is_final)`。
#: is_final=True 的那一次调用片段为空，表示「正文到此为止」——
#: 前端据此把光标收掉、把「引用来源」侧栏补全。
DeltaFn = Callable[[str, bool], None]
#: 思考流式增量回调：`on_thought(step, 思考片段, is_final)`，流式写入工具调用框（默认折叠）。
ThoughtFn = Callable[[int, str, bool], None]

#: 生成答案时的 token 预算：默认取 LLM_MAX_TOKENS，但不低于 GENERATE_MIN_TOKENS；
#: 万一还是被思维链吃光（正文为空 / finish_reason=length），最多加到
#: GENERATE_MAX_TOKENS 再问一次。上限刻意留有富余 —— 思维链模型一段答案
#: 实测要 6000-10000 token（思考占大头），4096 那种预算必然只拿到空正文。
GENERATE_MIN_TOKENS = 4096
GENERATE_MAX_TOKENS = 32768
DEFAULT_AGENT_STEPS = 8
MAX_AGENT_STEPS = 16


@dataclass
class Answer:
    question: str
    text: str
    evidence: list[Evidence] = field(default_factory=list)
    subqueries: list[dict] = field(default_factory=list)
    rounds: int = 0
    trace: list[tuple[str, dict]] = field(default_factory=list)
    error: str = ""
    prompt: str = ""          # dry_run 时填充：真正会送进模型的上下文
    # 引用来源（结构化，给右侧「引用来源」侧栏用）。正文里只留 [n] 标号，
    # 链接一律收进侧栏 —— 见 Agent.citation_payload。
    citations: list[dict] = field(default_factory=list)
    # 对话卡片（活动/赛事、附件、关键时间）。由 wayfinder.qa.cards 从证据里确定性抽取，
    # 不经模型生成——见 cards.py 的模块说明。
    cards: dict = field(default_factory=dict)
    # RAG 真实性/引用核验元数据（已索引片段数、有效引用编号、平均权威/时效分、上下文模式等）
    grounding: dict = field(default_factory=dict)


# --------------------------------------------------------------------------- #
def rrf_merge(rank_lists: list[list[int]], k: int = 60) -> list[tuple[int, float]]:
    """倒数排名融合（指南 §7.2）：多路子查询的排名结果合并排序。"""
    scores: dict[int, float] = {}
    for ranks in rank_lists:
        for i, doc_id in enumerate(ranks, start=1):
            scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (k + i)
    return sorted(scores.items(), key=lambda kv: -kv[1])


_WEB_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
           "(KHTML, like Gecko) Chrome/122.0 Safari/537.36")

# 公网原件往往是整页，用这些信号挑出真正有信息的段落
_INFO_HINTS = (
    "报名", "截止", "时间", "日期", "条件", "要求", "对象", "资格", "流程", "赛制",
    "奖项", "奖金", "组织", "主办", "承办", "联系", "费用", "名额", "名额",
    "初赛", "复赛", "决赛", "国赛", "省赛", "校赛", "评审", "材料", "提交",
    "推免", "保研", "学分", "绩点", "考试", "科目", "招生", "培养", "就业",
)
_DATE_IN_TEXT = re.compile(r"\d{4}\s*[-/年]\s*\d{1,2}")


def _condense(text: str, limit: int) -> str:
    """把长正文压到 limit 字符：**只挑有信息的段落**，不够再回填开头段落。

    公网原件（赛事官网、新闻页）里大量是导航、页脚、相关推荐。若按
    「靠前优先」截断，预算会被导航吃光，真正写「报名截止 2027-01-15」的
    那一段反而进不了上下文。
    """
    if not text:
        return ""
    if len(text) <= limit:
        return text
    paras = [p.strip() for p in text.split("\n") if p.strip()]
    if not paras:
        return text[:limit]

    scored: list[tuple[float, int, str]] = []
    for i, p in enumerate(paras):
        s = float(sum(1 for h in _INFO_HINTS if h in p))
        if _DATE_IN_TEXT.search(p):
            s += 1.5
        if len(p) < 8:                       # 过短的碎片（面包屑、单字行）
            s -= 0.5
        scored.append((s, i, p))

    informative = [t for t in scored if t[0] >= 1.0]
    informative.sort(key=lambda t: (-t[0], t[1]))

    picked: list[tuple[int, str]] = []
    used = 0
    for _, i, p in informative:
        if used + len(p) > limit:
            continue
        picked.append((i, p))
        used += len(p)
        if used >= limit * 0.9:
            break

    if used < limit * 0.5:                   # 信息段落太少 → 用开头段落回填
        for _, i, p in sorted(scored, key=lambda t: t[1]):
            if any(i == j for j, _ in picked):
                continue
            if used + len(p) > limit:
                continue
            picked.append((i, p))
            used += len(p)
            if used >= limit * 0.9:
                break

    if not picked:
        return text[:limit]
    picked.sort(key=lambda t: t[0])          # 恢复原文顺序
    return "\n".join(p for _, p in picked)


class Agent:
    def __init__(self, store: Store | None, llm: LLM, searcher: WebSearcher | None = None,
                 settings: Settings | None = None,
                 calculator: Calculator | None = None,
                 registry: ToolRegistry | None = None) -> None:
        self.store = store
        self.llm = llm
        self.searcher = searcher
        self.s = settings or SETTINGS
        self.calculator = calculator
        self.registry = registry or build_default_registry()

    # ------------------------------------------------------------------ #
    # Agent 循环（多轮对话 + 自主工具调用 + 证据账本 + 确定性卡片）
    # ------------------------------------------------------------------ #
    def run_loop(
        self,
        messages: list[dict[str, Any]],
        *,
        max_steps: int | None = None,
        file_ids: list[str] | None = None,
        calc_context: dict[str, Any] | None = None,
        trace: TraceFn | None = None,
        dry_run: bool = False,
        on_delta: DeltaFn | None = None,
        on_thought: ThoughtFn | None = None,
        cancel_event: threading.Event | None = None,
        upload_dir: Path | None = None,
        allow_local_urls: bool = False,
    ) -> Answer:
        """执行真正的 Agent 工具循环：Thought → Tool Call(s) → Observation → Answer。

        · 即使本地语料库为空（0 篇），仍可通过华农官方列表页存档 + 实时浏览、
          网页抓取、文档（Word/Excel/PPT/PDF/TXT）解析、公网搜索与计算器正常运行；
        · 支持多轮对话历史；
        · 端点不支持原生 OpenAI `tools` 时自动降级到结构化 ReAct JSON 协议；
        · 过程里拿到的所有校内通知、网页、文档自动登记进 `EvidenceLedger` 分配 `[n]`，
          收尾时复用 `cards.build_cards()` 生成确定性活动/附件/时间卡片。
        """
        tr = trace or (lambda step, data: None)
        question = self._extract_latest_question(messages)
        if dry_run:
            return self.answer_iter(
                question, max_rounds=0, trace=tr, dry_run=True, on_delta=on_delta
            )

        steps_limit = max(
            1,
            min(
                int(max_steps if max_steps is not None else DEFAULT_AGENT_STEPS),
                MAX_AGENT_STEPS,
            ),
        )
        ledger = EvidenceLedger()
        ctx_budget = ContextBudget.from_settings(self.s.llm)
        rag_index = SessionRAGIndex(
            compact=ctx_budget.compact_mode,
            chunk_chars=ctx_budget.chunk_chars,
        )
        up_dir = Path(upload_dir) if upload_dir else DEFAULT_UPLOAD_DIR
        calc = self.calculator
        if calc is None:
            try:
                calc = Calculator()
            except Exception:
                calc = None

        ctx = ToolContext(
            store=self.store,
            searcher=self.searcher,
            calculator=calc,
            settings=self.s,
            ledger=ledger,
            upload_dir=up_dir,
            calc_context=dict(calc_context or {}),
            cancel_event=cancel_event,
            allow_local_urls=allow_local_urls,
            rag=rag_index,
            budget=ctx_budget,
            user_question=question,
        )

        # 预加载用户本次对话上传的文档（登记进账本、缓存并自动切块入 RAG 索引）
        attached_notes: list[str] = []
        for fid in file_ids or []:
            doc = load_uploaded_document(str(fid), up_dir, ledger, rag=rag_index)
            if doc is not None:
                attached_notes.append(
                    f"- [{doc.evidence_n}] doc_id=`{doc.doc_id}` | {doc.name}（.{doc.kind}，共 {len(doc.text)} 字，已入 RAG 索引）"
                )
        if attached_notes:
            tr(
                "attachments_loaded",
                {
                    "count": len(attached_notes),
                    "chunks_indexed": rag_index.count(),
                    "parents_indexed": rag_index.parent_count(),
                },
            )
            if rag_index.count() > 0:
                tr(
                    "rag_ingest",
                    {
                        "step": 0,
                        "tool": "upload",
                        "added": rag_index.count(),
                        "chunks_indexed": rag_index.count(),
                        "parents_indexed": rag_index.parent_count(),
                        "sources": rag_index.source_count(),
                    },
                )

        system_prompt = self._build_agent_system(ctx)
        conv: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        conv.extend(self._sanitize_history(messages, attached_notes, budget=ctx_budget))

        schemas = self.registry.openai_schemas()
        react_mode = False
        called_sigs: set[str] = set()
        final_text = ""
        error_msg = ""
        steps_used = 0
        budget = ctx_budget.output_tokens

        for step in range(1, steps_limit + 1):
            if cancel_event is not None and cancel_event.is_set():
                error_msg = "已按用户请求停止本次执行。"
                break
            steps_used = step
            conv, did_compact = compact_conversation(conv, ctx_budget)
            if did_compact:
                tr(
                    "context_compact",
                    {
                        "step": step,
                        "context_window": ctx_budget.context_window,
                        "compact_mode": ctx_budget.compact_mode,
                        "chunks_indexed": rag_index.count(),
                    },
                )
            tr("thinking", {"step": step, "max_steps": steps_limit, "mode": "react" if react_mode else "tools"})

            try:
                if not react_mode:
                    turn = self._call_llm_step(
                        conv,
                        tools=schemas,
                        max_tokens=budget,
                        on_delta=on_delta,
                        on_thought=on_thought,
                        step=step,
                    )
                else:
                    turn = self._call_llm_step(
                        conv,
                        tools=None,
                        max_tokens=budget,
                        on_delta=None,
                        on_thought=on_thought,
                        step=step,
                    )
            except ToolCallingUnsupported:
                react_mode = True
                tr("fallback", {"reason": "endpoint_no_native_tools"})
                conv[0]["content"] = (
                    system_prompt
                    + "\n"
                    + prompts.REACT_FALLBACK_INSTRUCTION.replace(
                        "{tools_desc}", self._tools_desc_text()
                    )
                )
                try:
                    turn = self._call_llm_step(
                        conv,
                        tools=None,
                        max_tokens=budget,
                        on_delta=None,
                        on_thought=on_thought,
                        step=step,
                    )
                except LLMError as e:
                    error_msg = str(e)
                    break
            except LLMError as e:
                error_msg = str(e)
                break

            # ---- ReAct 降级模式：从文本中解析 JSON 动作或最终回答 ----
            if react_mode:
                parsed_calls, react_final, react_thought = self._parse_react_reply(turn.content)
                if react_thought:
                    tr("thought", {"step": step, "text": react_thought[:240]})
                if not parsed_calls:
                    final_text = react_final or turn.content
                    if on_delta is not None and final_text:
                        on_delta(final_text, False)
                        on_delta("", True)
                    break
                conv.append({"role": "assistant", "content": turn.content})
                obs_parts = self._execute_tool_calls(
                    step, parsed_calls, ctx, called_sigs, tr
                )
                obs_blob = "\n\n".join(
                    f"【工具结果：{tc.name}】\n{out_text}"
                    for tc, out_text in obs_parts
                )
                conv.append({"role": "user", "content": f"工具执行结果如下，请继续下一步决策或给出最终回答：\n\n{obs_blob}"})
                continue

            # ---- 原生 Function Calling 模式 ----
            if turn.has_tool_calls:
                if turn.content.strip():
                    tr("thought", {"step": step, "text": turn.content.strip()[:240]})
                elif not turn.reasoning.strip() and on_thought is not None:
                    # 普通非推理模型不会吐出 reasoning_content：生成简短规划思考流写入折叠思考块
                    plan_items = []
                    for tc in turn.tool_calls:
                        spec = self.registry.get(tc.name)
                        lbl = spec.label if spec else tc.name
                        args = tc.parsed_arguments()
                        arg_hint = "，".join(f"{k}={str(v)[:28]}" for k, v in list(args.items())[:2] if v not in ("", None))
                        plan_items.append(f"{lbl}（{arg_hint}）" if arg_hint else lbl)
                    plan_txt = f"第 {step} 步检索规划：准备并行调用 " + "、".join(plan_items) + "，收集官方一手依据并切块入 RAG。"
                    on_thought(step, plan_txt, False)
                    on_thought(step, "", True)
                conv.append({
                    "role": "assistant",
                    "content": turn.content or "",
                    "tool_calls": [tc.as_openai_dict() for tc in turn.tool_calls],
                })
                obs_parts = self._execute_tool_calls(
                    step, turn.tool_calls, ctx, called_sigs, tr
                )
                for tc, out_text in obs_parts:
                    conv.append({
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "name": tc.name,
                        "content": out_text,
                    })
                continue

            # 没有工具调用 → 本轮即为最终答案
            final_text = turn.content.strip()
            break

        # 步数耗尽仍未产出最终正文 → 注入 RAG 精选原文包，强制无工具收尾总结一次
        if not final_text and not error_msg and not (cancel_event is not None and cancel_event.is_set()):
            tr("thinking", {"step": steps_used + 1, "max_steps": steps_limit, "finalizing": True})
            rag_pack = ""
            if rag_index.count() > 0:
                hits = rag_index.retrieve(
                    question,
                    top_k=5 if ctx_budget.compact_mode else 8,
                    max_tokens=ctx_budget.rag_pack_tokens,
                )
                rag_pack = rag_index.format_context(hits, max_tokens=ctx_budget.rag_pack_tokens)
            fin_prompt = (
                "已达到最大检索步数。请停止调用工具，严格基于已获取的证据给出完整、清晰的中文最终回答"
                "（每条具体数据紧跟 [n] 引用，不要贴裸 URL，找不到的事实如实说明未能证实）。"
            )
            if rag_pack:
                fin_prompt += f"\n\n【会话 RAG 精选原文证据包（已按相关性与权威/时效排序）】\n{rag_pack}"
            conv.append({"role": "user", "content": fin_prompt})
            conv, _ = compact_conversation(conv, ctx_budget)
            try:
                turn = self._call_llm_step(
                    conv,
                    tools=None,
                    max_tokens=budget,
                    on_delta=on_delta,
                    on_thought=on_thought,
                    step=steps_used + 1,
                )
                final_text = turn.content.strip()
                if react_mode:
                    _, rf, _ = self._parse_react_reply(final_text)
                    if rf:
                        final_text = rf
            except LLMError as e:
                error_msg = str(e)

        if rag_index.count() > 0:
            tr(
                "rag_rerank",
                {
                    "step": steps_used,
                    "hits": min(rag_index.parent_count(), 6),
                    "chunks_indexed": rag_index.count(),
                    "parents_indexed": rag_index.parent_count(),
                },
            )
        evidence = ledger.items()
        tr("evidence", {"count": len(evidence), "chunks_indexed": rag_index.count()})
        cards = self._build_cards(evidence)
        tr("cards", {"stats": cards.get("stats", {})})
        cites = self.citation_payload(evidence)
        grounding = audit_grounding(final_text, evidence, rag_index, ctx_budget)
        tr("grounding", grounding)

        return Answer(
            question=question,
            text=final_text,
            evidence=evidence,
            rounds=steps_used,
            error=error_msg,
            cards=cards,
            citations=cites,
            grounding=grounding,
        )

    def _call_llm_step(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None,
        max_tokens: int,
        on_delta: DeltaFn | None,
        on_thought: ThoughtFn | None = None,
        step: int = 1,
    ) -> TurnResult:
        """执行一轮 LLM 调用（思考与正文双通道实时流式下发 + 非流式兜底）。"""
        want_stream = (on_delta is not None) or (on_thought is not None)
        if not want_stream:
            turn = self.llm.chat_turn(
                messages,
                tools=tools,
                tool_choice="auto" if tools else None,
                temperature=0.2,
                max_tokens=max_tokens,
                stream=False,
            )
            if not turn.has_tool_calls and not turn.content.strip() and turn.finish_reason == "length":
                bigger = min(max_tokens * 2, GENERATE_MAX_TOKENS)
                if bigger > max_tokens:
                    turn = self.llm.chat_turn(
                        messages,
                        tools=tools,
                        tool_choice="auto" if tools else None,
                        temperature=0.2,
                        max_tokens=bigger,
                        stream=False,
                    )
            return turn

        # 双通道流式：
        # 1) reasoning_content / <think> 思考段实时经 on_thought 写入工具调用框（前端默认折叠）；
        # 2) 正式正文 content 实时经 on_delta 写入回答正文气泡，不再被 reasoning 阻塞；
        # 3) 若端点不支持 stream（非 ToolCallingUnsupported 的 LLMError），自动退回非流式。
        sent = False
        thought_started = False
        thought_closed = False

        def close_thought() -> None:
            nonlocal thought_closed
            if thought_started and not thought_closed and on_thought is not None:
                thought_closed = True
                on_thought(step, "", True)

        def on_reason_piece(piece: str) -> None:
            nonlocal thought_started
            if not piece or on_thought is None:
                return
            thought_started = True
            on_thought(step, piece, False)

        def on_piece(piece: str) -> None:
            nonlocal sent
            if not piece or on_delta is None:
                return
            close_thought()
            sent = True
            on_delta(piece, False)

        try:
            turn = self.llm.chat_turn(
                messages,
                tools=tools,
                tool_choice="auto" if tools else None,
                temperature=0.2,
                max_tokens=max_tokens,
                stream=True,
                on_delta=on_piece if on_delta is not None else None,
                on_reasoning=on_reason_piece if on_thought is not None else None,
            )
        except ToolCallingUnsupported:
            close_thought()
            raise
        except LLMError:
            close_thought()
            if sent:
                raise
            # 端点可能不支持流式 → 退回同步调用
            turn = self.llm.chat_turn(
                messages,
                tools=tools,
                tool_choice="auto" if tools else None,
                temperature=0.2,
                max_tokens=max_tokens,
                stream=False,
            )
            if turn.reasoning and on_thought is not None:
                on_thought(step, turn.reasoning, False)
                on_thought(step, "", True)
            if not turn.has_tool_calls and turn.content and on_delta is not None:
                on_delta(turn.content, False)
                on_delta("", True)
            return turn

        close_thought()
        if turn.has_tool_calls:
            return turn

        # 思维链吃满预算导致正文为空/截断且还没往外发过 → 翻倍重试
        if (not turn.content.strip() or turn.finish_reason == "length") and not sent:
            bigger = min(max_tokens * 2, GENERATE_MAX_TOKENS)
            if bigger > max_tokens:
                try:
                    turn2 = self.llm.chat_turn(
                        messages,
                        tools=tools,
                        tool_choice="auto" if tools else None,
                        temperature=0.2,
                        max_tokens=bigger,
                        stream=False,
                    )
                    if turn2.content.strip() or turn2.has_tool_calls:
                        turn = turn2
                except LLMError:
                    pass
            if not turn.has_tool_calls and turn.content and on_delta is not None:
                on_delta(turn.content, False)
                on_delta("", True)
            return turn

        if not sent and turn.content and on_delta is not None:
            on_delta(turn.content, False)
            sent = True
        if sent and on_delta is not None:
            on_delta("", True)
        return turn

    def _execute_tool_calls(
        self,
        step: int,
        tool_calls: list[ToolCall],
        ctx: ToolContext,
        called_sigs: set[str],
        tr: TraceFn,
    ) -> list[tuple[ToolCall, str]]:
        """并行执行同一轮的多个工具调用，带重复调用拦截与 trace 事件推送。"""
        indexed: list[tuple[int, ToolCall, dict[str, Any], str]] = []
        for idx, tc in enumerate(tool_calls):
            args = tc.parsed_arguments()
            sig = f"{tc.name}:{json.dumps(args, ensure_ascii=False, sort_keys=True)}"
            spec = self.registry.get(tc.name)
            tr(
                "tool_call",
                {
                    "step": step,
                    "id": tc.id,
                    "name": tc.name,
                    "label": spec.label if spec else tc.name,
                    "args": args,
                },
            )
            indexed.append((idx, tc, args, sig))

        def run_one(item: tuple[int, ToolCall, dict[str, Any], str]) -> tuple[int, ToolCall, str]:
            idx, tc, args, sig = item
            t0 = time.time()
            if sig in called_sigs:
                ms = int((time.time() - t0) * 1000)
                text = "提示：本轮会话已经用完全相同的参数调用过该工具，避免重复调用。请更换参数/工具，或基于已有证据组织答案。"
                tr(
                    "tool_result",
                    {
                        "step": step,
                        "id": tc.id,
                        "name": tc.name,
                        "ok": True,
                        "summary": "跳过重复调用",
                        "ms": ms,
                    },
                )
                return idx, tc, text
            called_sigs.add(sig)
            before_chunks = ctx.rag.count() if ctx.rag is not None else 0
            out = self.registry.execute(tc.name, ctx, args)
            ms = int((time.time() - t0) * 1000)
            spec = self.registry.get(tc.name)
            tr(
                "tool_result",
                {
                    "step": step,
                    "id": tc.id,
                    "name": tc.name,
                    "label": spec.label if spec else tc.name,
                    "ok": out.ok,
                    "summary": out.summary or ("完成" if out.ok else "失败"),
                    "ms": ms,
                },
            )
            if ctx.rag is not None:
                after_chunks = ctx.rag.count()
                if after_chunks > before_chunks:
                    tr(
                        "rag_ingest",
                        {
                            "step": step,
                            "tool": tc.name,
                            "added": after_chunks - before_chunks,
                            "chunks_indexed": after_chunks,
                            "parents_indexed": ctx.rag.parent_count(),
                            "sources": ctx.rag.source_count(),
                        },
                    )
                if tc.name == "rag_search" and out.ok:
                    tr(
                        "rag_rerank",
                        {
                            "step": step,
                            "hits": int((out.data or {}).get("hits") or 0),
                            "hydrated": int((out.data or {}).get("hydrated") or 0),
                            "query": str((out.data or {}).get("query") or ""),
                            "chunks_indexed": after_chunks,
                            "parents_indexed": ctx.rag.parent_count(),
                        },
                    )
            return idx, tc, out.text

        if len(indexed) == 1:
            _, tc, text = run_one(indexed[0])
            return [(tc, text)]

        results: list[tuple[int, ToolCall, str]] = []
        with cf.ThreadPoolExecutor(max_workers=min(4, len(indexed))) as ex:
            for r in ex.map(run_one, indexed):
                results.append(r)
        results.sort(key=lambda x: x[0])
        return [(tc, text) for _, tc, text in results]

    def _build_agent_system(self, ctx: ToolContext) -> str:
        art_count = 0
        if ctx.store is not None:
            try:
                art_count = ctx.store.count_articles()
            except Exception:
                art_count = 0
        if art_count > 0:
            corpus_status = f"本地 SQLite 语料库已有 {art_count} 篇校内通知（可用 search_corpus 快速查，也可用 browse_official_list 实时查最新官网）。"
        else:
            corpus_status = "本地语料库当前为空（0 篇）。请直接通过 list_official_channels + browse_official_list 实时检索华农官网通知，并配合 fetch_webpage / fetch_and_parse_document / web_search / calc 工具。"

        user_ctx_lines: list[str] = []
        snap = ctx.calc_context or {}
        if snap:
            bits = []
            if snap.get("major_id"):
                bits.append(f"专业={snap['major_id']}")
            if snap.get("grade"):
                bits.append(f"年级={snap['grade']}")
            if snap.get("cohort_size") or snap.get("rank"):
                bits.append(f"排名={snap.get('rank', '?')}/{snap.get('cohort_size', '?')}")
            if isinstance(snap.get("scores"), dict) and snap["scores"]:
                bits.append(f"已录成绩={len(snap['scores'])}门")
            if isinstance(snap.get("basket"), list) and snap["basket"]:
                bits.append(f"活动篮={len(snap['basket'])}项")
            if bits:
                user_ctx_lines.append("【用户已授权附带的学业计算器概况】" + "；".join(bits) + "（可直接调 evaluate_academic_plan / calc_target_gpa 精确测算）。")

        ch_limit = 4 if (ctx.budget is not None and ctx.budget.compact_mode) else 10
        tpl = prompts.AGENT_SYSTEM_COMPACT if (ctx.budget is not None and ctx.budget.compact_mode) else prompts.AGENT_SYSTEM
        return tpl.format(
            today=datetime.date.today().isoformat(),
            corpus_status=corpus_status,
            channels_summary=ch_mod.summary_for_prompt(max_items=ch_limit),
            user_context="\n".join(user_ctx_lines),
        )

    @staticmethod
    def _sanitize_history(
        messages: list[dict[str, Any]],
        attached_notes: list[str],
        *,
        budget: ContextBudget | None = None,
    ) -> list[dict[str, Any]]:
        max_msgs = (budget.history_turns * 2) if budget is not None else 16
        ast_cap = 900 if (budget is not None and budget.compact_mode) else 2600
        cleaned: list[dict[str, Any]] = []
        for m in (messages or [])[-max_msgs:]:
            if not isinstance(m, dict):
                continue
            role = str(m.get("role") or "").strip().lower()
            if role not in ("user", "assistant"):
                continue
            content = str(m.get("content") or "").strip()
            if not content:
                continue
            if role == "assistant" and len(content) > ast_cap:
                content = content[: max(200, ast_cap - 120)] + "\n…（历史回答已折叠）"
            cleaned.append({"role": role, "content": content})
        if not cleaned:
            cleaned.append({"role": "user", "content": ""})
        if attached_notes:
            note_block = (
                "\n\n【用户本次附带的上传文档（已自动切块入 RAG 索引，可直接调用 rag_search 或 read_document 精查）】\n"
                + "\n".join(attached_notes)
            )
            # 附加到最后一条 user 消息
            for i in range(len(cleaned) - 1, -1, -1):
                if cleaned[i]["role"] == "user":
                    cleaned[i]["content"] += note_block
                    break
        return cleaned

    @staticmethod
    def _extract_latest_question(messages: list[dict[str, Any]]) -> str:
        for m in reversed(messages or []):
            if isinstance(m, dict) and str(m.get("role") or "").lower() == "user":
                text = str(m.get("content") or "").strip()
                if text:
                    return text
        return ""

    def _tools_desc_text(self) -> str:
        lines = []
        for spec in self.registry.specs():
            props = (spec.parameters or {}).get("properties") or {}
            args_str = ", ".join(props.keys())
            lines.append(f"- {spec.name}({args_str}): {spec.description}")
        return "\n".join(lines)

    @staticmethod
    def _parse_react_reply(raw: str) -> tuple[list[ToolCall], str, str]:
        """解析 ReAct JSON 降级回复，返回 (tool_calls, final_answer, thought)。"""
        text = (raw or "").strip()
        if not text:
            return [], "", ""
        try:
            obj = extract_json(text)
        except LLMError:
            return [], text, ""
        if not isinstance(obj, dict):
            return [], text, ""
        thought = str(obj.get("thought") or "").strip()
        final = str(obj.get("final_answer") or "").strip()
        calls_raw = obj.get("tool_calls") or []
        calls: list[ToolCall] = []
        if isinstance(calls_raw, list):
            for i, item in enumerate(calls_raw[:3], 1):
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or "").strip()
                if not name:
                    continue
                args = item.get("arguments")
                if isinstance(args, dict):
                    args_str = json.dumps(args, ensure_ascii=False)
                else:
                    args_str = str(args or "{}")
                calls.append(ToolCall(id=f"react_{i}", name=name, arguments=args_str))
        return calls, final, thought

    # ------------------------------------------------------------------ #
    def answer(self, question: str, *, max_rounds: int | None = None,
               trace: TraceFn | None = None, dry_run: bool = False,
               on_delta: DeltaFn | None = None) -> Answer:
        return self.answer_iter(question, max_rounds=max_rounds, trace=trace,
                                dry_run=dry_run, on_delta=on_delta)

    def answer_iter(self, question: str, *, max_rounds: int | None = None,
                    trace: TraceFn | None = None, dry_run: bool = False,
                    on_delta: DeltaFn | None = None) -> Answer:
        """同步执行完整流程（带上限保护）。trace 回调用于前端展示中间步骤。

        dry_run=True 时：跳过所有 LLM 调用（分解用确定性兜底、缺口检测跳过），
        只跑到证据聚合为止，并把最终 prompt 放进 Answer.prompt。
        用于「不花 token 验证抓取与检索是否靠谱」。

        on_delta 给定时，最终回答改为**流式生成**：正文增量边走边回调，
        用户不用等整段答案生成完才看到第一个字。
        """
        rounds = 0 if dry_run else (self.s.agent_max_rounds if max_rounds is None else max_rounds)
        tr = trace or (lambda step, data: None)

        # ① 意图分解
        if dry_run or not self.llm.configured:
            subqueries = self.fallback_subqueries(question)
        else:
            subqueries = self._decompose(question)
        tr("decompose", {"subqueries": subqueries})
        if not subqueries:
            subqueries = [{"query": question, "scope": "site", "why": "兜底"}]

        evidence: list[Evidence] = []
        seen: set[str] = set()
        tried: list[str] = [sq["query"] for sq in subqueries]
        pending = list(subqueries)

        for rnd in range(rounds + 1):
            if not pending:
                break
            tr("retrieve", {"round": rnd + 1, "queries": [q["query"] for q in pending]})
            found = self._retrieve(pending, question)
            new_count = 0
            for ev in found:
                key = ev.url
                if key in seen:
                    continue
                seen.add(key)
                evidence.append(ev)
                new_count += 1
            tr("retrieved", {"round": rnd + 1, "new": new_count, "total": len(evidence)})

            if rnd >= rounds:
                break
            pending = self._find_gaps(question, evidence, tried)
            tried.extend(q["query"] for q in pending)
            tr("gaps", {"round": rnd + 1, "missing": pending})

        # 编号（生成前的最终顺序：校内优先，按分数/时效）
        self._rank_and_budget(evidence)
        tr("evidence", {"count": len(evidence)})

        # ⑧ 卡片装配（无模型、无网络；失败不影响答题）
        cards = self._build_cards(evidence)
        tr("cards", {"stats": cards.get("stats", {})})

        if dry_run:
            prompt = self.build_prompt(question, evidence)
            return Answer(question=question, text="", evidence=evidence,
                          subqueries=subqueries, rounds=0, prompt=prompt,
                          cards=cards, citations=self.citation_payload(evidence))

        # ⑥⑦ 生成
        cites = self.citation_payload(evidence)
        try:
            if on_delta is not None:
                text = self._generate_stream(question, evidence, on_delta)
            else:
                text = self._generate(question, evidence)
        except LLMError as e:
            return Answer(question=question, text="", evidence=evidence,
                          subqueries=subqueries, rounds=rounds, error=str(e),
                          cards=cards, citations=cites)
        return Answer(question=question, text=text, evidence=evidence,
                      subqueries=subqueries, rounds=rounds, cards=cards,
                      citations=cites)

    def _build_cards(self, evidence: list[Evidence]) -> dict:
        """把证据整理成对话卡片（活动/赛事、附件、关键时间）。

        刻意不让它抛异常：卡片是「加分项」，抽不出来也不该让整个问答失败。
        装配前已经把附件名从库里取过一次，所以这里把 store 一起传进去。
        """
        try:
            from . import cards as cards_mod

            return cards_mod.build_cards(evidence, store=self.store).as_dict()
        except Exception as e:                     # noqa: BLE001
            return {"activities": [], "files": [], "times": [],
                    "stats": {"error": f"{type(e).__name__}: {e}"}}

    # ------------------------------------------------------------------ #
    def _decompose(self, question: str) -> list[dict]:
        try:
            raw = self.llm.complete_json(
                prompts.DECOMPOSE.format(question=question),
                system=prompts.SYSTEM, temperature=0.2, max_tokens=1100,
            )
        except LLMError:
            return []
        items = raw if isinstance(raw, list) else (raw.get("subqueries") if isinstance(raw, dict) else [])
        out: list[dict] = []
        for it in items or []:
            if not isinstance(it, dict):
                continue
            q = str(it.get("query") or "").strip()
            if len(q) < 2:
                continue
            scope = "web" if str(it.get("scope", "site")).lower().startswith("web") else "site"
            out.append({"query": q, "scope": scope, "why": str(it.get("why") or "")[:80]})
        return out[:8]

    def _retrieve(self, queries: list[dict], question: str) -> list[Evidence]:
        """并行跑所有子查询（站内 + 公网），再按 RRF + 分数排序汇总。"""
        site_q = [q for q in queries if q["scope"] == "site"]
        web_q = [q for q in queries if q["scope"] == "web"]
        results: list[Evidence] = []
        rank_lists: list[list[int]] = []
        pool: dict[int, Evidence] = {}

        def run_site(q: dict) -> list[Hit]:
            try:
                return self.store.search(q["query"], top_k=self.s.agent_top_k, prefer_bio=True)
            except Exception:
                return []

        if site_q:
            with cf.ThreadPoolExecutor(max_workers=min(6, len(site_q))) as ex:
                per_query = list(ex.map(run_site, site_q))
            attach_ranks: list[int] = []
            for q, hits in zip(site_q, per_query):
                ranks = []
                for h in hits:
                    ev = pool.get(h.article_id)
                    if ev is None:
                        ev = Evidence(
                            n=0, title=h.title, url=h.url, pub_date=h.pub_date,
                            snippet=h.snippet, source="site", article_id=h.article_id,
                            topic=h.topic, college=h.college, site_name=h.site_name,
                            score=h.score,
                        )
                        pool[h.article_id] = ev
                    else:
                        ev.score = max(ev.score, h.score)
                    ranks.append(h.article_id)
                rank_lists.append(ranks)
                # 附件正文命中：把命中的附件所归属的文章顶上（华农的报名表/赛程/名额
                # 表大多只在附件里，正文里那句「详见附件」是检索不到关键信息的）
                try:
                    for a in self.store.search_attachments(q["query"], top_k=4):
                        aid = int(a.get("article_id") or 0)
                        if not aid:
                            continue
                        attach_ranks.append(aid)
                        ev = pool.get(aid)
                        if ev is None:
                            ev = Evidence(
                                n=0, title=a.get("title") or "", url=a.get("article_url") or "",
                                pub_date=a.get("pub_date") or "", snippet=a.get("snippet") or "",
                                source="site", article_id=aid, topic=a.get("topic") or "",
                                college=a.get("college") or "", score=0.0,
                            )
                            pool[aid] = ev
                        ev.attach_hits.append({
                            "attachment_id": int(a.get("attachment_id") or 0),
                            "filename": a.get("filename") or "",
                            "stored": a.get("stored") or "",
                            "kind": a.get("kind") or "",
                            "snippet": a.get("snippet") or "",
                        })
                        ev.score = max(ev.score, 2.0)
                except Exception:
                    pass
            if attach_ranks:
                rank_lists.append(attach_ranks)
            merged = rrf_merge(rank_lists) if rank_lists else []
            order = [doc_id for doc_id, _ in merged]
            for doc_id, rrf in merged:
                pool[doc_id].score += rrf * 10
            # 未进入合并（不应发生）的兜底
            for doc_id in pool:
                if doc_id not in order:
                    order.append(doc_id)
            results.extend(pool[d] for d in order)

        # 公网
        if web_q and self.searcher and self.searcher.available:
            def run_web(q: dict) -> list[WebResult]:
                try:
                    return self.searcher.search(q["query"], top_k=4)
                except Exception:
                    return []

            with cf.ThreadPoolExecutor(max_workers=min(4, len(web_q))) as ex:
                for hits in ex.map(run_web, web_q):
                    for w in hits:
                        results.append(Evidence(
                            n=0, title=w.title, url=w.url, snippet=w.snippet,
                            source="web", score=0.2,
                        ))
        return results

    # ------------------------------------------------------------------ #
    def _find_gaps(self, question: str, evidence: list[Evidence], tried: list[str]) -> list[dict]:
        if not evidence:
            return []
        digest = "\n".join(
            f"- [{e.source}] {e.title[:70]}（{e.pub_date or '无日期'}）" for e in evidence[:28]
        )
        try:
            raw = self.llm.complete_json(
                prompts.GAP.format(question=question, evidence_digest=digest,
                                   tried="、".join(tried[:16])),
                system=prompts.SYSTEM, temperature=0.0, max_tokens=800,
            )
        except LLMError:
            return []
        if isinstance(raw, dict) and raw.get("sufficient") is True:
            return []
        items = (raw or {}).get("missing") if isinstance(raw, dict) else None
        out: list[dict] = []
        for it in (items or [])[:3]:
            if not isinstance(it, dict):
                continue
            q = str(it.get("query") or "").strip()
            if len(q) < 2 or q in tried:
                continue
            scope = "web" if str(it.get("scope", "site")).lower().startswith("web") else "site"
            out.append({"query": q, "scope": scope, "why": str(it.get("why") or "")[:80]})
        return out

    # ------------------------------------------------------------------ #
    def _rank_and_budget(self, evidence: list[Evidence]) -> None:
        """排序 + 去重 + 预算裁剪 + 补齐正文，并给最终证据编号。

        预算：正文总字符数（默认 ~26k 字符，约 15k tokens）。超预算时优先
        保留「有日期 + 校内 + 主题相关」的证据，并压缩每条正文长度。
        公网证据原来只有搜索结果摘要，这里会真正抓一次原页正文，
        否则模型只能看到一两句话，容易对赛事规则/时间给出含糊甚至错误的表述。
        """
        import os

        budget = int(env_compat("EVIDENCE_BUDGET", "26000"))
        per_doc = int(env_compat("EVIDENCE_CHARS", "900"))
        web_chars = int(env_compat("WEB_CHARS", "1400"))
        max_web_fetch = int(env_compat("WEB_FETCH", "4"))
        max_docs = int(env_compat("EVIDENCE_DOCS", "24"))

        # 去重：同一 URL 只留分数最高的
        best: dict[str, Evidence] = {}
        for e in evidence:
            cur = best.get(e.url)
            if cur is None or e.score > cur.score:
                best[e.url] = e
        items = list(best.values())

        today = datetime.date.today()

        def rank(e: Evidence) -> tuple:
            fresh = 0
            if e.pub_date:
                try:
                    days = (today - datetime.date.fromisoformat(e.pub_date[:10])).days
                    fresh = 1 if days <= 730 else 0
                except ValueError:
                    fresh = 0
            return (
                0 if e.source == "site" else 1,     # 校内证据优先
                -fresh,
                -e.score,
            )

        items.sort(key=rank)
        items = items[:max_docs]

        # 补齐公网正文
        web_needing = [e for e in items if e.source == "web" and not e.body][:max_web_fetch]
        if web_needing:
            fetched = self._fetch_web_bodies(web_needing, web_chars)
            for e, body in zip(web_needing, fetched):
                if body:
                    e.body = body

        total = 0
        kept: list[Evidence] = []
        attach_budget = int(env_compat("ATTACH_CHARS", "1600"))
        for e in items:
            e.stale = bool(e.age_days is not None and e.age_days > 548)   # >18 个月
            if e.source == "site" and e.article_id and not e.body:
                art = self.store.get_article(e.article_id, max_chars=per_doc * 3)
                e.body = (art or {}).get("body") or e.snippet
            limit = web_chars if e.source == "web" else per_doc
            # 公网原件是整页，先抽含关键信息的段落，再截断
            text = (e.body or e.snippet or "")
            text = _condense(text, limit)
            # 附件正文：报名截止、赛程、名额、加分表几乎只在附件里，
            # 只把当前证据正文里没有的信息（附件本身）接在后面，预算单独算。
            if e.source == "site" and e.article_id and attach_budget > 0:
                extra = self._attachment_excerpt(e, attach_budget)
                if extra:
                    text = f"{text}\n\n【该通知附件的正文（系统已下载并解析）】\n{extra}"
            e.snippet = text
            if total + len(text) > budget and kept:
                continue
            total += len(text)
            kept.append(e)
        evidence[:] = kept
        for i, e in enumerate(evidence, 1):
            e.n = i

    def _attachment_excerpt(self, e: Evidence, limit: int) -> str:
        """取这篇文章附件的正文摘录（优先取与问题相关的段落由 _condense 负责）。"""
        try:
            raw = self.store.attachment_text_map(
                int(e.article_id), max_chars_each=max(600, limit // 2), max_total=limit * 2)
        except Exception:
            return ""
        if not raw.strip():
            return ""
        return _condense(raw, limit)

    def _fetch_web_bodies(self, evs: list[Evidence], limit: int) -> list[str]:
        """并行抓公网原始页面并抽正文（用独立 Fetcher 避免污染站点限速表）。"""
        from ..crawl.fetcher import Fetcher
        from ..crawl.parse import html_to_text

        try:
            f = Fetcher(user_agent=_WEB_UA, timeout=15, retries=0, delay=0.2, jitter=0.2)
        except Exception:
            return [""] * len(evs)

        def one(e: Evidence) -> str:
            try:
                res = f.fetch(e.url, check_robots=False)
                if not res.ok or not res.text:
                    return ""
                text = html_to_text(res.text)
                return text if len(text) > 120 else ""
            except Exception:
                return ""

        with cf.ThreadPoolExecutor(max_workers=min(4, len(evs))) as ex:
            return list(ex.map(one, evs))

    # ------------------------------------------------------------------ #
    @staticmethod
    def _fmt_site(e: Evidence) -> str:
        head = f"[{e.n}] {e.title}"
        meta = []
        if e.pub_date:
            meta.append(f"发布时间 {e.pub_date}")
        if e.college:
            meta.append(e.college)
        if e.site_name:
            meta.append(e.site_name)
        if e.stale:
            meta.append("⚠️可能已过期")
        line = head + ("（" + "；".join(meta) + "）" if meta else "")
        return f"{line}\nURL: {e.url}\n正文：{e.snippet}\n"

    @staticmethod
    def _fmt_web(e: Evidence) -> str:
        return f"[{e.n}] {e.title}\nURL: {e.url}\n摘要：{e.snippet}\n"

    def _generate(self, question: str, evidence: list[Evidence]) -> str:
        prompt = self._answer_prompt(question, evidence)
        budget = max(int(self.s.llm.max_tokens or 0), GENERATE_MIN_TOKENS)
        text = self.llm.complete(prompt, system=prompts.SYSTEM,
                                 temperature=0.3, max_tokens=budget)
        if text.strip() and self.llm.last_finish_reason != "length":
            return text

        # 空正文 / 被截断：思维链模型最容易撞这个坑 —— 它把预算先花在
        # reasoning_content 上，轮到 content 时预算已经用完（finish_reason=length）。
        # 这里翻倍预算再问一次；接口不接受这么大的 max_tokens（400）就作罢。
        bigger = min(budget * 2, GENERATE_MAX_TOKENS)
        if bigger > budget:
            try:
                retry = self.llm.complete(prompt, system=prompts.SYSTEM,
                                          temperature=0.3, max_tokens=bigger)
            except LLMError:
                retry = ""
            if retry.strip():
                return retry

        if text.strip():
            return text                      # 截断但有正文，总比什么都没有强
        raise LLMError(
            f"模型「{self.s.llm.model}」没有返回正文（{budget} token 的预算可能被思维链用尽）。"
            f"可在 .env 里调大 LLM_MAX_TOKENS（如 16384），或改用非思维链模型（如 deepseek-chat）。")

    def _generate_stream(self, question: str, evidence: list[Evidence],
                         on_delta: DeltaFn | None = None) -> str:
        """边生成边把正文增量交给调用方（前端流式显示的入口）。

        容错与 `_generate` 一致（预算被思维链吃光就换更大的 budget 重来、
        端点不支持 stream 就退回非流式整段生成），区别是「失败之后还能不能重来」
        要看**有没有已经往外发过正文**：

        · 还没发过 → 安静重来，用户看到的是「想了一会儿，然后开始往外蹦字」；
        · 已经发了一半 → 不能重来（用户会看到两份正文），如实抛错。

        还有一个「发不发得早」的问题：思维链模型的 reasoning_content 混在同一
        条流里，而它随时可能因为预算耗尽把整段正文作废。所以：

        · 流里出现过 reasoning_content（deepseek-flash / reasoner 这类）
          → 整段攒着，确认完整之后再按片段补发（仍是逐段下发，只是晚一点）；
        · 没出现过（普通对话模型）→ 来一段发一段，首字最快。
        """
        emit: DeltaFn = on_delta or (lambda piece, final=False: None)
        prompt = self._answer_prompt(question, evidence)
        budget = max(int(self.s.llm.max_tokens or 0), GENERATE_MIN_TOKENS)
        msgs = [{"role": "system", "content": prompts.SYSTEM},
                {"role": "user", "content": prompt}]
        sent = False                          # 已经往客户端发过正文了吗

        def send(piece: str, final: bool = False) -> None:
            nonlocal sent
            if piece:
                sent = True
            emit(piece, final)

        def read(limit: int) -> tuple[list[str], bool]:
            """收一轮流，返回 (正文片段, 是否完整结束)。中途不补发攒下的片段。"""
            held, live = [], False
            for piece in self.llm.stream_chat(msgs, temperature=0.3, max_tokens=limit):
                held.append(piece)
                if self.llm.last_reasoning and not live:
                    continue                  # 思维链模型：先攒着
                live = True
                send(piece)
            return held, self.llm.last_finish_reason != "length"

        def done(pieces: list[str]) -> str:
            """补发攒下的片段（如果还没发过）、收尾，返回完整正文。"""
            if not sent:
                for piece in pieces:
                    send(piece)
            emit("", True)
            return "".join(pieces)

        # ---- 第一轮：流式 ----
        try:
            held, complete = read(budget)
        except LLMError:
            if sent:
                raise                         # 发过一半就别重来
            held, complete = [], False
        if complete and "".join(held).strip():
            return done(held)

        if not sent:
            # ---- 第二轮：预算被思维链吃光，加预算再流一次 ----
            # 之所以还是流式而不是直接退回 `_generate`：默认预算（LLM_MAX_TOKENS，
            # 常见 8192）在思维链模型上经常不够，退回非流式就等于这段回答永远是
            # 「等一分钟，然后一次性蹦出来」，正好是这次要治的问题。
            bigger = min(budget * 2, GENERATE_MAX_TOKENS)
            if bigger > budget:
                try:
                    held2, complete2 = read(bigger)
                except LLMError:
                    held2, complete2 = [], False
                if "".join(held2).strip() and (complete2 or not "".join(held).strip()):
                    return done(held2)

            # ---- 第三轮：端点根本不支持 stream，退回非流式整段生成 ----
            try:
                text = self._generate(question, evidence)
            except LLMError:
                if "".join(held).strip():
                    return done(held)          # 截断但有正文，总比什么都没有强
                raise
            send(text, True)
            return text

        text = "".join(held)
        if text.strip():
            return done(held)                  # 已经发出去且被截断：只能将就
        raise LLMError(
            f"模型「{self.s.llm.model}」没有返回正文（{budget} token 的预算可能被思维链用尽）。"
            f"可在 .env 里调大 LLM_MAX_TOKENS（如 16384），或改用非思维链模型（如 deepseek-chat）。")

    def _answer_prompt(self, question: str, evidence: list[Evidence]) -> str:
        """把证据拼成最终回答的 prompt（_generate / _generate_stream / dry-run 共用）。

        当配置为短上下文窗口模型（如 4K/8K）时，自动改走 RAG 切块检索并按 Token 预算装填，
        确保不会溢出上下文窗口，同时每条片段仍严格附带 `[n]` 来源编号。
        """
        ctx_budget = ContextBudget.from_settings(self.s.llm)
        if ctx_budget.compact_mode and evidence:
            rag = SessionRAGIndex(compact=True, chunk_chars=ctx_budget.chunk_chars)
            for e in evidence:
                raw = e.body or e.snippet or ""
                if e.attach_hits:
                    att_s = "\n".join(
                        f"附件《{a.get('filename','')}》：{a.get('snippet','')}"
                        for a in e.attach_hits
                    )
                    raw = f"{raw}\n{att_s}".strip()
                rag.ingest(e, raw)
            site_evs = [e for e in evidence if e.source != "web"]
            web_evs = [e for e in evidence if e.source == "web"]
            site_hits = [h for h in rag.retrieve(question, top_k=6, max_tokens=int(ctx_budget.rag_pack_tokens * 0.65)) if h.chunk.source != "web"]
            web_hits = [h for h in rag.retrieve(question, top_k=4, max_tokens=int(ctx_budget.rag_pack_tokens * 0.35)) if h.chunk.source == "web"]
            site = rag.format_context(site_hits, max_tokens=int(ctx_budget.rag_pack_tokens * 0.65)) if site_evs else ""
            web = rag.format_context(web_hits, max_tokens=int(ctx_budget.rag_pack_tokens * 0.35)) if web_evs else ""
            return prompts.ANSWER.format(
                question=question,
                site_evidence=site or "（无）",
                web_evidence=web or "（无）",
                today=datetime.date.today().isoformat(),
            )
        site = "\n".join(self._fmt_site(e) for e in evidence if e.source == "site")
        web = "\n".join(self._fmt_web(e) for e in evidence if e.source == "web")
        return prompts.ANSWER.format(
            question=question,
            site_evidence=site or "（无）",
            web_evidence=web or "（无）",
            today=datetime.date.today().isoformat(),
        )

    def build_prompt(self, question: str, evidence: list[Evidence]) -> str:
        """暴露给 --dry-run：不调用 LLM，只看真正会送进模型的上下文。"""
        return self._answer_prompt(question, evidence)

    @staticmethod
    def fallback_subqueries(question: str) -> list[dict]:
        """没有 LLM 时的确定性分解：用关键词把问题映射到几类子查询。

        这样 `ask --dry-run` 与「未配置 key 时的检索兜底」都仍然可用。
        """
        dims = [
            ("竞赛", "site", "生命科学学院 大学生 竞赛 通知"),
            ("大赛", "site", "学科竞赛 大赛 报名"),
            ("创新", "site", "创新创业 大创 项目 申报"),
            ("挑战杯", "site", "挑战杯 课外学术科技作品"),
            ("推免", "site", "推免 免试 攻读 研究生"),
            ("保研", "site", "推免 工作 细则 实施方案"),
            ("考研", "site", "研究生 招生 复试"),
            ("科研", "site", "科研训练 实验室 本科生"),
            ("就业", "site", "就业 招聘 毕业生"),
            ("国际", "site", "国际交流 交换 留学"),
            ("学分", "site", "竞赛 学分 认定 奖励"),
            ("奖", "site", "奖学金 评选 公示"),
        ]
        qs: list[dict] = []
        for kw, scope, query in dims:
            if kw in question:
                qs.append({"query": query, "scope": scope, "why": f"问题提到「{kw}」"})
        if not qs:                            # 完全没命中就按通用维度铺开
            qs = [
                {"query": "竞赛 大赛 报名 通知", "scope": "site", "why": "通用竞赛维度"},
                {"query": "推免 研究生 推荐", "scope": "site", "why": "通用升学维度"},
                {"query": "创新创业 项目 申报", "scope": "site", "why": "通用双创维度"},
            ]
        # 补公网查询，用于拿赛事规则/含金量。
        # 必须带「大学生」限定词：否则「生物竞赛」会被搜成中学生物奥赛，
        # 返回一堆与高校学生发展无关的结果（实测踩过）。
        qs.append({"query": "全国大学生 生命科学竞赛 报名时间 参赛条件", "scope": "web",
                   "why": "国家级赛事官方安排"})
        qs.append({"query": "大学生 创新创业 挑战杯 互联网+ 时间 含金量", "scope": "web",
                   "why": "双创赛事规则与时间表"})
        return qs[:8]

    # ------------------------------------------------------------------ #
    @staticmethod
    def citation_payload(evidence: list[Evidence]) -> list[dict]:
        """引用来源的结构化数据 —— 给右侧「引用来源」侧栏渲染（含权威性与时效性评分）。"""
        from .scoring import evaluate_source

        out: list[dict] = []
        for e in evidence:
            if e.authority_tier and e.trust_score > 0:
                a_score, a_tier, a_reason = e.authority_score, e.authority_tier, e.authority_reason
                f_score, f_label, t_score = e.freshness_score, e.freshness_label, e.trust_score
                stale = bool(e.stale)
            else:
                sc = evaluate_source(
                    url=e.url, title=e.title, snippet=e.snippet or e.body[:300],
                    pub_date=e.pub_date, source=e.source,
                )
                a_score, a_tier, a_reason = sc.authority_score, sc.authority_tier, sc.authority_reason
                f_score, f_label, t_score = sc.freshness_score, sc.freshness_label, sc.trust_score
                stale = bool(e.stale or sc.stale)
            out.append({
                "n": e.n,
                "title": e.title,
                "url": e.url,
                "pub_date": e.pub_date,
                "source": e.source,
                "tag": (
                    "上传文档" if e.source == "upload"
                    else "公网" if e.source == "web"
                    else (e.college or e.site_name or "校内")
                ),
                "stale": stale,
                "authority_score": a_score,
                "authority_tier": a_tier,
                "authority_reason": a_reason,
                "freshness_score": f_score,
                "freshness_label": f_label,
                "trust_score": t_score,
            })
        return out

    @staticmethod
    def evidence_payload(evidence: list[Evidence]) -> list[dict]:
        """正文下方「检索命中」列表用的轻量证据（不含正文，避免页面过大）。"""
        return [{"n": e.n, "title": e.title, "url": e.url, "pub_date": e.pub_date,
                 "source": e.source,
                 "tag": "公网" if e.source == "web" else (e.college or e.site_name or "校内")}
                for e in evidence]

    def build_citations(self, answer: Answer) -> str:
        """纯文本引用列表（CLI 打印用；网页端用 citation_payload）。"""
        lines = []
        for e in answer.evidence:
            tag = "公网" if e.source == "web" else (e.college or e.site_name or "校内")
            date = f"（{e.pub_date}）" if e.pub_date else ""
            stale = " ⚠️可能已过期" if e.stale else ""
            lines.append(f"[{e.n}] {e.title} — {e.url}{date} · {tag}{stale}")
        return "\n".join(lines)
