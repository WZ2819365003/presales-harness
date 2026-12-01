import { useEffect, useMemo, useRef, useState } from "react";
import { api, saveOptions, type Estimate, type LengthScale, type RunOptions } from "../api";
import { LengthSlider } from "../components/LengthSlider";
import { go } from "../router";

const ACCEPT = [".md", ".docx", ".pptx", ".xlsx", ".doc", ".ppt", ".xls"];
const MAX_FILES = 10;
const MAX_MB = 20;
const MAX_TEXT = 20000;
const IMAGE_MODES: [RunOptions["images"], string][] = [
  ["cache-first", "有缓存就复用"],
  ["cache-only", "只用缓存，不花钱"],
  ["generate", "全部重新生成"],
  ["placeholder", "占位图"],
];

const sizeOf = (bytes: number) =>
  bytes > 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)} MB` : `${Math.ceil(bytes / 1024)} KB`;

export function NewPage() {
  const [text, setText] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [dragging, setDragging] = useState(false);
  const [scale, setScale] = useState<LengthScale | null>(null);
  const [options, setOptions] = useState<RunOptions>({
    length: 20000,
    writer: "doubao",
    images: "cache-first",
    budget_yuan: null,
  });
  const [estimate, setEstimate] = useState<Estimate | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const picker = useRef<HTMLInputElement>(null);

  useEffect(() => {
    api
      .lengthScale()
      .then((s) => {
        setScale(s);
        setOptions((o) => ({ ...o, length: s.default }));
      })
      .catch((e: Error) => setError(e.message));
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      api.estimate(options).then(setEstimate).catch(() => setEstimate(null));
    }, 300);
    return () => window.clearTimeout(timer);
  }, [options.length, options.writer, options.images]);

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
    setFiles((old) => [...old, ...Array.from(list).filter((f) => !old.some((o) => o.name === f.name))]);
  };

  const canSubmit = !busy && !fileProblem && text.length <= MAX_TEXT && (text.trim() || files.length);

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      const intake = await api.createIntake(text, files);
      saveOptions(intake.id, options);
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
          粘贴客户交底或上传资料。系统先把原文逐段抽出来、记下出处，整理成交底草稿后由你核对，确认了才开始写。
        </p>
      </div>
      {error && <div className="alert error">{error}</div>}
      <div className="compose">
        <div>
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
        </div>

        <aside className="settings" aria-label="这一轮怎么跑">
          {scale && (
            <LengthSlider
              scale={scale}
              value={options.length}
              onChange={(length) => setOptions((o) => ({ ...o, length }))}
            />
          )}
          <div className="field">
            <label>写作模型</label>
            <div className="row">
              {(["doubao", "deepseek"] as const).map((w) => (
                <label key={w} className="choice">
                  <input
                    type="radio"
                    name="writer"
                    checked={options.writer === w}
                    onChange={() => setOptions((o) => ({ ...o, writer: w }))}
                  />
                  {w === "doubao" ? "豆包" : "DeepSeek"}
                </label>
              ))}
            </div>
          </div>
          <div className="field">
            <label>配图</label>
            <div className="row">
              {IMAGE_MODES.map(([mode, name]) => (
                <label key={mode} className="choice">
                  <input
                    type="radio"
                    name="images"
                    checked={options.images === mode}
                    onChange={() => setOptions((o) => ({ ...o, images: mode }))}
                  />
                  {name}
                </label>
              ))}
            </div>
          </div>
          <div className="field">
            <label htmlFor="budget">
              单轮预算 <span className="hint">（元，超过就自动停）</span>
            </label>
            <input
              id="budget"
              type="number"
              min={0.5}
              step={0.5}
              placeholder={estimate ? `默认 ${estimate.budget_per_run}` : ""}
              value={options.budget_yuan ?? ""}
              onChange={(e) =>
                setOptions((o) => ({ ...o, budget_yuan: e.target.value ? Number(e.target.value) : null }))
              }
            />
          </div>
          {estimate && (
            <div className="estimate">
              <div>
                预计花费 <span className="yuan">约 {estimate.yuan.toFixed(2)} 元</span>
              </div>
              <p className="hint">
                文字 {estimate.text.toFixed(2)} 元，图 {estimate.images.toFixed(2)} 元。{estimate.basis}
              </p>
            </div>
          )}
          <div className="field" style={{ marginTop: 18, marginBottom: 0 }}>
            <button type="button" className="primary" disabled={!canSubmit} onClick={submit}>
              {busy ? "正在提取……" : "提取原文"}
            </button>
            <span className="hint">这一步只在本机解析文件，不调用模型、不花钱。</span>
          </div>
        </aside>
      </div>
    </>
  );
}
