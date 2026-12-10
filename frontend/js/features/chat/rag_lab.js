/* ===================== RAG 核心算法科普动画与代码展示台 =====================
 * 复用于两处：
 *   1. 主页空态红框区（#rag-lab）：6 个核心算法环节交互轮播 + 动态科普图解 + 真实核心代码；
 *   2. 对话运行中的 .rag-stage：当前环节实时同步科普微动画，并支持展开查看本环节对应代码。
 */
import { esc } from '../../shared/dom.js';

/** 单遍词法 Python 语法高亮（避免二次正则误匹配已生成的 HTML 属性如 py-str）。 */
const PY_TOKEN_RE = /(#[^\n]*)|("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|\b(def|return|for|in|if|else|elif|and|or|not|None|True|False|float|int|str|round|len|ceil|min)\b|\b(\d+(?:\.\d+)?)\b/g;

export function highlightPy(code){
  const src = String(code || '');
  let out = '';
  let last = 0;
  let m;
  PY_TOKEN_RE.lastIndex = 0;
  while((m = PY_TOKEN_RE.exec(src)) !== null){
    if(m.index > last) out += esc(src.slice(last, m.index));
    const [tok, cmt, str, kw, num] = m;
    if(cmt) out += `<span class="py-cmt">${esc(cmt)}</span>`;
    else if(str) out += `<span class="py-str">${esc(str)}</span>`;
    else if(kw) out += `<span class="py-kw">${esc(kw)}</span>`;
    else if(num) out += `<span class="py-num">${esc(num)}</span>`;
    else out += esc(tok);
    last = m.index + tok.length;
  }
  if(last < src.length) out += esc(src.slice(last));
  return out;
}

/** 6 大 RAG 核心技术与算法科普元数据（与 wayfinder/qa/rag.py、scoring.py、rag_tools.py 保持一致）。 */
export const RAG_STAGES = [
  {
    id: 'hydrate',
    step: '01',
    tab: '懒加载补入',
    title: '双层账本去重 + 本地 SQLite 懒加载补入',
    badge: 'store.py · rag_tools.py',
    plain: '抓到的网页/附件先按 URL 去重登记 [n] 账本；若会话 RAG 命中不足 2 条且本地库非空，自动从 SQLite FTS5 拉取 Top-3 校内通知切块补入。',
    codeFile: 'wayfinder/qa/tools/rag_tools.py',
    code:
`# 会话命中不足 2 条 → 自动从本地 SQLite 补入 Top-3
if ev_filter is None and len(hits) < min(2, top_k):
    hydrated = _hydrate_from_local_store(ctx, query)
    if hydrated > 0:
        hits = ctx.rag.retrieve(query, top_k=top_k)

# _hydrate_from_local_store(): FTS5 粗召回 → 切块入库
for h in ctx.store.search(query, top_k=3):
    ev = ctx.ledger.add(title=h.title, url=h.url)
    ctx.rag.ingest(ev, body)  # 写入会话父子块索引`,
    visualHtml: () => `
      <div class="rlab-vis vis-hydrate">
        <div class="vh-box vh-db">
          <span class="vh-ic">DB</span>
          <b>SQLite FTS5</b>
          <small>2-gram 本地粗召回</small>
        </div>
        <div class="vh-pipe">
          <span class="vh-pkt p1">[1]</span>
          <span class="vh-pkt p2">[2]</span>
          <span class="vh-pkt p3">[3]</span>
          <span class="vh-cap">命中 &lt; 2 触发 Top-3 补入</span>
        </div>
        <div class="vh-box vh-mem">
          <span class="vh-ic ok">RAG</span>
          <b>EvidenceLedger</b>
          <small>URL 去重 · 稳定编号 [n]</small>
        </div>
      </div>`,
  },
  {
    id: 'chunk',
    step: '02',
    tab: '父子块切分',
    title: '结构感知 Parent-Child 父子块 + 前导头',
    badge: 'rag.py · chunk_text',
    plain: '先按页码/章节切出 340–580 字完整父块，再细分为 ~200 字子块并注入「标题+章节」前导头；子块负责精准找，命中后归并返回整块父文。',
    codeFile: 'wayfinder/qa/rag.py',
    code:
`# 1. 结构感知切父块（页码/章节/空行，保留重叠）
raw_parents = chunk_text(body, target_chars=560, overlap=55)
# 2. 细分 ~200 字子块 + 注入 Contextual Header 前导头
for parent_text in raw_parents:
    children = _split_children(parent_text, child_chars=200)
    for child in children:
        blob = f"{evidence.title} {section} {child}"
        toks = _tokenize(blob)  # 检索子块 → 命中返回 parent_text`,
    visualHtml: () => `
      <div class="rlab-vis vis-chunk">
        <div class="vc-parent">
          <div class="vc-hd">父块（560字 · 完整语境，保留“上述人员”前文）</div>
          <div class="vc-children">
            <div class="vc-child c1">
              <span class="vc-hdr">前导头: 《推免细则》· 第2页</span>
              <span>子块 A（~200字）</span>
            </div>
            <div class="vc-child c2 hit">
              <span class="vc-hdr">前导头: 《推免细则》· 第2页</span>
              <span>子块 B（精准命中！）</span>
            </div>
          </div>
          <div class="vc-back">↑ 按 parent_id 归并，向模型返回完整父块</div>
        </div>
      </div>`,
  },
  {
    id: 'tokenize',
    step: '03',
    tab: '分词与同义词',
    title: '中英 2-gram 混合分词 + 16 组校园同义词扩展',
    badge: 'rag.py · _tokenize',
    plain: '中文按 2-gram 切词、英文数字保留整词（如 iGEM/2026）；命中校园同义词组时自动补齐官方公文术语（降权 0.55），打通“保研 vs 推免”语义鸿沟。',
    codeFile: 'wayfinder/qa/rag.py',
    code:
`# 中英混合 2-gram 分词 + 16 组校园同义词扩展
_SYNONYM_GROUPS = (
    ("保研", "推免", "推荐免试", "免试攻读研究生"),
    ("大创", "大学生创新创业训练计划", "攀登计划"),
    ("互联网+", "国创赛", "国际大学生创新大赛"),
)
base_tokens, syn_tokens, syn_phrases = expand_query_terms(q)
bm25 += 1.00 * bm25_score(base_tokens)  # 原词全权
bm25 += 0.55 * bm25_score(syn_tokens)   # 同义词降权补召回`,
    visualHtml: () => `
      <div class="rlab-vis vis-tok">
        <div class="vt-q">提问：<b>“保研 加分 iGEM”</b></div>
        <div class="vt-row">
          <span class="vt-lbl">原词 1.0×</span>
          <span class="vt-tok t-base d1">保研</span>
          <span class="vt-tok t-base d2">加分</span>
          <span class="vt-tok t-base d3">igem</span>
        </div>
        <div class="vt-row">
          <span class="vt-lbl">扩展 0.55×</span>
          <span class="vt-tok t-syn d2">推免</span>
          <span class="vt-tok t-syn d3">推荐免试</span>
          <span class="vt-tok t-syn d4">创新能力</span>
          <span class="vt-tok t-syn d5">scau-china</span>
        </div>
      </div>`,
  },
  {
    id: 'score',
    step: '04',
    tab: '权威×时效精排',
    title: '权威分级 × 时效衰减 + BM25 混合精排',
    badge: 'scoring.py · rag.py',
    plain: '按 0.62×权威 + 0.38×时效算出综合可信度（超过 18 个月乘 0.86 衰减），再与 BM25 相关性相乘重排；同源最多取 2 块，防长文霸榜。',
    codeFile: 'wayfinder/qa/scoring.py + rag.py',
    code:
`# scoring.py: 权威性(S/A/B/C) × 时效性综合分
trust = round(0.62 * auth_score + 0.38 * fresh_score, 1)

# rag.py: 相关性 × 权威/时效因子融合 + 单源限流
trust_factor = 0.72 + 0.38 * (trust / 100.0)
if c.stale:
    trust_factor *= 0.86  # 超过 18 个月降权
final_score = (bm25 + phrase_bonus) * trust_factor`,
    visualHtml: () => `
      <div class="rlab-vis vis-score">
        <div class="vs-row r-top">
          <span class="vs-tier s">S·96</span>
          <span class="vs-name">华农生科院官网 · 2026-09</span>
          <span class="vs-bar"><i style="--p:95%"></i></span>
          <b>94.8</b>
        </div>
        <div class="vs-row r-mid">
          <span class="vs-tier s">S·94</span>
          <span class="vs-name">iGEM-SCAU Wiki · 2025</span>
          <span class="vs-bar"><i style="--p:84%"></i></span>
          <b>87.9</b>
        </div>
        <div class="vs-row r-low">
          <span class="vs-tier c">C·32</span>
          <span class="vs-name">商业代写广告 · 降权</span>
          <span class="vs-bar low"><i style="--p:34%"></i></span>
          <b>44.2</b>
        </div>
      </div>`,
  },
  {
    id: 'compact',
    step: '05',
    tab: '短上下文压缩',
    title: '4K/8K 短上下文保守估算与 4 级渐进压缩',
    badge: 'rag.py · compact_conversation',
    plain: '按中英保守公式（中文×0.78 + 英文×0.34）实时算 Token；接近上限时自动将较早工具长文压缩为 [n] 摘要，原文仍留在 RAG 随时精查。',
    codeFile: 'wayfinder/qa/rag.py',
    code:
`# 保守估算中英混合 Token，防 4K/8K 窗口溢出
def estimate_tokens(text: str) -> int:
    cjk = len(_CJK_RE.findall(text))
    return ceil(cjk * 0.78 + (len(text) - cjk) * 0.34)

# 超出 input_budget → 较早工具输出压成短摘要，原文留 RAG
if estimate_messages_tokens(conv) > budget.input_budget:
    m["content"] = _summarize_tool_message(content, name)`,
    visualHtml: () => `
      <div class="rlab-vis vis-compact">
        <div class="vp-meter">
          <div class="vp-head"><span>4K 上下文预算槽</span><b>5628 → 1455 tok ✓</b></div>
          <div class="vp-track">
            <span class="vp-limit" title="安全预算线 2459 tok"></span>
            <span class="vp-fill"></span>
          </div>
        </div>
        <div class="vp-flow">
          <span class="vp-old">旧网页 8000字</span>
          <span class="vp-arr">⟹</span>
          <span class="vp-new">[已压缩保留 [1][2] · 原文留 RAG]</span>
        </div>
      </div>`,
  },
  {
    id: 'verify',
    step: '06',
    tab: '声明级核验',
    title: '声明级编号、日期与带单位数值忠实度校验',
    badge: 'rag.py · audit_grounding',
    plain: '回答生成后逐句抽取出带 [n] 的日期与「数值+单位」（如 3.0分 / 85%），对照对应 [n] 原文联合校验，防幻觉编号与篡改数字。',
    codeFile: 'wayfinder/qa/rag.py',
    code:
`# 标准化日期（2026年9月18日 → 2026-09-18）+ 数值单位联合对齐
for num_norm, unit, raw_claim in _extract_unit_claims(sent):
    if (num_norm, unit) not in all_unit_nums:
        unverified.append({
            "type": "number",
            "claim": raw_claim,   # 如篡改 5.0分（原文是 3.0分）
            "cite_ids": cite_ids,
        })`,
    visualHtml: () => `
      <div class="rlab-vis vis-verify">
        <div class="vv-scan"></div>
        <div class="vv-line ok">
          <span class="vv-tag">✓ 对齐</span>
          <span>iGEM 金奖加 <b>3.0分</b> · <b>2026-09-18</b> [1]</span>
        </div>
        <div class="vv-line bad">
          <span class="vv-tag">✗ 拦截</span>
          <span>误写加 <b>5.0分</b> · <b>2026-09-28</b> [1] → 标红复核</span>
        </div>
      </div>`,
  },
];

const STAGE_MAP = Object.fromEntries(RAG_STAGES.map(s => [s.id, s]));

/** 把运行时的 RAG 阶段名映射到对应科普环节（含实时参数注入）。 */
export function getLiveStageInfo(mode, liveData){
  const d = liveData || {};
  const mapId = ({
    retrieve: 'hydrate',
    chunk: 'chunk',
    rank: 'score',
    tokenize: 'tokenize',
    compact: 'compact',
    verify_ok: 'verify',
    verify_warn: 'verify',
  })[mode] || 'hydrate';
  const st = STAGE_MAP[mapId] || RAG_STAGES[0];
  let liveNote = st.plain;
  if(mode === 'retrieve' && d.tool){
    liveNote = `当前正在调用 ${d.tool} 获取一手原文；若命中不足且本地 SQLite 有语料将自动懒加载补入。`;
  }else if(mode === 'chunk' && d.chunks){
    liveNote = `已通过 chunk_text + _split_children 切分 ${d.parents || 0} 个父块 / ${d.chunks} 个子块（带前导头），来自 ${d.sources || 0} 份来源。`;
  }else if(mode === 'rank'){
    const hyd = d.hydrated ? `（含本地 SQLite 懒加载补入 ${d.hydrated} 段）` : '';
    const qbit = d.query ? `查询「${String(d.query).slice(0, 18)}」已做 2-gram 分词与同义词扩展，` : '';
    liveNote = `${qbit}正在按 BM25 × (0.62权威+0.38时效) 混合重排${hyd}。`;
  }else if(mode === 'compact' && d.context_window){
    liveNote = `检测到 ${Math.round(d.context_window / 1024)}K 短上下文窗口：已触发 compact_conversation() 折叠旧轮工具长文，完整切片保留在 RAG（${d.chunks || 0} 段）。`;
  }else if(mode === 'verify_ok'){
    liveNote = `audit_grounding() 已核对全部 [n] 编号、标准化日期与带单位数值，全部与引用原文一致。`;
  }else if(mode === 'verify_warn'){
    liveNote = `audit_grounding() 检测到 ${d.unverified || 0} 处日期/数值未在对应 [n] 原文中直接匹配，已在右栏高亮提示复核。`;
  }
  return {
    stage: st,
    liveNote,
    codeHtml: highlightPy(st.code),
  };
}

let labCtrl = null;

/** 挂载「RAG 工作原理现场科普」演示台（无对话时手动切换，对话时随当前 RAG 进度自动联动）。 */
export function mountRagLab(host){
  if(!host || host._ragLabMounted) return;
  host._ragLabMounted = true;

  host.innerHTML = `
    <div class="rag-intro-hd rlab-top">
      <span class="rag-dot"></span>
      <b>RAG 工作原理现场科普</b>
      <span class="rag-sub" id="rlab-status">点击下方算法环节查看动效与源码</span>
    </div>
    <div class="rlab-tabs" role="tablist">
      ${RAG_STAGES.map((s, i) => `
        <button type="button" class="rlab-tab${i === 0 ? ' on' : ''}" data-idx="${i}" data-id="${esc(s.id)}" role="tab">
          <span class="rt-no">${esc(s.step)}</span><span>${esc(s.tab)}</span>
        </button>`).join('')}
    </div>
    <div class="rlab-body">
      <div class="rlab-left">
        <div class="rlab-shd">
          <b id="rlab-stitle"></b>
          <span class="rlab-file" id="rlab-sbadge"></span>
        </div>
        <div class="rlab-stage-box" id="rlab-vis"></div>
        <div class="rlab-plain" id="rlab-plain"></div>
      </div>
      <div class="rlab-right">
        <div class="rlab-code-hd">
          <span class="rc-dots"><i></i><i></i><i></i></span>
          <span class="rc-file" id="rlab-cfile"></span>
        </div>
        <pre class="rlab-code"><code id="rlab-code"></code></pre>
      </div>
    </div>
  `;

  const tabs = Array.from(host.querySelectorAll('.rlab-tab'));
  const elStatus = host.querySelector('#rlab-status');
  const elTitle = host.querySelector('#rlab-stitle');
  const elBadge = host.querySelector('#rlab-sbadge');
  const elVis = host.querySelector('#rlab-vis');
  const elPlain = host.querySelector('#rlab-plain');
  const elCFile = host.querySelector('#rlab-cfile');
  const elCode = host.querySelector('#rlab-code');
  const defaultStatus = '点击下方算法环节查看动效与源码';

  const render = (idx, liveNote, statusText) => {
    const activeIdx = ((idx % RAG_STAGES.length) + RAG_STAGES.length) % RAG_STAGES.length;
    const st = RAG_STAGES[activeIdx];
    tabs.forEach((b, i) => b.classList.toggle('on', i === activeIdx));
    if(elTitle) elTitle.textContent = `${st.step}. ${st.title}`;
    if(elBadge) elBadge.textContent = st.badge;
    if(elVis) elVis.innerHTML = st.visualHtml();
    if(elPlain) elPlain.textContent = liveNote || st.plain;
    if(elCFile) elCFile.textContent = st.codeFile;
    if(elCode) elCode.innerHTML = highlightPy(st.code);
    if(elStatus && statusText !== undefined) elStatus.textContent = statusText || defaultStatus;
  };

  tabs.forEach(btn => {
    btn.addEventListener('click', () => {
      const idx = parseInt(btn.dataset.idx || '0', 10) || 0;
      render(idx);
    });
  });

  labCtrl = {
    setStage(stageId, liveNote, statusText){
      const idx = RAG_STAGES.findIndex(s => s.id === stageId);
      if(idx < 0) return;
      render(idx, liveNote, statusText);
    },
    reset(){
      render(0, '', defaultStatus);
    },
  };

  render(0);
}

/** 对话进行时同步切换「RAG 工作原理现场科普」到当前执行环节。 */
export function setRagLabStage(stageId, liveNote, statusText){
  if(labCtrl) labCtrl.setStage(stageId, liveNote, statusText);
}

/** 清空对话后恢复现场科普卡默认状态。 */
export function resetRagLab(){
  if(labCtrl) labCtrl.reset();
}
