import { useEffect, useRef, useState } from "react";
import { keep, stored } from "../runCache";
import { emptyReplica, receive, type Envelope, type Replica } from "./core";

export type FlowLink = "connecting" | "live" | "complete" | "missing" | "retrying";

export type FlowTree = {
  replica: Replica;
  link: FlowLink;
  /** 丢掉的重复事件、因缺号重取快照的次数：给验收看的计数。 */
  counters: { applied: number; duplicate: number; resync: number; reconnect: number };
};

/**
 * 订阅一棵容器树：/api/flows/<id>/stream。每次连上服务端先发整棵树，再按 seq 推增量。
 * 收到重复的丢掉；缺号或基线不符就断开重连（重连必然先拿到快照）；网络断了浏览器自动重连。
 */
/** round 变了就重连（运行停住后又续跑时用：停住时服务端已发 complete、关了流）。 */
export function useFlowTree(id: string | null, view: "execution" | "business" = "execution", round = 0): FlowTree {
  const [replica, setReplica] = useState<Replica>(emptyReplica);
  const [link, setLink] = useState<FlowLink>("connecting");
  const [counters, setCounters] = useState({ applied: 0, duplicate: 0, resync: 0, reconnect: 0 });
  const current = useRef<Replica>(emptyReplica);

  useEffect(() => {
    if (!id) return;
    current.current = emptyReplica;
    setReplica(emptyReplica);
    setLink("connecting");
    let source: EventSource | null = null;
    let closed = false;
    // 本地存过的树先画出来（只用于显示）；服务器的快照到了照常替换
    const key = `flow-${view}:${id}`;
    void stored<Replica>(key).then((cached) => {
      if (!closed && cached && current.current.seq < 0) setReplica(cached);
    });
    let opened = 0;
    let heard = Date.now();
    let retry = 0;
    // 中间有代理时，服务端挂了浏览器可能收不到断开：12 秒没听到任何消息（心跳 5 秒一次）就主动重连
    const watchdog = window.setInterval(() => {
      if (closed || !source || source.readyState === EventSource.CLOSED) return; // 已结束或在等再探
      if (Date.now() - heard > 12_000) {
        setLink("retrying");
        source.close();
        open();
      }
    }, 3000);

    const open = () => {
      heard = Date.now();
      source = new EventSource(`/api/flows/${encodeURIComponent(id)}/stream?view=${view}`);
      source.onopen = () => {
        opened += 1;
        if (opened > 1) setCounters((c) => ({ ...c, reconnect: c.reconnect + 1 }));
        setLink("live");
      };
      source.addEventListener("ping", () => {
        heard = Date.now();
      });
      source.addEventListener("flow", (message) => {
        heard = Date.now();
        const envelope = JSON.parse((message as MessageEvent).data) as Envelope;
        const [next, outcome] = receive(current.current, envelope);
        current.current = next;
        setCounters((c) => ({ ...c, [outcome]: c[outcome] + 1 }));
        if (outcome === "applied") setReplica(next);
        if (outcome === "resync") {
          // 重新连：服务端第一条就是最新快照
          source?.close();
          if (!closed) open();
        }
      });
      source.addEventListener("complete", () => {
        source?.close();
        setLink("complete");
        if (current.current.state) keep(key, current.current);
      });
      source.addEventListener("missing", () => {
        // 还没有这棵树（历史运行，或刚建还没写入）：过一会儿再探，树建好了就接上
        source?.close();
        setLink("missing");
        if (!closed) retry = window.setTimeout(open, 10_000);
      });
      source.onerror = () => {
        if (source?.readyState === EventSource.CLOSED) return;
        setLink("retrying"); // EventSource 自己会重连
      };
    };
    open();
    return () => {
      closed = true;
      window.clearInterval(watchdog);
      window.clearTimeout(retry);
      source?.close();
    };
  }, [id, view, round]);

  return { replica, link, counters };
}
