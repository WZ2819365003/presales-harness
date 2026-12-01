import { useCallback, useEffect, useRef, useState } from "react";

/**
 * 读数据；每次拿到新数据都重新判断 keepPolling(data)，为真就隔 ms 再读。
 * 所以从“不用轮询”变成“要轮询”（比如点了开始整理）时会自动接上。
 * key 变了（比如从一轮运行切到另一轮）就清掉旧数据重新读，避免页面短暂显示上一轮的内容。
 */
export function usePoll<T>(
  load: () => Promise<T>,
  keepPolling: (data: T) => boolean,
  ms: number,
  key: string,
) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const loadRef = useRef(load);
  loadRef.current = load;
  const keepRef = useRef(keepPolling);
  keepRef.current = keepPolling;

  const keyRef = useRef(key);
  keyRef.current = key;

  const refresh = useCallback(async () => {
    const asked = keyRef.current;
    try {
      const next = await loadRef.current();
      if (asked !== keyRef.current) return null; // 回来晚了，页面已经切走
      setData(next);
      setError(null);
      return next;
    } catch (e) {
      if (asked === keyRef.current) setError(e instanceof Error ? e.message : String(e));
      return null;
    }
  }, []);

  useEffect(() => {
    setData(null);
    setError(null);
    void refresh();
  }, [refresh, key]);

  useEffect(() => {
    if (data === null || !keepRef.current(data)) return;
    const timer = window.setTimeout(() => void refresh(), ms);
    return () => window.clearTimeout(timer);
  }, [data, refresh, ms]);

  return { data, error, refresh, setData };
}
