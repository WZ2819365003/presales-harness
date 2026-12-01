const content = document.querySelector('#content');
const nav = document.querySelector('#project-list');
const stages = [
  ['建档与大纲','整理项目交底'],
  ['确认大纲','确认撰写范围'],
  ['撰写与双审','正文、门禁与返修'],
  ['Word 出件','装配、回扫和发布'],
];
const states = {outline_running:'生成大纲',approval:'待确认大纲',draft_running:'撰写与审查',materials_running:'多章生成',ready:'已发布',error:'需要处理'};
let providers = {};
let current = '';
let lastRender = '';
let pending = false;
const el = (tag, text, cls) => {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (cls) node.className = cls;
  return node;
};

async function api(url, payload) {
  const response = await fetch(url, payload ? {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)} : {});
  const body = await response.json();
  if (!response.ok) throw Error(body.error || '请求失败。');
  return body;
}
function displayError(where, error) {
  where.hidden = false;
  where.textContent = error.message;
}
async function listProjects() {
  const jobs = await api('/api/projects');
  nav.replaceChildren();
  for (const job of jobs) {
    const item = el('button', '', 'navitem');
    item.type = 'button';
    item.setAttribute('aria-current', String(current === job.id));
    item.append(el('b', job.name), el('span', states[job.status]));
    item.onclick = () => selectProject(job.id);
    nav.append(item);
  }
  if (!jobs.length) nav.append(el('span','暂无项目','empty'));
}
function steps(job) {
  let stage = {outline_running:0,approval:1,draft_running:2,materials_running:2,ready:4}[job?.status] ?? -1;
  let labels = stages.map(([label]) => label);
  if (job?.workflow === 'materials') {
    labels = ['建档取材','写作与配图','章节验收','Word 出件'];
    if (job.status === 'materials_running') {
      const events = new Set(job.events.map(e => e.label));
      stage = events.has('发布') ? 3 : events.has('Hook') ? 2 : events.has('写作') ? 1 : 0;
    }
  }
  if (job?.status === 'draft_running' && job.events.some(e => e.label === '出件')) stage = 3;
  if (job?.status === 'error') stage = job.retry_phase === 'outline' ? 0 : 2;
  document.querySelector('#steps').replaceChildren(...labels.map((label, i) => {
    const li = el('li','',i < stage ? 'done' : i === stage ? 'current' : '');
    li.append(el('strong', i < stage ? '✓' : String(i+1)), el('span',label));
    return li;
  }));
}
function showCreate() {
  current = '';
  lastRender = '';
  history.replaceState(null,'',location.pathname);
  content.replaceChildren(document.querySelector('#create-view').content.cloneNode(true));
  steps();
  const form = document.querySelector('#create-form');
  for (const target of [form.writer,form.reviewer]) {
    for (const [name,model] of Object.entries(providers)) {
      const option = new Option(model.label + (model.ready ? '' : '（待配置）'),name);
      option.disabled = !model.ready;
      target.add(option);
    }
  }
  form.writer.value = providers.doubao?.ready ? 'doubao' : 'deepseek';
  form.reviewer.value = providers.deepseek?.ready ? 'deepseek' : 'doubao';
  document.querySelector('#example').onclick = () => {
    form.name.value = '示范园区空调台账核对方案';
    form.customer.value = '示范园区运维中心（虚构）';
    form.chapter.value = '实施安排';
    form.brief.value = '本交底数据全部虚构。示范园区拟核对空调设备台账，已有一号楼设备编号及安装位置清册，二号楼清册待物业提供。物业负责协调现场进入，入场时间待双方确认。现场采用只读核对，不调整空调设备运行参数。先检查现有台账，按设备编号、安装位置和运行状态登记差异。对无法核对的设备保留开口项，不按同类设备推定。现场记录由物业与实施人员共同复核，最终交付设备清单、差异登记表和待确认事项清单。';
  };
  form.onsubmit = async event => {
    event.preventDefault();
    const button = form.querySelector('[type=submit]');
    const message = form.querySelector('.formerror');
    button.disabled = true;
    message.hidden = true;
    try {
      const job = await api('/api/projects',Object.fromEntries(new FormData(form)));
      await selectProject(job.id);
    } catch (error) { displayError(message,error); }
    finally { button.disabled = false; }
  };
  for (const tab of document.querySelectorAll('.modes button')) {
    tab.onclick = () => tab.dataset.mode === 'materials' ? showMaterials() : showCreate();
  }
  listProjects().catch(console.error);
}
let lengthScale = null;
const wan = n => (n / 10000).toFixed(n % 10000 ? 1 : 0) + ' 万';
async function showMaterials() {
  showCreate();
  for (const tab of document.querySelectorAll('.modes button')) tab.setAttribute('aria-selected', String(tab.dataset.mode === 'materials'));
  content.querySelector('#create-form').replaceWith(document.querySelector('#materials-view').content.cloneNode(true));
  content.querySelector('.heading p').textContent = '四章售前决策方案：规划分工与篇幅后分章写作，豆包配图，测算由锁定引擎回填，发布 Word。';
  const form = document.querySelector('#materials-form');
  for (const [name,model] of Object.entries(providers)) {
    const option = new Option(model.label + (model.ready ? '' : '（待配置）'),name);
    option.disabled = !model.ready;
    form.writer.add(option);
  }
  form.writer.value = providers.doubao?.ready ? 'doubao' : 'deepseek';
  lengthScale = lengthScale || await api('/api/length-scale');
  const {fixed,unit,tiers,beyond} = lengthScale;
  const range = form.length;
  const start = Math.max(0, tiers.findIndex(t => t.目标 === lengthScale.default));
  Object.assign(range, {min: 0, max: tiers.length - 1, step: 1, value: start});
  range.removeAttribute('name');
  const ticks = document.querySelector('#length-ticks');
  ticks.replaceChildren(...tiers.map((t, i) => {
    const pos = i / (tiers.length - 1) * 100;
    const tick = el('span','', 'tick' + (i === 0 ? ' edge-l' : i === tiers.length - 1 ? ' edge-r' : ''));
    tick.style.left = pos + '%';
    tick.append(el('b', t.档), el('span', wan(t.目标)));
    return tick;
  }));
  const update = () => {
    const tier = tiers[Number(range.value)];
    const narrative = tier.目标 - fixed;
    const perSection = Math.max(1, Math.round(narrative / 6 / unit));
    document.querySelector('#length-value').textContent = `${tier.档} · 约 ${tier.目标.toLocaleString()} 字`;
    const ref = tier.参照.length ? `参照成果库：${tier.参照.join('、')}。` :
      tier.档 === '满额' ? `四章模板的上限。${beyond.length ? '更长的归档方案（' + beyond.join('、') + '）超出四章规模。' : ''}` : '介于相邻两档之间。';
    document.querySelector('#length-hint').textContent = ref +
      `测算章与引擎回填约 ${fixed.toLocaleString()} 字固定，其余分给六个叙述小节；按归档方案叶子节中位约 ${unit} 字一个单元，` +
      `每节约 ${perSection} 个三级单元，由规划代理按轻重分配。` +
      `图下限 ${tier.图下限} 张（含技术图与测算图 ${lengthScale.fixed_figures} 张，取归档方案图密度中位 ${lengthScale.figure_density} 张/千字的一半），不足时逐节反馈补图。`;
  };
  range.oninput = update;
  update();
  document.querySelector('#materials-example').onclick = async () => {
    const sample = await api('/api/example/materials?name=' + (form.dataset.sample = form.dataset.sample === 'cold-chain' ? 'biopharma' : 'cold-chain'));
    form.name.value = sample.name;
    form.customer.value = sample.customer;
    form.brief.value = sample.brief;
    form.extra.value = JSON.stringify({financial:sample.financial, resources:sample.resources, images:sample.images}, null, 2);
    form.querySelector('.advanced').open = true;
  };
  form.onsubmit = async event => {
    event.preventDefault();
    const button = form.querySelector('[type=submit]');
    const message = form.querySelector('.formerror');
    button.disabled = true;
    message.hidden = true;
    try {
      let extra;
      try { extra = JSON.parse(form.extra.value || '{}'); }
      catch { throw Error('测算参数、资源与图位须为有效 JSON。'); }
      const job = await api('/api/projects', {...extra, workflow:'materials', name:form.name.value, customer:form.customer.value,
        brief:form.brief.value, writer:form.writer.value, length:tiers[Number(range.value)].目标,
        figure_mode:form.figure_mode.value});
      await selectProject(job.id);
    } catch (error) { displayError(message,error); }
    finally { button.disabled = false; }
  };
}
function section(title) {
  const node = el('section','','section');
  if (title) node.append(el('h2',title));
  return node;
}
function reportPreview(markdown) {
  const report = el('article','','preview');
  const lines = markdown.trim().split(/\r?\n/);
  let paragraph = [];
  const flush = () => {
    if (paragraph.length) report.append(el('p',paragraph.join(' ')));
    paragraph = [];
  };
  const cells = line => line.trim().replace(/^\||\|$/g,'').split('|').map(value => value.trim());
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i].trim();
    if (!line) { flush(); continue; }
    if (line.startsWith('## ')) {
      flush();
      report.append(el('h3',line.slice(3)));
    } else if (line.startsWith('[TABLE:')) {
      let start = i + 1;
      while (start < lines.length && !lines[start].trim()) start++;
      if (!lines[start]?.trim().startsWith('|')) { paragraph.push(line); continue; }
      flush();
      i = start - 1;
      const region = el('div','','table-scroll');
      const table = el('table');
      table.append(el('caption',line.slice(7,-1).trim()));
      const headers = el('thead');
      const head = el('tr');
      cells(lines[++i]).forEach(text => {
        const cell = el('th',text);
        cell.scope = 'col';
        head.append(cell);
      });
      headers.append(head);
      const body = el('tbody');
      while (lines[i+1]?.trim().startsWith('|')) {
        const row = cells(lines[++i]);
        if (row.every(text => /^:?-+:?$/.test(text))) continue;
        const tr = el('tr');
        row.forEach(text => tr.append(el('td',text)));
        body.append(tr);
      }
      table.append(headers,body);
      region.append(table);
      report.append(region);
    } else {
      paragraph.push(line);
    }
  }
  flush();
  return report;
}
function addApproval(job) {
  const node = section('确认大纲');
  const form = el('form','','editor');
  form.className = '';
  const title = el('input');
  title.value = job.outline.title;
  title.required = true;
  title.maxLength = 42;
  const scope = el('textarea');
  scope.value = job.outline.scope;
  scope.rows = 4;
  scope.required = true;
  scope.maxLength = 500;
  const lede = el('label','小节标题');
  lede.append(title);
  const range = el('label','撰写范围');
  range.append(scope);
  const button = el('button','确认并开始撰写 ↗','primary');
  const error = el('p','','formerror');
  error.hidden = true;
  error.setAttribute('role','alert');
  form.append(lede,range,button,error);
  form.onsubmit = event => {
    event.preventDefault();
    change(job.id,'approve',{title:title.value,scope:scope.value},button,error);
  };
  node.append(form);
  return node;
}
async function change(id, operation, payload, button, error) {
  button.disabled = true;
  error.hidden = true;
  try {
    render(await api('/api/projects/'+id+'/'+operation,payload));
    listProjects().catch(console.error);
  } catch (caught) { displayError(error,caught); }
  finally { button.disabled = false; }
}
function render(job) {
  if (current !== job.id) return;
  const stamp = JSON.stringify([job.id,job.status,job.events.length,job.error]);
  if (stamp === lastRender) return;
  lastRender = stamp;
  steps(job);
  const head = el('div','','heading');
  head.append(el('span',states[job.status], 'status '+job.status),el('h1',job.name),
              el('p',job.customer+'　·　'+job.chapter));
  content.replaceChildren(head);
  if (job.status === 'approval') content.append(addApproval(job));
  if (job.status === 'error') {
    const box = section('任务需要处理');
    const retry = el('button','重试当前阶段','primary');
    const error = el('p','','formerror');
    error.hidden = true;
    retry.onclick = () => change(job.id,'retry',{},retry,error);
    box.append(el('pre',job.error,'failure'),el('div','','statusline'),error);
    box.querySelector('.statusline').append(retry);
    content.append(box);
  }
  if (job.status === 'ready') {
    const box = section('报告交付');
    const row = el('div','','statusline');
    const download = el('a','下载 Word ↓','primary');
    download.href = '/api/projects/'+job.id+'/download';
    row.append(el('span',job.filename,'lead'),download);
    box.append(row);
    if (job.preview) box.append(reportPreview(job.preview));
    content.append(box);
  }
  if (job.events.length || job.status.endsWith('running')) {
    const box = section('运行记录');
    const log = el('ol','','log');
    for (const item of job.events) {
      const line = el('li');
      const time = el('time',new Date(item.time).toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit'}));
      line.append(time,el('span',item.label+' · '+(item.message.length>350 ? item.message.slice(0,350)+'…' : item.message)));
      const detail = item.detail || (item.message.length>350 ? item.message : '');
      if (detail) {
        const disclosure = el('details');
        disclosure.append(el('summary','查看详情'),el('pre',detail));
        line.append(disclosure);
      }
      log.append(line);
    }
    box.append(log);
    if (job.status.endsWith('running')) box.append(el('p','任务正在后台执行，可以稍后返回。','lead'));
    content.append(box);
  }
}
async function selectProject(id) {
  current = id;
  lastRender = '';
  history.replaceState(null,'','#'+id);
  try {
    render(await api('/api/projects/'+id));
    await listProjects();
  } catch (error) {
    content.replaceChildren(el('p',error.message,'formerror'));
  }
}
async function update() {
  if (!current || pending) return;
  const id = current;
  pending = true;
  try {
    const job = await api('/api/projects/'+id);
    if (id !== current) return;
    const old = lastRender;
    render(job);
    if (old !== lastRender) await listProjects();
  } catch (error) { console.error(error); }
  finally { pending = false; }
}
document.querySelector('#new').onclick = showCreate;
(async () => {
  providers = await api('/api/providers');
  for (const data of Object.values(providers)) {
    const p = el('div','','provider');
    p.append(el('b',data.label),el('span',data.ready ? '已配置' : '待配置',data.ready?'on':''));
    document.querySelector('#providers').append(p);
  }
  const id = location.hash.slice(1);
  if (/^([a-f0-9]{24}|RUN-\d{8}-[0-9A-Z]{26})$/.test(id)) await selectProject(id);
  else showCreate();
  setInterval(update,2200);
})().catch(error => content.replaceChildren(el('p',error.message,'formerror')));
