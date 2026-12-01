#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""配图引擎——草稿里的 `[IMAGE: 描述 | 图名]` 是图描述的**唯一真源**。

## 为什么有这个脚本

本轮（某港区项目）实测踩过：生图提示词写在 `中间件/生图提示词.md` 喂 codex，
正文里另写一份 `[IMAGE: 描述 | 图名]` 喂读者与渲染器，**两份描述已经不一致**
（问题清单 3.4）。同一件事写两处、改一处不带另一处，是必然漂移的结构。

本脚本把这条路掰直：**描述只写在草稿里**，生图从草稿抽，通用尾缀（生图范式.md
的「通用铁律」与「版式饱满」段）由脚本拼，作者不必也不该在描述里重复它们。
另建提示词文件的做法就此作废——见 `assets/contracts/图像资产契约.md`。

## 引擎是可插拔的后端，占位是一等公民

`配置/项目配置.json` 的 `AI生图.provider` ∈ `none | codex | minirouter`：

| provider | 行为 |
|---|---|
| `none`（缺省） | 只列清单、**退出 0**。带描述的占位框是**合法终态**，不是失败态 |
| `codex` | 逐张顺序调 Codex CLI 内置 image_gen（禁并发；抢共享目录会出重复图） |
| `minirouter` | 调 minirouter `/v1/images/generations`（key 只读环境变量，不落盘） |

写这行时（2026-09-07）**两个真后端都不可用**：codex CLI 无 usage、minirouter
图像通道已停。所以 `none` 不是降级路径而是主路径——出件必须在无引擎时也走得通。

## 用法

    # ① 列清单（任何 provider 都先跑这个）
    python3 lib/scripts/gen_image.py --draft 草稿/*.md
    # ② 生成（真花钱/花额度，须 AI生图.启用=true 且带 --go）
    python3 lib/scripts/gen_image.py --draft 草稿/*.md --go [--apply]
    # ③ 回填（不调引擎：已存在的 png 就地改写为 [IMAGE_ASSET:]，幂等）
    python3 lib/scripts/gen_image.py --draft 草稿/*.md --apply

文件名由「章序号_图序」派生：`素材库/AI生图/fig<章号>_<章内图序>.png`。
**图序按章内全部图标记（`[IMAGE:]` 与 `[IMAGE_ASSET:]` 一起）的文档序数算**，
与 `generate_docx.js` 的图注编号同源——所以回填一半也不会让剩下的号漂移，
`--apply` 因此是幂等的。

退出码（见 assets/contracts/闸协议.md）：
    0 正常（含 provider=none 只列清单）
    1 `--strict-desc` 时有描述过短（<60 汉字）——提示级
    2 生图失败 / 开关未开却 --go / 参数或文件错误
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
HARNESS_ROOT = HERE.parent.parent
PARADIGM = HARNESS_ROOT / "assets" / "presets" / "生图范式.md"

# 描述合格线：≥60 汉字。低于此数的描述生不出可用的图（"架构图"三个字模型只能瞎猜），
# 也不足以让读者从占位框里看懂这里本该是什么——占位是一等公民，占位文案就得能读。
def _min_desc_zh() -> int:
    """图描述最少汉字——真源是 颗粒度基准.json 的 报告体.图描述最少汉字（B4 的 RS-022
    「图描述过短」与本脚本 IG-001 是同一判据的两个入口，阈值只此一份；读不到时退回 60）。"""
    try:
        import json as _json
        d = _json.loads((HERE.parents[1] / "assets" / "contracts" / "颗粒度基准.json").read_text(encoding="utf-8"))
        v = d.get("报告体", {}).get("图描述最少汉字")
        v = v.get("值") if isinstance(v, dict) else v
        return int(v) if v else 60
    except Exception:  # noqa: BLE001
        return 60


MIN_DESC_ZH = _min_desc_zh()

# 类型前缀可选：`[IMAGE: 数据图。描述 | 图名]`。不写也行（现有草稿都不写），
# 只用于决定尾缀走"版式饱满"还是"坐标轴齐全"，不影响描述本身。
TYPES = ("架构图", "分层图", "流程图", "关系图", "数据图", "实况图", "示意图", "效果图")

# 范式五「实物拓扑效果图」：不写类型前缀时按描述自动识别（等距 + 效果图）。
# 识别后换专用尾缀、落 JPG——照片级画面存 PNG 单张 3MB，整份 docx 会超发送上限。
SCENE_RE = re.compile(r"^\s*等距.*效果图", re.S)


def resolve_type(typ: str | None, desc: str) -> str | None:
    """显式类型优先；未写时，描述以「等距」开头且含「效果图」的判为效果图。"""
    if typ:
        return typ
    return "效果图" if SCENE_RE.search(desc or "") else None
_TYPE_ALT = "|".join(TYPES)

IMG_RE = re.compile(
    r"\[IMAGE:\s*(?:(" + _TYPE_ALT + r")。)?([^\]|]+?)(?:\s*\|\s*([^\]]+))?\]")
ASSET_RE = re.compile(r"\[IMAGE_ASSET:\s*([^\]|]+?)(?:\s*\|\s*([^\]]+))?\]")
MARKER_RE = re.compile(r"\[IMAGE(?:_ASSET)?:[^\]]*\]", re.I)

ZH_RE = re.compile(r"[一-鿿]")

# 目录别名：项目内目录名正在由 config/ 迁往 配置/，两种都要认（同 _paths._DIR_ALIASES）。
_DIR_ALIASES = {"配置": ("配置", "config"), "草稿": ("草稿",), "素材库": ("素材库",)}


# ─── 通用尾缀：从 生图范式.md 抽，不在这里再写一份 ─────────────────────────
# 范式文件是契约（已进 check_contract_integrity 的 TRACKED）。尾缀在此硬编码会变成
# 第二真源，改了范式不带脚本——正是 3.4 要治的病。故运行时抽取，抽不到才回落并告警。
_FALLBACK_LAW = ("全中文标注不得有乱码或英文、16:9 横版、要素简洁文字少、"
                 "布局工整逻辑清晰、图中不加标题（标题只在图注）。")
_FALLBACK_LAYOUT = ("版式必须饱满：主体内容占画布宽度 90% 以上、高度 90% 以上，"
                    "四周外边距不超过画布高度的 4%；同级元素等宽铺满可用空间、"
                    "间距不超过元素宽度的 6%；相邻分组之间不留空带；"
                    "严禁大面积空白与孤岛式小方块。")
# 配色约定（范式文件"配色约定"节）——三类图共用，写成一句可直接进提示词。
PALETTE = ("企业蓝配色：深蓝 #1F4E79、中蓝 #2E75B6、浅蓝 #BDD7EE，文字中性灰 #595959，"
           "仅关键处用暖橙 #ED7D31 强调，色相不超过三个，禁彩虹配色与高饱和大面积铺色。")
# 范式三（数据分析图）不套"版式饱满"那套色块几何，它的硬要求是刻度与单位。
DATA_CLAUSE = ("白色绘图区配浅灰网格线，坐标轴、刻度、单位、图例齐全，"
               "不套任何界面外壳、不加导航栏或指标卡。")
# 生图铁律第一条（范式文件"两条通用硬约束·一"）：交给 codex 的指令必须以它开头。
NO_CODE_DRAWING = ("必须调用 image_gen 工具生成图片，"
                   "严禁编写任何 Python／PIL／matplotlib／SVG／sips／cairo／graphviz 代码绘图。")


def _paradigm_text() -> str:
    try:
        return PARADIGM.read_text(encoding="utf-8")
    except OSError:
        return ""


def _clean(s: str) -> str:
    """去 markdown 记号与换行，保留字间空格（"16:9 横版"不该被压成"16:9横版"）。"""
    return re.sub(r"\s+", " ", re.sub(r"[*>]", "", s)).strip()


def suffix_parts() -> tuple[str, str, list[str]]:
    """(通用铁律, 版式饱满, 告警列表)——从 生图范式.md 抽，抽不到回落。

    只取铁律那一句（到第一个句号为止）：其后的「提示词须自包含、≥35 中文字」
    是写给作者的要求，不是写给生图模型的，塞进提示词只会变成噪声。
    """
    text = _paradigm_text()
    warn: list[str] = []
    m = re.search(r"通用铁律（每条提示词必带）：(.+?)。", text, re.S)
    law = (_clean(m.group(1)) + "。") if m else ""
    if not law:
        law = _FALLBACK_LAW
        warn.append("生图范式.md 里没抽到「通用铁律」段——尾缀已回落到脚本内置副本，"
                    "两处可能已漂移，请核对 assets/presets/生图范式.md")
    m = re.search(r"(版式必须饱满：.+?)(?:\n\s*\n|$)", text, re.S)
    layout = _clean(m.group(1)) if m else ""
    if not layout:
        layout = _FALLBACK_LAYOUT
        warn.append("生图范式.md 里没抽到「版式必须饱满」段——同上")
    return law, layout, warn


_FALLBACK_SCENE = ("整体为干净的商务科技风三维效果图，类似电力行业投标方案中的系统效果图；浅蓝灰渐变背景；"
                   "企业蓝为主色，数据流青色，指令流橙色，主要对象配白底圆角标签卡（小图标加中文名称）；"
                   "画面饱满，主体占画布90%以上；16:9横版。")


def scene_clause() -> str:
    """效果图尾缀：从 生图范式.md 范式五「效果图尾缀：」一行抽，抽不到回落。"""
    m = re.search(r"^效果图尾缀：(.+)$", _paradigm_text(), re.M)
    return _clean(m.group(1)) if m else _FALLBACK_SCENE


def build_prompt(desc: str, typ: str | None) -> str:
    """描述 + 通用尾缀。作者只写描述，尾缀一律由脚本拼——描述里别重复写。

    效果图（范式五）不拼"版式饱满"几何与企业蓝三色配色：那两段是为框图写的，
    压在三维实景上会把画面拉回扁平色块（深圳地铁项目实测）。"""
    law, layout, _ = suffix_parts()
    body = desc.strip().rstrip("。")
    if resolve_type(typ, desc) == "效果图":
        return f"{body}。\n\n{law}\n{scene_clause()}"
    tail = DATA_CLAUSE if typ == "数据图" else layout
    return f"{body}。\n\n{law}\n{tail}\n{PALETTE}"


def compress_scene(out: Path, max_w: int = 1600, quality: int = 88) -> None:
    """效果图落盘后统一转 JPG：宽 ≤1600px、质量 88。后端写出来的可能是 PNG 字节，
    这里按内容重编码，不信扩展名。缺 PIL 时保持原样（只是体积大）。"""
    try:
        from PIL import Image
    except ImportError:
        return
    im = Image.open(out).convert("RGB")
    if im.width > max_w:
        im = im.resize((max_w, round(im.height * max_w / im.width)), Image.LANCZOS)
    im.save(out, format="JPEG", quality=quality, optimize=True)


# ─── 项目定位与配置 ────────────────────────────────────────────────────────
def _sub(root: Path, kind: str) -> Path:
    """按逻辑名取项目子目录（兼容 config/ 与 配置/），都不在时返回规范名。"""
    for n in _DIR_ALIASES[kind]:
        if (root / n).is_dir():
            return root / n
    return root / _DIR_ALIASES[kind][0]


def project_root(draft: Path) -> Path:
    """由草稿路径反推项目根——**不读 .current_project**。

    测试与并行项目都要能各自成立，绑死全局活动项目会让"给哪份草稿生图"这件事
    取决于一个跟参数无关的全局状态。草稿一律在 <项目>/草稿/ 下，父之父即项目根。
    """
    p = draft.resolve().parent
    if p.name in _DIR_ALIASES["草稿"]:
        return p.parent
    return p


def load_config(root: Path) -> dict:
    f = _sub(root, "配置") / "项目配置.json"
    if not f.exists():
        return {}
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise SystemExit(f"❌ {f} 不是合法 JSON：{e}")


def ai_settings(cfg: dict) -> dict:
    a = cfg.get("AI生图") or {}
    return {
        "provider": (a.get("provider") or "none").strip().lower(),
        "启用": bool(a.get("启用")),
        "size": a.get("尺寸") or "1536x1024",
        "quality": a.get("质量") or "low",
        "model": a.get("模型") or "gpt-image-2",
        "codex_bin": a.get("codex二进制") or os.environ.get("CODEX_BIN") or "codex",
        "codex_model": a.get("codex模型") or "",
        "api_base": a.get("接口地址") or "https://minirouter.vip/v1",
    }


def chapter_no(draft: Path, cfg: dict) -> int:
    """章号：优先按 项目配置.章节 的 draft 字段对上，其次取文件名前导数字。"""
    name = draft.name
    for sec in (cfg.get("章节") or {}).values():
        if isinstance(sec, dict) and sec.get("draft") == name:
            try:
                return int(sec.get("章号"))
            except (TypeError, ValueError):
                pass
    m = re.match(r"^(\d+)", name)
    return int(m.group(1)) if m else 0


# ─── 扫描：草稿是描述的唯一真源 ────────────────────────────────────────────
class Fig:
    """一条图标记。序 = 章内全部图标记的文档序数（含已回填的 IMAGE_ASSET）。"""

    __slots__ = ("章", "序", "图名", "描述", "类型", "标记", "已回填", "资产路径", "草稿")

    def __init__(self, 章, 序, 图名, 描述, 类型, 标记, 已回填, 资产路径, 草稿):
        self.章, self.序, self.图名, self.描述 = 章, 序, 图名, 描述
        self.类型, self.标记, self.已回填 = 类型, 标记, 已回填
        self.资产路径, self.草稿 = 资产路径, 草稿

    @property
    def 汉字数(self) -> int:
        return len(ZH_RE.findall(self.描述 or ""))

    @property
    def 文件名(self) -> str:
        ext = "jpg" if resolve_type(self.类型, self.描述) == "效果图" else "png"
        return f"fig{self.章}_{self.序}.{ext}"

    @property
    def 相对路径(self) -> str:
        return f"素材库/AI生图/{self.文件名}"

    def as_dict(self) -> dict:
        return {"草稿": self.草稿.name, "章": self.章, "序": self.序,
                "图名": self.图名, "类型": self.类型, "描述": self.描述,
                "描述汉字数": self.汉字数, "已回填": self.已回填,
                "文件名": self.文件名, "资产路径": self.资产路径}


def scan(draft: Path, cfg: dict) -> list[Fig]:
    text = draft.read_text(encoding="utf-8")
    ch = chapter_no(draft, cfg)
    out: list[Fig] = []
    for i, m in enumerate(MARKER_RE.finditer(text), 1):
        raw = m.group(0)
        a = ASSET_RE.match(raw)
        if a:
            out.append(Fig(ch, i, (a.group(2) or "").strip(), "", None, raw,
                           True, a.group(1).strip(), draft))
            continue
        g = IMG_RE.match(raw)
        if g:
            out.append(Fig(ch, i, (g.group(3) or "").strip(), g.group(2).strip(),
                           g.group(1), raw, False, None, draft))
    return out


def collect(drafts: list[Path]) -> tuple[Path, dict, list[Fig]]:
    root = project_root(drafts[0])
    cfg = load_config(root)
    figs: list[Fig] = []
    for d in sorted(drafts):
        figs.extend(scan(d, cfg))
    return root, cfg, figs


# ─── 清单 ──────────────────────────────────────────────────────────────────
def print_list(figs: list[Fig], st: dict, root: Path) -> int:
    thin = 0
    print(f"项目 {root.name} ｜ provider={st['provider']} ｜ 启用={st['启用']} "
          f"｜ 共 {len(figs)} 张（已回填 {sum(1 for f in figs if f.已回填)}）")
    print(f"{'章':>3} {'序':>3}  {'状态':<6} {'汉字':>4}  图名 / 描述")
    for f in figs:
        if f.已回填:
            print(f"{f.章:>3} {f.序:>3}  {'已回填':<6} {'-':>4}  "
                  f"{f.图名 or '(无图名)'} ← {f.资产路径}")
            continue
        n = f.汉字数
        short = n < MIN_DESC_ZH
        thin += short
        flag = "描述过短" if short else "待生成"
        print(f"{f.章:>3} {f.序:>3}  {flag:<6} {n:>4}  {f.图名 or '(无图名)'}")
        print(f"{'':>9}→ {f.文件名} ← {f.描述[:60]}…")
        if short:
            print(f"{'':>9}⚠ 描述仅 {n} 汉字（<{MIN_DESC_ZH}）——"
                  f"生不出可用的图，占位框也读不懂，回草稿补元素/布局/突出项")
    for w in suffix_parts()[2]:
        print(f"⚠ {w}")
    return thin


# ─── 生成后端 ──────────────────────────────────────────────────────────────
def _codex_prompt(prompt: str, out: Path) -> str:
    """Codex 指令：铁律开头（不写它有相当概率自作主张写脚本画图）+ 绝对落点结尾
    （不指定落点时 codex 每次自选位置和名字，按 mtime 收图会漏会错配）。"""
    return (f"{NO_CODE_DRAWING}\n\n{prompt}\n\n"
            f"生成后把最终图片保存为 {out}，覆盖同名文件，不要另存别处、不要改名。")


def _codex_why(err: str, out: str) -> str:
    """从 codex 输出里认出真实失败原因，认不出再给兜底猜测。

    原先一律报「多半是走了 SVG/脚本绘图」，再附上 stderr 的最后 400 字。
    2026-09-24 实测：真因是「Your workspace is out of credits」，但尾部 400 字
    恰好截到了 skill 上下文预算的提示，报错读起来像是提示词出了问题——
    一次额度用尽被读成了一次绘图方式错误。额度类失败要换号或等待，
    绘图方式类失败要改提示词，两种处置完全不同，不能共用一句猜测。
    """
    text = err + "\n" + out
    rules = [
        (("out of credits",), "额度用尽（workspace out of credits）——换号或等额度恢复，不是提示词问题"),
        (("usage_limit_reached", "429 Too Many Requests"), "用量达到上限（429 usage_limit_reached）——换号或等额度恢复"),
        # 不认 AuthRequiredError：codex 每次都会打印 context7 等 MCP 插件的鉴权噪声，
        # 与生图成败无关，认了就会把任何未识别故障都误报成「认证失败」。
        (("not logged in", "Please run `codex login`", "401 Unauthorized"), "认证失败——检查 codex 登录状态"),
        (("timed out", "ETIMEDOUT", "ECONNRESET", "network"), "网络异常——重跑一次通常即可"),
    ]
    import re as _re
    for keys, why in rules:
        if any(k.lower() in text.lower() for k in keys):
            m = _re.search(r'"resets_in_seconds":\s*(\d+)', text)
            if m:
                why += f"，约 {int(m.group(1)) / 3600:.1f} 小时后恢复"
            return why
    return "原因未识别（常见为改走 SVG/脚本绘图）；输出尾部：" + text.strip()[-300:]


def gen_codex(prompt: str, out: Path, st: dict) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.setdefault("CODEX_HOME", str(Path.home() / ".codex"))
    cmd = [st["codex_bin"], "exec", "--skip-git-repo-check",
           "--sandbox", "danger-full-access"]
    if st["codex_model"]:
        cmd += ["-m", st["codex_model"]]
    cmd.append(_codex_prompt(prompt, out))
    try:
        # stdin 必须给 /dev/null——否则 codex exec 等 stdin 挂死（实测）。
        r = subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=900)
    except FileNotFoundError:
        raise RuntimeError(f"找不到 codex 二进制「{st['codex_bin']}」："
                           f"设 AI生图.codex二进制 为真实绝对路径（alias 不算）")
    except subprocess.TimeoutExpired:
        raise RuntimeError("codex 超时（900s）")
    if not out.exists():
        raise RuntimeError(f"codex 未产出 {out.name}：{_codex_why(r.stderr or '', r.stdout or '')}")


def _curl(args: list[str]) -> dict:
    # 走 curl 不走 urllib：Cloudflare 按 TLS 指纹掐 Python 客户端（投标侧实测）。
    r = subprocess.run(["curl", "-sS", "--http1.1", "--max-time", "300", *args],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"curl 失败：{r.stderr.strip()[:300]}")
    try:
        return json.loads(r.stdout)
    except json.JSONDecodeError:
        raise RuntimeError(f"接口返回非 JSON：{r.stdout[:300]}")


def gen_minirouter(prompt: str, out: Path, st: dict) -> None:
    key = os.environ.get("MINIROUTER_API_KEY", "").strip()
    if not key:
        raise RuntimeError("环境变量 MINIROUTER_API_KEY 为空——密钥只从环境读，不落盘")
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {"model": st["model"], "prompt": prompt, "n": 1,
               "size": st["size"], "quality": st["quality"]}
    resp = _curl(["-X", "POST", f"{st['api_base']}/images/generations",
                  "-H", f"Authorization: Bearer {key}",
                  "-H", "Content-Type: application/json",
                  "-d", json.dumps(payload, ensure_ascii=False)])
    d = (resp.get("data") or [{}])[0]
    if d.get("b64_json"):
        out.write_bytes(base64.b64decode(d["b64_json"]))
    elif d.get("url"):
        r = subprocess.run(["curl", "-sSL", "--max-time", "300", "-o", str(out), d["url"]],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"下载图片失败：{r.stderr.strip()[:200]}")
    else:
        raise RuntimeError(f"接口响应无图：{json.dumps(resp, ensure_ascii=False)[:300]}")


PROVIDERS = {"codex": gen_codex, "minirouter": gen_minirouter}


def _读留痕(outdir: Path) -> dict:
    """生成留痕：png → 当初喂给引擎的描述。缺失或损坏一律当空，不挡出图。"""
    import json as _json
    p = outdir / "生成留痕.json"
    if not p.exists():
        return {}
    try:
        return _json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def generate(figs: list[Fig], root: Path, st: dict) -> list[tuple[Fig, str]]:
    """逐张顺序生成——禁并发。并发会从共享目录抢到错文件，产出重复图（投标侧实测）。

    「文件在就跳过」曾把重画需求静默吃掉：把 `[IMAGE_ASSET:]` 改回带新描述的
    `[IMAGE:]` 想重画，旧 png 还躺在盘上，于是跳过生成、直接回填旧图——正文改了、
    图没改，而 `--apply` 之后描述又从草稿消失，再也查不出来。2026-09-19 某县改版
    实测：16 张里 11 张被这样跳过。判据因此改为「文件在**且**描述与留痕一致」才跳过。
    """
    fn = PROVIDERS[st["provider"]]
    outdir = _sub(root, "素材库") / "AI生图"
    fails: list[tuple[Fig, str]] = []
    todo = [f for f in figs if not f.已回填]
    留 = _读留痕(outdir)
    for i, f in enumerate(todo, 1):
        out = outdir / f.文件名
        if out.exists():
            旧 = str((留.get(f.文件名) or {}).get("描述") or "")
            if not 旧 or 旧.strip() == (f.描述 or "").strip():
                print(f"[{i}/{len(todo)}] 跳过 {f.文件名}（已存在，描述未变）")
                continue
            tag = "（描述已变，重画）"
        else:
            tag = ""
        print(f"[{i}/{len(todo)}] {f.图名 or '(无图名)'} → {f.文件名} …{tag}", flush=True)
        try:
            fn(build_prompt(f.描述, f.类型), out, st)
            if resolve_type(f.类型, f.描述) == "效果图":
                compress_scene(out)
            print(f"   ✅ {out.stat().st_size // 1024} KB")
        except Exception as e:  # noqa: BLE001 —— 失败逐张记账，不中断整批
            fails.append((f, str(e)[:200]))
            print(f"   ⚠ {e}")
    return fails


# ─── 回填：幂等 ────────────────────────────────────────────────────────────
def apply_assets(drafts: list[Path], root: Path, cfg: dict) -> tuple[int, list[Fig]]:
    """把已生成 png 对应的 `[IMAGE:]` 就地改写为 `[IMAGE_ASSET:]`。

    幂等靠序号口径保证：序 = 章内全部图标记的文档序数，回填不增删标记，
    所以第二次跑时剩下的占位仍算出同一个 figN_M，不重复改、不漂移。
    缺 png 的占位一律不动——占位是合法终态。
    """
    imgdir = _sub(root, "素材库") / "AI生图"
    done, miss = 0, []
    for d in sorted(drafts):
        text = d.read_text(encoding="utf-8")
        orig = text
        记: list = []
        for f in scan(d, cfg):
            if f.已回填:
                continue
            if not (imgdir / f.文件名).exists():
                miss.append(f)
                continue
            name = f" | {f.图名}" if f.图名 else ""
            text = text.replace(f.标记, f"[IMAGE_ASSET: {f.相对路径}{name}]", 1)
            记.append(f)
            done += 1
        if text != orig:
            d.write_text(text, encoding="utf-8")
        # 留痕里的草稿指纹必须取「回填之后」的内容：回填本身会改写这份 md，
        # 若在改写前取指纹，每张刚生成的图都会立刻被判成「比草稿旧」。
        for f in 记:
            _记留痕(imgdir, f, d, text)
    return done, miss


def 草稿指纹(text: str) -> str:
    """草稿正文的指纹。图标记本身不计入——把 `[IMAGE:]` 回填成 `[IMAGE_ASSET:]`
    只是换了个写法，不是内容变了，不该让同章其它图全体变「旧」。"""
    import hashlib
    body = re.sub(r"\[IMAGE(_ASSET)?:[^\]]*\]", "", text)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


def _记留痕(imgdir: Path, f, draft: Path, text: str) -> None:
    """把「这张 png 是照哪段描述生出来的」记下来。

    2026-09-12 某县项目实测的洞：回填成 `[IMAGE_ASSET:]` 那一刻，生成它的描述
    就从仓库里消失了。后来正文按客户意见删掉了「超融合算力底座」与一切与上一版的
    对比，**五张图里仍然印着这些字**——正文改了、图没改，而任何一道内容闸都看不见
    图里的文字（口语闸、事实闸、案例闸扫的都是 md）。留痕把图的文字重新变成可扫描的
    文本，check_figure_provenance 据此判「图比草稿旧」与「图里出现了禁用表述」。
    """
    import json as _json
    from datetime import datetime as _dt
    lp = imgdir / "生成留痕.json"
    try:
        rec = _json.loads(lp.read_text(encoding="utf-8")) if lp.exists() else {}
    except Exception:
        rec = {}          # 留痕损坏不该挡住出图，重建即可
    rec[f.文件名] = {"图名": f.图名, "描述": f.描述, "草稿": draft.name,
                     "草稿指纹": 草稿指纹(text),
                     "回填时间": _dt.now().strftime("%Y-%m-%d %H:%M:%S")}
    lp.write_text(_json.dumps(rec, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                  encoding="utf-8")


# ─── 入口 ──────────────────────────────────────────────────────────────────
def expand(paths: list[str]) -> list[Path]:
    out: list[Path] = []
    for s in paths:
        p = Path(s)
        if p.is_dir():
            out.extend(sorted(p.glob("*.md")))
        elif p.exists():
            out.append(p)
        else:
            raise SystemExit(f"❌ 草稿不存在：{p}")
    if not out:
        raise SystemExit("❌ --draft 未匹配到任何 md 文件")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="配图引擎：描述唯一真源在草稿 [IMAGE:]，后端可插拔（none/codex/minirouter）")
    ap.add_argument("--draft", nargs="+", required=True, help="草稿 md 路径（可多个/可给目录）")
    ap.add_argument("--go", action="store_true", help="真调引擎生成（默认只列清单）")
    ap.add_argument("--apply", action="store_true",
                    help="把已存在 png 的占位改写为 [IMAGE_ASSET:]（幂等；可单独用）")
    ap.add_argument("--strict-desc", action="store_true",
                    help="有描述过短（<60 汉字）时返 1（提示级，见 闸清单.pending/C3.json）")
    ap.add_argument("--json", action="store_true", help="清单以 JSON 输出，供机器消费")
    ap.add_argument("--force", action="store_true", help="AI生图.启用=false 时仍允许 --go")
    a = ap.parse_args(argv)

    drafts = expand(a.draft)
    root, cfg, figs = collect(drafts)
    st = ai_settings(cfg)

    if a.json:
        print(json.dumps({"项目": root.name, "provider": st["provider"], "启用": st["启用"],
                          "图": [f.as_dict() for f in figs]}, ensure_ascii=False, indent=2))
        thin = sum(1 for f in figs if not f.已回填 and f.汉字数 < MIN_DESC_ZH)
    else:
        thin = print_list(figs, st, root)

    rc = 0
    if a.go:
        if st["provider"] not in PROVIDERS:
            # provider=none 不是失败——只列清单，正常退出。占位是一等公民。
            print(f"\nprovider={st['provider']}：无生图后端，只列清单。"
                  f"带描述的占位框是合法终态，装配与出件照常。")
        elif not st["启用"] and not a.force:
            print("\n❌ 配置 AI生图.启用=false —— 生图是花额度操作，"
                  "确认要跑就把开关打开或加 --force")
            return 2
        else:
            fails = generate(figs, root, st)
            if fails:
                print(f"\n❌ {len(fails)} 张失败：" +
                      "；".join(f"{f.文件名}（{msg}）" for f, msg in fails))
                rc = 2

    if a.apply:
        done, miss = apply_assets(drafts, root, cfg)
        print(f"\n✅ 回填 {done} 张（草稿已更新，重跑 generate_docx 生效）"
              if done else "\n（无可回填的图，草稿未改动）")
        if miss:
            print(f"⚠ 仍缺 {len(miss)} 张 png，占位保留：" +
                  "，".join(f"{f.文件名}" for f in miss[:12]))

    if thin and a.strict_desc and rc == 0:
        print(f"\n⚠ {thin} 张描述过短（<{MIN_DESC_ZH} 汉字）")
        rc = 1
    return rc


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001 —— 闸协议：未捕获异常一律归一为 2
        print(f"❌ gen_image 执行错误：{e}")
        sys.exit(2)
