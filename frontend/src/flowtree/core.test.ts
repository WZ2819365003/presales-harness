import { describe, expect, it } from "vitest";
import { applyPatch, emptyReplica, receive, type Envelope, type Replica } from "./core";
import { layout } from "./layout";
import power from "./fixtures/power-price.json";
import presales from "./fixtures/presales-replay.json";

const fixtures = { presales: presales.events as Envelope[], power: power.events as Envelope[] };

function play(events: Envelope[]): Replica {
  let replica = emptyReplica;
  for (const e of events) [replica] = receive(replica, e);
  return replica;
}

describe.each(Object.entries(fixtures))("%s 工作流", (_, events) => {
  it("按序应用每一条，版本连续，最后整棵树完成", () => {
    let replica = emptyReplica;
    for (const e of events) {
      const [next, outcome] = receive(replica, e);
      expect(outcome).toBe("applied");
      expect(next.state!.version).toBe(e.seq);
      replica = next;
    }
    expect(replica.state!.status).toBe("done");
  });

  it("重复事件丢掉，结果不变", () => {
    const noisy = events.flatMap((e, i) => (i % 3 === 0 ? [e, e, events[Math.max(0, i - 2)]!] : [e]));
    expect(play(noisy)).toEqual(play(events));
  });

  it("缺号要求重取快照；拿到快照后接着收", () => {
    // 跳过一条后面紧跟着增量的增量（后面若是快照，接收端直接追上，不需要重取）
    const candidates = events.filter(
      (e, i) => e.event.type === "STATE_DELTA" && events[i + 1]?.event.type === "STATE_DELTA",
    );
    const gap = candidates[Math.floor(candidates.length / 2)]!.seq;
    let replica = emptyReplica;
    const outcomes = [];
    for (const e of events) {
      if (e.seq === gap) continue;
      const [next, outcome] = receive(replica, e);
      outcomes.push(outcome);
      replica = next;
      if (outcome === "resync") break;
    }
    expect(outcomes).toContain("resync");
    const full = play(events);
    const [after] = receive(replica, { seq: full.seq, event: { type: "STATE_SNAPSHOT", snapshot: full.state! } });
    expect(after).toEqual(full);
  });

  it("每个前缀都能布局：子节点都落在父容器里", () => {
    let replica = emptyReplica;
    for (const e of events) {
      [replica] = receive(replica, e);
      const boxes = layout(replica.state!);
      const byId = new Map(boxes.map((b) => [b.id, b]));
      expect(boxes).toHaveLength(Object.keys(replica.state!.nodes).length);
      for (const b of boxes) {
        if (!b.parent) continue;
        const p = byId.get(b.parent)!;
        expect(b.x + b.w).toBeLessThanOrEqual(p.w);
        expect(b.y + b.h).toBeLessThanOrEqual(p.h);
      }
    }
  });
});

it("两个工作流的结构确实不同（同一套组件渲染）", () => {
  const a = play(fixtures.presales).state!;
  const b = play(fixtures.power).state!;
  expect(Object.keys(a.nodes)).not.toEqual(Object.keys(b.nodes));
  expect(Object.values(b.nodes).some((n) => n.origin === "runtime")).toBe(true);
});

it("补丁拒绝不安全路径", () => {
  const doc = { nodes: { a: { s: 1 } } };
  expect(() => applyPatch(doc, [{ op: "add", path: "/nodes/__proto__", value: {} }])).toThrow();
  expect(() => applyPatch(doc, [{ op: "add", path: "/nodes/a", value: {} }])).toThrow();
  expect(() => applyPatch(doc, [{ op: "replace", path: "/nodes/b/s", value: 2 }])).toThrow();
  expect(applyPatch(doc, [{ op: "replace", path: "/nodes/a/s", value: 2 }]).nodes.a.s).toBe(2);
  expect(doc.nodes.a.s).toBe(1);
});
