import { expect, it } from "vitest";
import { parseReport } from "./RunDiagnosis";

it("把诊断 Markdown 拆成标题、段落、表格、列表", () => {
  const blocks = parseReport("# 运行诊断 RUN-1\n\n写作 8 节共 14 稿。\n\n## 逐节稿次\n\n| 小节 | 稿数 |\n|---|---:|\n| 11 | 1 |\n| 12 | 2 |\n\n- 篇幅建议 3\n- 缺图 1\n");
  expect(blocks.map((b) => b.kind)).toEqual(["heading", "text", "heading", "table", "list"]);
  expect(blocks[3]).toEqual({ kind: "table", rows: [["小节", "稿数"], ["11", "1"], ["12", "2"]] });
});
