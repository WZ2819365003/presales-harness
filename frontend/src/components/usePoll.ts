import { useCallback, useEffect, useRef, useState } from "react";

/**
 * 每次读取成功后判断是否继续轮询；连续失败时退避，满五次后等用户重新读取。
 * 切换任务或退出页面时，清理定时器并忽略上一轮请求的结果。
 */
export function usePoll<T>(
  load: () => Promise<T>,
  keepPolling: (data: T) => boolean,
  ms: number,
  key: string,
  enabled = true,
) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const loadRef = useRef(load);
  loadRef.current = load;
  const keepRef = useRef(keepPolling);
  keepRef.current = keepPolling;

  const refreshRef = useRef<(() => Promise<T | null>) | null>(null);
  const refresh = useCallback(() => refreshRef.current?.() ?? Promise.resolve(null), []);

  useEffect(() => {
    setData(null);
    setError(null);
    if (!enabled) return;
    let failures = 0;
    let request = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;

    async function read(): Promise<T | null> {
      const current = ++request;
      let next: T;
      try {
        next = await loadRef.current();
      } catch (e) {
        if (current !== request) return null;
        failures += 1;
        if (failures < 5) {
          timer = setTimeout(read, Math.min(1500 * 2 ** (failures - 1), 10_000));
        } else {
          setError(e instanceof Error ? e.message : String(e));
        }
        return null;
      }
      if (current !== request) return null;
      failures = 0;
      setError(null);
      setData(next);
      if (keepRef.current(next)) timer = setTimeout(read, ms);
      return next;
    }

    refreshRef.current = () => {
      clearTimeout(timer);
      failures = 0;
      setError(null);
      return read();
    };
    void read();
    return () => {
      request += 1;
      clearTimeout(timer);
      refreshRef.current = null;
    };
  }, [enabled, key, ms]);

  return { data, error, refresh, setData };
}
