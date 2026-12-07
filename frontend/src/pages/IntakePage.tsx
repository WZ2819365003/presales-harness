import { useEffect, useState } from "react";
import {
  api,
  loadOptions,
  type Block,
  type Draft,
  type Intake,
  type Item,
  type Param,
  type ResourceRow,
  type RunOptions,
} from "../api";
import { AcceptButton } from "../components/AcceptButton";
import { Badge } from "../components/Badge";
import { SourceChips, SourcePanel, type Focus } from "../components/SourcePanel";
import { usePoll } from "../components/usePoll";
import { go } from "../router";
import { numbersIn } from "../trace";

const SECTIONS = ["现状", "目标", "边界", "待确认事项"];
const UNITS: Record<string, string> = {
  年迁移电量: "kWh",
  综合价差: "元/kWh",
  系统建设投资: "元",
  固定年运营费: "元",
  系统折旧年限: "年",
  折现率: "%",
  测算期: "年",
};
const SLOTS: Record<string, string> = { "11": "站区接入示意", "21": "平台总体架构", "22": "试点推进流程" };
const DEFAULTS: RunOptions = { length: 20000, writer: "doubao", images: "cache-first", budget_yuan: null };
const NO_FOCUS: Focus = { ids: [], values: [] };

const entryClass = (status: string) =>
  `entry${status === "待确认" ? " pending" : status === "用户确认" ? " user" : ""}`;

export function IntakePage({ id }: { id: string }) {
  const { data, error, refresh, setData } = usePoll(
    () => api.intake(id),
    (d) => d.status === "drafting",
    1500,
    id,
  );
  const [focus, setFocus] = useState<Focus>(NO_FOCUS);
  const options = loadOptions(id, DEFAULTS);

  if (error && !data) return <div className="alert error">{error}</div>;
  if (!data) return <p className="empty">正在读取整理单……</p>;

  return (
    <>
      <div className="page-head">
        <h1>{data.draft?.name || "整理交底"}</h1>
        <Badge status={data.status} />
        {data.simulated && <span className="badge idle">模拟回复</span>}
        <p className="lede">
          {data.files.length > 0 ? `${data.files.length} 个附件` : "只有文本栏"}，提取出 {data.blocks.length} 段原文。
        </p>
      </div>
      {error && <div className="alert error">{error}</div>}
      {(data.status === "extracted" || data.status === "failed") && (
        <StartDraft intake={data} options={options} onStarted={refresh} onRoles={setData} />
      )}
      {data.status === "drafting" && (
        <div className="panel" role="status">
          正在整理：模型把原文整理成交底栏目，代码再逐条核对出处和数字。一般一分钟内完成，页面会自动刷新。
        </div>
      )}
      {data.status === "confirmed" && data.run_id && (
        <div className="panel">
          这份交底已确认并开始运行。<a href={`#/tasks/${data.run_id}`}>查看运行进度</a>
        </div>
      )}
      {data.draft && (data.status === "drafted" || data.status === "confirmed") ? (
        <Review intake={data} draft={data.draft} options={options} focus={focus} setFocus={setFocus} onSaved={setData} />
      ) : (
        <SourcePanel
          blocks={data.blocks}
          roles={data.roles}
          focus={focus}
          onRole={
            data.status === "extracted"
              ? (file, role) => api.setRoles(id, { [file]: role }).then(setData)
              : undefined
          }
        />
      )}
    </>
  );
}

function StartDraft(props: {
  intake: Intake;
  options: RunOptions;
  onStarted: () => void;
  onRoles: (intake: Intake) => void;
}) {
  const { intake, options, onStarted } = props;
  const [simulated, setSimulated] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const start = async () => {
    setBusy(true);
    setProblem(null);
    try {
      await api.startDraft(intake.id, options.writer, simulated);
      onStarted();
    } catch (e) {
      setProblem(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="panel">
      {intake.status === "failed" && <div className="alert error">上次整理没有成功：{intake.error}</div>}
      <p>
        先看看下面每个文件的角色对不对：客户交底和测算表会整份交给模型，招标文件、技术规范只给要点，历史案例只给索引。
      </p>
      <div style={{ display: "flex", gap: 12, alignItems: "center", marginTop: 12, flexWrap: "wrap" }}>
        <button type="button" className="primary" disabled={busy} onClick={start}>
          {simulated.trim() ? "用模拟回复整理" : `开始整理（${options.writer === "doubao" ? "豆包" : "DeepSeek"}）`}
        </button>
        <span className="hint">会调用一次文字模型，按 token 计费。</span>
      </div>
      {problem && <div className="alert error" style={{ marginTop: 12 }}>{problem}</div>}
      <details style={{ marginTop: 14 }}>
        <summary>开发用：粘贴一份模拟的模型回复，不调用模型</summary>
        <textarea
          aria-label="模拟的模型回复"
          rows={6}
          value={simulated}
          onChange={(e) => setSimulated(e.target.value)}
          placeholder='{"name": "...", "sections": {...}, "financial": {...}}'
          style={{ marginTop: 8 }}
        />
      </details>
    </div>
  );
}

function Review(props: {
  intake: Intake;
  draft: Draft;
  options: RunOptions;
  focus: Focus;
  setFocus: (f: Focus) => void;
  onSaved: (intake: Intake) => void;
}) {
  const { intake, options, focus, setFocus, onSaved } = props;
  const [draft, setDraft] = useState<Draft>(props.draft);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [replay, setReplay] = useState("");
  const locked = intake.status === "confirmed";

  useEffect(() => {
    setDraft(props.draft);
    setDirty(false);
  }, [props.draft]);

  const change = (next: Draft) => {
    setDraft(next);
    setDirty(true);
  };
  const setItem = (section: string, index: number, patch: Partial<Item>) => {
    const items = [...(draft.sections[section] ?? [])];
    const old = items[index];
    if (!old) return;
    items[index] = { ...old, ...patch, status: "用户确认", note: "" };
    change({ ...draft, sections: { ...draft.sections, [section]: items } });
  };
  const setParam = (name: string, patch: Partial<Param>) => {
    const old = draft.financial[name];
    if (!old) return;
    change({ ...draft, financial: { ...draft.financial, [name]: { ...old, ...patch, status: "用户确认", note: "" } } });
  };
  const setRow = (index: number, patch: Partial<ResourceRow>) => {
    const rows = [...draft.resources];
    const old = rows[index];
    if (!old) return;
    rows[index] = { ...old, ...patch, status: "用户确认" };
    change({ ...draft, resources: rows });
  };

  const save = async (): Promise<Intake | null> => {
    setBusy(true);
    setProblem(null);
    try {
      const saved = await api.saveDraft(intake.id, draft);
      onSaved(saved);
      return saved;
    } catch (e) {
      setProblem(e instanceof Error ? e.message : String(e));
      return null;
    } finally {
      setBusy(false);
    }
  };
  const confirm = async () => {
    const saved = dirty ? await save() : intake;
    if (!saved || saved.open_items.length > 0) return;
    setBusy(true);
    try {
      const run = await api.confirm(intake.id, options, replay.trim());
      go(`/tasks/${run.id}`);
    } catch (e) {
      setProblem(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  };

  const pending = intake.open_items.length;
  return (
    <>
      <div className="review">
        <div className="draft">
          <section>
            <h2>项目</h2>
            <div className="field" style={{ marginTop: 10 }}>
              <label htmlFor="name">项目名称</label>
              <input id="name" type="text" disabled={locked} value={draft.name} onChange={(e) => change({ ...draft, name: e.target.value })} />
            </div>
            <div className="field">
              <label htmlFor="customer">客户</label>
              <input id="customer" type="text" disabled={locked} value={draft.customer} onChange={(e) => change({ ...draft, customer: e.target.value })} />
            </div>
          </section>

          <section>
            <h2>测算参数</h2>
            <p className="hint">数值换算成基本单位填写。每个数都要能在原文里找到（点出处编号就能看到）；原文里没有的，系统会联网查公开资料给出建议值（查不到就按行业经验估算），标“待确认”，认可或改填后才能开跑。</p>
            {!!intake.financial_references?.length && (
              <details>
                <summary>公开测算参考</summary>
                <ul>
                  {intake.financial_references.map((source) => (
                    <li key={source.url}>
                      <a href={source.url} target="_blank" rel="noreferrer">{source.title}</a>
                      <div className="hint">{source.summary}</div>
                    </li>
                  ))}
                </ul>
              </details>
            )}
            <table className="params">
              <thead>
                <tr>
                  <th scope="col">参数</th>
                  <th scope="col">数值</th>
                  <th scope="col">原文写法与出处</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(draft.financial).map(([name, p]) => (
                  <tr key={name} className={p.status === "待确认" ? "pending" : undefined}>
                    <td>
                      {name}
                      <div>
                        <Badge status={p.status} />
                      </div>
                    </td>
                    <td>
                      <input
                        type="number"
                        aria-label={`${name}（${UNITS[name]}）`}
                        disabled={locked}
                        value={p.value ?? ""}
                        onChange={(e) =>
                          // 手改了数值，原文写法就不再对应它：清空，交底里改用手填的数值和单位
                          setParam(name, { value: e.target.value === "" ? null : Number(e.target.value), quote: "" })
                        }
                      />
                      <span className="unit">{UNITS[name]}</span>
                    </td>
                    <td>
                      <div>
                        {p.quote ||
                          (p.status === "用户确认" ? (
                            <span className="hint">人工填写，交底里写作“{p.value ?? "—"} {UNITS[name]}”</span>
                          ) : (
                            <span className="hint">（原文里没找到）</span>
                          ))}
                      </div>
                      <div className="entry-meta" style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 4 }}>
                        <SourceChips ids={p.sources} values={p.value === null ? [] : [p.value]} focus={focus} onFocus={setFocus} />
                      </div>
                      {p.note && <div className="hint" style={{ color: "var(--peak)" }}>{p.note}</div>}
                      {p.origin && p.origin !== "资料" && (
                        <div className="hint">
                          {p.origin === "联网检索" ? "公开资料：" : "行业经验估算，没有可直接引用的公开资料"}
                          {p.references?.map((r) => (
                            <a key={r.url} href={r.url} target="_blank" rel="noreferrer" style={{ marginRight: 8 }}>
                              {r.title}
                            </a>
                          ))}
                        </div>
                      )}
                      {p.status === "待确认" && !locked && p.value !== null && (
                        <AcceptButton what={`${p.value} ${UNITS[name]}`} onAccept={() => setParam(name, {})} />
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>

          {SECTIONS.map((section) => (
            <section key={section}>
              <h2>{section}</h2>
              {(draft.sections[section] ?? []).length === 0 && <p className="hint">原文里没有相关内容。</p>}
              {(draft.sections[section] ?? []).map((item, i) => (
                <div key={i} className={entryClass(item.status)}>
                  <textarea
                    aria-label={`${section}第 ${i + 1} 条`}
                    rows={Math.max(1, Math.ceil(item.text.length / 40))}
                    disabled={locked}
                    value={item.text}
                    onChange={(e) => setItem(section, i, { text: e.target.value })}
                  />
                  <div className="meta">
                    <Badge status={item.status} />
                    <SourceChips ids={item.sources} values={numbersIn(item.text)} focus={focus} onFocus={setFocus} />
                    {item.note && <span className="note">{item.note}</span>}
                  </div>
                  {item.status === "待确认" && !locked && (
                    <AcceptButton what={item.text.slice(0, 16)} onAccept={() => setItem(section, i, {})} />
                  )}
                </div>
              ))}
            </section>
          ))}

          {!locked && (intake.uncited?.length ?? 0) > 0 && (
            <Uncited
              blocks={intake.blocks.filter((b) => intake.uncited?.includes(b.id))}
              taken={new Set(Object.values(draft.sections).flatMap((items) => items.flatMap((i) => i.sources)))}
              focus={focus}
              setFocus={setFocus}
              onAdd={(section, block) =>
                change({
                  ...draft,
                  sections: {
                    ...draft.sections,
                    [section]: [
                      ...(draft.sections[section] ?? []),
                      { text: block.text, sources: [block.id], status: "用户确认", note: "" },
                    ],
                  },
                })
              }
            />
          )}

          <section>
            <h2>测算资源</h2>
            {!draft.resources.length && <p className="hint">原文未列明测算资源。</p>}
            {draft.resources.map((row, i) => (
              <div key={i} className={entryClass(row.status)}>
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 8 }}>
                  {row.cells.map((cell, c) => (
                    <input
                      key={c}
                      type="text"
                      aria-label={["名称", "规模口径", "确认依据"][c]}
                      disabled={locked}
                      value={cell}
                      onChange={(e) => {
                        const cells = [...row.cells];
                        cells[c] = e.target.value;
                        setRow(i, { cells });
                      }}
                    />
                  ))}
                </div>
                <div className="meta">
                  <Badge status={row.status} />
                  <SourceChips ids={row.sources} values={[]} focus={focus} onFocus={setFocus} />
                </div>
              </div>
            ))}
            {!locked && draft.resources.length < 12 && (
              <button type="button" onClick={() => change({
                ...draft, resources: [...draft.resources, { cells: ["", "", ""], sources: [], status: "待确认" }],
              })}>添加资源</button>
            )}
          </section>

          <section>
            <h2>技术插图</h2>
            <p className="hint">图里不写数字，只描述画面。</p>
            {Object.entries(draft.images).map(([slot, figure]) => (
              <div key={slot} className="field">
                <label htmlFor={`cap-${slot}`}>{SLOTS[slot] ?? slot}</label>
                <input
                  id={`cap-${slot}`}
                  type="text"
                  disabled={locked}
                  value={figure.caption}
                  onChange={(e) => change({ ...draft, images: { ...draft.images, [slot]: { ...figure, caption: e.target.value } } })}
                />
                <textarea
                  aria-label={`${SLOTS[slot] ?? slot}的画面描述`}
                  rows={2}
                  disabled={locked}
                  value={figure.prompt}
                  onChange={(e) => change({ ...draft, images: { ...draft.images, [slot]: { ...figure, prompt: e.target.value } } })}
                />
              </div>
            ))}
          </section>
        </div>
        <SourcePanel blocks={intake.blocks} roles={intake.roles} layers={intake.context?.layers} focus={focus} />
      </div>

      {!locked && (
        <div className="confirm-bar">
          {pending > 0 ? (
            <span>
              <Badge status="待确认" /> 还有 {pending} 条要处理：改正，或核对后认可
            </span>
          ) : (
            <span>
              <Badge status="ok" /> 所有条目都已核对
            </span>
          )}
          {problem && <span style={{ color: "var(--danger)" }}>{problem}</span>}
          <span className="spacer" />
          <span className="hint">
            篇幅 {options.length.toLocaleString("zh-CN")} 字，{options.writer === "doubao" ? "豆包" : "DeepSeek"}写作
          </span>
          {dirty && (
            <button type="button" className="link" disabled={busy} onClick={() => { setDraft(props.draft); setDirty(false); }}>
              放弃修改
            </button>
          )}
          <button type="button" disabled={!dirty || busy} onClick={save}>
            保存修改
          </button>
          <details>
            <summary>开发用</summary>
            <input
              type="text"
              aria-label="录制回放来源"
              placeholder="录制文件或历史运行编号，填了就不调用模型"
              value={replay}
              onChange={(e) => setReplay(e.target.value)}
              style={{ width: 280, marginTop: 6 }}
            />
          </details>
          <button type="button" className="primary" disabled={busy || (pending > 0 && !dirty)} onClick={confirm}>
            {replay.trim() ? "确认并回放" : "确认并开跑"}
          </button>
        </div>
      )}
    </>
  );
}

/** 还没变成事实的原文：整理时模型容易漏掉责任分工、暂停恢复条件这类句子，这里让用户决定要不要补进交底。 */
function Uncited(props: {
  blocks: Block[];
  taken: Set<string>;
  focus: Focus;
  setFocus: (f: Focus) => void;
  onAdd: (section: string, block: Block) => void;
}) {
  const { blocks, taken, focus, setFocus, onAdd } = props;
  const [target, setTarget] = useState<Record<string, string>>({});
  const open = blocks.filter((b) => !taken.has(b.id));
  if (open.length === 0) return null;
  return (
    <section>
      <h2>还没进交底的原文</h2>
      <p className="hint">
        这些段落没有被任何条目引用。确实相关的，选一个栏目加进去（原样加入，记为已人工确认）；无关的不用管。
      </p>
      {open.map((block) => (
        <div key={block.id} className="entry">
          <div>{block.text.length > 160 ? block.text.slice(0, 160) + "……" : block.text}</div>
          <div className="meta">
            <SourceChips ids={[block.id]} values={[]} focus={focus} onFocus={setFocus} />
            <span className="hint">{block.file}</span>
            <select
              aria-label={`${block.id} 加到哪个栏目`}
              value={target[block.id] ?? "边界"}
              onChange={(e) => setTarget({ ...target, [block.id]: e.target.value })}
              style={{ width: "auto" }}
            >
              {SECTIONS.map((s) => (
                <option key={s}>{s}</option>
              ))}
            </select>
            <button type="button" className="link" onClick={() => onAdd(target[block.id] ?? "边界", block)}>
              加进交底
            </button>
          </div>
        </div>
      ))}
    </section>
  );
}
