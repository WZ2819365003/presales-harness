import { lazy, Suspense } from "react";
import { IntakePage } from "./pages/IntakePage";
import { useRoute } from "./router";

// 演示页带 React Flow 和动效库，按需加载，不拖慢其他页面
const DemoPage = lazy(() => import("./demo/DemoPage").then((m) => ({ default: m.DemoPage })));
const FlowLivePage = lazy(() => import("./flowtree/FlowPage").then((m) => ({ default: m.FlowLivePage })));
const FlowSamplePage = lazy(() => import("./flowtree/FlowPage").then((m) => ({ default: m.FlowSamplePage })));
const Workspace = lazy(() => import("./workspace/Workspace").then((m) => ({ default: m.Workspace })));

export function App() {
  const route = useRoute();
  // 运行现场演示：全屏，不带旧版侧栏（设计规范见 frontend/DESIGN.md）
  if (route.page !== "intake")
    return (
      <Suspense fallback={<div className="min-h-screen bg-[#0b0c0e]" />}>
        {route.page === "demo" ? (
          <DemoPage />
        ) : route.page === "flow" ? (
          <FlowLivePage id={route.id} />
        ) : route.page === "flowSample" ? (
          <FlowSamplePage sample={route.id} />
        ) : route.page === "workspace" ? (
          <Workspace taskId={route.id} replay={route.replay} />
        ) : null}
      </Suspense>
    );
  // 只剩“资料确认”用旧版页面：左边只留回工作台的入口
  return (
    <div className="shell">
      <nav className="nav" aria-label="主导航">
        <div className="brand">售前方案工作台</div>
        <a href="#/">回到工作台</a>
      </nav>
      <main>
        <IntakePage id={route.id} />
      </main>
    </div>
  );
}
