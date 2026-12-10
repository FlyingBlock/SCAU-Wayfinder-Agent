"""LLM 适配层：任何 OpenAI 兼容的 /chat/completions 端点。

默认 DeepSeek（中文强、便宜），也可指向 Ollama / vLLM / 通义 / 智谱等，
只要在 .env 里写 LLM_BASE_URL + LLM_MODEL + LLM_API_KEY。

关键点（对应指南 §8.6 的坑）：
  · 模型名/端点是**显式配置**的，不做任何“静默回退”，配错就报错，
    避免“以为在调用 A 实际在调用 B”。
  · 所有 JSON 输出都走 `complete_json`，带容错解析（模型常包 ```json 围栏）。
  · 记录每次调用的 token 用量，便于成本核算（指南 §10.5/§10.6）。
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Iterator

from ..core.config import LLMSettings

JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)


class LLMError(RuntimeError):
    pass


class LLMNotConfigured(LLMError):
    pass


class ToolCallingUnsupported(LLMError):
    """端点或模型不支持原生 OpenAI tools / tool_calls 参数。"""


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str = "{}"

    def parsed_arguments(self) -> dict:
        raw = (self.arguments or "").strip()
        if not raw:
            return {}
        try:
            obj = json.loads(raw)
            return obj if isinstance(obj, dict) else {"value": obj}
        except Exception:
            try:
                obj = extract_json(raw)
                return obj if isinstance(obj, dict) else {"value": obj}
            except Exception:
                return {}

    def as_openai_dict(self) -> dict:
        return {
            "id": self.id,
            "type": "function",
            "function": {"name": self.name, "arguments": self.arguments or "{}"},
        }


@dataclass
class TurnResult:
    content: str = ""
    reasoning: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str = ""

    @property
    def has_tool_calls(self) -> bool:
        return bool(self.tool_calls)


_TOOL_UNSUPPORTED_RE = re.compile(
    r"tool|function_call|functions|tool_choice|not\s+support",
    re.I,
)


@dataclass
class Usage:
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    seconds: float = 0.0

    def add(self, prompt: int, completion: int, secs: float) -> None:
        self.calls += 1
        self.prompt_tokens += prompt
        self.completion_tokens += completion
        self.seconds += secs

    def line(self) -> str:
        total = self.prompt_tokens + self.completion_tokens
        return (f"LLM 调用 {self.calls} 次｜prompt {self.prompt_tokens} + "
                f"completion {self.completion_tokens} = {total} tokens｜{self.seconds:.1f}s")


@dataclass
class LLM:
    settings: LLMSettings
    usage: Usage = field(default_factory=Usage)
    #: 最近一次调用的事实：有些模型（deepseek-flash / deepseek-reasoner 这类
    #: **思维链模型**）先写一大段 reasoning_content，正文才轮到 content。
    #: max_tokens 给小了就会出现「思考没写完、content 是空字符串」——
    #: 接口不报错，只看返回值分不出「模型没话说」和「预算被思考吃光了」，
    #: 所以把这两项留给调用方（见 agent._generate 的加预算重试）。
    last_finish_reason: str = ""
    last_reasoning: str = ""

    # ------------------------------------------------------------------ #
    @property
    def configured(self) -> bool:
        return bool(self.settings.api_key)

    def _payload(self, messages: list[dict], *, temperature: float | None,
                 max_tokens: int | None, json_mode: bool,
                 tools: list[dict] | None = None,
                 tool_choice: str | dict | None = None) -> dict:
        payload: dict = {
            "model": self.settings.model,
            "messages": messages,
            "temperature": self.settings.temperature if temperature is None else temperature,
            "max_tokens": max_tokens or self.settings.max_tokens,
            "stream": False,
        }
        if json_mode:
            # DeepSeek 与多数 OpenAI 兼容端点都支持；不支持时服务端会忽略或报错，
            # 因此调用方仍需容错解析。
            payload["response_format"] = {"type": "json_object"}
        if tools:
            payload["tools"] = tools
            if tool_choice is not None:
                payload["tool_choice"] = tool_choice
        return payload

    def chat(self, messages: list[dict], *, temperature: float | None = None,
             max_tokens: int | None = None, json_mode: bool = False,
             retries: int = 2) -> str:
        if not self.configured:
            raise LLMNotConfigured(
                "未配置 LLM API key。请在 wayfinder/.env 里写入：\n"
                "  DEEPSEEK_API_KEY=sk-xxxx\n"
                "或运行： python -m wayfinder setup-key"
            )
        url = self.settings.base_url.rstrip("/") + "/chat/completions"
        body = json.dumps(self._payload(messages, temperature=temperature,
                                        max_tokens=max_tokens, json_mode=json_mode)).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.settings.api_key}",
            "Accept": "application/json",
        }

        last_err = ""
        for attempt in range(retries + 1):
            req = urllib.request.Request(url, data=body, headers=headers, method="POST")
            t0 = time.time()
            try:
                with urllib.request.urlopen(req, timeout=self.settings.timeout) as r:
                    data = json.loads(r.read().decode("utf-8", "ignore"))
                secs = time.time() - t0
                choices = data.get("choices") or []
                if not choices:
                    raise LLMError(f"响应没有 choices：{str(data)[:300]}")
                msg = choices[0].get("message") or {}
                text = msg.get("content") or ""
                self.last_finish_reason = str(choices[0].get("finish_reason") or "")
                self.last_reasoning = msg.get("reasoning_content") or ""
                u = data.get("usage") or {}
                self.usage.add(int(u.get("prompt_tokens") or 0),
                               int(u.get("completion_tokens") or 0), secs)
                return text
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf-8", "ignore")[:400]
                last_err = f"HTTP {e.code}: {detail}"
                if e.code in (400, 401, 403, 404, 422):
                    break                      # 配置/鉴权问题，重试无意义
                time.sleep(1.5 * (attempt + 1))
            except urllib.error.URLError as e:
                last_err = f"网络错误: {e}"
                time.sleep(1.5 * (attempt + 1))
            except LLMError as e:
                last_err = str(e)
                time.sleep(1.0)
            except Exception as e:
                last_err = f"{type(e).__name__}: {e}"
                time.sleep(1.0)
        raise LLMError(f"LLM 调用失败（model={self.settings.model} url={url}）：{last_err}")

    # ------------------------------------------------------------------ #
    # 流式输出（前端「边生成边显示」靠它）
    #
    # 与 chat() 的分工：
    #   · 这里**不重试**。多轮流式一旦已经吐出过正文，重试就等于把同一段话
    #     再说一遍，前端接到的是两份内容。异常直接抛出去，由调用方决定
    #     「要不要换一条路（非流式）重来」——见 agent.Agent._generate_stream。
    #   · 思维链模型的 reasoning_content（思考过程）混在同一个流里一起下发，
    #     这里按「只要正文」的既定口径丢弃，只 yield content 增量，
    #     免得把模型的内部草稿当成答案显示给用户。
    # ------------------------------------------------------------------ #
    def stream_chat(self, messages: list[dict], *, temperature: float | None = None,
                    max_tokens: int | None = None) -> Iterator[str]:
        """向端点发一次 `stream: true` 的请求，逐段 yield 正文增量。"""
        if not self.configured:
            raise LLMNotConfigured(
                "未配置 LLM API key。请在 wayfinder/.env 里写入：\n"
                "  DEEPSEEK_API_KEY=sk-xxxx\n"
                "或运行： python -m wayfinder setup-key"
            )
        url = self.settings.base_url.rstrip("/") + "/chat/completions"
        payload = self._payload(messages, temperature=temperature,
                                max_tokens=max_tokens, json_mode=False)
        payload["stream"] = True
        req = urllib.request.Request(
            url, data=json.dumps(payload).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {self.settings.api_key}",
                     "Accept": "text/event-stream"})

        self.last_finish_reason = ""
        self.last_reasoning = ""
        t0 = time.time()
        try:
            try:
                with urllib.request.urlopen(req, timeout=self.settings.timeout) as r:
                    yield from self._read_sse(r)
            except urllib.error.HTTPError as e:
                # 端点不支持 stream（常见）或鉴权/参数错：一律包成 LLMError 抛出去，
                # 让 agent 有机会退回非流式。漏出原始的 HTTPError 就没法兜了。
                detail = e.read().decode("utf-8", "ignore")[:300]
                raise LLMError(f"LLM 流式调用失败（model={self.settings.model} "
                               f"url={url}）：HTTP {e.code}: {detail}") from e
            except urllib.error.URLError as e:
                raise LLMError(f"LLM 流式调用失败（model={self.settings.model} "
                               f"url={url}）：网络错误: {e}") from e
        finally:
            self.usage.seconds += time.time() - t0

    def _read_sse(self, resp) -> Iterator[str]:
        """把一条 text/event-stream 响应解析成正文增量（丢掉思考过程）。"""
        for raw in resp:
            line = raw.decode("utf-8", "ignore").strip()
            if not line.startswith("data:"):
                continue                      # 空行 / 注释 / event: 行
            data = line[5:].strip()
            if not data or data == "[DONE]":
                continue
            try:
                obj = json.loads(data)
            except json.JSONDecodeError:
                continue                      # 心跳或半截行
            choices = obj.get("choices") or []
            if not choices:
                continue
            choice = choices[0]
            if choice.get("finish_reason"):
                self.last_finish_reason = str(choice["finish_reason"])
            delta = choice.get("delta") or {}
            if delta.get("reasoning_content"):
                self.last_reasoning += str(delta["reasoning_content"])
            piece = delta.get("content")
            if piece:
                yield str(piece)
            u = obj.get("usage")                    # 有些端点只在最后一帧带
            if u:
                self.usage.add(int(u.get("prompt_tokens") or 0),
                               int(u.get("completion_tokens") or 0), 0.0)

    # ------------------------------------------------------------------ #
    # Agent 工具调用轮次：支持原生 tools + 流式增量解析（content + tool_calls）
    # ------------------------------------------------------------------ #
    def chat_turn(
        self,
        messages: list[dict],
        *,
        tools: list[dict] | None = None,
        tool_choice: str | dict | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        stream: bool = False,
        on_delta: Callable[[str], None] | None = None,
        on_reasoning: Callable[[str], None] | None = None,
        retries: int = 1,
    ) -> TurnResult:
        """执行一轮 Agent 对话，返回正文、思考内容与工具调用列表。

        当端点不支持原生 `tools` 参数时抛出 `ToolCallingUnsupported`，
        调用方可据此无感降级到 ReAct JSON 协议。
        """
        if not self.configured:
            raise LLMNotConfigured(
                "未配置 LLM API key。请在 wayfinder/.env 里写入：\n"
                "  DEEPSEEK_API_KEY=sk-xxxx\n"
                "或运行： python -m wayfinder setup-key"
            )
        if stream:
            return self._chat_turn_stream(
                messages,
                tools=tools,
                tool_choice=tool_choice,
                temperature=temperature,
                max_tokens=max_tokens,
                on_delta=on_delta,
                on_reasoning=on_reasoning,
            )
        return self._chat_turn_sync(
            messages,
            tools=tools,
            tool_choice=tool_choice,
            temperature=temperature,
            max_tokens=max_tokens,
            retries=retries,
        )

    def _chat_turn_sync(
        self,
        messages: list[dict],
        *,
        tools: list[dict] | None = None,
        tool_choice: str | dict | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        retries: int = 1,
    ) -> TurnResult:
        url = self.settings.base_url.rstrip("/") + "/chat/completions"
        body = json.dumps(
            self._payload(
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                json_mode=False,
                tools=tools,
                tool_choice=tool_choice,
            )
        ).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.settings.api_key}",
            "Accept": "application/json",
        }
        last_err = ""
        for attempt in range(retries + 1):
            req = urllib.request.Request(url, data=body, headers=headers, method="POST")
            t0 = time.time()
            try:
                with urllib.request.urlopen(req, timeout=self.settings.timeout) as r:
                    data = json.loads(r.read().decode("utf-8", "ignore"))
                secs = time.time() - t0
                choices = data.get("choices") or []
                if not choices:
                    raise LLMError(f"响应没有 choices：{str(data)[:300]}")
                choice = choices[0]
                msg = choice.get("message") or {}
                content = str(msg.get("content") or "")
                reasoning = str(
                    msg.get("reasoning_content")
                    or msg.get("reasoning")
                    or msg.get("thinking")
                    or ""
                )
                finish = str(choice.get("finish_reason") or "")
                tcs = self._parse_tool_calls(msg.get("tool_calls"))
                self.last_finish_reason = finish
                self.last_reasoning = reasoning
                u = data.get("usage") or {}
                self.usage.add(
                    int(u.get("prompt_tokens") or 0),
                    int(u.get("completion_tokens") or 0),
                    secs,
                )
                return TurnResult(
                    content=content,
                    reasoning=reasoning,
                    tool_calls=tcs,
                    finish_reason=finish,
                )
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf-8", "ignore")[:400]
                if tools and e.code in (400, 422) and _TOOL_UNSUPPORTED_RE.search(detail):
                    raise ToolCallingUnsupported(f"HTTP {e.code}: {detail}") from e
                last_err = f"HTTP {e.code}: {detail}"
                if e.code in (400, 401, 403, 404, 422):
                    break
                time.sleep(1.5 * (attempt + 1))
            except urllib.error.URLError as e:
                last_err = f"网络错误: {e}"
                time.sleep(1.5 * (attempt + 1))
            except LLMError as e:
                last_err = str(e)
                time.sleep(1.0)
            except Exception as e:
                last_err = f"{type(e).__name__}: {e}"
                time.sleep(1.0)
        raise LLMError(f"LLM 调用失败（model={self.settings.model} url={url}）：{last_err}")

    def _chat_turn_stream(
        self,
        messages: list[dict],
        *,
        tools: list[dict] | None = None,
        tool_choice: str | dict | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        on_delta: Callable[[str], None] | None = None,
        on_reasoning: Callable[[str], None] | None = None,
    ) -> TurnResult:
        url = self.settings.base_url.rstrip("/") + "/chat/completions"
        payload = self._payload(
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            json_mode=False,
            tools=tools,
            tool_choice=tool_choice,
        )
        payload["stream"] = True
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.settings.api_key}",
                "Accept": "text/event-stream",
            },
        )
        self.last_finish_reason = ""
        self.last_reasoning = ""
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        tc_acc: dict[int, dict] = {}
        # 兼容将思考内容包在 <think>...</think> 标签里混入 content 的模型（如 Ollama DeepSeek-R1 / QwQ）
        in_think = False
        think_buf = ""

        def emit_reasoning(piece: str) -> None:
            if not piece:
                return
            reasoning_parts.append(piece)
            self.last_reasoning += piece
            if on_reasoning is not None:
                on_reasoning(piece)

        def emit_content(piece: str) -> None:
            if not piece:
                return
            content_parts.append(piece)
            if on_delta is not None and not tc_acc:
                on_delta(piece)

        def feed_content(chunk: str, *, flush: bool = False) -> None:
            nonlocal in_think, think_buf
            buf = think_buf + chunk
            think_buf = ""
            while buf:
                if in_think:
                    end_i = buf.find("</think>")
                    if end_i >= 0:
                        emit_reasoning(buf[:end_i])
                        buf = buf[end_i + len("</think>") :]
                        in_think = False
                        continue
                    if not flush and len(buf) > 8:
                        emit_reasoning(buf[:-8])
                        think_buf = buf[-8:]
                    elif flush:
                        emit_reasoning(buf)
                    else:
                        think_buf = buf
                    break
                else:
                    start_i = buf.find("<think>")
                    if start_i >= 0:
                        emit_content(buf[:start_i])
                        buf = buf[start_i + len("<think>") :]
                        in_think = True
                        continue
                    if not flush and "<" in buf[-7:]:
                        cut = buf.rfind("<", max(0, len(buf) - 7))
                        emit_content(buf[:cut])
                        think_buf = buf[cut:]
                    else:
                        emit_content(buf)
                    break

        t0 = time.time()
        try:
            try:
                with urllib.request.urlopen(req, timeout=self.settings.timeout) as r:
                    while True:
                        raw = r.readline()
                        if not raw:
                            break
                        line = raw.decode("utf-8", "ignore").strip()
                        if not line.startswith("data:"):
                            continue
                        data_str = line[5:].strip()
                        if not data_str or data_str == "[DONE]":
                            continue
                        try:
                            obj = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue
                        u = obj.get("usage")
                        if u:
                            self.usage.add(
                                int(u.get("prompt_tokens") or 0),
                                int(u.get("completion_tokens") or 0),
                                0.0,
                            )
                        choices = obj.get("choices") or []
                        if not choices:
                            continue
                        choice = choices[0]
                        if choice.get("finish_reason"):
                            self.last_finish_reason = str(choice["finish_reason"])
                        delta = choice.get("delta") or {}
                        r_chunk = (
                            delta.get("reasoning_content")
                            or delta.get("reasoning")
                            or delta.get("thinking")
                            or delta.get("thought")
                        )
                        if r_chunk:
                            emit_reasoning(str(r_chunk))
                        if delta.get("tool_calls"):
                            for tc in delta["tool_calls"]:
                                idx = int(tc.get("index", 0))
                                slot = tc_acc.setdefault(
                                    idx, {"id": "", "name": "", "arguments": ""}
                                )
                                if tc.get("id"):
                                    slot["id"] = str(tc["id"])
                                fn = tc.get("function") or {}
                                if fn.get("name"):
                                    slot["name"] += str(fn["name"])
                                if fn.get("arguments"):
                                    slot["arguments"] += str(fn["arguments"])
                        piece = delta.get("content")
                        if piece:
                            feed_content(str(piece), flush=False)
                feed_content("", flush=True)
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf-8", "ignore")[:300]
                if tools and e.code in (400, 422) and _TOOL_UNSUPPORTED_RE.search(detail):
                    raise ToolCallingUnsupported(f"HTTP {e.code}: {detail}") from e
                raise LLMError(
                    f"LLM 流式调用失败（model={self.settings.model} url={url}）：HTTP {e.code}: {detail}"
                ) from e
            except urllib.error.URLError as e:
                raise LLMError(
                    f"LLM 流式调用失败（model={self.settings.model} url={url}）：网络错误: {e}"
                ) from e
        finally:
            self.usage.seconds += time.time() - t0

        tcs: list[ToolCall] = []
        for idx in sorted(tc_acc):
            slot = tc_acc[idx]
            if slot["name"]:
                tcs.append(
                    ToolCall(
                        id=slot["id"] or f"call_{idx + 1}",
                        name=slot["name"],
                        arguments=slot["arguments"] or "{}",
                    )
                )
        return TurnResult(
            content="".join(content_parts),
            reasoning="".join(reasoning_parts),
            tool_calls=tcs,
            finish_reason=self.last_finish_reason,
        )

    @staticmethod
    def _parse_tool_calls(raw_list) -> list[ToolCall]:
        out: list[ToolCall] = []
        if not isinstance(raw_list, list):
            return out
        for i, item in enumerate(raw_list, 1):
            if not isinstance(item, dict):
                continue
            fn = item.get("function") or {}
            name = str(fn.get("name") or "").strip()
            if not name:
                continue
            args = fn.get("arguments")
            if isinstance(args, dict):
                args_str = json.dumps(args, ensure_ascii=False)
            else:
                args_str = str(args or "{}")
            out.append(
                ToolCall(
                    id=str(item.get("id") or f"call_{i}"),
                    name=name,
                    arguments=args_str,
                )
            )
        return out

    # ------------------------------------------------------------------ #
    def complete(self, prompt: str, *, system: str = "", temperature: float | None = None,
                 max_tokens: int | None = None) -> str:
        msgs = ([{"role": "system", "content": system}] if system else []) + \
               [{"role": "user", "content": prompt}]
        return self.chat(msgs, temperature=temperature, max_tokens=max_tokens)

    def complete_json(self, prompt: str, *, system: str = "", temperature: float | None = 0.0,
                      max_tokens: int | None = None) -> object:
        """要一段 JSON，并尽最大努力解析出来。失败时抛 LLMError。"""
        raw = self.complete(prompt, system=system, temperature=temperature,
                            max_tokens=max_tokens)
        return extract_json(raw)

    def health(self) -> tuple[bool, str]:
        """真实调用一次，用于自检/前端状态灯。"""
        if not self.configured:
            return False, "未配置 API key"
        try:
            out = self.chat(
                [{"role": "user", "content": "只回复两个字：可用"}],
                max_tokens=256, temperature=0.0, retries=0,
            )
            # 思维链模型常把这点预算全花在思考上、正文为空。能拿回思考内容就说明
            # 端点与 key 都是通的，不该让设置面板显示「验证失败」。
            return True, (out or self.last_reasoning or "").strip()[:40]
        except Exception as e:
            return False, str(e)[:300]


def extract_json(raw: str) -> object:
    """从模型输出里抠出 JSON：直接解析 → 剥 ```围栏 → 截取首尾括号。"""
    if raw is None:
        raise LLMError("空响应")
    text = raw.strip()
    if not text:
        raise LLMError("空响应")

    for cand in (text, *(m.group(1).strip() for m in JSON_FENCE_RE.finditer(text))):
        try:
            return json.loads(cand)
        except Exception:
            pass
        for opener, closer in (("{", "}"), ("[", "]")):
            i, j = cand.find(opener), cand.rfind(closer)
            if 0 <= i < j:
                try:
                    return json.loads(cand[i: j + 1])
                except Exception:
                    continue
    raise LLMError(f"无法解析 JSON：{text[:300]}")
