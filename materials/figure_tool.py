"""Called only by the OpenCode image tool. Provider keys stay on the Mini."""
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import mini_gateway
import runtime

CACHE=runtime.ROOT/".runtime/image-cache"
MODES=("cache-first","cache-only","generate","placeholder")


def placeholder_png(caption, slot):
    """开发用占位图：浅灰底，写图位与图题。不调用任何接口，结果可复现。"""
    import io
    from PIL import Image, ImageDraw, ImageFont
    image=Image.new("RGB",(1600,900),(236,240,236))
    draw=ImageDraw.Draw(image)
    try:
        font=ImageFont.truetype("/System/Library/Fonts/PingFang.ttc",56)
    except OSError:
        font=ImageFont.load_default()
    draw.rectangle((40,40,1560,860),outline=(120,150,130),width=6)
    draw.text((100,380),f"示意图占位 {slot}",fill=(60,80,70),font=font)
    draw.text((100,480),str(caption)[:28],fill=(60,80,70),font=font)
    buffer=io.BytesIO()
    image.save(buffer,format="PNG")
    return buffer.getvalue()


def policy(work):
    path=work/"figure-policy.json"
    mode=json.loads(path.read_text()).get("mode") if path.is_file() else "cache-first"
    return mode if mode in MODES else "cache-first"


def cached(prompt):
    """Return (image path, meta) for an identical prompt generated before, verified by hash."""
    key=hashlib.sha256(prompt.encode()).hexdigest()
    meta_path=CACHE/f"{key}.json"
    if not meta_path.is_file():
        return None
    meta=json.loads(meta_path.read_text())
    image=CACHE/meta["cache_file"]
    if not image.is_file() or hashlib.sha256(image.read_bytes()).hexdigest()!=meta["sha256"]:
        return None
    return image,meta


def remember(prompt, data, meta, suffix):
    CACHE.mkdir(parents=True,exist_ok=True)
    key=hashlib.sha256(prompt.encode()).hexdigest()
    (CACHE/f"{key}{suffix}").write_bytes(data)
    runtime.dump(CACHE/f"{key}.json",{**meta,"cache_file":f"{key}{suffix}","sha256":hashlib.sha256(data).hexdigest()})


def render(work, slot):
    plan=json.loads((work/"figure-jobs.json").read_text())
    if slot not in plan:
        raise ValueError("图位未批准。")
    dest=work/"project/素材库/AI生图"
    dest.mkdir(parents=True,exist_ok=True)
    record=dest/f"fig{slot}.json"
    task=plan[slot]
    fingerprint=hashlib.sha256(task["prompt"].encode()).hexdigest()
    if record.is_file():
        old=json.loads(record.read_text())
        path=dest/old["filename"]
        if (path.is_file() and old["prompt_sha256"]==fingerprint and
                old["sha256"]==hashlib.sha256(path.read_bytes()).hexdigest()):
            return old
    mode=policy(work)
    if mode=="placeholder":
        data=placeholder_png(task["caption"],slot)
        output=dest/f"fig{slot}.png"
        output.write_bytes(data)
        result={"model":"本地占位图","request_id":"","placeholder":True,"slot":slot,"caption":task["caption"],
                "filename":output.name,"sha256":hashlib.sha256(data).hexdigest(),"prompt_sha256":fingerprint}
        runtime.dump(record,result)
        return result
    hit=cached(task["prompt"]) if mode!="generate" else None
    if hit:
        image,cache_meta=hit
        data=image.read_bytes()
        meta={k:v for k,v in cache_meta.items() if k not in ("cache_file","sha256")}
        meta["reused_from_cache"]=True
        suffix=image.suffix
    elif mode=="cache-only":
        raise RuntimeError(f"图位 {slot} 在缓存中没有同提示词的图，当前为只用缓存模式，不调用豆包生图。")
    else:
        data,meta=mini_gateway.image(task["prompt"])
        suffix=".png" if data.startswith(b"\x89PNG\r\n\x1a\n") else ".jpg" if data.startswith(b"\xff\xd8\xff") else ""
        if not suffix:
            raise RuntimeError("豆包返回的图像格式不受支持。")
        remember(task["prompt"],data,meta,suffix)
    output=dest/f"fig{slot}{suffix}"
    temporary=output.with_suffix(".partial")
    temporary.write_bytes(data)
    temporary.replace(output)
    result={**meta,"slot":slot,"caption":task["caption"],"filename":output.name,
            "sha256":hashlib.sha256(data).hexdigest(),"prompt_sha256":fingerprint}
    runtime.dump(record,result)
    return result


if __name__=="__main__":
    try:
        print(json.dumps(render(Path(sys.argv[1]),sys.argv[2]),ensure_ascii=False))
    except Exception as error:
        sys.exit(str(error))
