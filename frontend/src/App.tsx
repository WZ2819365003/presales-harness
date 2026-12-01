import { useEffect, useState } from "react";
import { api, type IntakeRow } from "./api";
import { IntakePage } from "./pages/IntakePage";
import { NewPage } from "./pages/NewPage";
import { RunPage } from "./pages/RunPage";
import { RunsPage } from "./pages/RunsPage";
import { useRoute } from "./router";

export function App() {
  const route = useRoute();
  const [recent, setRecent] = useState<IntakeRow[]>([]);
  useEffect(() => {
    api.intakes().then(setRecent).catch(() => setRecent([]));
  }, [route]);

  const current = (page: string) => (route.page === page ? "page" : undefined);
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
