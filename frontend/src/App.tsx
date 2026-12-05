import { lazy, Suspense, useEffect, useState } from "react";
import { api, type IntakeRow } from "./api";
import { IntakePage } from "./pages/IntakePage";
import { NewPage } from "./pages/NewPage";
import { RunPage } from "./pages/RunPage";
import { RunsPage } from "./pages/RunsPage";
import { useRoute } from "./router";

// 演示页带 React Flow 和动效库，按需加载，不拖慢其他页面
const DemoPage = lazy(() => import("./demo/DemoPage").then((m) => ({ default: m.DemoPage })));
const BoardPage = lazy(() => import("./run/BoardPage").then((m) => ({ default: m.BoardPage })));
const FlowLivePage = lazy(() => import("./flowtree/FlowPage").then((m) => ({ default: m.FlowLivePage })));
const FlowSamplePage = lazy(() => import("./flowtree/FlowPage").then((m) => ({ default: m.FlowSamplePage })));
const Workspace = lazy(() => import("./workspace/Workspace").then((m) => ({ default: m.Workspace })));

export function App() {
  const route = useRoute();
  const fullScreen = ["demo", "board", "workspace", "flow", "flowSample"].includes(route.page);
  const [recent, setRecent] = useState<IntakeRow[]>([]);
  useEffect(() => {
    if (fullScreen) return; // 新页面不用旧侧栏
    api.intakes().then(setRecent).catch(() => setRecent([]));
  }, [route, fullScreen]);

  const current = (page: string) => (route.page === page ? "page" : undefined);
  // 运行现场演示：全屏，不带旧版侧栏（设计规范见 frontend/DESIGN.md）
  if (fullScreen)
    return (
      <Suspense fallback={<div className="min-h-screen bg-[#0b0c0e]" />}>
        {route.page === "demo" ? (
          <DemoPage />
        ) : route.page === "board" ? (
          <BoardPage id={route.id} />
        ) : route.page === "flow" ? (
          <FlowLivePage id={route.id} />
        ) : route.page === "flowSample" ? (
          <FlowSamplePage sample={route.id} />
        ) : route.page === "workspace" ? (
          <Workspace taskId={route.id} replay={route.replay} />
        ) : null}
      </Suspense>
    );
  return (
    <div className="shell">
      <nav className="nav" aria-label="主导航">
        <div className="brand">售前方案工作台</div>
        <a href="#/new" aria-current={current("new")}>新建方案</a>
        <a href="#/runs" aria-current={route.page === "runs" || route.page === "run" ? "page" : undefined}>
          运行记录
        </a>
        {recent.length > 0 && (
          <div className="recent">
            最近的整理单
            {recent.slice(0, 8).map((row) => (
              <a key={row.id} href={`#/intakes/${row.id}`} title={row.files.join("、")}>
                {row.name || row.files[0] || "文本栏"}
              </a>
            ))}
          </div>
        )}
      </nav>
      <main>
        {route.page === "new" && <NewPage />}
        {route.page === "intake" && <IntakePage id={route.id} />}
        {route.page === "runs" && <RunsPage />}
        {route.page === "run" && <RunPage id={route.id} />}
      </main>
    </div>
  );
}
