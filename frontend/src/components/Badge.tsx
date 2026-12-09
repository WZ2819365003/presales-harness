const LABELS: Record<string, [string, string]> = {
  ok: ["已核对", "ok"],
  待确认: ["待确认", "pending"],
  用户确认: ["已人工确认", "user"],
  自动采用: ["已自动采用", "idle"],
  extracted: ["已提取", "idle"],
  drafting: ["整理中", "run"],
  drafted: ["待确认草稿", "pending"],
  confirmed: ["已开跑", "ok"],
  queued: ["排队中", "idle"],
  writing: ["写作中", "run"],
  publishing: ["出 Word 中", "run"],
  diagnosing: ["诊断中", "run"],
  delivered: ["已交付", "ok"],
  ready: ["已交付", "ok"],
  failed: ["失败", "fail"],
  error: ["失败", "fail"],
  budget_halted: ["因预算暂停", "pending"],
  outline_review: ["待确认大纲", "pending"],
  edit_review: ["待确认修改单", "pending"],
};

export function Badge({ status }: { status: string }) {
  const [text, tone] = LABELS[status] ?? [status, "idle"];
  return <span className={`badge ${tone}`}>{text}</span>;
}
