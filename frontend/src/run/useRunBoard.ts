import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, type RunDetail, type RunEvent } from "../api";
import { keep, stored } from "../runCache";
import { useReplay } from "../demo/useReplay";
import { eventTime, liveState } from "./live";

export const TERMINAL = ["delivered", "failed", "budget_halted", "outline_review", "edit_review"];

/**
 * 一轮运行的看板数据：先收历史事件再接实时；进行中实时跟随，已结束停在终点、可回放。
 * 独立看板页和任务工作台的“运行看板”标签共用。
 */
export function useRunBoard(id: string, round = 0) {
  const [meta, setMeta] = useState<RunDetail | null>(null);
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [now, setNow] = useState(() => Date.now());

  const refresh = useCallback(() => api.run(id).then(setMeta).catch((e: Error) => setError(e.message)), [id]);
  useEffect(() => {
    setMeta(null);
    // 本地存过的先显示，服务器的回来再替换
    let live = true;
    void stored<RunDetail>(`run:${id}`).then((d) => live && d && setMeta((m) => m ?? d));
    return () => { live = false; };
  }, [id]);
  const received = useRef<RunEvent[]>([]);
  useEffect(() => {
    setError(null);
    void refresh();
  }, [refresh, round]);

  // 先收历史，再接实时；运行结束时服务端发 complete
  useEffect(() => {
    setEvents([]);
    received.current = [];
    let live = true;
    void stored<RunEvent[]>(`events:${id}`).then((cached) => {
      if (live && cached?.length) setEvents((old) => merge(old, cached));
    });
    const source = new EventSource(`/api/runs/${id}/events`);
    source.addEventListener("progress", (message) => {
      const entry = JSON.parse((message as MessageEvent).data) as RunEvent;
      received.current.push(entry);
      setEvents((old) => merge(old, [entry]));
    });
    source.addEventListener("complete", () => {
      source.close();
      // 收齐了：已交付的运行把全部事件存本地，下次打开不用等事件流
      void refresh().then(() => keep(`events:${id}`, received.current));
    });
    return () => {
      live = false;
      source.close();
    };
  }, [id, refresh, round]);

  const terminal = meta ? TERMINAL.includes(meta.status) : false;
  useEffect(() => {
    if (terminal) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [terminal]);

  const first = events.length ? eventTime(events[0]!) : null;
  const last = events.length ? eventTime(events[events.length - 1]!) : null;
  const duration = first && last ? Math.max(1, (last - first) / 1000) : 1;
  const replay = useReplay(duration, 8, true);
  const { seek } = replay;
  // 已结束的运行打开时停在终点（事件是陆续收到的，时长要等收齐才定）
  useEffect(() => {
    if (terminal) seek(duration);
  }, [terminal, duration, seek]);
  // 回放时只取截止时刻之前的事件；实时运行取全部
  const cutoff = terminal && first ? first + replay.t * 1000 : Number.POSITIVE_INFINITY;
  const shown = useMemo(() => events.filter((e) => eventTime(e) <= cutoff), [events, cutoff]);
  const count = shown.length;
  // 只在纳入的事件条数变化时重算（回放时每帧都会生成新的 shown 数组）
  const state = useMemo(() => liveState(shown), [count, events]); // eslint-disable-line
  const clockNow = terminal ? cutoff : now;
  const elapsed = terminal ? replay.t : first ? (now - first) / 1000 : 0;
  const structured = events.length === 0 || events.some((e) => e.ag);

  return { meta, events, error, terminal, replay, duration, state, clockNow, elapsed, structured, refresh };
}

/** 合并两批事件：按序号去重、排序。 */
function merge(old: RunEvent[], more: RunEvent[]): RunEvent[] {
  const fresh = more.filter((e) => !old.some((o) => o.seq === e.seq));
  if (!fresh.length) return old;
  return [...old, ...fresh].sort((a, b) => a.seq - b.seq);
}
