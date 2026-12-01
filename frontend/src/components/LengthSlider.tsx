import type { LengthScale, Tier } from "../api";

export function nearestTier(scale: LengthScale, value: number): Tier | undefined {
  return [...scale.tiers].sort((a, b) => Math.abs(a.目标 - value) - Math.abs(b.目标 - value))[0];
}

export function LengthSlider(props: {
  scale: LengthScale;
  value: number;
  onChange: (value: number) => void;
}) {
  const { scale, value, onChange } = props;
  const tier = nearestTier(scale, value);
  const at = (target: number) => ((target - scale.min) / (scale.max - scale.min)) * 100;
  return (
    <div className="field">
      <label htmlFor="length">篇幅</label>
      <div className="length-value">
        <strong>{value.toLocaleString("zh-CN")} 字</strong>
        {tier && <span className="tier">接近“{tier.档}”档，至少 {tier.图下限} 张图</span>}
      </div>
      <input
        id="length"
        type="range"
        min={scale.min}
        max={scale.max}
        step={100}
        value={value}
        onChange={(e) => onChange(Number(e.target.value))}
        list="length-tiers"
      />
      <datalist id="length-tiers">
        {scale.tiers.map((t) => (
          <option key={t.档} value={t.目标} label={t.档} />
        ))}
      </datalist>
      <div className="ticks" aria-hidden="true">
        {scale.tiers.map((t) => (
          <span key={t.档} style={{ left: `${at(t.目标)}%` }} className={t === tier ? "on" : undefined}>
            <button type="button" className="link" tabIndex={-1} onClick={() => onChange(t.目标)}>
              {t.档}
            </button>
          </span>
        ))}
      </div>
      {tier && tier.参照.length > 0 && (
        <p className="refs">成果库里同档的方案：{tier.参照.join("；")}</p>
      )}
    </div>
  );
}
