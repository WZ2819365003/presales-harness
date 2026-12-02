import { useEffect, useState } from "react";
import { api, type RunDetail, type RunEvent } from "../api";
import { AgentProgress } from "../components/AgentProgress";
import { Badge } from "../components/Badge";
import { usePoll } from "../components/usePoll";

const STAGES: [string, string][] = [
  ["write", "规划与写作"],
  ["publish", "装配并出 Word"],
  ["diagnose", "诊断"],
];
const ACTIVE = ["queued", "writing", "publishing", "diagnosing"];
const RETRYABLE = ["failed", "budget_halted"];

const clock = (time: string) =>
  new Date(time).toLocaleTimeString("zh-CN", { hour12: false, hour: "2-digit", minute: "2-digit" });

export function RunPage({ id }: { id: string }) {
  const { data, error, refresh } = usePoll(
    () => api.run(id),
    (d: RunDetail) => ACTIVE.includes(d.status),
    3000,
    id,
  );
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [streamEpoch, setStreamEpoch] = useState(0);

  // 实时进度：先收历史，再接实时；断线后浏览器带着最后的序号自动续上。
  useEffect(() => setEvents([]), [id]);
  useEffect(() => {
    const source = new EventSource(`/api/runs/${id}/events`);
    source.addEventListener("progress", (message) => {
      const entry = JSON.parse((message as MessageEvent).data) as RunEvent;
      setEvents((old) => (old.some((e) => e.seq === entry.seq) ? old : [...old, entry]));
    });
    source.addEventListener("complete", () => {
      source.close();
      void refresh();
    });
    return () => source.close();
  }, [id, refresh, streamEpoch]);

  if (error && !data) return <div className="alert error">{error}</div>;
  if (!data) return <p className="empty">正在读取运行……</p>;

  return (
    <>
      <div className="page-head">
        <h1>{data.name}</h1>
        <Badge status={data.status} />
        {data.replay && <span className="badge idle">录制回放</span>}
        <a className="button-link" href={`#/board/${id}`}>运行看板</a>
        <p className="lede">
          {data.customer}。目标 {data.length?.toLocaleString("zh-CN")} 字，{data.writer === "doubao" ? "豆包" : "DeepSeek"}写作。
        </p>
      </div>
      {data.error && (
        <div className={`alert ${data.status === "budget_halted" ? "warn" : "error"}`}>{data.error}</div>
      )}
      <ol className="stages" aria-label="阶段">
        {STAGES.map(([key, name]) => {
          const stage = data.stages.find((s) => s.stage === key);
          const tone = !stage
            ? ""
            : stage.status === "done"
              ? "done"
              : stage.status === "running"
                ? "running"
                : data.status === "budget_halted"
                  ? "budget"
                  : "failed";
          return (
            <li key={key} className={tone}>
              {name}
              <div className="hint">
                {!stage ? "未开始" : stage.status === "done" ? "完成" : stage.status === "running" ? "进行中" : "暂停"}
                {stage && stage.attempts > 1 ? `，第 ${stage.attempts} 次` : ""}
              </div>
            </li>
          );
        })}
      </ol>
      <AgentProgress run={data} events={events} />
      <div className="run-grid">
        <div>
          <h2 style={{ marginBottom: 8 }}>进度</h2>
          <ul className="events" aria-live="polite">
            {events.map((e) => (
              <li key={e.seq} className={e.label === "失败" ? "fail" : e.label === "预算" ? "budget" : undefined}>
                <span className="time">{clock(e.time)}</span>
                <span className="tag">{e.label}</span>
                <span>{e.message}</span>
              </li>
            ))}
          </ul>
        </div>
        <aside>
          <Cost run={data} />
          {data.filename && data.status === "delivered" && (
            <div className="panel">
              <h3>交付</h3>
              <p style={{ margin: "6px 0 12px" }}>{data.filename}</p>
              <a className="button-link" href={`/api/runs/${id}/download`} download>
                下载 Word
              </a>
            </div>
          )}
          {RETRYABLE.includes(data.status) && (
            <Retry run={data} onDone={() => {
              setStreamEpoch((epoch) => epoch + 1);
              void refresh();
            }} />
          )}
        </aside>
      </div>
    </>
  );
}

function Cost({ run }: { run: RunDetail }) {
  const { spent, estimate, budget } = run.cost;
  const scaleMax = Math.max(budget, estimate ?? 0, spent, 0.01);
  return (
    <div className="panel">
      <h3>花费</h3>
      <div className="meter" role="img" aria-label={`已花 ${spent.toFixed(2)} 元，预算 ${budget.toFixed(2)} 元`}>
        <div className="spent" style={{ width: `${(spent / scaleMax) * 100}%` }} />
        {estimate !== null && <div className="estimate" style={{ left: `${(estimate / scaleMax) * 100}%` }} />}
      </div>
      <p>
        已花约 {spent.toFixed(2)} 元，预估 {estimate === null ? "—" : `${estimate.toFixed(2)} 元`}，预算 {budget.toFixed(2)} 元
      </p>
      {run.estimate?.basis && <p className="hint">{run.estimate.basis}</p>}
    </div>
  );
}

function Retry({ run, onDone }: { run: RunDetail; onDone: () => void }) {
  const halted = run.status === "budget_halted";
  const [budget, setBudget] = useState(halted ? Math.ceil(run.cost.budget * 1.5) : run.cost.budget);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  return (
    <div className="panel">
      <h3>{halted ? "提高预算后续跑" : "从检查点续跑"}</h3>
      <p className="hint" style={{ margin: "6px 0 10px" }}>
        已完成的阶段不会重做，已花的钱照算。
      </p>
      {halted && (
        <div className="field">
          <label htmlFor="new-budget">新的单轮预算（元）</label>
          <input id="new-budget" type="number" min={run.cost.spent} step={0.5} value={budget} onChange={(e) => setBudget(Number(e.target.value))} />
        </div>
      )}
      <button
        type="button"
        className="primary"
        disabled={busy || (halted && budget <= run.cost.spent)}
        onClick={async () => {
          setBusy(true);
          try {
            await api.retry(run.id, halted ? budget : null);
            onDone();
          } catch (e) {
            setProblem(e instanceof Error ? e.message : String(e));
          } finally {
            setBusy(false);
          }
        }}
      >
        续跑
      </button>
      {problem && <div className="alert error" style={{ marginTop: 10 }}>{problem}</div>}
    </div>
  );
}
