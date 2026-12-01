import { useMemo, useRef, useState } from "react";
import { api } from "../api";
import { go } from "../router";

const ACCEPT = [".md", ".docx", ".pptx", ".xlsx", ".doc", ".ppt", ".xls"];
const MAX_FILES = 10;
const MAX_MB = 20;
const MAX_TEXT = 20000;
const sizeOf = (bytes: number) =>
  bytes > 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)} MB` : `${Math.ceil(bytes / 1024)} KB`;

export function NewPage() {
  const [text, setText] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const picker = useRef<HTMLInputElement>(null);

  const fileProblem = useMemo(() => {
    if (files.length > MAX_FILES) return `一次最多 ${MAX_FILES} 个附件。`;
    const big = files.find((f) => f.size > MAX_MB * 1024 * 1024);
    if (big) return `${big.name} 超过 ${MAX_MB} MB。`;
    const odd = files.find((f) => !ACCEPT.some((s) => f.name.toLowerCase().endsWith(s)));
    if (odd) return `${odd.name}：只收 ${ACCEPT.join("、")}。`;
    return null;
  }, [files]);

  const addFiles = (list: FileList | null) => {
    if (!list) return;
    const selected = Array.from(list);
    setFiles((old) => [...old, ...selected.filter((f) => !old.some((o) => o.name === f.name))]);
  };

  const canSubmit = !busy && !fileProblem && text.length <= MAX_TEXT && (text.trim() || files.length);

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      const intake = await api.createIntake(text, files);
      go(`/intakes/${intake.id}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  };

  return (
    <>
      <div className="page-head">
        <h1>新建方案</h1>
        <p className="lede">
          粘贴交底或上传资料，提取原文后即可开始整理。
        </p>
      </div>
      {error && <div className="alert error">{error}</div>}
      <div className="intake-compose">
        <div className="field">
          <label htmlFor="brief">客户交底</label>
          <textarea
            id="brief"
            rows={14}
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder="现状、目标、边界、测算口径……直接粘贴即可，不用整理格式。"
          />
          <span className={`counter${text.length > MAX_TEXT ? " over" : ""}`}>
            {text.length.toLocaleString("zh-CN")} / {MAX_TEXT.toLocaleString("zh-CN")} 字
          </span>
        </div>
        <div className="field">
          <label>附件</label>
          <div
            className={`drop${dragging ? " active" : ""}`}
            onDragOver={(e) => {
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragging(false);
              addFiles(e.dataTransfer.files);
            }}
          >
            把 Word、PPT、Excel 或 .md 拖到这里，或{" "}
            <button type="button" className="link" onClick={() => picker.current?.click()}>
              选择文件
            </button>
            <div className="hint">
              最多 {MAX_FILES} 个，每个不超过 {MAX_MB} MB；旧格式会自动转换。招标文件、历史案例也可以一起放，系统按角色决定读多少。
            </div>
            <input
              ref={picker}
              type="file"
              multiple
              hidden
              accept={ACCEPT.join(",")}
              onChange={(e) => {
                addFiles(e.target.files);
                e.target.value = "";
              }}
            />
          </div>
          {files.length > 0 && (
            <ul className="files">
              {files.map((f) => (
                <li key={f.name}>
                  <span>{f.name}</span>
                  <span className="size">{sizeOf(f.size)}</span>
                  <button
                    type="button"
                    className="link"
                    onClick={() => setFiles((old) => old.filter((o) => o !== f))}
                  >
                    移除
                  </button>
                </li>
              ))}
            </ul>
          )}
          {fileProblem && <div className="alert error">{fileProblem}</div>}
        </div>
        <button type="button" className="primary" disabled={!canSubmit} onClick={submit}>
          {busy ? "正在提取……" : "提取原文"}
        </button>
      </div>
    </>
  );
}
