/**
 * 浏览器本地缓存：点开任务时取到的数据存进内存和 IndexedDB，离开任务、刷新页面、隔天再来都还在。
 *
 * - 再打开同一任务：先用本地这份立即显示，再向服务器核对一次，有变化就换成新的；
 * - 已交付的运行不会再变：这一页里取过一次就不再重复请求（同一请求正在路上时也合并成一次）；
 * - 进行中的运行照常实时请求，只做合并，不存本地；
 * - 登录身份变了（换账号、退出）时清掉，不让别人的数据留在这台浏览器里。
 */

const DB = "presales-cache";
const STORE = "kv";
/** 本地最多存多少条，超过时删最早存的。 */
const LIMIT = 400;

let opened: Promise<IDBDatabase | null> | null = null;

function database(): Promise<IDBDatabase | null> {
  opened ??= new Promise((resolve) => {
    if (typeof indexedDB === "undefined") return resolve(null);
    const request = indexedDB.open(DB, 1);
    request.onupgradeneeded = () => request.result.createObjectStore(STORE);
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => resolve(null);
  });
  return opened;
}

async function idb<T>(mode: IDBTransactionMode, act: (store: IDBObjectStore) => IDBRequest): Promise<T | undefined> {
  const db = await database();
  if (!db) return undefined;
  return new Promise((resolve) => {
    try {
      const request = act(db.transaction(STORE, mode).objectStore(STORE));
      request.onsuccess = () => resolve(request.result as T);
      request.onerror = () => resolve(undefined);
    } catch {
      resolve(undefined); // 存储满了、隐私模式：没有缓存照样能用
    }
  });
}

type Entry = { at: number; value: unknown };
const memory = new Map<string, unknown>();
const inflight = new Map<string, Promise<unknown>>();
/** 这一页里已经向服务器核对过的键。 */
const checked = new Set<string>();
/** 已交付、内容不会再变的运行。 */
const settled = new Set<string>();

async function save(key: string, value: unknown) {
  await idb("readwrite", (s) => s.put({ at: Date.now(), value } satisfies Entry, key));
  const keys = await idb<IDBValidKey[]>("readonly", (s) => s.getAllKeys());
  if (keys && keys.length > LIMIT) {
    const all = await idb<Entry[]>("readonly", (s) => s.getAll());
    const order = keys.map((k, i) => [k, all?.[i]?.at ?? 0] as const).sort((a, b) => a[1] - b[1]);
    for (const [k] of order.slice(0, keys.length - LIMIT)) await idb("readwrite", (s) => s.delete(k));
  }
}

const runOf = (key: string) => key.slice(key.indexOf(":") + 1);

/** 记下运行状态：已交付的运行，内存里已有的数据一并存本地。 */
export function noteStatus(runId: string, status: string | undefined) {
  if (status !== "delivered" || settled.has(runId)) return;
  settled.add(runId);
  for (const [key, value] of memory) if (runOf(key) === runId) void save(key, value);
}

/** 本地存的那份（先看内存，再看 IndexedDB）；没有返回 undefined。 */
export async function stored<T>(key: string): Promise<T | undefined> {
  if (memory.has(key)) return memory.get(key) as T;
  const entry = await idb<Entry>("readonly", (s) => s.get(key));
  if (entry && !memory.has(key)) memory.set(key, entry.value);
  return memory.get(key) as T | undefined;
}

/** 向服务器取，合并重复请求；已交付的运行这一页里只取一次，取到的存本地。键写成“种类:运行编号”。 */
export function load<T>(key: string, fetcher: () => Promise<T>): Promise<T> {
  const runId = runOf(key);
  if (settled.has(runId) && checked.has(key) && memory.has(key)) return Promise.resolve(memory.get(key) as T);
  const pending = inflight.get(key);
  if (pending) return pending as Promise<T>;
  const request = fetcher()
    .then((value) => {
      memory.set(key, value);
      checked.add(key);
      if (settled.has(runId)) void save(key, value);
      return value;
    })
    .finally(() => inflight.delete(key));
  inflight.set(key, request);
  return request;
}

/** 直接存一份（如运行结束时收齐的事件、看板树）。只存已交付的运行。 */
export function keep(key: string, value: unknown) {
  memory.set(key, value);
  if (settled.has(runOf(key))) void save(key, value);
}

/** 换账号或退出时清空。 */
export async function clearCache() {
  memory.clear();
  checked.clear();
  settled.clear();
  await idb("readwrite", (s) => s.clear());
}
