import { useEffect, useState } from "react";

/**
 * 认可一条“待确认”的内容要点两下：第一下说清楚要认可的是什么，第二下才生效，几秒不点就复原。
 * 防止把模型填错的数（比如被备注里的指令改成的“1 元”）顺手点过去。
 */
export function AcceptButton({ what, onAccept }: { what: string; onAccept: () => void }) {
  const [armed, setArmed] = useState(false);
  useEffect(() => {
    if (!armed) return;
    const timer = window.setTimeout(() => setArmed(false), 4000);
    return () => window.clearTimeout(timer);
  }, [armed]);
  return (
    <div className="accept">
      <button
        type="button"
        className={armed ? "armed" : "link"}
        onClick={() => (armed ? onAccept() : setArmed(true))}
      >
        {armed ? `再点一次，确认“${what}”无误` : "我核对过，认可这一条"}
      </button>
    </div>
  );
}
