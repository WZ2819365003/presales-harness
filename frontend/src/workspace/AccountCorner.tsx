import { Check, Copy, KeyRound, LockKeyhole, LogIn, LogOut, Terminal, Trash2, UserPlus, Users } from "lucide-react";
import { DropdownMenu } from "radix-ui";
import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { cn } from "@/lib/utils";
import { auth, type AccountRow, type Keys } from "../api";
import { authStore, useAuth, type Role } from "../auth";

const ROLE: Record<Role, string> = { admin: "管理员", user: "成员" };
const FIELD =
  "mt-1.5 h-10 w-full rounded-md border border-white/[0.09] bg-background/60 px-3 text-sm text-foreground outline-none transition-colors placeholder:text-muted-foreground/70 focus:border-primary/60";
const PRIMARY =
  "inline-flex h-10 items-center justify-center gap-2 rounded-md bg-primary px-4 text-sm font-medium text-primary-foreground transition-opacity hover:opacity-90 disabled:opacity-50";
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
                <Terminal className="size-4 text-muted-foreground" /> 命令行令牌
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
      <Sheet open={panel === "token"} close={() => setPanel(null)} title="命令行令牌" note="命令行要用令牌登录才能提交、续跑、评分。令牌只显示这一次，丢了就再生成一个。">
        <CliToken />
      </Sheet>
      <Sheet open={panel === "keys"} close={() => setPanel(null)} title="API Key" note="写作和画图各用一把。这里配的优先于服务器 .env；画图没配就沿用写作那把。保存后只显示末 4 位。">
        <KeysForm />
      </Sheet>
      <Sheet open={panel === "accounts"} close={() => setPanel(null)} title="账号管理" note="管理员能配 API Key、加删账号；成员能提交方案和续跑。">
        <AccountsForm self={user?.username ?? ""} />
      </Sheet>
    </div>
  );
}

function Sheet({ open, close, title, note, children }: { open: boolean; close: () => void; title: string; note: string; children: ReactNode }) {
  return (
    <Dialog open={open} onOpenChange={(o) => !o && close()}>
      <DialogContent className="w-[min(92vw,460px)]">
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

function CliToken() {
  const [label, setLabel] = useState("我的电脑");
  const [token, setToken] = useState("");
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState("");
  const make = () => auth.cliToken(label.trim() || "命令行").then((r) => setToken(r.token), (e: Error) => setError(e.message));
  const copy = () => navigator.clipboard.writeText(token).then(() => setCopied(true));
  if (!token)
    return (
      <div className="space-y-4">
        <label className="block text-[13px]">
          备注（哪台电脑用）
          <input className={FIELD} value={label} maxLength={80} onChange={(e) => setLabel(e.target.value)} />
        </label>
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        <button type="button" onClick={make} className={PRIMARY}>
          <Terminal className="size-4" /> 生成令牌
        </button>
      </div>
    );
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2 rounded-md border border-primary/30 bg-primary/[0.06] p-2.5">
        <code className="min-w-0 flex-1 truncate font-mono text-[12px]">{token}</code>
        <button type="button" onClick={copy} aria-label="复制令牌" className="flex size-8 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-white/[0.06] hover:text-foreground">
          {copied ? <Check className="size-4 text-success" /> : <Copy className="size-4" />}
        </button>
      </div>
      <div className="text-[13px] leading-6 text-muted-foreground">
        在终端运行下面这条，按提示粘贴令牌：
        <code className="mt-1.5 block rounded-md bg-background/70 px-3 py-2 font-mono text-[12px] text-foreground">uv run presales login</code>
      </div>
    </div>
  );
}

function KeysForm() {
  const [keys, setKeys] = useState<Keys | null>(null);
  const [draft, setDraft] = useState({ writer: "", image: "" });
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  useEffect(() => {
    auth.keys().then(setKeys, (e: Error) => setMessage({ ok: false, text: e.message }));
  }, []);
  const save = async (body: { writer?: string; image?: string }, done: string) => {
    setBusy(true);
    setMessage(null);
    try {
      setKeys(await auth.saveKeys(body));
      setDraft({ writer: "", image: "" });
      setMessage({ ok: true, text: done });
    } catch (e) {
      setMessage({ ok: false, text: e instanceof Error ? e.message : "保存失败。" });
    } finally {
      setBusy(false);
    }
  };
  const changed = Object.fromEntries(Object.entries(draft).filter(([, v]) => v.trim())) as { writer?: string; image?: string };
  const rows: { name: "writer" | "image"; label: string }[] = [
    { name: "writer", label: "写作（文本模型）" },
    { name: "image", label: "画图（生图模型）" },
  ];
  return (
    <form
      className="space-y-5"
      onSubmit={(e) => {
        e.preventDefault();
        void save(changed, "已保存，下一次调用起生效。");
      }}
    >
      {rows.map(({ name, label }) => {
        const state = keys?.[name];
        return (
          <div key={name}>
            <div className="flex items-baseline justify-between text-[13px]">
              <label htmlFor={`key-${name}`}>{label}</label>
              <span className="text-[11px] text-muted-foreground">
                {state ? (
                  <>
                    {state.origin}
                    {state.tail && <span className="ml-1.5 font-mono text-foreground/80">····{state.tail}</span>}
                  </>
                ) : (
                  "读取中"
                )}
              </span>
            </div>
            <input
              id={`key-${name}`}
              className={FIELD}
              type="password"
              autoComplete="off"
              placeholder="粘贴新的 key，留空不改"
              value={draft[name]}
              onChange={(e) => setDraft({ ...draft, [name]: e.target.value })}
            />
            {state?.origin === "网页配置" && (
              <button type="button" disabled={busy} onClick={() => void save({ [name]: "" }, "已清除网页配置，改用服务器 .env。")} className="mt-1.5 text-[12px] text-muted-foreground underline-offset-4 hover:text-foreground hover:underline">
                清除网页配置
              </button>
            )}
          </div>
        );
      })}
      {message && <p role={message.ok ? "status" : "alert"} className={cn("text-sm", message.ok ? "text-success" : "text-destructive")}>{message.text}</p>}
      <button type="submit" disabled={busy || Object.keys(changed).length === 0} className={PRIMARY}>
        <KeyRound className="size-4" /> {busy ? "保存中……" : "保存"}
      </button>
    </form>
  );
}

function AccountsForm({ self }: { self: string }) {
  const [rows, setRows] = useState<AccountRow[]>([]);
  const [form, setForm] = useState({ username: "", password: "", role: "user" as Role });
  const [error, setError] = useState("");
  const load = () => auth.accounts().then(setRows, (e: Error) => setError(e.message));
  useEffect(() => {
    void load();
  }, []);
  const add = async (e: FormEvent) => {
    e.preventDefault();
    setError("");
    try {
      await auth.addAccount(form.username.trim(), form.password, form.role);
      setForm({ username: "", password: "", role: "user" });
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
        <fieldset className="flex gap-4 text-[13px]">
          <legend className="sr-only">角色</legend>
          {(["user", "admin"] as Role[]).map((role) => (
            <label key={role} className="flex items-center gap-1.5">
              <input type="radio" name="role" checked={form.role === role} onChange={() => setForm({ ...form, role })} className="accent-[var(--primary)]" />
              {ROLE[role]}
            </label>
          ))}
        </fieldset>
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        <button type="submit" className={PRIMARY}>
          <UserPlus className="size-4" /> 添加账号
        </button>
      </form>
    </div>
  );
}
