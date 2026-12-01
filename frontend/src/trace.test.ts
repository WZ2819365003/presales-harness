import { describe, expect, it } from "vitest";
import { numbersIn, segments } from "./trace";

describe("数字溯源", () => {
  it("按单位折算", () => {
    expect(numbersIn("可迁移电量 48 万 kWh")).toContain(480000);
    expect(numbersIn("折现率 8%")).toContain(0.08);
    expect(numbersIn("共 1,200 台")).toContain(1200);
  });

  it("原文里对上的数字被标出来", () => {
    const parts = segments("系统总投资 84 万元，折旧 10 年", [840000]);
    expect(parts.filter((p) => p.hit).map((p) => p.text.trim())).toEqual(["84 万"]);
    expect(parts.map((p) => p.text).join("")).toBe("系统总投资 84 万元，折旧 10 年");
  });
});
