import { expect, it } from "vitest";
import { parse } from "./router";

it("解析页面路由", () => {
  expect(parse("")).toEqual({ page: "workspace", id: null });
  expect(parse("#/tasks")).toEqual({ page: "workspace", id: null });
  expect(parse("#/tasks/RUN-1")).toEqual({ page: "workspace", id: "RUN-1" });
  expect(parse("#/intakes/IN-20261201-X")).toEqual({ page: "intake", id: "IN-20261201-X" });
});

it("旧地址转到工作台", () => {
  expect(parse("#/new")).toEqual({ page: "workspace", id: null });
  expect(parse("#/runs")).toEqual({ page: "workspace", id: null });
  expect(parse("#/runs/RUN-1")).toEqual({ page: "workspace", id: "RUN-1" });
  expect(parse("#/board/RUN-1")).toEqual({ page: "workspace", id: "RUN-1" });
});

it("opens an archived task directly in replay mode", () => {
  expect(parse("#/tasks/RUN-1/replay")).toEqual({ page: "workspace", id: "RUN-1", replay: true });
});
