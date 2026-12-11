import { useSyncExternalStore } from "react";
import { clearCache } from "./runCache";

// 登录状态：令牌放在浏览器 localStorage，所有接口请求自动带上。
// 不登录也能看回放；提交、确认、重试要登录；配 API Key、加账号只给管理员。

export type Role = "admin" | "user";
export type User = { username: string; role: Role };
type Session = { token: string | null; user: User | null; ready: boolean; loginOpen: boolean; demo: boolean };

const KEY = "presales:token";
let session: Session = { token: readToken(), user: null, ready: false, loginOpen: false, demo: false };
const listeners = new Set<() => void>();

function readToken(): string | null {
  try {
    return localStorage.getItem(KEY);
  } catch {
    return null;
  }
}

function set(next: Partial<Session>) {
  session = { ...session, ...next };
  try {
    if (session.token) localStorage.setItem(KEY, session.token);
    else localStorage.removeItem(KEY);
  } catch {
    /* 隐私模式存不了：本页有效 */
  }
  if (session.ready) forgetOthers(session.user?.username ?? "");
  listeners.forEach((l) => l());
}

/** 本地缓存属于哪个身份：换了人（含登录、退出）就清掉，别人的数据不留在这台浏览器里。 */
const OWNER = "presales:cache-owner";
function forgetOthers(who: string) {
  try {
    if (localStorage.getItem(OWNER) === who) return;
    localStorage.setItem(OWNER, who);
  } catch {
    return;
  }
  void clearCache();
}

export const authStore = {
  get: () => session,
  signedIn: (token: string, user: User) => set({ token, user, ready: true, loginOpen: false }),
  restored: (user: User | null, demo = false) => set({ user, demo, token: user ? session.token : null, ready: true, ...(demo ? { loginOpen: false } : {}) }),
  signedOut: () => set({ token: null, user: null, ready: true }),
  /** 被锁住的输入框、按钮点一下就弹登录框。 */
  askLogin: () => { if (session.ready && !session.demo) set({ loginOpen: true }); },
  closeLogin: () => set({ loginOpen: false }),
  header: (): Record<string, string> => (session.token ? { Authorization: `Bearer ${session.token}` } : {}),
};

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** 当前登录的人（null = 没登录）和是否已向服务器核实过。 */
export function useAuth(): Session {
  return useSyncExternalStore(subscribe, authStore.get);
}
