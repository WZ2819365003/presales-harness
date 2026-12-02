import { api, type RunRow } from "../api";
import { Badge } from "../components/Badge";
import { usePoll } from "../components/usePoll";

const ACTIVE = ["queued", "writing", "publishing", "diagnosing"];

export function RunsPage() {
  const { data, error } = usePoll(
    () => api.runs(),
    (rows: RunRow[]) => rows.some((r) => ACTIVE.includes(r.status)),
    4000,
    "runs",
  );
  return (
    <>
      <div className="page-head">
        <h1>运行记录</h1>
        <p className="lede">每一轮都在这里：进度、花费和交付的 Word。</p>
      </div>
      {error && <div className="alert error">{error}</div>}
      {data && data.length === 0 && (
        <p className="empty">
          还没有运行。<a href="#/new">新建一个方案</a>
        </p>
      )}
      {data && data.length > 0 && (
        <table className="runs">
          <thead>
            <tr>
              <th scope="col">方案</th>
              <th scope="col">状态</th>
              <th scope="col">开始时间</th>
              <th scope="col">实验标签</th>
            </tr>
          </thead>
          <tbody>
            {data.map((r) => (
              <tr key={r.id}>
                <td>
                  <a href={`#/runs/${r.id}`}>{r.scenario}</a>
                  <div className="hint">
                    {r.id} · <a href={`#/board/${r.id}`}>看板</a>
                  </div>
                </td>
                <td>
                  <Badge status={r.status} />
                </td>
                <td>{new Date(r.created).toLocaleString("zh-CN", { hour12: false })}</td>
                <td>{r.experiment ?? ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}
