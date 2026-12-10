# 功能一览

| 能力 | 说明 | 入口 |
|---|---|---|
| Agent 多轮对话 | 自主工具循环（原生 `tools` + ReAct 降级），无本地语料也能实时检索 | `POST /api/chat` / `qa/agent.py` |
| 官方通知列表存档 | 华农 55 个官方活动/竞赛/教务/学院通知列表页（标注可搜内容），支持实时浏览 | `GET /api/channels` / `seed/scau_notice_lists.json` |
| 全网权威检索与评分 | 支持全网权威源（含 iGEM 官网、iGEM-SCAU 战队 Wiki 等）定向检索，按权威性(S/A/B/C)与时效性打分重排并在右栏展示 | `qa/scoring.py` / `seed/authority_sources.json` |
| RAG 与短上下文适配 | Parent-Child 父子块 + 校园同义词扩展 + BM25/权威融合检索，4K/8K 短上下文自动压缩，并做声明级数值/日期忠实度核验 | `qa/rag.py` / `qa/tools/rag_tools.py` |
| 文档上传与分片解析 | 支持对话内上传或远程抓取 Word/Excel/PPT/PDF/TXT/ZIP/图片并分片检索 | `POST /api/chat/upload` / `qa/tools/doc_tools.py` |
| 校内检索 | SQLite + FTS5，中文 bigram 分词 + 覆盖度重排 | `search` / `/api/search` |
| 双通道流式输出 | SSE 推 `meta` / `thought_delta`（工具框内默认折叠流式思考）/ `trace` / `answer_delta`（正文流式）/ `answer` / `cards` | `frontend/js/features/chat/index.js` |
| 对话卡片 | 活动、附件、关键时间；分值来自已核验名录，不由模型生成 | `qa/cards.py` |
| 附件解析 | pdf / doc / docx / xls / xlsx / ppt / zip / 图片，42 种扩展名 | `documents/` |
| OCR | 百度智能云（可选），图片与扫描件提字 | `documents/ocr.py` |
| 登录墙 | CAS 表单登录 / Cookie 导入 / 验证码 OCR，凭据只落 `.auth/` | `crawl/auth.py` |
| 计算器 | 绩点 / 综测 / 推免 / 门槛 / 活动篮 / 赛事名录 | `calc/` + `frontend/js/features/calc/` |
| 活动列表 | 后端筛选/排序，前端只渲染 | `/api/calc/activities` |
