import { KeyRound, LockKeyhole, LogIn, LogOut, Terminal, Trash2, UserPlus, Users } from "lucide-react";
import { DropdownMenu } from "radix-ui";
import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { cn } from "@/lib/utils";
import { auth, type AccountRow } from "../api";
import { authStore, useAuth, type Role } from "../auth";
import { ConnectPanel } from "./account/ConnectPanel";
import { KeysPanel } from "./account/KeysPanel";
import { FIELD as BASE_FIELD, PRIMARY } from "./account/ui";

const ROLE: Record<Role, string> = { admin: "管理员", user: "成员" };
const FIELD = `mt-1.5 ${BASE_FIELD}`;
const ITEM =
  "flex cursor-default items-center gap-2.5 rounded-md px-2.5 py-2 text-[13px] outline-none data-[highlighted]:bg-white/[0.07]";

type Panel = "token" | "keys" | "accounts" | null;

function Avatar({ name, admin }: { name: string; admin: boolean }) {
  return (
    <span className={cn("avatar-ring relative flex size-8 shrink-0 items-center justify-center rounded-full", admin && "avatar-ring-admin")}>
      <span className="relative z-10 flex size-[30px] items-center justify-center rounded-full bg-sidebar font-mono text-[13px] uppercase">
        {name.slice(0, 1)}
      </span>
    </span>
  );
}

/** 左下角：没登录显示“登录”；登录后是头像和菜单（命令行令牌；管理员另有 API Key 和账号管理）。 */
export function AccountCorner({ collapsed }: { collapsed: boolean }) {
  const { user, ready, loginOpen } = useAuth();
  const [panel, setPanel] = useState<Panel>(null);
  useEffect(() => {
    void auth.restore();
  }, []);

  return (
    <div className={cn("border-t border-white/[0.06]", collapsed ? "flex justify-center py-3" : "p-3")}>
      {!user ? (
        <button
          type="button"
          onClick={authStore.askLogin}
          disabled={!ready}
          aria-label="登录"
          title={collapsed ? "登录" : undefined}
          className={cn(
            "flex items-center gap-2.5 rounded-lg text-sm transition-colors hover:bg-white/[0.06]",
            collapsed ? "size-9 justify-center text-muted-foreground" : "w-full px-3 py-2.5",
          )}
        >
          <LockKeyhole className="size-4 text-muted-foreground" />
          {!collapsed && (
            <>
              <span className="min-w-0 flex-1 text-left">
                <span className="block text-foreground">登录</span>
                <span className="block text-[11px] text-muted-foreground">没登录只能看回放</span>
              </span>
              <LogIn className="size-4 text-muted-foreground" />
            </>
          )}
        </button>
      ) : (
        <DropdownMenu.Root>
          <DropdownMenu.Trigger
            className={cn(
              "flex items-center gap-2.5 rounded-lg text-left transition-colors outline-none hover:bg-white/[0.06] focus-visible:ring-2 focus-visible:ring-ring data-[state=open]:bg-white/[0.07]",
              collapsed ? "p-0.5" : "w-full px-2 py-2",
            )}
            aria-label={`账号 ${user.username}`}
          >
            <Avatar name={user.username} admin={user.role === "admin"} />
            {!collapsed && (
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[13px] leading-5">{user.username}</span>
                <span className="block text-[11px] text-muted-foreground">{ROLE[user.role]}</span>
              </span>
            )}
          </DropdownMenu.Trigger>
          <DropdownMenu.Portal>
            <DropdownMenu.Content
              side="top"
              align="start"
              sideOffset={8}
              className="dark z-50 w-60 rounded-lg border border-white/[0.09] bg-popover p-1.5 text-foreground shadow-[0_16px_48px_-16px_rgb(0_0_0/0.9)] data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:slide-in-from-bottom-1"
            >
              <div className="px-2.5 pt-1.5 pb-2 text-[11px] text-muted-foreground">
                已登录 <span className="text-foreground">{user.username}</span>
              </div>
              <DropdownMenu.Item className={ITEM} onSelect={() => setPanel("token")}>
                <Terminal className="size-4 text-muted-foreground" /> 命令行与 AI 接入
              </DropdownMenu.Item>
              {user.role === "admin" && (
                <>
                  <DropdownMenu.Item className={ITEM} onSelect={() => setPanel("keys")}>
                    <KeyRound className="size-4 text-muted-foreground" /> API Key（写作、画图）
                  </DropdownMenu.Item>
                  <DropdownMenu.Item className={ITEM} onSelect={() => setPanel("accounts")}>
                    <Users className="size-4 text-muted-foreground" /> 账号管理
                  </DropdownMenu.Item>
                </>
              )}
              <DropdownMenu.Separator className="my-1 h-px bg-white/[0.06]" />
              <DropdownMenu.Item className={ITEM} onSelect={() => void auth.logout()}>
                <LogOut className="size-4 text-muted-foreground" /> 退出登录
              </DropdownMenu.Item>
            </DropdownMenu.Content>
          </DropdownMenu.Portal>
        </DropdownMenu.Root>
      )}

      <LoginDialog open={loginOpen && !user} />
      <Sheet wide open={panel === "token"} close={() => setPanel(null)} title="命令行与 AI 接入" note="生成一个令牌，就能在终端用 presales 命令，或者让 Claude、Cursor 等 AI 直接帮你提交和查看方案。">
        <ConnectPanel />
      </Sheet>
      <Sheet wide open={panel === "keys"} close={() => setPanel(null)} title="API Key 设置" note="写作和画图各一组。这里配的优先于服务器 .env；留空的项用默认值。改完先点“测试连接”，再保存。">
        <KeysPanel />
      </Sheet>
      <Sheet open={panel === "accounts"} close={() => setPanel(null)} title="账号管理" note="这里只能添加成员：能提交方案、续跑。管理员账号只能在服务器上用命令行建。">
        <AccountsForm self={user?.username ?? ""} />
      </Sheet>
    </div>
  );
}

function Sheet({ open, close, title, note, wide, children }: { open: boolean; close: () => void; title: string; note: string; wide?: boolean; children: ReactNode }) {
  return (
    <Dialog open={open} onOpenChange={(o) => !o && close()}>
      <DialogContent className={cn(wide ? "w-[min(94vw,620px)]" : "w-[min(92vw,460px)]", "max-h-[88vh] overflow-y-auto")}>
        <DialogTitle>{title}</DialogTitle>
        <DialogDescription>{note}</DialogDescription>
        <div className="mt-5">{open && children}</div>
      </DialogContent>
    </Dialog>
  );
}

function LoginDialog({ open }: { open: boolean }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await auth.login(username.trim(), password);
      setPassword("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "登录失败，请重试。");
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog open={open} onOpenChange={(o) => !o && authStore.closeLogin()}>
      <DialogContent>
        <DialogTitle>登录工作台</DialogTitle>
        <DialogDescription>登录后可以提交方案、确认开写和续跑。不登录也能看所有回放。</DialogDescription>
        <form onSubmit={submit} className="mt-5 space-y-4">
          <label className="block text-[13px]">
            账号
            <input className={FIELD} value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" autoFocus required />
          </label>
          <label className="block text-[13px]">
            密码
            <input className={FIELD} type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" required />
          </label>
          {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
          <button type="submit" disabled={busy || !username.trim() || !password} className={cn(PRIMARY, "w-full")}>
            {busy ? "正在登录……" : "登录"}
          </button>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function AccountsForm({ self }: { self: string }) {
  const [rows, setRows] = useState<AccountRow[]>([]);
  const [form, setForm] = useState({ username: "", password: "" });
  const [error, setError] = useState("");
  const load = () => auth.accounts().then(setRows, (e: Error) => setError(e.message));
  useEffect(() => {
    void load();
  }, []);
  const add = async (e: FormEvent) => {
    e.preventDefault();
    setError("");
    try {
      await auth.addAccount(form.username.trim(), form.password);
      setForm({ username: "", password: "" });
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "添加失败。");
    }
  };
  const remove = async (name: string) => {
    if (!window.confirm(`删除账号 ${name}？它的登录和命令行令牌会一起失效。`)) return;
    await auth.removeAccount(name).catch((err: Error) => setError(err.message));
    await load();
  };
  return (
    <div className="space-y-5">
      <ul className="max-h-48 divide-y divide-white/[0.05] overflow-y-auto rounded-md border border-white/[0.07]">
        {rows.map((r) => (
          <li key={r.username} className="flex items-center gap-3 px-3 py-2">
            <span className="min-w-0 flex-1 truncate text-[13px]">{r.username}</span>
            <span className="text-[11px] text-muted-foreground">{ROLE[r.role]}</span>
            {r.username !== self ? (
              <button type="button" onClick={() => void remove(r.username)} aria-label={`删除 ${r.username}`} className="flex size-7 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-destructive/10 hover:text-destructive">
                <Trash2 className="size-3.5" />
              </button>
            ) : (
              <span className="w-7 text-center text-[11px] text-muted-foreground">我</span>
            )}
          </li>
        ))}
      </ul>
      <form onSubmit={add} className="space-y-3">
        <div className="grid grid-cols-2 gap-3">
          <label className="block text-[13px]">
            账号
            <input className={FIELD} value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} autoComplete="off" required />
          </label>
          <label className="block text-[13px]">
            初始密码（至少 8 位）
            <input className={FIELD} type="password" minLength={8} value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} autoComplete="new-password" required />
          </label>
        </div>
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        <button type="submit" className={PRIMARY}>
          <UserPlus className="size-4" /> 添加成员
        </button>
      </form>
    </div>
  );
}
