"""Agent 循环、无语料实时检索、文档解析、计算器工具与官方列表存档离线自测。

跑法：
    python tests/test_agent_loop.py

不联网、不花 token：用进程内假 OpenAI 端点 + 假官网 + 空 SQLite 库，验证：
  1. 华农官方通知列表页存档完整可用（含 jwc 5113/list1.psp、sfs xstzcscj/list.htm 等）；
  2. SSRF 防护拦截本机/内网/非 http 协议；
  3. 空语料库（0 篇）下，原生 tool_calls 多步循环（查存档 → 抓列表 → 抓正文 → 解析 Word/Excel/PPT/TXT → 流式输出 + 卡片）；
  4. 端点不支持 tools 时自动降级 ReAct JSON 循环，并调用确定性学业计算引擎；
  5. 重复调用拦截与取消信号；
  6. 真 HTTP 服务：GET /api/channels、POST /api/chat/upload、POST /api/chat（空库多轮 + 上传文档）。
"""
from __future__ import annotations

import base64
import http.client
import io
import json
import shutil
import sys
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(errors="replace")  # type: ignore[union-attr]
    except (AttributeError, OSError, ValueError):
        pass

from wayfinder.api.registry import build_router  # noqa: E402
from wayfinder.calc import Calculator  # noqa: E402
from wayfinder.core.config import CrawlSettings, LLMSettings, Settings  # noqa: E402
from wayfinder.corpus.store import Store  # noqa: E402
from wayfinder.qa import channels as ch_mod  # noqa: E402
from wayfinder.qa.agent import Agent  # noqa: E402
from wayfinder.qa.llm import LLM  # noqa: E402
from wayfinder.qa.tools.base import validate_url  # noqa: E402
from wayfinder.server.http import ApplicationServer  # noqa: E402
from wayfinder.services import Services  # noqa: E402

FAILURES: list[str] = []


def check(cond: bool, msg: str) -> None:
    print(("  ✓ " if cond else "  ✗ ") + msg)
    if not cond:
        FAILURES.append(msg)


def make_mini_docx(text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "word/document.xml",
            f'<?xml version="1.0" encoding="UTF-8"?>'
            f'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f'<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>',
        )
    return buf.getvalue()


def make_mini_pptx(slide_text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "ppt/slides/slide1.xml",
            f'<?xml version="1.0" encoding="UTF-8"?>'
            f'<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
            f'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
            f'<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>{slide_text}</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>',
        )
    return buf.getvalue()


# --------------------------------------------------------------------------- #
# 假华农官网（提供列表页 + 正文页 + docx/pptx/txt 附件）
# --------------------------------------------------------------------------- #
DOCX_BYTES = make_mini_docx("2026年挑战杯校赛细则：报名截止时间为2026年11月18日17:00，本科生跨院组队不超过8人。")
PPTX_BYTES = make_mini_pptx("挑战杯宣讲要点：一等奖综测与推免按学校最新奖励办法认定。")


class FakeSiteHandler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):  # noqa: N802
        if self.path.startswith("/list.htm"):
            html = (
                "<html><head><title>创新创业学院—通知公告</title></head><body>"
                '<ul><li><a href="/2026/1020/c4449a9001/page.htm" title="关于举办2026年挑战杯华南农业大学校赛的通知">'
                '关于举办2026年挑战杯华南农业大学校赛的通知</a><span>2026-10-20</span></li></ul>'
                "</body></html>"
            ).encode("utf-8")
            self._send(200, "text/html; charset=utf-8", html)
        elif self.path.startswith("/2026/1020/c4449a9001/page.htm"):
            html = (
                "<html><head><title>关于举办2026年挑战杯华南农业大学校赛的通知</title></head><body>"
                "<div class='wp_articlecontent'>"
                "<p>发布时间：2026-10-20</p>"
                "<p>各位同学：2026年挑战杯华南农业大学校赛启动，具体报名截止与细则详见附件。</p>"
                '<p><a href="/files/rules.docx">附件1：挑战杯校赛实施细则.docx</a></p>'
                '<p><a href="/files/guide.pptx">附件2：宣讲说明.pptx</a></p>'
                "</div></body></html>"
            ).encode("utf-8")
            self._send(200, "text/html; charset=utf-8", html)
        elif self.path.startswith("/files/rules.docx"):
            self._send(200, "application/vnd.openxmlformats-officedocument.wordprocessingml.document", DOCX_BYTES)
        elif self.path.startswith("/files/guide.pptx"):
            self._send(200, "application/vnd.openxmlformats-officedocument.presentationml.presentation", PPTX_BYTES)
        else:
            self._send(404, "text/plain", b"not found")

    def _send(self, code: int, ctype: str, data: bytes) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


# --------------------------------------------------------------------------- #
# 假 OpenAI 端点（支持多步原生 tool_calls 流式 + ReAct 降级测试）
# --------------------------------------------------------------------------- #
LLM_SCENARIO: dict = {"mode": "native", "site_base": "", "step": 0}


class FakeLLMHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        mode = LLM_SCENARIO["mode"]
        stream = bool(body.get("stream"))
        tools = body.get("tools")

        if mode == "react" and tools:
            self._json({"error": {"message": "tools parameter is not supported by this model"}}, 400)
            return

        LLM_SCENARIO["step"] += 1
        step = LLM_SCENARIO["step"]
        base = LLM_SCENARIO["site_base"]

        if mode == "native":
            if step == 1:
                self._reply(stream, tool_calls=[
                    {"id": "c1", "name": "list_official_channels", "arguments": json.dumps({"query": "挑战杯"}, ensure_ascii=False)},
                    {"id": "c2", "name": "search_competition_registry", "arguments": json.dumps({"query": "挑战杯"}, ensure_ascii=False)},
                ])
            elif step == 2:
                self._reply(stream, tool_calls=[
                    {"id": "c3", "name": "browse_official_list", "arguments": json.dumps({"url_or_id": f"{base}/list.htm", "keyword": "挑战杯"}, ensure_ascii=False)},
                ])
            elif step == 3:
                self._reply(stream, tool_calls=[
                    {"id": "c4", "name": "fetch_webpage", "arguments": json.dumps({"url": f"{base}/2026/1020/c4449a9001/page.htm"}, ensure_ascii=False)},
                ])
            elif step == 4:
                self._reply(stream, tool_calls=[
                    {"id": "c5", "name": "fetch_and_parse_document", "arguments": json.dumps({"url": f"{base}/files/rules.docx"}, ensure_ascii=False)},
                    {"id": "c6", "name": "fetch_and_parse_document", "arguments": json.dumps({"url": f"{base}/files/guide.pptx"}, ensure_ascii=False)},
                ])
            else:
                self._reply(
                    stream,
                    content="## 挑战杯校赛说明\n\n2026年挑战杯校赛已启动 [1]，报名截止时间为 **2026年11月18日17:00**，本科生跨院组队不超过 8 人 [2]。奖项按学校竞赛奖励办法认定 [3]。",
                )
        elif mode == "react":
            if step == 1:
                self._reply(
                    False,
                    content=json.dumps({
                        "thought": "先调用计算引擎测算当前 GPA 与门槛",
                        "tool_calls": [{"name": "evaluate_academic_plan", "arguments": {"cohort_size": 100, "rank": 10}}],
                    }, ensure_ascii=False),
                )
            else:
                self._reply(
                    False,
                    content=json.dumps({
                        "thought": "拿到计算结果，直接总结",
                        "final_answer": "已完成学业评估（ReAct 降级模式验证通过）。",
                    }, ensure_ascii=False),
                )
        elif mode == "upload":
            msgs = body.get("messages") or []
            user_blob = "\n".join(str(m.get("content") or "") for m in msgs if m.get("role") == "user")
            if step == 1 and "upload:" in user_blob:
                import re
                m = re.search(r"(upload:[A-Za-z0-9_]+)", user_blob)
                doc_id = m.group(1) if m else ""
                self._reply(stream, tool_calls=[
                    {"id": "u1", "name": "read_document", "arguments": json.dumps({"doc_id": doc_id, "query": "截止"}, ensure_ascii=False)},
                ])
            else:
                self._reply(
                    stream,
                    reasoning="先核对刚才抓取的文档附件里的截止日期，再整理给学生。",
                    content="已解析上传文档：报名截止日期为 2026-12-25 [1]。",
                )
        elif mode == "think_tag":
            self._reply(
                stream,
                content="<think>先检查证据再输出正式答案。</think>最终正式结论：已完成双通道流式核验。",
            )
        else:
            # 重复调用测试：连续两次同样调用，第 3 步收尾
            if step in (1, 2):
                self._reply(stream, tool_calls=[
                    {"id": f"dup_{step}", "name": "list_official_channels", "arguments": json.dumps({"query": "教务"}, ensure_ascii=False)},
                ])
            else:
                self._reply(stream, content="去重拦截后正常完成总结。")

    def _json(self, obj: dict, code: int = 200) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _reply(self, stream: bool, *, content: str = "", reasoning: str = "", tool_calls: list[dict] | None = None) -> None:
        if not stream:
            msg: dict = {"role": "assistant", "content": content}
            if reasoning:
                msg["reasoning_content"] = reasoning
            if tool_calls:
                msg["tool_calls"] = [
                    {"id": tc["id"], "type": "function", "function": {"name": tc["name"], "arguments": tc["arguments"]}}
                    for tc in tool_calls
                ]
            self._json({
                "choices": [{"message": msg, "finish_reason": "tool_calls" if tool_calls else "stop"}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 25},
            })
            return

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()

        def frame(obj: dict) -> None:
            self.wfile.write(f"data: {json.dumps(obj, ensure_ascii=False)}\n\n".encode("utf-8"))
            self.wfile.flush()

        if reasoning:
            rmid = max(1, len(reasoning) // 2)
            frame({"choices": [{"delta": {"reasoning_content": reasoning[:rmid]}}]})
            frame({"choices": [{"delta": {"reasoning_content": reasoning[rmid:]}}]})

        if tool_calls:
            for idx, tc in enumerate(tool_calls):
                frame({"choices": [{"delta": {"tool_calls": [{
                    "index": idx, "id": tc["id"], "type": "function",
                    "function": {"name": tc["name"], "arguments": tc["arguments"][:10]},
                }]}}]})
                frame({"choices": [{"delta": {"tool_calls": [{
                    "index": idx, "function": {"arguments": tc["arguments"][10:]},
                }]}}]})
            frame({"choices": [{"delta": {}, "finish_reason": "tool_calls"}], "usage": {"prompt_tokens": 40, "completion_tokens": 15}})
        else:
            mid = max(1, len(content) // 2)
            frame({"choices": [{"delta": {"content": content[:mid]}}]})
            frame({"choices": [{"delta": {"content": content[mid:]}}]})
            frame({"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 60, "completion_tokens": 30}})
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def start_srv(handler_cls) -> tuple[ThreadingHTTPServer, str]:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def main() -> int:
    print("=" * 74)
    print("Agent 循环、官方通知存档与空库运行离线自测")
    print("=" * 74)

    # 1. 官方通知列表页存档检查
    print("\n[1] 华农官方活动/竞赛通知列表页存档")
    all_ch = ch_mod.load_channels()
    check(len(all_ch) >= 40, f"已加载 {len(all_ch)} 个官方列表页存档")
    check(all(c.unit and c.title and c.url and c.can_find for c in all_ch), "每条存档都含单位、标题、URL 与「能搜到什么」说明")
    urls = {c.url for c in all_ch} | {u for c in all_ch for u in c.alt_urls}
    check("https://jwc.scau.edu.cn/5113/list1.psp" in urls, "包含本科生院教务公告 https://jwc.scau.edu.cn/5113/list1.psp")
    check("https://sfs.scau.edu.cn/xstzcscj/list.htm" in urls, "包含外国语学院学生通知 https://sfs.scau.edu.cn/xstzcscj/list.htm")
    sfs_hits = ch_mod.find_channels("外国语 外研社")
    check(bool(sfs_hits) and any("sfs.scau.edu.cn" in c.url for c in sfs_hits), "关键词「外国语 外研社」精准命中外院列表页")
    jwc_hits = ch_mod.find_channels("保研 教务公告")
    check(bool(jwc_hits) and any("jwc.scau.edu.cn" in c.url for c in jwc_hits), "关键词「保研 教务公告」精准命中本科生院列表页")

    # 2. SSRF 安全校验
    print("\n[2] SSRF 与协议安全校验")
    check(not validate_url("http://127.0.0.1:8848/api/status")[0], "拦截 127.0.0.1 环回地址")
    check(not validate_url("http://192.168.1.10/admin")[0], "拦截 192.168.x 内网地址")
    check(not validate_url("file:///etc/passwd")[0], "拦截 file:// 协议")
    check(validate_url("https://jwc.scau.edu.cn/5113/list1.psp")[0], "放行合法公开 HTTPS 地址")

    tmp = ROOT / "_test_tmp" / "agent_loop"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    site_srv, site_base = start_srv(FakeSiteHandler)
    llm_srv, llm_base = start_srv(FakeLLMHandler)
    app_srv = None

    try:
        empty_store = Store(tmp / "empty.db")
        check(empty_store.count_articles() == 0, "测试库为空（0 篇语料）")

        settings = Settings(
            llm=LLMSettings(api_key="sk-test", base_url=llm_base, model="fake-agent-model", max_tokens=4096),
            crawl=CrawlSettings(data_dir=tmp),
        )
        calc = Calculator()

        # 3. 空库多步原生 Function Calling + 流式 + Word/PPT 解析
        print("\n[3] 空语料库原生 Tool Calling 多步循环（列表 → 网页 → Word/PPT 解析 → 流式回答）")
        LLM_SCENARIO.update({"mode": "native", "site_base": site_base, "step": 0})
        agent = Agent(empty_store, LLM(settings.llm), searcher=None, settings=settings, calculator=calc)
        traces: list[tuple[str, dict]] = []
        deltas: list[str] = []
        thoughts: list[tuple[int, str, bool]] = []
        ans = agent.run_loop(
            [{"role": "user", "content": "挑战杯校赛什么时候截止报名？"}],
            max_steps=8,
            trace=lambda s, d: traces.append((s, d)),
            on_delta=lambda piece, final=False: deltas.append(piece) if piece else None,
            on_thought=lambda st, piece, final=False: thoughts.append((st, piece, final)),
            allow_local_urls=True,
        )
        tool_names = [d["name"] for s, d in traces if s == "tool_call"]
        trace_steps = {s for s, _ in traces}
        check("list_official_channels" in tool_names, "第 1 步调用了官方列表存档工具")
        check("search_competition_registry" in tool_names, "并行调用了已核验赛事名录工具")
        check("browse_official_list" in tool_names, "实时抓取了官方列表页")
        check("fetch_webpage" in tool_names, "抓取了通知正文并提取附件链接")
        check(tool_names.count("fetch_and_parse_document") == 2, "解析了 Word(.docx) 与 PPT(.pptx) 两份附件")
        check(any(p for _, p, _ in thoughts), "普通非推理模型也会生成每步规划思考流写入折叠思考框")
        check({"rag_ingest", "rag_rerank", "grounding"}.issubset(trace_steps),
              "完整推送 rag_ingest → rag_rerank → grounding 全链路 RAG 阶段事件")
        check("2026年11月18日" in ans.text, f"最终答案包含文档解析结果：{ans.text[:48]}…")
        check(len(deltas) >= 2 and "".join(deltas) == ans.text, "流式增量正常下发")
        check(len(ans.citations) >= 3, f"证据账本自动登记 {len(ans.citations)} 条来源供右侧栏展示")
        check(bool(ans.cards and (ans.cards.get("activities") or ans.cards.get("times"))), "底部确定性卡片自动生成")

        # 4. ReAct JSON 降级 + 计算器引擎
        print("\n[4] 不支持原生 tools 端点 → 自动降级 ReAct JSON + 学业计算引擎")
        LLM_SCENARIO.update({"mode": "react", "site_base": site_base, "step": 0})
        traces2: list[tuple[str, dict]] = []
        ans2 = agent.run_loop(
            [{"role": "user", "content": "帮我评估一下我的保研门槛"}],
            max_steps=6,
            trace=lambda s, d: traces2.append((s, d)),
            allow_local_urls=True,
        )
        check(any(s == "fallback" for s, _ in traces2), "捕获 ToolCallingUnsupported 并切换 ReAct 降级")
        check(any(s == "tool_call" and d.get("name") == "evaluate_academic_plan" for s, d in traces2), "成功调用本地确定性学业计算引擎")
        check("ReAct 降级模式验证通过" in ans2.text, f"降级模式输出最终答案：{ans2.text}")

        # 5. 重复调用拦截
        print("\n[5] 重复工具调用防死循环")
        LLM_SCENARIO.update({"mode": "dup", "site_base": site_base, "step": 0})
        traces3: list[tuple[str, dict]] = []
        ans3 = agent.run_loop(
            [{"role": "user", "content": "查教务列表"}],
            max_steps=5,
            trace=lambda s, d: traces3.append((s, d)),
        )
        check(any(s == "tool_result" and "重复" in str(d.get("summary") or "") for s, d in traces3), "拦截完全相同的重复调用")
        check("正常完成总结" in ans3.text, "拦截后顺利收尾")

        # 6. 真 HTTP 服务：/api/channels + /api/chat/upload + /api/chat（空库多轮）
        print("\n[6] 真 HTTP 接口（/api/channels + /api/chat/upload + POST /api/chat 空库）")
        svc = Services(settings=settings)
        app_srv = ApplicationServer(("127.0.0.1", 0), build_router(svc))
        threading.Thread(target=app_srv.serve_forever, daemon=True).start()
        port = app_srv.server_address[1]

        def req(method: str, path: str, body: dict | None = None):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
            headers = {"Content-Type": "application/json"} if payload is not None else {}
            conn.request(method, path, body=payload, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            ctype = resp.getheader("Content-Type") or ""
            conn.close()
            return resp.status, ctype, raw

        st, _, raw = req("GET", "/api/channels?q=%E5%A4%96%E5%9B%BD%E8%AF%AD")
        ch_data = json.loads(raw)
        check(st == 200 and ch_data.get("total", 0) >= 1
              and any("sfs.scau.edu.cn/xstzcscj/list.htm" in c["url"] for c in ch_data["channels"]),
              "GET /api/channels 返回外国语学院学生通知列表")

        txt_b64 = base64.b64encode("竞赛报名须知：最终提交截止日期为 2026-12-25。".encode("utf-8")).decode("ascii")
        st, _, raw = req("POST", "/api/chat/upload", {"name": "notice.txt", "content_base64": txt_b64})
        up = json.loads(raw)
        check(st == 200 and up.get("ok") and up.get("file_id") and up.get("chars", 0) > 10,
              f"POST /api/chat/upload 上传并解析 TXT 成功（file_id={up.get('file_id')}）")

        LLM_SCENARIO.update({"mode": "upload", "site_base": site_base, "step": 0})
        st, ctype, raw = req("POST", "/api/chat", {
            "messages": [{"role": "user", "content": "这份文档里的截止日期是什么时候？"}],
            "file_ids": [up["file_id"]],
            "max_steps": 6,
        })
        sse_text = raw.decode("utf-8", "replace")
        check(st == 200 and "text/event-stream" in ctype, "POST /api/chat 返回 SSE 流")
        check("empty_corpus" not in sse_text, "空语料库下 POST /api/chat 不再被 empty_corpus 阻断")
        check("event: meta" in sse_text and "event: trace" in sse_text and "event: answer" in sse_text and "event: done" in sse_text,
              "完整下发 meta / trace / answer / done 事件")
        check("event: thought_delta" in sse_text and "event: answer_delta" in sse_text and "rag_ingest" in sse_text,
              "POST /api/chat 同时流式下发 thought_delta、answer_delta 与 rag_ingest 事件")
        check("2026-12-25" in sse_text, "Agent 成功读取上传文档并回答正确截止日期")

        # 7. 全网权威源匹配 + 权威性/时效性打分 + web_search 重排 + citation_payload
        print("\n[7] 全网权威源匹配与权威性/时效性打分（iGEM / iGEM-SCAU / 时效 / 重排）")
        from wayfinder.qa import scoring
        from wayfinder.qa.ledger import EvidenceLedger
        from wayfinder.qa.tools import build_default_registry
        from wayfinder.qa.tools.base import ToolContext

        matched_igem = scoring.match_authority_sources("iGEM SCAU 战队 2025")
        matched_ids = [m["id"] for m in matched_igem]
        check("igem-official" in matched_ids and "igem-scau" in matched_ids,
              f"查询 iGEM SCAU 同时命中 iGEM 官网与 iGEM-SCAU 战队官网：{matched_ids}")

        sc_igem = scoring.evaluate_source(
            url="https://competition.igem.org/calendar",
            title="iGEM 2026 Competition Calendar",
            pub_date="2026-09-01",
            source="web",
        )
        sc_scau_team = scoring.evaluate_source(
            url="https://2025.igem.wiki/scau-china/",
            title="SCAU-China | iGEM 2025 Wiki",
            pub_date="",
            source="web",
        )
        sc_old = scoring.evaluate_source(
            url="https://jwc.scau.edu.cn/2021/0501/c5113a10001/page.htm",
            title="2021 年旧通知",
            pub_date="2021-05-01",
            source="site",
        )
        sc_spam = scoring.evaluate_source(
            url="https://random-blog.example.com/post/igem-dai-xie",
            title="iGEM 竞赛代写保过辅导培训机构",
            pub_date="2026-10-01",
            source="web",
        )
        check(sc_igem.authority_tier == "S" and sc_igem.authority_score >= 94,
              f"iGEM 官网判为 S 级权威（{sc_igem.authority_tier}·{sc_igem.authority_score}）")
        check(sc_scau_team.authority_tier == "S" and sc_scau_team.authority_score >= 92,
              f"iGEM-SCAU 战队官网判为 S 级权威（{sc_scau_team.authority_tier}·{sc_scau_team.authority_score}，年份={sc_scau_team.extracted_date}）")
        check(sc_old.stale and sc_old.freshness_score <= 30,
              f"2021 年旧通知识别为已过期（时效={sc_old.freshness_score}·{sc_old.freshness_label}）")
        check(sc_spam.authority_tier == "C" and sc_spam.trust_score < sc_igem.trust_score - 30,
              f"商业代写低质站点降为 C 级（综合 {sc_spam.trust_score} < iGEM 官网 {sc_igem.trust_score}）")

        from types import SimpleNamespace

        class FakeSearcher:
            available = True
            provider = "mock"

            def __init__(self):
                self.last_query = ""

            def search(self, query: str, top_k: int = 6):
                self.last_query = query
                return [
                    SimpleNamespace(title="iGEM 代写辅导包拿金牌", url="https://spam.example.com/igem", snippet="包过保奖培训机构"),
                    SimpleNamespace(title="SCAU-China 2025 Wiki", url="https://2025.igem.wiki/scau-china/", snippet="SCAU-China 2025 synthetic biology project"),
                    SimpleNamespace(title="iGEM Competition Rules 2026", url="https://competition.igem.org/about/rules", snippet="Updated 2026-08-15 official rules"),
                ][:top_k]

        fake_searcher = FakeSearcher()
        ctx = ToolContext(
            store=empty_store,
            ledger=EvidenceLedger(),
            searcher=fake_searcher,
            settings=settings,
            calculator=calc,
        )
        reg = build_default_registry()
        ch_res = reg.execute("list_official_channels", ctx, {"query": "iGEM 合成生物学"})
        check(ch_res.ok and "igem.org" in ch_res.text and "igem.wiki/scau-china" in ch_res.text,
              "list_official_channels 自动附带 iGEM 官网与 iGEM-SCAU 战队官网直达链接")

        ws_res = reg.execute("web_search", ctx, {"query": "iGEM SCAU", "site_domain": "igem.org", "top_k": 5})
        ws_out = ws_res.text
        check(ws_res.ok and fake_searcher.last_query.startswith("site:igem.org "),
              f"web_search 支持 site_domain 精准限定官网域名：{fake_searcher.last_query}")
        pos_igem = ws_out.find("competition.igem.org")
        pos_spam = ws_out.find("spam.example.com")
        check(pos_igem != -1 and (pos_spam == -1 or pos_igem < pos_spam),
              "web_search 按综合权威/时效分重排，iGEM 官网排在低质商业站之前")

        cits = Agent.citation_payload(ctx.ledger.items())
        check(bool(cits) and all(
            c.get("authority_tier") and c.get("authority_score") is not None
            and c.get("freshness_score") is not None and c.get("trust_score") is not None
            for c in cits
        ), f"citation_payload 输出完整权威性/时效性/综合分字段（共 {len(cits)} 条）")

        # 8. RAG 机制、短上下文窗口（4K/8K）适配与引用忠实度核验
        print("\n[8] RAG 切块检索、短上下文窗口（4K）自适应压缩与引用真实性核验")
        from wayfinder.qa.rag import (
            ContextBudget,
            SessionRAGIndex,
            audit_grounding,
            compact_conversation,
            estimate_messages_tokens,
        )

        # 8.1 短上下文预算计算（4K 模型）
        llm_4k = LLMSettings(api_key="sk-test", base_url=llm_base, model="qwen2.5:7b-4k", max_tokens=8192, context_window=4096)
        budget_4k = ContextBudget.from_settings(llm_4k)
        check(budget_4k.compact_mode is True, f"4K 模型自动开启短上下文紧凑模式（input_budget={budget_4k.input_budget}, output={budget_4k.output_tokens}）")
        check(budget_4k.output_tokens <= 1500 and budget_4k.input_budget + budget_4k.output_tokens < 4096,
              "4K 模型输出预算自动收缩，确保输入+输出绝不溢出窗口")

        # 8.2 结构化切块 + BM25 × 权威/时效融合检索
        rag = SessionRAGIndex(compact=True, chunk_chars=budget_4k.chunk_chars)
        rag_ledger = EvidenceLedger()
        ev_official = rag_ledger.add(
            title="华南农业大学生命科学学院 2026 年推免细则",
            url="https://life.scau.edu.cn/2026/0901/c123a456/page.htm",
            source="site",
            pub_date="2026-09-01",
            body="",
        )
        long_official = (
            "===== 第 1 页 =====\n"
            "一、总则\n" + ("本细则适用于生命科学学院全日制本科生推免资格遴选与综合素质测评。" * 18) + "\n"
            "===== 第 2 页 =====\n"
            "二、学业与创新加分标准\n"
            "申请推免的同学学业成绩占比 85%，创新能力占比 10%，发展素养占比 5%。"
            "iGEM 国际基因工程机器大赛获金奖团队核心成员最高可认定 3.0 分创新加分，截止提交材料日期为 2026-09-18。\n"
            "===== 第 3 页 =====\n"
            "三、公示与申诉\n" + ("公示期为五个工作日，如有异议请向学院推免工作小组书面反映。" * 18)
        )
        n_chunks = rag.ingest(ev_official, long_official)
        check(n_chunks >= 3, f"超长官方细则按页/章节切分为 {n_chunks} 个可追溯 RAG 原文块")

        ev_spam = rag_ledger.add(
            title="某机构保研代写保过广告",
            url="https://ads.example.com/baoyan",
            source="web",
            pub_date="2026-09-02",
            body="iGEM 金奖代写保过，加分 10 分，交钱就能拿推免名额。",
        )
        rag.ingest(ev_spam, "iGEM 金奖代写保过，加分 10 分，交钱就能拿推免名额。")

        rag_hits = rag.retrieve("iGEM 金奖 创新加分 截止日期", top_k=3, max_tokens=budget_4k.rag_pack_tokens)
        check(bool(rag_hits) and rag_hits[0].chunk.evidence_n == ev_official.n and "2026-09-18" in rag_hits[0].chunk.text,
              f"RAG 检索优先命中 S 级官方精确条款（[{rag_hits[0].chunk.evidence_n}] 定位={rag_hits[0].chunk.section}）")

        # 8.3 rag_search 工具调用
        rag_ctx = ToolContext(
            store=empty_store,
            ledger=rag_ledger,
            searcher=None,
            settings=settings,
            calculator=calc,
            rag=rag,
            budget=budget_4k,
            user_question="iGEM 金奖加分和材料截止日期？",
        )
        rag_out = reg.execute("rag_search", rag_ctx, {"query": "iGEM 金奖 截止日期", "top_k": 3})
        check(rag_out.ok and "2026-09-18" in rag_out.text and f"[{ev_official.n}]" in rag_out.text,
              "rag_search 工具成功返回带 [n] 与定位的精确原文片段")

        # 8.4 短上下文多轮对话自动压缩
        huge_conv = [
            {"role": "system", "content": "你是华农助手。"},
            {"role": "user", "content": "第一轮历史问题"},
            {"role": "assistant", "content": "第一轮历史回答" * 180},
            {"role": "user", "content": "iGEM 金奖推免加多少分？"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "fetch_webpage", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "c1", "name": "fetch_webpage", "content": f"证据编号：[{ev_official.n}]\n" + ("超长网页原文内容测试数据" * 450)},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "c2", "type": "function", "function": {"name": "rag_search", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "c2", "name": "rag_search", "content": rag_out.text},
        ]
        before_toks = estimate_messages_tokens(huge_conv)
        compacted_conv, did_compact = compact_conversation(huge_conv, budget_4k)
        after_toks = estimate_messages_tokens(compacted_conv)
        check(did_compact and before_toks > budget_4k.input_budget and after_toks <= budget_4k.input_budget,
              f"4K 短上下文自动压缩生效：{before_toks} tokens → {after_toks} tokens（预算上限 {budget_4k.input_budget}）")
        check("2026-09-18" in compacted_conv[-1]["content"], "压缩保留最新一步 RAG 原文片段不丢失关键数据")

        # 8.5 引用真实性/忠实度核验（编号 + 声明级数值/日期对齐）
        g_ok = audit_grounding(f"根据学院细则，iGEM 金奖最高可认定 3.0 分，截止 2026年9月18日 [{ev_official.n}]。", rag_ledger.items(), rag, budget_4k)
        g_bad = audit_grounding("根据细则，iGEM 金奖加 9.9 分 [99]。", rag_ledger.items(), rag, budget_4k)
        g_tamper = audit_grounding(f"根据细则，iGEM 金奖最高加 5.0 分，截止日期 2026-09-28 [{ev_official.n}]。", rag_ledger.items(), rag, budget_4k)
        check(g_ok["verified"] is True and ev_official.n in g_ok["valid_cited_ids"] and not g_ok["unverified_claims"],
              f"真实引用回答通过声明级核验（有效引用={g_ok['valid_cited_ids']}，均分={g_ok['avg_trust_score']}）")
        check(g_bad["verified"] is False and 99 in g_bad["invalid_cited_ids"],
              f"幻觉编号 [99] 被 RAG 核验准确拦截（invalid={g_bad['invalid_cited_ids']}）")
        tamper_claims = {c["claim"] for c in g_tamper.get("unverified_claims", [])}
        check(g_tamper["verified"] is False and "5.0分" in tamper_claims and "2026-09-28" in tamper_claims,
              f"引用真来源但篡改数值/日期被声明级核验拦截（unverified={sorted(tamper_claims)}）")

        # 8.6 Parent-Child 父子块上下文补全 + 校园同义词扩展（保研 ↔ 推荐免试攻读研究生）
        pc_rag = SessionRAGIndex(compact=False, chunk_chars=520)
        pc_ledger = EvidenceLedger()
        ev_syn = pc_ledger.add(
            title="华南农业大学推荐免试攻读研究生办法",
            url="https://jwc.scau.edu.cn/2026/0820/c5113a999/page.htm",
            source="site",
            pub_date="2026-08-20",
            body="",
        )
        pc_text = (
            "===== 第二章 申请对象与认定 =====\n"
            "凡我校全日制应届本科毕业生，思想品德优良且无不及格记录者，可申请推荐免试攻读研究生资格。"
            "在学科竞赛与大学生创新创业训练计划中表现突出者优先纳入综合评价，学院将根据培养方案核定综合绩点与德育表现。"
            "所有申报材料须经班主任初审、辅导员复核及学院推免工作小组终审，任何弄虚作假行为一经查实立即取消资格并记入诚信档案。"
            "（补充说明：本条适用范围为生命科学学院生物科学、生物技术与理科基地班全体专业本科生，"
            "须在规定时间窗口内通过教务系统提交学院审核材料并完成院内五个工作日的公开公示流程，逾期视为自动放弃。）\n"
            "上述人员若在国家级赛事获奖，按前款标准认定创新能力分值，最高不超过 10 分。"
        )
        pc_children = pc_rag.ingest(ev_syn, pc_text)
        check(pc_rag.parent_count() >= 1 and pc_children > pc_rag.parent_count(),
              f"Parent-Child 切块生效（父块={pc_rag.parent_count()}，子块={pc_children}）")
        syn_hits = pc_rag.retrieve("保研 上述人员 最高多少分", top_k=2, max_tokens=1000)
        check(bool(syn_hits) and "推荐免试攻读研究生" in syn_hits[0].chunk.text and "最高不超过 10 分" in syn_hits[0].chunk.text,
              "同义词扩展（保研→推荐免试）+ 父子块回溯同时命中首尾完整语境")

        # 8.7 端到端 4K 短上下文 Agent 循环（完整跑通 native 场景）
        settings_4k = Settings(
            llm=llm_4k,
            crawl=CrawlSettings(data_dir=tmp),
        )
        LLM_SCENARIO.update({"mode": "native", "site_base": site_base, "step": 0})
        agent_4k = Agent(empty_store, LLM(settings_4k.llm), searcher=None, settings=settings_4k, calculator=calc)
        ans_4k = agent_4k.run_loop(
            [{"role": "user", "content": "挑战杯校赛什么时候截止报名？"}],
            max_steps=8,
            allow_local_urls=True,
        )
        check("2026年11月18日" in ans_4k.text and ans_4k.grounding.get("compact_mode") is True and ans_4k.grounding.get("chunks_indexed", 0) > 0,
              f"4K 短上下文模式端到端 Agent 循环正常跑通（RAG 索引 {ans_4k.grounding.get('chunks_indexed')} 段，核验={ans_4k.grounding.get('verified')}）")

        # 9. <think>...</think> 内联思考标签双通道流式分离
        print("\n[9] 思考与正文双通道流式分离（reasoning_content + <think> 标签）")
        LLM_SCENARIO.update({"mode": "think_tag", "site_base": site_base, "step": 0})
        t_pieces: list[str] = []
        a_pieces: list[str] = []
        ans_think = agent.run_loop(
            [{"role": "user", "content": "测试思考流式分离"}],
            max_steps=3,
            on_thought=lambda step, piece, done: t_pieces.append(piece) if piece else None,
            on_delta=lambda piece, done: a_pieces.append(piece) if piece else None,
        )
        check("先检查证据再输出正式答案" in "".join(t_pieces) and "<think>" not in "".join(a_pieces),
              "内联 <think> 思考段自动剥离进 on_thought，正文流干净无标签残留")
        check("已完成双通道流式核验" in "".join(a_pieces) and ans_think.text == "".join(a_pieces),
              "正文流实时增量输出并与最终文本完全一致")

        empty_store.close()
    finally:
        site_srv.shutdown()
        site_srv.server_close()
        llm_srv.shutdown()
        llm_srv.server_close()
        if app_srv is not None:
            app_srv.shutdown()
            app_srv.server_close()
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n" + "=" * 74)
    if FAILURES:
        print(f"❌ {len(FAILURES)} 项未通过")
        return 1
    print("✅ 全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
