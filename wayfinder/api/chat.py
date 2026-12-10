"""问答与 Agent 循环 API：`/api/chat`（POST 多轮 SSE）、`/api/ask`（GET 兼容）、
`/api/chat/upload`（上传文档解析）、`/api/chat/cancel`（中断运行）、`/api/channels`（官方列表页存档）。

事件协议（前端订阅）：
  trace         ``{step, data}``：Agent 思考、工具调用、工具结果、证据聚合、卡片统计
  answer_delta  正文增量
  answer_end    正文说完了（前端收光标）
  answer        最终正文 + 引用来源 + token 用量；dry 模式只带 evidence_count
  cards         活动 / 附件 / 关键时间卡片
  done          本次结束

注意：
  · 即使本地语料库为空（0 篇），正常 Agent 对话也不再阻断：Agent 会通过内置的
    华农官方通知列表页存档 + 实时抓取、公网搜索、文档解析与计算器正常工作。
  · `dry=1` 仍保持完全离线不调模型（空库时返回 `empty_corpus` 提示）。
"""
from __future__ import annotations

import base64
import queue
import threading
import uuid
from typing import Any, Iterator

from ..protocol.http import Request, Response, error_response, json_response, sse_response
from ..services import Services

#: 队列里的哨兵：结果对象与结束标记，避免和正常事件名冲突。
_RESULT = "__result__"
_DONE = "__done__"
_ERROR = "__error__"

#: 进行中的 Agent 运行取消表（run_id -> Event），用于用户点击「停止」立即中断。
_RUNS_LOCK = threading.Lock()
_ACTIVE_RUNS: dict[str, threading.Event] = {}


def _register_run(run_id: str) -> tuple[str, threading.Event]:
    rid = (run_id or "").strip() or uuid.uuid4().hex[:12]
    ev = threading.Event()
    with _RUNS_LOCK:
        _ACTIVE_RUNS[rid] = ev
    return rid, ev


def _release_run(run_id: str) -> None:
    with _RUNS_LOCK:
        _ACTIVE_RUNS.pop(run_id, None)


def cancel(req: Request, svc: Services) -> Response:
    """中断一次正在进行的 Agent 循环。"""
    del svc
    rid = str((req.body or {}).get("run_id") or req.query.get("run_id") or "").strip()
    if not rid:
        return error_response("缺少 run_id", 400)
    with _RUNS_LOCK:
        ev = _ACTIVE_RUNS.get(rid)
    if ev is not None:
        ev.set()
        return json_response({"ok": True, "cancelled": True, "run_id": rid})
    return json_response({"ok": True, "cancelled": False, "run_id": rid})


def upload(req: Request, svc: Services) -> Response:
    """上传文档（Word/Excel/PPT/PDF/TXT/图片/ZIP），解析并返回 file_id。"""
    if not req.local:
        return error_response("上传接口仅接受本机请求", 403)
    body = req.body or {}
    name = str(body.get("name") or "").strip()
    b64 = str(body.get("content_base64") or "").strip()
    if not name or not b64:
        return error_response("缺少 name 或 content_base64", 400)
    if "," in b64[:120] and b64.startswith("data:"):
        b64 = b64.split(",", 1)[1]
    try:
        raw = base64.b64decode(b64, validate=False)
    except Exception:
        return error_response("文件内容 base64 解码失败", 400)
    res = svc.save_upload(name, raw)
    status = 200 if res.get("ok") or res.get("file_id") else 400
    return json_response(res, status=status)


def channels(req: Request, svc: Services) -> Response:
    """返回华南农业大学官方活动、竞赛、教务、学院通知列表页存档。"""
    q = (req.query.get("q") or "").strip()
    category = (req.query.get("category") or "").strip()
    unit = (req.query.get("unit") or "").strip()
    scope = (req.query.get("scope") or "").strip()
    try:
        limit = int(req.query.get("limit") or 100)
    except ValueError:
        limit = 100
    items = svc.official_channels(q, category=category, unit=unit, scope=scope, limit=limit)
    return json_response({"total": len(items), "channels": items})


def chat(req: Request, svc: Services) -> Response:
    """POST /api/chat：多轮 Agent 循环 SSE 流。"""
    body = req.body or {}
    raw_msgs = body.get("messages")
    messages: list[dict[str, Any]] = []
    if isinstance(raw_msgs, list):
        for m in raw_msgs:
            if isinstance(m, dict) and m.get("role") in ("user", "assistant"):
                messages.append({"role": str(m["role"]), "content": str(m.get("content") or "")})
    question = str(body.get("question") or body.get("q") or "").strip()
    if question and (not messages or messages[-1].get("role") != "user"):
        messages.append({"role": "user", "content": question})

    try:
        max_steps = int(body.get("max_steps") or body.get("steps") or 8)
    except (TypeError, ValueError):
        max_steps = 8
    max_steps = max(1, min(max_steps, 16))

    dry = bool(body.get("dry"))
    file_ids = [str(x) for x in (body.get("file_ids") or []) if x]
    calc_context = body.get("calc_context") if isinstance(body.get("calc_context"), dict) else {}
    run_id = str(body.get("run_id") or "").strip()
    return sse_response(
        _events(
            messages=messages,
            max_steps=max_steps,
            dry=dry,
            svc=svc,
            file_ids=file_ids,
            calc_context=calc_context,
            run_id=run_id,
        )
    )


def ask(req: Request, svc: Services) -> Response:
    """GET /api/ask：兼容旧接口（单轮问题，内部同样走 Agent 循环）。"""
    question = (req.query.get("q") or "").strip()
    try:
        raw_steps = req.query.get("steps") or req.query.get("rounds")
        max_steps = int(raw_steps) if raw_steps else 8
        # 旧参数 rounds=1/2/3 映射成合理的 Agent 步数（最少 6 步）
        if req.query.get("rounds") and not req.query.get("steps"):
            max_steps = max(6, min(max_steps * 4, 14))
    except ValueError:
        max_steps = 8
    dry = (req.query.get("dry") or "").lower() in ("1", "true", "yes")
    messages = [{"role": "user", "content": question}] if question else []
    return sse_response(
        _events(
            messages=messages,
            max_steps=max_steps,
            dry=dry,
            svc=svc,
            file_ids=[],
            calc_context={},
            run_id="",
        )
    )


def _latest_question(messages: list[dict[str, Any]]) -> str:
    for m in reversed(messages):
        if m.get("role") == "user" and str(m.get("content") or "").strip():
            return str(m["content"]).strip()
    return ""


def _events(
    *,
    messages: list[dict[str, Any]],
    max_steps: int,
    dry: bool,
    svc: Services,
    file_ids: list[str],
    calc_context: dict[str, Any],
    run_id: str,
) -> Iterator[tuple[str, dict]]:
    question = _latest_question(messages)
    if not question and not file_ids:
        yield "answer", {"code": "empty_question", "text": "", "error": "", "citations": []}
        yield "done", {}
        return

    if not svc.settings.llm.configured and not dry:
        yield "answer", {"code": "llm_not_configured", "text": "", "citations": [], "error": ""}
        yield "done", {}
        return

    rid, cancel_event = _register_run(run_id)
    store = svc.store()
    try:
        # 仅在离线验证 dry=1 且本地库为空时沿用 empty_corpus 提示；
        # 正常 Agent 模式即使本地语料库为空也能通过官方列表页 + 网页/文档/公网/计算器正常工作！
        if dry and store.count_articles() == 0:
            yield "answer", {"code": "empty_corpus", "text": "", "citations": [], "error": ""}
            yield "done", {}
            return

        yield "meta", {"run_id": rid, "corpus_articles": store.count_articles()}

        agent = svc.agent(store)
        llm = agent.llm
        q: queue.Queue = queue.Queue()

        def trace(step: str, data: dict) -> None:
            q.put(("trace", {"step": step, "data": data}))

        def delta(piece: str, final: bool = False) -> None:
            if piece:
                q.put(("answer_delta", {"text": piece}))
            if final:
                q.put(("answer_end", {}))

        def thought_delta(step: int, piece: str, final: bool = False) -> None:
            if piece or final:
                q.put(("thought_delta", {"step": step, "text": piece, "done": bool(final)}))

        def worker() -> None:
            try:
                q.put((
                    _RESULT,
                    agent.run_loop(
                        messages,
                        max_steps=max_steps,
                        file_ids=file_ids,
                        calc_context=calc_context,
                        trace=trace,
                        dry_run=dry,
                        on_delta=delta,
                        on_thought=thought_delta,
                        cancel_event=cancel_event,
                        upload_dir=svc.upload_dir(),
                    ),
                ))
            except BaseException as e:  # noqa: BLE001 - 交给生成器翻译
                q.put((_ERROR, e))
            finally:
                q.put((_DONE, None))

        threading.Thread(target=worker, daemon=True, name="agent-worker").start()

        result = None
        while True:
            kind, payload = q.get()
            if kind == _DONE:
                break
            if kind == _RESULT:
                result = payload
                continue
            if kind == _ERROR:
                raise payload
            yield kind, payload

        if result is None:
            yield "answer", {"code": "no_result", "text": "", "error": "", "citations": []}
        elif dry:
            yield "answer", {
                "text": "",
                "dry": True,
                "evidence_count": len(result.evidence),
                "prompt_chars": len(result.prompt),
                "error": "",
                "citations": result.citations,
            }
        else:
            yield "answer", {
                "text": result.text,
                "error": result.error,
                "citations": result.citations,
                "grounding": result.grounding,
                "usage": llm.usage.line(),
                "steps": result.rounds,
            }
        if result is not None and result.cards:
            yield "cards", result.cards
    except (BrokenPipeError, ConnectionResetError):
        cancel_event.set()
        raise
    except Exception as e:  # noqa: BLE001 - 流里报错要能看懂
        yield "answer", {
            "code": "unexpected_error",
            "text": "",
            "error": f"{type(e).__name__}: {e}",
            "citations": [],
        }
    finally:
        cancel_event.set()
        _release_run(rid)
        store.close()
        yield "done", {}
