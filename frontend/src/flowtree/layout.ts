// 简单的嵌套盒子布局（第一期不上 ELK）：容器按 layout 横排或竖排子节点，顶边对齐。
// 输入只有树的结构（父子、顺序、横竖），与具体工作流无关。

import { childrenOf, type FlowNode, type FlowState } from "./core";

export const LEAF = { w: 208, h: 68 };
const HEADER = 38;
const PAD = 12;
const GAP = { row: 44, column: 10 };
const TOP_GAP = 56;
const EMPTY = { w: 232, h: 124 };

export type Box = { id: string; parent: string | null; x: number; y: number; w: number; h: number; node: FlowNode; container: boolean };

/** 每个节点的位置（相对父容器）和大小；顶层从左到右排。 */
export function layout(state: FlowState): Box[] {
  const boxes: Box[] = [];
  const size = new Map<string, { w: number; h: number }>();

  const measure = (node: FlowNode): { w: number; h: number } => {
    const kids = childrenOf(state, node.id);
    let result: { w: number; h: number };
    if (node.kind === "task") result = LEAF;
    else if (kids.length === 0) result = EMPTY;
    else {
      const sizes = kids.map(measure);
      const gap = GAP[node.layout];
      const inner =
        node.layout === "row"
          ? { w: sizes.reduce((s, k) => s + k.w, 0) + gap * (sizes.length - 1), h: Math.max(...sizes.map((k) => k.h)) }
          : { w: Math.max(...sizes.map((k) => k.w)), h: sizes.reduce((s, k) => s + k.h, 0) + gap * (sizes.length - 1) };
      result = { w: inner.w + PAD * 2, h: inner.h + HEADER + PAD };
    }
    size.set(node.id, result);
    return result;
  };

  const place = (node: FlowNode, x: number, y: number) => {
    const own = size.get(node.id)!;
    const kids = childrenOf(state, node.id);
    boxes.push({ id: node.id, parent: node.parent, x, y, w: own.w, h: own.h, node, container: node.kind !== "task" });
    let cx = PAD;
    let cy = HEADER;
    for (const kid of kids) {
      const k = size.get(kid.id)!;
      // 竖排时子节点撑满容器宽度，看起来是整齐的一列
      if (node.layout === "column") size.set(kid.id, { w: own.w - PAD * 2, h: k.h });
      place(kid, cx, cy);
      if (node.layout === "row") cx += k.w + GAP.row;
      else cy += k.h + GAP.column;
    }
  };

  const roots = childrenOf(state, null);
  roots.forEach(measure);
  let x = 0;
  for (const root of roots) {
    place(root, x, 0);
    x += size.get(root.id)!.w + TOP_GAP;
  }
  return boxes;
}

/** 结构签名：只在节点增删、父子或大小变化时才变，用来决定要不要重新铺满视口。 */
export function signature(boxes: Box[]): string {
  return boxes.map((b) => `${b.id}:${b.w}x${b.h}`).join("|");
}
