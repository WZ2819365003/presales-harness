import { useEffect, useState } from "react";

// 路由用 #/…：页面由 API 直接托管，不需要服务端回退。
export type Route =
  | { page: "new" }
  | { page: "intake"; id: string }
  | { page: "runs" }
  | { page: "run"; id: string }
  | { page: "demo" }
  | { page: "board"; id: string }
  | { page: "workspace"; id: string | null; replay?: boolean }
  | { page: "flow"; id: string }
  | { page: "flowSample"; id: string };

export function parse(hash: string): Route {
  const [, page, id, mode] = hash.replace(/^#\/?/, "/").split("/");
  // 任务工作台是默认首页；旧页面（新建、运行记录、运行详情、整理单）仍可用原地址打开
  if (!page) return { page: "workspace", id: null };
  if (page === "tasks") return { page: "workspace", id: id || null, ...(id && mode === "replay" && { replay: true }) };
  if (page === "intakes" && id) return { page: "intake", id };
  if (page === "runs" && id) return { page: "run", id };
  if (page === "runs") return { page: "runs" };
  if (page === "demo") return { page: "demo" };
  if (page === "board" && id) return { page: "board", id };
  if (page === "flows" && id) return { page: "flow", id: decodeURIComponent(id) };
  if (page === "flowtree") return { page: "flowSample", id: id || "presales" };
  return { page: "new" };
}

export function go(path: string): void {
  window.location.hash = path;
}

export function useRoute(): Route {
  const [route, setRoute] = useState(() => parse(window.location.hash));
  useEffect(() => {
    const update = () => setRoute(parse(window.location.hash));
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);
  return route;
}
