import { Terminal, Trash2 } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { auth, type CliTokenRow } from "../../api";
import { CopyButton, Code, FIELD, Notice, PRIMARY, SecretInput } from "./ui";

const PLACEHOLDER = "<你的令牌>";

function when(iso: string | null) {
  return iso ? new Date(iso).toLocaleString("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "";
}

/** 命令行令牌 + 接到 AI 客户端（MCP）的教程。 */
export function ConnectPanel() {
  const [token, setToken] = useState("");
  return (
    <div className="space-y-6">
      <TokenSection token={token} setToken={setToken} />
      <Guide token={token} />
    </div>
  );
}

function TokenSection({ token, setToken }: { token: string; setToken: (t: string) => void }) {
  const [rows, setRows] = useState<CliTokenRow[]>([]);
  const [label, setLabel] = useState("我的电脑");
  const [error, setError] = useState("");
  const load = () => auth.cliTokens().then(setRows, (e: Error) => setError(e.message));
  useEffect(() => {
    void load();
  }, []);
  const make = async () => {
    setError("");
    try {
      setToken((await auth.cliToken(label.trim() || "命令行")).token);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "生成失败。");
    }
  };
  const revoke = async (row: CliTokenRow) => {
    if (!window.confirm(`吊销“${row.label ?? "命令行"}”？用这个令牌的命令行和 AI 客户端会立刻失效。`)) return;
    await auth.revokeCliToken(row.id).catch((e: Error) => setError(e.message));
    await load();
  };
  return (
    <section>
      <h3 className="text-sm font-medium">令牌</h3>
      <p className="mt-0.5 text-[12px] text-muted-foreground">命令行和 AI 客户端都用它登录，权限和你的账号一样。长期有效，不用了就吊销。</p>
      {token ? (
        <div className="mt-3 space-y-2">
          <div className="flex items-center gap-1.5">
            <div className="min-w-0 flex-1">
              <SecretInput readOnly value={token} aria-label="新令牌" onFocus={(e) => e.currentTarget.select()} className="border-primary/40 bg-primary/[0.06]" />
            </div>
            <CopyButton text={token} label="复制令牌" />
          </div>
          <p className="text-[12px] text-warning">只显示这一次，关掉就看不到了。下面的命令和配置已经自动填好这个令牌。</p>
        </div>
      ) : (
        <div className="mt-3 flex gap-2">
          <input className={FIELD} value={label} maxLength={80} onChange={(e) => setLabel(e.target.value)} aria-label="备注（哪台电脑用）" placeholder="备注：哪台电脑用" />
          <button type="button" onClick={() => void make()} className={`${PRIMARY} shrink-0`}>
            <Terminal className="size-4" /> 生成令牌
          </button>
        </div>
      )}
      {error && <div className="mt-2"><Notice ok={false}>{error}</Notice></div>}
      {rows.length > 0 && (
        <ul className="mt-3 divide-y divide-white/[0.05] rounded-md border border-white/[0.07]">
          {rows.map((r) => (
            <li key={r.id} className="flex items-center gap-3 px-3 py-2 text-[12px]">
              <span className="min-w-0 flex-1 truncate text-[13px] text-foreground">{r.label ?? "命令行"}</span>
              <span className="text-muted-foreground">
                建于 {when(r.created)} · {r.last_used ? `最近用 ${when(r.last_used)}` : "还没用过"}
              </span>
              <button type="button" onClick={() => void revoke(r)} aria-label={`吊销 ${r.label ?? "命令行"}`} title="吊销" className="flex size-7 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-destructive/10 hover:text-destructive">
                <Trash2 className="size-3.5" />
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function Steps({ children }: { children: ReactNode }) {
  return <ol className="mt-3 list-decimal space-y-3.5 pl-5 text-[13px] leading-6 marker:text-muted-foreground">{children}</ol>;
}

function Guide({ token }: { token: string }) {
  const origin = window.location.origin;
  const mcp = `${origin}/mcp`;
  const t = token || PLACEHOLDER;
  const mask = (s: string) => (token ? s.replaceAll(token, `${token.slice(0, 8)}…`) : s);
  const local = /^https?:\/\/(localhost|127\.0\.0\.1|\[::1\])(:|$)/.test(origin);
  const plainHttp = origin.startsWith("http://") && !local;

  const cliLogin = `uv run presales login --api ${origin}`;
  const cliPaste = `pbpaste | uv run presales login --api ${origin} --token-stdin`;
  const claudeCode = `claude mcp add --transport http presales ${mcp} \\\n  --header "Authorization: Bearer ${t}"`;
  const desktop = JSON.stringify(
    {
      mcpServers: {
        presales: {
          command: "npx",
          args: ["-y", "mcp-remote", mcp, "--header", "Authorization:${AUTH}", ...(plainHttp ? ["--allow-http"] : [])],
          env: { AUTH: `Bearer ${t}` },
        },
      },
    },
    null,
    2,
  );
  const cursor = JSON.stringify({ mcpServers: { presales: { url: mcp, headers: { Authorization: `Bearer ${t}` } } } }, null, 2);

  return (
    <section>
      <h3 className="text-sm font-medium">怎么接</h3>
      <p className="mt-0.5 text-[12px] text-muted-foreground">
        {token ? "复制下面对应的命令或配置即可。" : "先在上面生成令牌，下面的命令和配置会自动填好；不生成的话把 <你的令牌> 换成自己的。"}
      </p>
      <Tabs defaultValue="cli" className="mt-3">
        <TabsList className="w-full">
          <TabsTrigger value="cli">命令行</TabsTrigger>
          <TabsTrigger value="claude-code">Claude Code</TabsTrigger>
          <TabsTrigger value="desktop">Claude 桌面版</TabsTrigger>
          <TabsTrigger value="cursor">Cursor 等</TabsTrigger>
        </TabsList>

        <TabsContent value="cli">
          <Steps>
            <li>
              打开终端，进入本项目目录（装了 <code className="font-mono text-[12px]">uv</code> 的那台电脑）。
            </li>
            <li>
              运行这条，按提示粘贴令牌、回车：
              <Code text={cliLogin} />
              <span className="text-[12px] text-muted-foreground">Mac 上已经复制了令牌的话，也可以一步到位：</span>
              <Code text={cliPaste} />
            </li>
            <li>
              确认登上了：
              <Code text="uv run presales whoami" />
              之后 <code className="font-mono text-[12px]">presales run</code>、续跑、评分等命令就能用了。令牌存在本机 <code className="font-mono text-[12px]">~/.config/presales/</code>，只有你自己能读；退出用 <code className="font-mono text-[12px]">uv run presales logout</code>。
            </li>
          </Steps>
        </TabsContent>

        <TabsContent value="claude-code">
          <Steps>
            <li>
              在终端运行（只要运行一次，以后每次开 Claude Code 都在）：
              <Code text={claudeCode} shown={mask(claudeCode)} />
            </li>
            <li>
              打开 Claude Code，输入 <code className="font-mono text-[12px]">/mcp</code>，看到 presales 显示已连接就好了。
            </li>
            <li>直接用中文说，比如“列出我最近的方案任务”“给某银行写一份数据中台方案，写完把 Word 链接给我”。</li>
          </Steps>
        </TabsContent>

        <TabsContent value="desktop">
          <Steps>
            <li>
              电脑上要有 Node.js（终端里 <code className="font-mono text-[12px]">node -v</code> 能出版本号）。桌面版通过 mcp-remote 这个小工具转接。
            </li>
            <li>
              打开 Claude 桌面版 → 设置 → 开发者 → 编辑配置，把下面这段合并进 <code className="font-mono text-[12px]">claude_desktop_config.json</code>（原来没有内容就整段替换）。也可以直接下载：
              <Code text={desktop} shown={mask(desktop)} file="claude_desktop_config.json" />
            </li>
            <li>完全退出桌面版再打开，输入框下方的工具列表里出现 presales 就能用了。</li>
          </Steps>
        </TabsContent>

        <TabsContent value="cursor">
          <Steps>
            <li>
              Cursor：把下面这段放进 <code className="font-mono text-[12px]">~/.cursor/mcp.json</code>（或项目里的 <code className="font-mono text-[12px]">.cursor/mcp.json</code>）。也可以直接下载：
              <Code text={cursor} shown={mask(cursor)} file="mcp.json" />
            </li>
            <li>
              其他支持 MCP 的客户端（Windsurf、Cline、Codex 等）填同样两样：地址 <code className="font-mono text-[12px]">{mcp}</code>，请求头 <code className="font-mono text-[12px]">Authorization: Bearer 令牌</code>，传输方式选 Streamable HTTP。
            </li>
          </Steps>
        </TabsContent>
      </Tabs>
      <p className="mt-4 text-[12px] leading-5 text-muted-foreground">
        AI 能做的事：列任务、看进度、读各章正文、拿 Word 下载链接、提交新方案（会花钱）。配置文件里有令牌，别发给别人；泄露了就在上面吊销。
      </p>
    </section>
  );
}
