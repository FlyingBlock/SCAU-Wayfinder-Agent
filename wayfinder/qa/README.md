# wayfinder/qa/ — 问答编排

把「问题」变成「带引用的答案 + 卡片」，是唯一会调用 LLM 的领域。

## 文件

| 文件 | 作用 |
|---|---|
| `prompts.py` | 全部系统提示词：Agent 循环指令、ReAct 降级协议、引用纪律、输出结构 |
| `llm.py` | OpenAI 兼容客户端：`chat` / `stream_chat` / `chat_turn`（原生 `tools` + 流式拼接）/ `health` |
| `agent.py` | Agent 工具循环（`run_loop`）与兼容旧检索流程（`answer` / `dry_run`） |
| `ledger.py` | 会话级证据账本（稳定分配 `[n]`）与已解析长文档分片/搜索缓存 |
| `channels.py` | 华南农业大学官方活动/竞赛通知列表页存档检索（读 `seed/scau_notice_lists.json`） |
| `scoring.py` | 全网权威来源库匹配（读 `seed/authority_sources.json`，含 iGEM / iGEM-SCAU 战队等）与权威性/时效性打分 |
| `rag.py` | 会话级 RAG 切块检索（BM25 + 中英 bigram + 权威/时效融合）、短上下文窗口（4K/8K）预算压缩与引用忠实度核验 |
| `tools/` | 工具层：官方列表浏览、全网权威搜索与重排、网页抓取、文档解析、会话 RAG 检索（`rag_search`）、本地语料、计算器 |
| `cards.py` | 从证据确定性抽取活动 / 附件 / 关键时间，并匹配已核验名录 |
| `websearch.py` | 公网搜索适配器（ddg / bocha / tavily / bing / none） |

## 生成协议

`Agent.answer(question, max_rounds, trace, dry_run, on_delta)`：

- `trace(step, data)`：检索过程，步骤名 `decompose` / `retrieve` / `retrieved` / `gaps` / `evidence` / `cards`；
- `on_delta(piece, final)`：正文增量；`final=True` 的那次片段为空，表示正文结束；
- 返回 `Answer`：`text` / `citations` / `cards` / `error` / `evidence` / `subqueries` / `prompt`。

## 硬规则

- 卡片**不由模型生成**：分数和时间来自证据与 `calcdata/`，匹配不上就如实标注。
- 检索不到就不编 URL / 日期 / 赛事名；正文只留 `[n]`，链接由前端右栏统一展示。
- 采集与卡片装配都不调模型；只有最终生成调。
- 思维链模型被截断时先攒再决定发不发，预算不够就加预算重试（见 `test_stream.py`）。
