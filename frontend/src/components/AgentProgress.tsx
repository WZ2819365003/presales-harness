import type { RunDetail, RunEvent } from "../api";

export function AgentProgress({ run, events }: { run: RunDetail; events: RunEvent[] }) {
  const newest = [...events].reverse();
  const last = (...labels: string[]) => newest.find((event) => labels.includes(event.label));
  const sourced = last("取材");
  const started = last("建档");
  const plan = last("规划");
  const figurePlan = last("配图");
  const chapter = last("写作", "状态板", "退改", "篇幅");
  const image = last("生图", "生图重试");
  const release = last("Hook", "发布", "交付");
  const count = sourced?.message.match(/为 (\d+) 节/)?.[1];
  const approved = new Set(
    events.filter((event) => event.label === "写作")
      .map((event) => event.message.match(/^(\d{2}) 已通过逐节检查/)?.[1])
      .filter(Boolean),
  ).size;
  const figures = events.filter((event) => event.label === "生图").length;
  const imageRetries = events.filter((event) => event.label === "生图重试").length;
  const writeDone = run.stages.some((stage) => stage.stage === "write" && stage.status === "done");
  const delivered = run.status === "delivered";
  const halted = ["failed", "budget_halted"].includes(run.status);
  const lanes = [
    { name: "取材", done: !!sourced || writeDone, active: !!started,
      metric: count ? `${count} 节取材` : "", event: sourced ?? started },
    { name: "规划", done: !!figurePlan || writeDone, active: !!sourced,
      metric: "", event: plan },
    { name: "写作与审校", done: writeDone || (!!count && Number(count) === approved),
      active: !!figurePlan || !!chapter, metric: count ? `${approved} / ${count} 节通过` : "", event: chapter },
    { name: "并行配图", done: writeDone, active: !!started,
      metric: [figures && `${figures} 条出图记录`, imageRetries && `${imageRetries} 次重试`].filter(Boolean).join(" · "),
      event: image },
    { name: "发布与诊断", done: delivered, active: writeDone,
      metric: "", event: release },
  ];

  return (
    <section className="agent-progress" aria-labelledby="agent-progress-title">
      <h2 id="agent-progress-title">智能体运行链路</h2>
      <ol>
        {lanes.map(({ name, done, active, metric, event }) => {
          const state = done ? "已完成" : active ? (halted ? "已暂停" : "进行中") : "待启动";
          return (
            <li key={name} data-state={state}>
              <div className="agent-lane-title"><strong>{name}</strong><span>{state}</span></div>
              {metric && <p className="agent-lane-metric">{metric}</p>}
              {event && <p className="agent-lane-event">{event.message.replace(/，调用编号 \S+$/, "")}</p>}
            </li>
          );
        })}
      </ol>
    </section>
  );
}
