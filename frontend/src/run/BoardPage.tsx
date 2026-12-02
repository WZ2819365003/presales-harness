import { BoardShell } from "@/board/BoardShell";
import { Playback } from "@/board/Playback";
import { useBoardProps } from "./RunBoardView";
import { useRunBoard } from "./useRunBoard";

function Notice({ children }: { children: React.ReactNode }) {
  return (
    <div className="dark flex min-h-screen items-center justify-center bg-background px-8 text-foreground">
      <div className="max-w-md text-center text-sm leading-6 text-muted-foreground">{children}</div>
    </div>
  );
}

/** 整页运行看板：进行中的运行实时跟随，已结束的运行可以回放。只吃结构化事件。 */
export function BoardPage({ id }: { id: string }) {
  const board = useRunBoard(id);
  const props = useBoardProps(id, board);
  const { meta } = board;
  if (board.error) return <Notice>读取运行失败：{board.error}</Notice>;
  if (!meta || !props) return <Notice>正在读取运行……</Notice>;
  if (!board.structured) {
    return (
      <Notice>
        这一轮运行早于结构化事件（2026-12-02 之前），没有看板数据。<br />
        <a className="text-primary underline-offset-4 hover:underline" href={`#/runs/${id}`}>回到运行详情</a>
      </Notice>
    );
  }
  const live = !board.terminal;
  return (
    <BoardShell
      {...props}
      eyebrow={
        <>
          <span className="inline-flex items-center gap-2">
            {live && <span className="size-1.5 animate-pulse rounded-full bg-primary motion-reduce:animate-none" />}
            {live ? "实时运行" : "运行回放"}
          </span>
          <span className="h-px w-6 bg-border" />
          <a href={`#/tasks/${id}`} className="hover:text-foreground">{id}</a>
        </>
      }
      title={meta.name}
      subtitle={`${meta.customer}，${meta.writer === "doubao" ? "豆包 Seed 2.1 Pro" : meta.writer} 写作，目标 ${meta.length.toLocaleString()} 字${meta.experiment ? `，实验 ${meta.experiment}` : ""}`}
      controls={board.terminal ? <Playback {...board.replay} duration={board.duration} /> : undefined}
      footer="看板只读结构化事件：每个步骤、每稿检查结论、每次模型调用的上下文和用量都由后端在发生时推送；已结束的运行按同一份事件回放。"
    />
  );
}
