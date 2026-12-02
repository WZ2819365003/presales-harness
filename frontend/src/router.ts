import { useEffect, useState } from "react";

// 路由用 #/…：页面由 API 直接托管，不需要服务端回退。
export type Route =
  | { page: "new" }
  | { page: "intake"; id: string }
  | { page: "runs" }
  | { page: "run"; id: string }
  | { page: "demo" };

export function parse(hash: string): Route {
  const [, page, id] = hash.replace(/^#\/?/, "/").split("/");
  if (page === "intakes" && id) return { page: "intake", id };
  if (page === "runs" && id) return { page: "run", id };
  if (page === "runs") return { page: "runs" };
  if (page === "demo") return { page: "demo" };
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
