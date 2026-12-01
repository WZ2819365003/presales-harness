"""Drive the local App and follow a materials run from the terminal."""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

def call(base, path, value=None):
    body=json.dumps(value).encode() if value is not None else None
    request=Request(base+path,data=body,headers={"Content-Type":"application/json"})
    try:
        with urlopen(request,timeout=10) as response:
            return json.load(response)
    except HTTPError as ex:
        raise RuntimeError(json.load(ex).get("error",str(ex))) from ex


def path_for(job_id):
    import re
    if not re.fullmatch(r"[a-f0-9]{24}",job_id):
        raise ValueError("运行编号格式无效。")
    from app import root
    return root(job_id)


def follow(base,job_id,watch=False):
    endpoint="/api/projects/"+job_id
    seen=0
    last=None
    while True:
        state=call(base,endpoint)
        for event in state["events"][seen:]:
            print(event["time"],event["label"],event["message"],flush=True)
            if event.get("detail"):
                print(event["detail"],flush=True)
        seen=len(state["events"])
        if last!=state["status"]:
            print(job_id, state["status"], flush=True)
        last=state["status"]
        if not watch or not last.endswith("_running"):
            if last=="error":
                print(state["error"],file=sys.stderr)
            if last=="ready":
                deliver=path_for(job_id)/"交付"/state["filename"]
                print(deliver if deliver.is_file() else path_for(job_id)/"workspace/project/输出"/state["filename"])
            return last!="error"
        time.sleep(2)


def main():
    p=argparse.ArgumentParser(description="本地售前工作台 CLI")
    p.add_argument("--server",default="http://127.0.0.1:8765")
    sub=p.add_subparsers(dest="command",required=True)
    rp=sub.add_parser("replay",help="用录制离线重跑规划与写作，不调用模型 API")
    rp.add_argument("cassette",help="录制文件 .jsonl，或一个历史运行编号（从其回执转换）")
    rp.add_argument("scenario",help="情景 JSON")
    rp.add_argument("--length",type=int,default=20000)
    rp.add_argument("--nearest",action="store_true",help="缺失的调用用同一节最近一次回复顶上（历史录制用）")
    rp.add_argument("--publish",action="store_true",help="继续插图（占位图）、装配、落盘钩子并发布 Word")
    lp=sub.add_parser("lessons",help="查看或确认跨运行写作经验")
    lp.add_argument("--approve",metavar="KEY")
    lp.add_argument("--reject",metavar="KEY")
    for name in ("submit","logs","retry","score","diagnose"):
        cmd=sub.add_parser(name)
        cmd.add_argument("target",help="情景 JSON 文件" if name=="submit" else "运行编号")
        if name not in ("score","diagnose"):
            cmd.add_argument("--watch",action="store_true")
        if name=="submit":
            cmd.add_argument("--writer",choices=("deepseek","doubao"),help="文字模型：写作、规划与主代理")
            cmd.add_argument("--length",type=int,help="全文目标篇幅（汉字），6000–30000")
            cmd.add_argument("--images",choices=("cache-first","cache-only","generate","placeholder"),default="cache-first",
                             help="配图：默认复用同提示词缓存，缺图才生成；cache-only 缺图即报错，不调用豆包")
        if name=="score":
            cmd.add_argument("--model",choices=("deepseek","doubao"),help="评分模型")
    args=p.parse_args()
    try:
        if args.command=="replay":
            from datetime import datetime
            from materials import replay
            source=Path(args.cassette)
            rows=replay.load(source) if source.is_file() else replay.from_run_traces(path_for(args.cassette))
            work=(Path(".runtime/replays")/datetime.now().strftime("%Y%m%d-%H%M%S")/"workspace").resolve()
            result=replay.run_offline(json.loads(Path(args.scenario).read_text()),rows,work,
                                      length=args.length,nearest=args.nearest,lessons_store=work.parent/"lessons.json",
                                      publish=args.publish)
            for label,message in result["events"]:
                print(label,message)
            sessions=result["sessions"]
            print(f"\n回放完成：{len(result['sections'])} 节，回放调用 {len(sessions.used)} 次，"
                  f"近似 {len(sessions.approximate)} 次，真实调用 0 次。工作区 {work}")
            if result["result"]:
                print(f"Word：{work.parent/'交付'/result['result']['filename']}")
            return 0
        if args.command=="lessons":
            from materials import lessons
            if args.approve or args.reject:
                row=lessons.set_status(args.approve or args.reject,"生效" if args.approve else "否决")
                print(args.approve or args.reject,row["状态"])
                return 0
            for key,row in sorted(lessons.load()["经验"].items(),key=lambda kv:(kv[1]["状态"],-kv[1]["命中次数"])):
                print(f"[{row['状态']}] {key}  命中 {row['命中次数']}  {row['规则']}")
            return 0
        if args.command=="submit":
            payload=json.loads(Path(args.target).read_text())
            payload["workflow"]="materials"
            if args.writer:
                payload["writer"]=args.writer
            if args.length:
                payload["length"]=args.length
            payload["figure_mode"]=args.images
            job=call(args.server,"/api/projects",payload)
            print(job["id"],flush=True)
            if not args.watch:
                return 0
            job_id=job["id"]
        else:
            job_id=args.target
            path_for(job_id)
        if args.command=="diagnose":
            from materials.diagnose import write
            print(write(path_for(job_id)))
            return 0
        if args.command=="score":
            from materials.score import score
            print(score(path_for(job_id),args.model))
            return 0
        if args.command=="retry":
            call(args.server,"/api/projects/"+job_id+"/retry",{})
        return 0 if follow(args.server,job_id,args.watch) else 1
    except (OSError,ValueError,RuntimeError,LookupError) as error:
        print(str(error),file=sys.stderr)
        return 1


if __name__=="__main__":
    sys.exit(main())
