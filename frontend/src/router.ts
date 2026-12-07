import { useEffect, useState } from "react";

// 路由用 #/…：页面由 API 直接托管，不需要服务端回退。
export type Route =
  | { page: "intake"; id: string }
  | { page: "demo" }
  | { page: "workspace"; id: string | null; replay?: boolean }
  | { page: "flow"; id: string }
  | { page: "flowSample"; id: string };

export function parse(hash: string): Route {
  const [, page, id, mode] = hash.replace(/^#\/?/, "/").split("/");
  // 任务工作台是默认首页；只剩“资料确认”还是单独的页面。
  // 旧地址（#/new、#/runs、#/runs/<编号>、#/board/<编号>）一律转到工作台，收藏的链接不会失效。
  if (page === "tasks") return { page: "workspace", id: id || null, ...(id && mode === "replay" && { replay: true }) };
  if ((page === "runs" || page === "board") && id) return { page: "workspace", id };
  if (page === "intakes" && id) return { page: "intake", id };
  if (page === "demo") return { page: "demo" };
  if (page === "flows" && id) return { page: "flow", id: decodeURIComponent(id) };
  if (page === "flowtree") return { page: "flowSample", id: id || "presales" };
  return { page: "workspace", id: null };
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
