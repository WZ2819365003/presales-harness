import { useEffect, useMemo, useRef } from "react";
import type { Block, Layer } from "../api";
import { segments } from "../trace";

export const ROLES = ["客户交底", "测算表", "招标文件", "技术规范", "历史案例", "其他"];
const LAYER_TEXT: Record<Layer, string> = {
  L2: "整理时读了全文",
  L1: "整理时只读了要点（标题、表格、含数字的段落）",
  L0: "整理时只读了索引",
};

export type Focus = { ids: string[]; values: number[] };

export function SourcePanel(props: {
  blocks: Block[];
  roles: Record<string, string>;
  layers?: Record<string, Layer>;
  focus: Focus;
  onRole?: (file: string, role: string) => void;
}) {
  const { blocks, roles, layers, focus, onRole } = props;
  const panel = useRef<HTMLDivElement>(null);
  const files = useMemo(() => {
    const grouped = new Map<string, Block[]>();
    blocks.forEach((b) => grouped.set(b.file, [...(grouped.get(b.file) ?? []), b]));
    return [...grouped.entries()];
  }, [blocks]);

  useEffect(() => {
    const first = focus.ids[0];
    if (!first || !panel.current) return;
    const target = panel.current.querySelector(`#src-${first}`);
    const smooth = window.matchMedia("(prefers-reduced-motion: no-preference)").matches;
    target?.scrollIntoView({ block: "center", behavior: smooth ? "smooth" : "auto" });
  }, [focus]);

  return (
    <div className="sources" ref={panel} aria-label="原文与出处">
      {files.map(([file, items]) => (
        <div key={file}>
          <div className="file">
            <h3>{file}</h3>
            {onRole ? (
              <select
                aria-label={`${file} 的角色`}
                value={roles[file] ?? "其他"}
                onChange={(e) => onRole(file, e.target.value)}
                style={{ width: "auto" }}
              >
                {ROLES.map((r) => (
                  <option key={r}>{r}</option>
                ))}
              </select>
            ) : (
              <span className="hint">{roles[file]}</span>
            )}
            {layers?.[file] && <span className="layer">{LAYER_TEXT[layers[file]]}</span>}
          </div>
          {items.map((b) => {
            const on = focus.ids.includes(b.id);
            return (
              <div key={b.id} id={`src-${b.id}`} className={`source-block ${b.kind}${on ? " focus" : ""}`}>
                <div className="where">
                  {b.id}　{b.locator}
                </div>
                {segments(b.text, on ? focus.values : []).map((s, i) =>
                  s.hit ? (
                    <mark key={i} className="num">
                      {s.text}
                    </mark>
                  ) : (
                    <span key={i}>{s.text}</span>
                  ),
                )}
              </div>
            );
          })}
        </div>
      ))}
    </div>
  );
}

export function SourceChips(props: {
  ids: string[];
  values: number[];
  focus: Focus;
  onFocus: (focus: Focus) => void;
}) {
  const { ids, values, focus, onFocus } = props;
  if (ids.length === 0) return <span className="hint">没有出处</span>;
  return (
    <>
      {ids.map((id) => (
        <button
          key={id}
          type="button"
          className="src"
          aria-pressed={focus.ids.includes(id) && focus.ids.length === ids.length}
          title="在右侧原文里找到这一段"
          onClick={() => onFocus({ ids, values })}
        >
          {id}
        </button>
      ))}
    </>
  );
}
