import { useEffect, useState } from "react";
import {
  api,
  loadOptions,
  type Block,
  type Draft,
  type Intake,
  type Item,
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

  const readError = error && (
    <div className="alert error" role="alert">
      {error} <button type="button" onClick={() => void refresh()}>重新读取</button>
    </div>
  );
  if (error && !data) return readError;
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
      {readError}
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
          placeholder='{"name": "...", "sections": {...}, "resources": [...]}'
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
            <p className="hint">这里不用填。开写后 AI 先定大纲和要测算的项，再从资料里逐项取数并写明出处；客户规模量必须能在资料原文里找到，找不到就留空、相关项不计入。取到的参数表在任务页“统稿规划”里看，开了大纲确认可以提意见修改。</p>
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
