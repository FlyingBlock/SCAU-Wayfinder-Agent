/* ===================== 主页对话：多轮 Agent 循环、上传解析与流式状态 ===================== */
import { $, esc } from '../../shared/dom.js';
import { getJSON, postJSON } from '../../shared/api.js';
import { emit, on } from '../../shared/events.js';
import { icon } from '../../shared/icons.js';
import { toast } from '../../shared/toast.js';
import { currentView } from '../../router.js';
import { getCalcSnapshot } from '../calc/state.js';
import {
  mdChat, SBOX, SOURCES, chatSourcesRender, chatSourcesToggle,
  sourcesInline, sourcesOpenPref, chatBindCites,
} from './content.js';
import { renderCards } from './cards.js';
import { mountRagLab, getLiveStageInfo, setRagLabStage, resetRagLab } from './rag_lab.js';

const CHAT_STATE = {
  busy: false,
  messages: [],        // 多轮对话历史 [{role: 'user'|'assistant', content}]
  uploads: [],         // 待随下一条消息发送的已上传文档 [{file_id, doc_id, name, kind, chars, ...}]
  controller: null,    // 当前流式请求的 AbortController
  runId: '',
};

/** 后端只给错误码；用户可见文案由前端决定。 */
function answerErrorText(code){
  return ({
    empty_question: '问题不能为空（也可以上传文档后再提问）。',
    llm_not_configured: '尚未配置 LLM API key。请在「设置 → 模型」填写，'
      + '或运行 python -m wayfinder setup-key；也可以先用「只检索不生成」或查看「官方列表存档」。',
    empty_corpus: '本地语料库当前为空，离线「仅检索验证」需要已有本地语料；'
      + '直接取消勾选「仅检索验证」发起正常对话，Agent 会自动实时抓取华农官方列表页与公网！',
    no_result: '这次生成没有返回结果，请稍后重试。',
  })[code] || '';
}

function chatPills(){
  getJSON('/api/status').then(d=>{
    const p=[];
    if(d.articles){
      p.push(`<span class="pill ok">语料 ${d.articles} 篇 / ${d.sites} 栏目</span>`);
    }else{
      p.push('<span class="pill ok" title="未抓取本地语料时，Agent 会自动实时抓取华农官方列表页与公网">实时检索模式（0 篇本地语料）</span>');
    }
    if(d.official_channels){
      p.push(`<span class="pill ch" style="cursor:pointer" title="点击浏览华农官方活动/竞赛通知列表页存档">官方列表 ${d.official_channels} 个</span>`);
    }
    p.push(`<span class="pill llm ${d.llm_configured?'ok':'err'}" style="cursor:pointer"
             title="点这里改 base URL / 模型名 / API key（${esc(d.llm_base_url||'')}）"
             >LLM ${d.llm_configured?esc(d.llm_model):`未配置 ${icon('settings')}`}</span>`);
    p.push(`<span class="pill ${d.web_search==='none'?'warn':'ok'}">公网 ${d.web_search==='none'?'已关闭':esc(d.web_search)}</span>`);
    if(d.last_crawl) p.push(`<span class="pill">最近抓取 ${esc(d.last_crawl)}</span>`);
    const box = $('#pill-chat');
    if(box){
      box.innerHTML = p.join('');
      const lp = box.querySelector('.pill.llm');
      if(lp) lp.onclick = () => emit('settings:open');
      const cp = box.querySelector('.pill.ch');
      if(cp) cp.onclick = () => openChannelsModal();
    }
  }).catch(()=>{ const box=$('#pill-chat'); if(box) box.innerHTML='<span class="pill err">状态读取失败</span>'; });
}

/* ---- 输入框：自动长高 / 发送 / 清空 ---- */
function chatResize(){
  const t = $('#q'); if(!t) return;
  t.style.height = 'auto';
  t.style.height = Math.min(t.scrollHeight, 190) + 'px';
}
function chatSync(){
  const empty = $('#chat-empty');
  const msgs = $('#msgs');
  const hasMsgs = !!(msgs && msgs.children.length);
  if(empty) empty.style.display = hasMsgs ? 'none' : '';
  const lab = $('#rag-lab');
  if(lab) lab.classList.toggle('in-chat', hasMsgs);
  if(currentView() !== 'chat' && !sourcesInline()
     && !$('#sources').classList.contains('closed'))
    chatSourcesToggle(false);
}
function chatScrollDown(){
  const s = $('#chat-scroll');
  if(s) s.scrollTop = s.scrollHeight;
}
function chatUser(text, files){
  const box = $('#msgs'); if(!box) return null;
  const el = document.createElement('div');
  el.className = 'msg-u';
  const tags = (files||[]).map(f=>`<span class="chipm" style="margin-right:4px">${icon('paperclip')} ${esc(f.name)}</span>`).join('');
  el.innerHTML = '<div class="bub">'
    + (tags ? `<div style="margin-bottom:5px">${tags}</div>` : '')
    + esc(text || '（请帮我解析并总结附带的文档）') + '</div>';
  box.appendChild(el);
  chatScrollDown();
  return el;
}
function chatAnswer(){
  const box = $('#msgs'); if(!box) return {};
  const el = document.createElement('div');
  el.className = 'msg-a';
  el.innerHTML = `<div class="av">${icon('brand')}</div><div class="ans">`
    + '<details class="agent-steps hide" open><summary><span class="spin"></span><span class="st-title">Agent 规划与执行过程</span><span class="cnt-tag"></span></summary>'
    + '<div class="rag-rail" aria-label="RAG 检索与核验管线">'
    +   '<span class="rr-step" data-stage="retrieve"><span class="rr-dot"></span><span class="rr-lb">检索获取</span></span>'
    +   '<span class="rr-line" data-line="1"></span>'
    +   '<span class="rr-step" data-stage="chunk"><span class="rr-dot"></span><span class="rr-lb">切块入库</span></span>'
    +   '<span class="rr-line" data-line="2"></span>'
    +   '<span class="rr-step" data-stage="rank"><span class="rr-dot"></span><span class="rr-lb">权威精排</span></span>'
    +   '<span class="rr-line" data-line="3"></span>'
    +   '<span class="rr-step" data-stage="verify"><span class="rr-dot"></span><span class="rr-lb">核验落库</span></span>'
    +   '<span class="rr-stat"></span>'
    + '</div>'
    + '<div class="rag-stage hide" data-mode="idle">'
    +   '<div class="rs-main">'
    +     '<div class="rs-vis"></div>'
    +     '<div class="rs-copy"><div class="rs-title">RAG 检索增强管线就绪</div><div class="rs-desc">先检索权威原文，再切块精排并核验数值与日期</div></div>'
    +   '</div>'
    +   '<details class="rs-code-box"><summary><span class="rs-code-tag">算法科普与源码</span><span class="rs-code-file"></span></summary><div class="rs-code-note"></div><pre class="rs-code-pre"><code></code></pre></details>'
    + '</div>'
    + '<div class="agent-steps-list"></div></details>'
    + '<div class="wait"><span class="spin"></span> Agent 启动中…</div>'
    + '<div class="body"></div>'
    + '<div class="stream-badge hide"><span class="sb-dot"></span><span class="sb-txt">正在基于 RAG 原文流式生成回答并实时对齐引用…</span></div>'
    + '<div class="cards-wrap"></div>'
    + '</div>';
  box.appendChild(el);
  chatScrollDown();
  const ans = el.querySelector('.ans');
  return {
    root: el, ans: ans,
    stepsBox: ans.querySelector('.agent-steps'),
    stepsTitle: ans.querySelector('.agent-steps .st-title'),
    stepsSpin: ans.querySelector('.agent-steps .spin'),
    stepsCount: ans.querySelector('.agent-steps .cnt-tag'),
    ragRail: ans.querySelector('.rag-rail'),
    ragStat: ans.querySelector('.rag-rail .rr-stat'),
    ragStage: ans.querySelector('.rag-stage'),
    ragStageVis: ans.querySelector('.rag-stage .rs-vis'),
    ragStageTitle: ans.querySelector('.rag-stage .rs-title'),
    ragStageDesc: ans.querySelector('.rag-stage .rs-desc'),
    ragCodeFile: ans.querySelector('.rag-stage .rs-code-file'),
    ragCodeNote: ans.querySelector('.rag-stage .rs-code-note'),
    ragCodePre: ans.querySelector('.rag-stage .rs-code-pre code'),
    stepsList: ans.querySelector('.agent-steps-list'),
    stepNodes: {},
    thoughtNodes: {},
    stepCount: 0,
    ragState: {retrieve:'', chunk:'', rank:'', verify:''},
    ragStats: {parents:0, chunks:0, sources:0, hits:0},
    wait: ans.querySelector('.wait'),
    body: ans.querySelector('.body'),
    streamBadge: ans.querySelector('.stream-badge'),
    cards: el.querySelector('.cards-wrap'),
    text: '',
    shownLen: 0,
  };
}

function chatLog(a, text){
  if(!text) return;
  SOURCES.trace += (SOURCES.trace ? '\n' : '') + text;
  chatSourcesRender();
}
function chatBusy(on){
  CHAT_STATE.busy = on;
  const go = $('#go'), find = $('#find'), nc = $('#new-chat'), ub = $('#upload-btn');
  if(go){
    go.disabled = false;
    go.innerHTML = icon(on ? 'stop' : 'send');
    go.title = on ? '停止当前 Agent 运行' : '发送（Enter）';
  }
  if(find) find.disabled = on;
  if(nc) nc.disabled = on;
  if(ub) ub.disabled = on;
}

/* 自适应丝滑流式输出引擎：细粒度 token 立即绘制，大块到达时平滑逐帧吐字（正文输出时不强行滚屏） */
const STREAM = {
  paint(a, full){
    if(!a || !a.body) return;
    const target = full ? (a.text || '') : (a.text || '').slice(0, a.shownLen || 0);
    a.body.innerHTML = mdChat(target, {streaming: !full && a.streaming}) +
      (!full && a.streaming ? '<span class="cursor"></span>' : '');
    chatBindCites(a.ans, a.body);
  },
  schedule(a){
    if(!a || !a.body) return;
    if(a.streamBadge) a.streamBadge.classList.remove('hide');
    if(a._raf) return;
    const tick = ()=>{
      a._raf = 0;
      const total = (a.text || '').length;
      const shown = a.shownLen || 0;
      const backlog = total - shown;
      if(backlog > 0){
        /* 细粒度流式 token（<=14字）直接整片吐出；大段突增按积压自适应加速吐字 */
        const step = backlog <= 14 ? backlog : Math.max(8, Math.ceil(backlog / 9));
        a.shownLen = Math.min(total, shown + step);
        this.paint(a, false);
        if(a.shownLen < total){
          a._raf = setTimeout(tick, 28);
          return;
        }
      }
      if(!a.streaming){
        if(a.streamBadge) a.streamBadge.classList.add('hide');
        this.paint(a, true);
      }
    };
    a._raf = setTimeout(tick, 18);
  },
  flush(a){
    if(!a) return;
    if(a._raf){ clearTimeout(a._raf); a._raf = 0; }
    a.streaming = false;
    a.shownLen = (a.text || '').length;
    if(a.streamBadge) a.streamBadge.classList.add('hide');
    this.paint(a, true);
  },
};

/* ---- 上传文档（Word / Excel / PPT / PDF / TXT / 图片 / ZIP） ---- */
function renderUploadBar(){
  const bar = $('#upload-bar'); if(!bar) return;
  if(!CHAT_STATE.uploads.length){
    bar.innerHTML = '';
    bar.classList.add('hide');
    return;
  }
  bar.classList.remove('hide');
  bar.innerHTML = CHAT_STATE.uploads.map((u, idx)=>{
    const meta = u.uploading ? '解析中…'
      : u.error ? esc(u.error)
      : `${esc((u.kind||'').toUpperCase())} · ${u.chars||0} 字`;
    return `<span class="up-chip ${u.error?'err':''}">
      ${u.uploading ? '<span class="spin"></span>' : icon('paperclip')}
      <span class="nm" title="${esc(u.name)}">${esc(u.name)}</span>
      <span class="mt">${meta}</span>
      <button type="button" class="rm" data-rm="${idx}" title="移除">×</button>
    </span>`;
  }).join('');
  bar.querySelectorAll('[data-rm]').forEach(btn=>{
    btn.onclick = ()=>{
      const i = parseInt(btn.dataset.rm, 10);
      if(!Number.isNaN(i)){ CHAT_STATE.uploads.splice(i, 1); renderUploadBar(); }
    };
  });
}

function readAsDataURL(file){
  return new Promise((resolve, reject)=>{
    const fr = new FileReader();
    fr.onload = () => resolve(String(fr.result || ''));
    fr.onerror = () => reject(new Error('读取本地文件失败'));
    fr.readAsDataURL(file);
  });
}

async function handleUploadFiles(fileList){
  const files = Array.from(fileList || []);
  if(!files.length) return;
  for(const file of files){
    if(file.size > 25 * 1024 * 1024){
      toast(`文件过大（超过 25MB）：${esc(file.name)}`);
      continue;
    }
    const slot = {name: file.name, uploading: true, file_id: '', chars: 0, kind: '', error: ''};
    CHAT_STATE.uploads.push(slot);
    renderUploadBar();
    try{
      const dataUrl = await readAsDataURL(file);
      const res = await postJSON('/api/chat/upload', {name: file.name, content_base64: dataUrl});
      slot.uploading = false;
      if(res && res.file_id){
        Object.assign(slot, res);
      }else{
        slot.error = (res && res.error) || '解析失败';
      }
    }catch(e){
      slot.uploading = false;
      slot.error = String(e.message || e);
    }
    renderUploadBar();
  }
}

/* ---- 官方活动/竞赛通知列表页存档弹窗 ---- */
async function openChannelsModal(){
  const box = document.createElement('div');
  box.className = 'att-modal';
  box.innerHTML = `<div class="att-box">
    <div class="att-hd"><b>华南农业大学官方活动 / 竞赛通知列表页存档</b>
      <span class="src" id="ch-stat">加载中…</span>
      <span class="lnk" data-x="1" style="margin-left:auto">关闭 ${icon('close')}</span></div>
    <div class="small">即使本地语料库为空，Agent 也会依据这份存档自动挑选对应官方列表页实时抓取最新通知与附件。</div>
    <div class="ch-filter">
      <input type="text" id="ch-q" placeholder="筛选学院、部门或关键词（如：教务、竞赛、外国语、生科院、保研）">
      <select id="ch-cat">
        <option value="">全部类别</option>
        <option value="competition">竞赛与创新创业</option>
        <option value="academic">教务与推免培养</option>
        <option value="student_affairs">学工、活动与奖助</option>
        <option value="research">学术讲座与科研/研究生</option>
        <option value="career">就业、招聘与实习</option>
        <option value="international">国际交流与留学</option>
        <option value="campus">校园综合服务</option>
      </select>
    </div>
    <div class="ch-list" id="ch-list"><div class="small">加载中…</div></div>
  </div>`;
  document.body.appendChild(box);
  box.onclick = e=>{ if(e.target === box) box.remove(); };
  box.querySelector('[data-x]').onclick = ()=> box.remove();

  let all = [];
  const render = ()=>{
    const q = (box.querySelector('#ch-q').value || '').trim().toLowerCase();
    const cat = box.querySelector('#ch-cat').value || '';
    const list = all.filter(c=>{
      if(cat && c.category !== cat) return false;
      if(!q) return true;
      const hay = `${c.unit} ${c.title} ${c.can_find} ${(c.keywords||[]).join(' ')} ${c.url}`.toLowerCase();
      return hay.includes(q);
    });
    box.querySelector('#ch-stat').textContent = `显示 ${list.length} / ${all.length} 个官方列表`;
    box.querySelector('#ch-list').innerHTML = list.length ? list.map(c=>`
      <div class="ch-item">
        <div class="hd">
          <span>${esc(c.unit)} · ${esc(c.title)}</span>
          <span class="chipm">${esc(c.category_label || c.category)}</span>
          ${c.volume ? `<span class="chipm">${esc(c.volume)}</span>` : ''}
          <button type="button" class="link-btn" style="margin-left:auto;font-size:12px"
                  data-ask-ch="${esc(c.unit + ' ' + c.title)}" data-ch-url="${esc(c.url)}">让 Agent 查这个列表</button>
        </div>
        <div class="desc">${esc(c.can_find)}</div>
        <a class="lk" href="${esc(c.url)}" target="_blank" rel="noopener">${esc(c.url)} ${icon('external')}</a>
      </div>`).join('') : '<div class="small">没有匹配的官方列表页。</div>';
    box.querySelectorAll('[data-ask-ch]').forEach(btn=>{
      btn.onclick = ()=>{
        const qEl = $('#q');
        if(qEl){
          qEl.value = `帮我实时抓取并整理「${btn.dataset.askCh}」（${btn.dataset.chUrl}）里最新有哪些值得关注的活动、竞赛或通知？`;
          qEl.dispatchEvent(new Event('input'));
          qEl.focus();
        }
        box.remove();
      };
    });
  };
  box.querySelector('#ch-q').addEventListener('input', render);
  box.querySelector('#ch-cat').addEventListener('change', render);
  try{
    const d = await getJSON('/api/channels?limit=200');
    all = d.channels || [];
    render();
  }catch(e){
    box.querySelector('#ch-list').innerHTML = `<div class="err-line" style="color:var(--err)">加载失败：${esc(String(e))}</div>`;
  }
}

/* ---- 纯检索（不花 token） ---- */
async function chatSearch(){
  const t = $('#q'); if(!t) return;
  const q = t.value.trim(); if(!q || CHAT_STATE.busy) return;
  chatUser(q); t.value=''; chatResize(); chatSync();
  SOURCES.reset(); SOURCES.kind = 'search'; chatSourcesRender();
  const a = chatAnswer();
  a.streaming = false; a.citesOn = false;
  if(a.wait) a.wait.innerHTML = '<span class="spin"></span> 检索中…';
  try{
    const d = await getJSON('/api/search?k=15&q='+encodeURIComponent(q));
    if(a.wait) a.wait.remove();
    if(!d.hits || !d.hits.length){
      const chs = d.channels || [];
      let html = d.total
        ? '本地语料库没有命中。试试更短的关键词（2-6 字），或直接发送让 Agent 实时联网检索。'
        : '本地语料库当前为空（0 篇）。直接按回车发送即可让 Agent 实时抓取华农官方列表页与公网！';
      if(chs.length){
        html += '<h3>推荐直接检索的华农官方列表页</h3>'
          + chs.map(c=>`<div class="hit"><div class="t">${esc(c.unit)} · ${esc(c.title)}</div>
              <div class="m">${esc(c.category_label||c.category)} · <a href="${esc(c.url)}" target="_blank" rel="noopener">${esc(c.url)}</a></div>
              <div class="s">${esc(c.can_find)}</div></div>`).join('');
      }
      a.body.innerHTML = html;
    }else{
      SOURCES.hits = d.hits.map((h, i)=>Object.assign({n:i+1}, h));
      a.body.innerHTML = `<h2>检索命中 ${d.hits.length} 条（库内 ${d.total} 篇）</h2>`
        + d.hits.map((h,i)=>`<div class="hit"><div class="t">${esc(h.title)}
            <span class="src-n">[${i+1}]</span></div>
            <div class="m">${esc(h.pub_date||'无日期')} · ${esc(h.college||h.site_name||'-')}
              · 链接见右侧「引用来源」栏</div>
            <div class="s">${esc(h.snippet)}</div></div>`).join('');
      chatSourcesRender();
    }
  }catch(e){
    if(a.wait) a.wait.remove();
    a.body.innerHTML = '<div class="err-line" style="color:var(--err)">检索失败：'+esc(String(e))+'</div>';
  }
  chatScrollDown();
}

function shortArgs(args){
  if(!args || typeof args !== 'object') return '';
  const bits = Object.entries(args).slice(0, 3).map(([k, v])=>{
    const s = typeof v === 'string' ? v : JSON.stringify(v);
    return `${k}=${s.length > 42 ? s.slice(0, 42) + '…' : s}`;
  });
  return bits.join(' · ');
}

/** 把后端结构化 trace 变成检索过程文案；展示顺序与措辞属于前端。 */
function traceText(step, data){
  const labels = {
    decompose: '① 意图分解', retrieve: '② 检索', retrieved: '   命中',
    gaps: '④ 缺口检测', evidence: '证据聚合',
    thinking: '思考规划', tool_call: '调用工具', tool_result: '工具结果',
    thought: '推理思路', fallback: '协议切换', attachments_loaded: '加载上传文档',
  };
  data = data || {};
  if(step === 'thinking'){
    return data.finalizing
      ? `第 ${data.step} 步：达到步数上限，正在汇总最终回答…`
      : `第 ${data.step}/${data.max_steps||''} 步：思考下一步动作…`;
  }
  if(step === 'tool_call'){
    const lb = data.label || data.name || '工具';
    const ag = shortArgs(data.args);
    return `→ 调用 ${lb}${ag ? '（' + ag + '）' : ''}`;
  }
  if(step === 'tool_result'){
    const lb = data.label || data.name || '工具';
    const ms = data.ms != null ? ` · ${data.ms}ms` : '';
    return `  ${data.ok === false ? '✗' : '✓'} ${lb}：${data.summary || '完成'}${ms}`;
  }
  if(step === 'thought') return `思路：${data.text || ''}`;
  if(step === 'fallback') return '端点不支持原生 tools，自动切换 ReAct JSON 循环';
  if(step === 'attachments_loaded') return `已加载 ${data.count || 0} 份上传文档（RAG 已索引 ${data.chunks_indexed || 0} 段）`;
  if(step === 'rag_ingest') return `RAG 父子块入库 +${data.added||0}（累计父块 ${data.parents_indexed||0} / 子块 ${data.chunks_indexed||0} · ${data.sources||0} 源）`;
  if(step === 'rag_rerank') return `RAG 权威×时效精排命中 ${data.hits||0} 段（总索引 ${data.chunks_indexed||0} 段）`;
  if(step === 'context_compact') return `短上下文自适应压缩（窗口 ${Math.round((data.context_window||0)/1024)}K，RAG 保留 ${data.chunks_indexed||0} 段可随时检索）`;
  if(step === 'grounding'){
    const ok = data.verified !== false ? '通过' : '需复核';
    const avg = data.avg_trust_score ? ` · 均分 ${data.avg_trust_score}` : '';
    const unv = (data.unverified_claims||[]).length ? ` · 待核对数值/日期 ${data.unverified_claims.length} 处` : '';
    return `RAG 核验${ok}：父子块 ${data.parents_indexed||0}/${data.chunks_indexed||0} · 有效引用 ${(data.valid_cited_ids||[]).length} 条${avg}${unv}`;
  }
  if(step === 'decompose'){
    const lines = [`${labels[step]}：${(data.subqueries||[]).length} 条子查询`];
    (data.subqueries||[]).forEach(x=>lines.push(`    [${x.scope}] ${x.query}`));
    return lines.join('\n');
  }
  if(step === 'retrieve')
    return `${labels[step]} 第 ${data.round} 轮：${(data.queries||[]).join('；')}`;
  if(step === 'retrieved')
    return `${labels[step]} 第 ${data.round} 轮 +${data.new}（累计 ${data.total}）`;
  if(step === 'gaps'){
    const missing = data.missing || [];
    return `${labels[step]}：` + (missing.length
      ? '补 ' + missing.map(x=>x.query).join('；') : '证据已足够');
  }
  if(step === 'evidence') return `${labels[step]}：${data.count} 条证据入账`;
  if(step === 'cards'){
    const st = data.stats || {};
    return `卡片：活动 ${st.activities||0} 张（命中名录 ${st.matched||0}）`
      + ` · 附件 ${st.files||0} 个 · 时间 ${st.times||0} 条`;
  }
  return step;
}

/** 渲染工具框内的实时 RAG 动画舞台 + 当前环节算法源码科普（随真实后端阶段切换）。 */
function updateRagStage(a, mode, title, desc, liveData){
  if(!a || !a.ragStage) return;
  a.ragStage.classList.remove('hide');
  a.ragStage.dataset.mode = mode;
  if(a.ragStageTitle) a.ragStageTitle.textContent = title || '';
  if(a.ragStageDesc) a.ragStageDesc.textContent = desc || '';
  const info = getLiveStageInfo(mode, liveData);
  if(a.ragCodeFile) a.ragCodeFile.textContent = `${info.stage.step} · ${info.stage.tab}（${info.stage.codeFile}）`;
  if(a.ragCodeNote) a.ragCodeNote.textContent = info.liveNote;
  if(a.ragCodePre) a.ragCodePre.innerHTML = info.codeHtml;
  /* 同步更新常驻的「RAG 工作原理现场科普」卡片到当前正在执行的环节 */
  setRagLabStage(
    info.stage.id,
    info.liveNote,
    `当前进度 · ${info.stage.step} ${info.stage.tab}`
  );
  if(!a.ragStageVis) return;
  const visuals = {
    retrieve: '<div class="rsv-scan"><span class="rsv-beam"></span><span class="rsv-tag t1">官网</span><span class="rsv-tag t2">FTS5</span><span class="rsv-tag t3">附件</span></div>',
    chunk: '<div class="rsv-chunk"><span class="rsv-blk b1"></span><span class="rsv-blk b2"></span><span class="rsv-blk b3"></span><span class="rsv-db">父/子</span></div>',
    rank: '<div class="rsv-rank"><span class="rsv-bar r1"></span><span class="rsv-bar r2"></span><span class="rsv-bar r3"></span></div>',
    compact: '<div class="rsv-compact"><span class="rsv-cfull"></span><span class="rsv-carr">→</span><span class="rsv-cmini">4K</span></div>',
    verify_ok: '<div class="rsv-verify ok"><span class="rsv-shield">✓</span><span class="rsv-laser"></span></div>',
    verify_warn: '<div class="rsv-verify warn"><span class="rsv-shield">!</span><span class="rsv-laser"></span></div>',
  };
  if(a._ragVisMode !== mode){
    a._ragVisMode = mode;
    a.ragStageVis.innerHTML = visuals[mode] || '';
  }
}

/** 更新工具框顶部的 4 阶段 RAG 流水线动画状态。 */
function setRagStage(a, stage, state, statText){
  if(!a || !a.ragRail) return;
  const order = ['retrieve', 'chunk', 'rank', 'verify'];
  const idx = order.indexOf(stage);
  if(idx >= 0){
    a.ragState[stage] = state;
    // 推进前置阶段自动置为完成态
    for(let i = 0; i < idx; i++){
      if(!a.ragState[order[i]] || a.ragState[order[i]] === 'active'){
        a.ragState[order[i]] = 'done';
      }
    }
  }
  order.forEach((st, i)=>{
    const el = a.ragRail.querySelector(`.rr-step[data-stage="${st}"]`);
    if(!el) return;
    const v = a.ragState[st] || '';
    el.classList.toggle('active', v === 'active');
    el.classList.toggle('done', v === 'done');
    el.classList.toggle('warn', v === 'warn');
    if(i > 0){
      const ln = a.ragRail.querySelector(`.rr-line[data-line="${i}"]`);
      if(ln){
        ln.classList.toggle('flowing', v === 'active');
        ln.classList.toggle('lit', v === 'done' || v === 'warn');
      }
    }
  });
  if(statText && a.ragStat){
    a.ragStat.textContent = statText;
    a.ragStat.classList.remove('bump');
    void a.ragStat.offsetWidth;
    a.ragStat.classList.add('bump');
  }
}

/** 实时将思考增量流式写入工具调用框（默认折叠，点击可随时展开看思考流）。 */
function appendThoughtDelta(a, step, piece, done){
  if(!a || !a.stepsBox || !a.stepsList) return;
  const key = String(step || 1);
  let rec = a.thoughtNodes[key];
  if(!rec){
    if(!piece) return;
    a.stepsBox.classList.remove('hide');
    const det = document.createElement('details');
    det.className = 'astep-think streaming';
    /* 默认折叠：不设 open 属性，用户想看时点一下即可展开看实时流 */
    det.innerHTML = `<summary>`
      + `<span class="tk-dot"></span>`
      + `<span class="tk-lb">思考中（第 ${esc(key)} 步）</span>`
      + `<span class="tk-prev"></span>`
      + `<span class="tk-len">0 字</span>`
      + `</summary>`
      + `<div class="tk-body"><span class="tk-txt"></span><span class="tk-cur"></span></div>`;
    a.stepsList.appendChild(det);
    rec = {
      el: det,
      lb: det.querySelector('.tk-lb'),
      prev: det.querySelector('.tk-prev'),
      len: det.querySelector('.tk-len'),
      txt: det.querySelector('.tk-txt'),
      body: det.querySelector('.tk-body'),
      text: '',
      shown: 0,
      timer: 0,
      step: key,
      done: false,
    };
    a.thoughtNodes[key] = rec;
    chatScrollDown();
  }
  const paintThought = ()=>{
    const cur = rec.text.slice(0, rec.shown);
    if(rec.txt) rec.txt.textContent = cur;
    if(rec.len) rec.len.textContent = `${cur.length} 字`;
    if(rec.prev){
      const flat = cur.replace(/\s+/g, ' ').trim();
      rec.prev.textContent = flat.length > 36 ? '…' + flat.slice(-36) : flat;
    }
    if(rec.el.open && rec.body) rec.body.scrollTop = rec.body.scrollHeight;
  };
  const drainThought = ()=>{
    rec.timer = 0;
    const left = rec.text.length - rec.shown;
    if(left > 0){
      const chunk = left <= 10 ? left : Math.max(6, Math.ceil(left / 6));
      rec.shown = Math.min(rec.text.length, rec.shown + chunk);
      paintThought();
      if(rec.shown < rec.text.length){
        rec.timer = setTimeout(drainThought, 24);
        return;
      }
    }
    if(rec.done){
      rec.el.classList.remove('streaming');
      rec.el.classList.add('done');
      if(rec.lb) rec.lb.textContent = `思考过程（第 ${rec.step} 步）`;
    }
  };
  if(piece){
    rec.text += piece;
    if(!rec.timer) rec.timer = setTimeout(drainThought, 16);
  }
  if(done && !rec.done){
    rec.done = true;
    if(!rec.timer) drainThought();
  }
}

function closeActiveThoughts(a){
  if(!a || !a.thoughtNodes) return;
  Object.values(a.thoughtNodes).forEach(rec=>{
    if(!rec.done) appendThoughtDelta(a, rec.step, '', true);
  });
}

function syncVerifyStage(a, grounding, citations){
  if(!a || !a.ragRail) return;
  const g = (grounding && typeof grounding === 'object') ? grounding : null;
  const ok = g ? (g.verified !== false) : true;
  const chunks = g ? (g.chunks_indexed || 0) : (a.ragStats ? a.ragStats.chunks : 0);
  const parents = g ? (g.parents_indexed || 0) : (a.ragStats ? a.ragStats.parents : 0);
  const cCount = g && Array.isArray(g.valid_cited_ids) ? g.valid_cited_ids.length : (Array.isArray(citations) ? citations.length : 0);
  const stat = chunks
    ? `核验${ok ? '通过' : '待复核'} · ${parents}/${chunks}块`
    : (cCount ? `核验${ok ? '通过' : '待复核'} · ${cCount}源` : '核验完成');
  setRagStage(a, 'verify', ok ? 'done' : 'warn', stat);
  const unv = (g && Array.isArray(g.unverified_claims)) ? g.unverified_claims.length : 0;
  updateRagStage(
    a,
    ok ? 'verify_ok' : 'verify_warn',
    ok ? '声明级核验通过 · 数据已落库对齐' : `声明级核验提醒 · 发现 ${unv} 处数值/日期待复核`,
    chunks
      ? `会话 RAG 共索引 ${parents} 父块 / ${chunks} 子块，已与 ${cCount} 条权威来源交叉核验`
      : `已完成 ${cCount} 条引用来源校验，点击正文 [n] 可定位右侧原文`,
    {unverified: unv, chunks, parents}
  );
}

/** 在回答气泡顶部实时更新可视化 Agent 步骤面板与 RAG 管线动效。 */
function updateAgentSteps(a, step, data){
  if(!a || !a.stepsBox || !a.stepsList) return;
  data = data || {};
  if(step === 'thinking'){
    a.stepsBox.classList.remove('hide');
    if(a.wait) a.wait.innerHTML = `<span class="spin"></span> 第 ${data.step} 步：${data.finalizing ? '汇总最终回答并核验引用…' : 'Agent 正在思考并调用工具…'}`;
    if(a.stepsTitle) a.stepsTitle.textContent = data.finalizing
      ? 'Agent 正在基于 RAG 原文生成最终回答…'
      : `Agent 推理中（第 ${data.step}/${data.max_steps||''} 步）`;
    if(data.finalizing){
      setRagStage(a, 'verify', 'active', '校验引用中…');
      updateRagStage(a, 'rank', '正在汇总高权威原文片段', '按相关性 × 权威/时效精排并准备声明级校验');
    }
    return;
  }
  if(step === 'tool_call'){
    closeActiveThoughts(a);
    a.stepsBox.classList.remove('hide');
    a.stepCount++;
    if(a.stepsCount) a.stepsCount.textContent = `${a.stepCount} 次工具调用`;
    if(data.name === 'rag_search'){
      setRagStage(a, 'rank', 'active');
      updateRagStage(a, 'tokenize', 'RAG 2-gram 分词与校园同义词扩展', `正在从会话父子块知识库精查「${String((data.args||{}).query||'').slice(0,22)}」`, {query: (data.args||{}).query || ''});
    }else if(['web_search','fetch_webpage','browse_official_list','fetch_and_parse_document','search_corpus','read_article','read_attachment','list_official_channels'].includes(data.name)){
      if(!a.ragState.retrieve || a.ragState.retrieve === 'active'){
        setRagStage(a, 'retrieve', 'active');
        updateRagStage(a, 'retrieve', '正在实时检索官方与全网权威来源', `调用 ${data.label || data.name} 采集一手通知与附件原文`, {tool: data.label || data.name});
      }
    }
    const row = document.createElement('div');
    row.className = 'astep';
    row.innerHTML = `<span class="st-ic"><span class="spin"></span></span>
      <div class="st-bd">
        <div><span class="st-lb">${esc(data.label || data.name)}</span>
          <span class="st-arg">${esc(shortArgs(data.args))}</span></div>
        <div class="st-res">执行中…</div>
      </div>`;
    a.stepsList.appendChild(row);
    a.stepNodes[data.id || String(a.stepCount)] = row;
    chatScrollDown();
    return;
  }
  if(step === 'tool_result'){
    const row = a.stepNodes[data.id];
    if(row){
      const ok = data.ok !== false;
      row.classList.toggle('fail', !ok);
      const ic = row.querySelector('.st-ic');
      if(ic) ic.innerHTML = ok ? icon('checkCircle', {cls:'ic-ok'}) : icon('xCircle', {cls:'ic-err'});
      const rs = row.querySelector('.st-res');
      if(rs) rs.textContent = `${data.summary || (ok ? '完成' : '失败')}${data.ms != null ? ' · ' + data.ms + 'ms' : ''}`;
    }
    if(data.name === 'web_search' && data.ok !== false){
      setRagStage(a, 'rank', 'done');
      updateRagStage(a, 'rank', '全网结果已按权威×时效重排', 'S/A 级官方最新来源已置顶，低权威/过期信息自动降权');
    }
    return;
  }
  if(step === 'rag_ingest'){
    a.stepsBox.classList.remove('hide');
    a.ragStats.parents = data.parents_indexed || 0;
    a.ragStats.chunks = data.chunks_indexed || 0;
    a.ragStats.sources = data.sources || 0;
    SOURCES.ragLive = {parents: a.ragStats.parents, chunks: a.ragStats.chunks, sources: a.ragStats.sources};
    chatSourcesRender();
    setRagStage(a, 'chunk', 'done', `父子块 ${a.ragStats.parents}/${a.ragStats.chunks}`);
    updateRagStage(a, 'chunk', 'Parent-Child 父子块切分入库', `已切分 ${a.ragStats.parents} 个完整父块 / ${a.ragStats.chunks} 个精细子块（来自 ${a.ragStats.sources} 份来源）`, {parents: a.ragStats.parents, chunks: a.ragStats.chunks, sources: a.ragStats.sources});
    return;
  }
  if(step === 'rag_rerank'){
    a.stepsBox.classList.remove('hide');
    a.ragStats.hits = data.hits || 0;
    const hydTxt = data.hydrated ? `（本地懒加载补入 +${data.hydrated} 段）` : '';
    setRagStage(a, 'rank', 'done', `精排命中 ${data.hits||0} 段`);
    updateRagStage(a, 'rank', '权威×时效融合精排完成', `同义词扩展 + BM25 命中 ${data.hits||0} 段高相关原文${hydTxt}`, {hydrated: data.hydrated || 0, query: data.query || ''});
    return;
  }
  if(step === 'context_compact'){
    a.stepsBox.classList.remove('hide');
    setRagStage(a, 'rank', a.ragState.rank || 'done', `短窗口 ${Math.round((data.context_window||0)/1024)}K · RAG ${data.chunks_indexed||0} 段`);
    updateRagStage(a, 'compact', '短上下文自适应压缩已触发', `旧轮长文本已折叠省 Token，完整原文仍保存在会话 RAG（${data.chunks_indexed||0} 段）`, {context_window: data.context_window || 0, chunks: data.chunks_indexed || 0});
    const row = document.createElement('div');
    row.className = 'astep rag-compact-note';
    row.innerHTML = `<span class="st-ic">${icon('bulb', {cls:'ic-acc'})}</span>
      <div class="st-bd"><div class="st-res">短上下文自适应：旧工具长文已压缩归档，完整原文留在 RAG（${esc(data.chunks_indexed||0)} 段）可随时检索</div></div>`;
    a.stepsList.appendChild(row);
    chatScrollDown();
    return;
  }
  if(step === 'grounding'){
    a.stepsBox.classList.remove('hide');
    syncVerifyStage(a, data, null);
    return;
  }
  if(step === 'thought' && data.text){
    const k = String(data.step || (a.stepCount + 1));
    if(!a.thoughtNodes[k]){
      appendThoughtDelta(a, k, data.text, true);
    }
  }
}

function finishAgentSteps(a, stepsUsed){
  closeActiveThoughts(a);
  if(!a || !a.stepsBox) return;
  if(a.stepsSpin) a.stepsSpin.remove();
  const hasThoughts = a.thoughtNodes && Object.keys(a.thoughtNodes).length > 0;
  if(a.stepsTitle){
    a.stepsTitle.textContent = a.stepCount
      ? `Agent 已完成（${stepsUsed || a.stepCount} 步 · 调用 ${a.stepCount} 次工具）`
      : (hasThoughts ? 'Agent 思考并完成回答' : 'Agent 直接回答');
  }
  if(!a.stepCount && !hasThoughts && a.stepsList && !a.stepsList.children.length){
    a.stepsBox.classList.add('hide');
  }else{
    a.stepsBox.open = false; // 回答落地后自动收起步骤面板，保持正文清爽
  }
}

/** 增量解析 POST /api/chat 的 text/event-stream 响应流。 */
async function readPostSSE(resp, onEvent){
  const reader = resp.body.getReader();
  const decoder = new TextDecoder('utf-8');
  let buf = '';
  let evName = 'message';
  let dataLines = [];

  const flush = ()=>{
    if(!dataLines.length) return;
    const raw = dataLines.join('\n');
    const name = evName || 'message';
    evName = 'message';
    dataLines = [];
    let obj = {};
    try{ obj = JSON.parse(raw); }catch(e){ obj = {raw}; }
    onEvent(name, obj);
  };

  while(true){
    const { value, done } = await reader.read();
    if(done) break;
    buf += decoder.decode(value, {stream: true});
    let idx;
    while((idx = buf.indexOf('\n')) >= 0){
      let line = buf.slice(0, idx);
      buf = buf.slice(idx + 1);
      if(line.endsWith('\r')) line = line.slice(0, -1);
      if(line === ''){
        flush();
      }else if(line.startsWith('event:')){
        evName = line.slice(6).trim();
      }else if(line.startsWith('data:')){
        dataLines.push(line.slice(5).trim());
      }
    }
  }
  flush();
}

function stopCurrentRun(){
  if(!CHAT_STATE.busy) return;
  if(CHAT_STATE.runId){
    postJSON('/api/chat/cancel', {run_id: CHAT_STATE.runId}).catch(()=>{});
  }
  if(CHAT_STATE.controller){
    try{ CHAT_STATE.controller.abort(); }catch(e){}
  }
}

function resetConversation(){
  if(CHAT_STATE.busy) stopCurrentRun();
  CHAT_STATE.messages = [];
  CHAT_STATE.uploads = [];
  const box = $('#msgs');
  if(box) box.innerHTML = '';
  renderUploadBar();
  SOURCES.reset();
  chatSourcesRender();
  resetRagLab();
  chatSync();
  const t = $('#q');
  if(t) t.focus();
}

async function chatAsk(){
  if(CHAT_STATE.busy){
    stopCurrentRun();
    return;
  }
  const t = $('#q'); if(!t) return;
  const q = t.value.trim();
  const readyUploads = CHAT_STATE.uploads.filter(u => u.file_id && !u.uploading);
  if(CHAT_STATE.uploads.some(u => u.uploading)){
    toast('还有文档正在解析中，请稍候…');
    return;
  }
  if(!q && !readyUploads.length) return;

  const userText = q || '请解析并总结我上传的文档核心内容。';
  const maxSteps = parseInt(($('#steps')||{}).value || '8', 10) || 8;
  const dry = !!($('#dry') && $('#dry').checked);
  const useCalc = !!($('#use-calc') && $('#use-calc').checked);
  const fileIds = readyUploads.map(u => u.file_id);
  const runId = 'r_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 7);

  chatBusy(true);
  chatUser(userText, readyUploads);
  CHAT_STATE.messages.push({role: 'user', content: userText});
  CHAT_STATE.uploads = [];
  renderUploadBar();
  t.value=''; chatResize(); chatSync();
  SOURCES.reset(); SOURCES.busy = true; chatSourcesRender();

  const a = chatAnswer();
  a.text = ''; a.streaming = true; a.citesOn = false; a._t0 = Date.now();
  if(a.wait) a.wait.innerHTML = '<span class="spin"></span> ' +
    (dry ? '仅检索验证（不调用模型）…' : 'Agent 正在分析问题并规划检索工具…');
  chatLog(a, (dry ? '[仅检索验证] ' : '[Agent] ') + '开始：' + userText);

  const ctrl = new AbortController();
  CHAT_STATE.controller = ctrl;
  CHAT_STATE.runId = runId;

  const payload = {
    messages: CHAT_STATE.messages,
    question: userText,
    max_steps: maxSteps,
    file_ids: fileIds,
    calc_context: useCalc ? getCalcSnapshot() : {},
    dry: dry,
    run_id: runId,
  };

  try{
    const resp = await fetch('/api/chat', {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'Accept': 'text/event-stream'},
      body: JSON.stringify(payload),
      signal: ctrl.signal,
    });
    if(!resp.ok || !resp.body){
      throw new Error(`HTTP ${resp.status}`);
    }
    await readPostSSE(resp, (ev, d)=>{
      if(ev === 'meta' && d.run_id){
        CHAT_STATE.runId = d.run_id;
      }else if(ev === 'thought_delta'){
        appendThoughtDelta(a, d.step, d.text || '', !!d.done);
      }else if(ev === 'trace'){
        if(d.step === 'tool_call' && a.text){
          /* 若模型在调工具前输出了简短过渡语，收进思考区并清空正文缓冲区，只留最终答案 */
          appendThoughtDelta(a, d.data && d.data.step, a.text, true);
          a.text = '';
          if(a.body) a.body.innerHTML = '';
        }
        chatLog(a, traceText(d.step, d.data));
        updateAgentSteps(a, d.step, d.data);
      }else if(ev === 'cards'){
        a.cardData = d;
        renderCards(a, d);
      }else if(ev === 'answer_delta'){
        if(!d.text) return;
        closeActiveThoughts(a);
        if(a.wait) a.wait.remove();
        if(!a._firstAt) a._firstAt = Date.now() - a._t0;
        a.streaming = true; a.text += d.text;
        chatSourcesRender();
        STREAM.schedule(a);
      }else if(ev === 'answer_end'){
        a.streaming = false;
        STREAM.schedule(a);
      }else if(ev === 'answer'){
        SOURCES.busy = false;
        if(a.wait) a.wait.remove();
        const hadDelta = (a.shownLen || 0) > 0;
        if(d.text) a.text = d.text;
        if(d.dry){
          a.text = `### 仅检索验证（未调用 LLM）\n\n`
            + `共检索到 **${d.evidence_count || 0}** 条证据，链接在「引用来源」栏；`
            + `正文只保留 [n] 标号。`;
        }
        if(Array.isArray(d.citations)){
          if(d.citations.length) SOURCES.setList(d.citations);
        }else if(typeof d.citations === 'string' && d.citations){
          SOURCES.setText(d.citations);
        }
        if(d.grounding && typeof d.grounding === 'object'){
          SOURCES.grounding = d.grounding;
        }
        /* 确保第 4 步「核验落库」在回答落地时必定点亮（含降级/直接回答场景） */
        if(!a.ragState.verify || a.ragState.verify === 'active'){
          syncVerifyStage(a, d.grounding, d.citations);
        }
        a.citesOn = true;
        finishAgentSteps(a, d.steps);
        const codeText = answerErrorText(d.code);
        a.streaming = false;
        if(codeText || d.error || d.dry){
          STREAM.flush(a);
          a.body.innerHTML = (a.text ? mdChat(a.text, {streaming:false}) : '')
            + (codeText ? `<div class="err-line" style="color:var(--err)">${esc(codeText)}</div>` : '')
            + (d.error ? `<div class="err-line" style="color:var(--err)">生成异常：${esc(d.error)}</div>` : '');
          chatBindCites(a.ans, a.body);
        }else if(a.text){
          /* 若尚未吐完（或上游非流式一次性返回），继续平滑吐字直至收尾并绑定正式 [n] 引用 */
          if(!hadDelta) a.shownLen = 0;
          if(a.shownLen >= a.text.length){
            STREAM.flush(a);
          }else{
            STREAM.schedule(a);
          }
        }
        if(a.text && !d.error && !d.code){
          CHAT_STATE.messages.push({role: 'assistant', content: a.text});
        }
        a.firstMs = a._firstAt || 0;
        if(d.usage){
          chatLog(a, d.usage);
          SOURCES.usage = d.usage;
        }
        if(d.text) chatLog(a, '正文 ' + d.text.length + ' 字符'
          + (a.firstMs ? ' · 首字 ' + a.firstMs + ' ms（流式）' : '（非流式）'));
        chatSourcesRender();
        if(a.cardData) renderCards(a, a.cardData);
        SOURCES.lastAnswer = {html: (SBOX() ? SBOX().innerHTML : ''),
                              refs: Object.keys(SOURCES.refs).length,
                              stripped: SOURCES.stripped, firstMs: a.firstMs,
                              text: a.text || ''};
      }
    });
  }catch(e){
    if(a.wait) a.wait.remove();
    a.streaming = false;
    finishAgentSteps(a, a.stepCount);
    if(e && e.name === 'AbortError'){
      chatLog(a, '已停止当前运行');
      if(!a.text) a.body.innerHTML = '<div class="small">已停止本次生成。</div>';
    }else{
      chatLog(a, '连接中断：' + String(e));
      a.body.innerHTML += `<div class="err-line" style="color:var(--err)">请求中断：${esc(String(e))}</div>`;
    }
  }finally{
    SOURCES.busy = false;
    CHAT_STATE.controller = null;
    CHAT_STATE.runId = '';
    chatBusy(false);
    chatPills();
  }
}

function chatBind(){
  const t = $('#q');
  if(t){
    t.addEventListener('input', chatResize);
    t.addEventListener('keydown', e=>{
      if(e.key === 'Enter' && !e.shiftKey){ e.preventDefault(); chatAsk(); }
    });
    t.focus();
    chatResize();
  }
  const go = $('#go'); if(go) go.onclick = chatAsk;
  const find = $('#find'); if(find) find.onclick = chatSearch;
  const nc = $('#new-chat'); if(nc) nc.onclick = resetConversation;
  const chBtn = $('#channels-btn'); if(chBtn) chBtn.onclick = openChannelsModal;
  const animChk = $('#toggle-anim');
  if(animChk){
    let animOn = true;
    try{
      const saved = localStorage.getItem('scau-anim');
      if(saved === '0') animOn = false;
    }catch(e){}
    animChk.checked = animOn;
    document.body.classList.toggle('no-anim', !animOn);
    animChk.addEventListener('change', ()=>{
      const on = !!animChk.checked;
      document.body.classList.toggle('no-anim', !on);
      try{ localStorage.setItem('scau-anim', on ? '1' : '0'); }catch(e){}
    });
  }
  mountRagLab($('#rag-lab'));

  const upBtn = $('#upload-btn');
  const upInput = $('#upload-input');
  if(upBtn && upInput){
    upBtn.onclick = ()=> upInput.click();
    upInput.onchange = ()=>{ handleUploadFiles(upInput.files); upInput.value = ''; };
  }
  const cbox = $('#cbox');
  if(cbox){
    cbox.addEventListener('dragover', e=>{ e.preventDefault(); cbox.classList.add('dragover'); });
    cbox.addEventListener('dragleave', ()=> cbox.classList.remove('dragover'));
    cbox.addEventListener('drop', e=>{
      e.preventDefault();
      cbox.classList.remove('dragover');
      if(e.dataTransfer && e.dataTransfer.files) handleUploadFiles(e.dataTransfer.files);
    });
  }

  const st = $('#sources-toggle');
  if(st) st.onclick = ()=> chatSourcesToggle();
  chatSourcesToggle(sourcesOpenPref());
  chatSourcesRender();
  chatSync();
  chatPills();
}

/* 设置保存后只发事件，对话页自己刷新状态，不反向依赖设置模块。 */
on('status:refresh', chatPills);

export { chatBind, chatSync, chatResize, chatPills, mdChat, renderCards };
