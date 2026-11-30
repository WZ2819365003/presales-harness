"""Numerical figures for the report, all anchored in the project cost engine."""
from __future__ import annotations

from copy import deepcopy
import json
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from benchmark.visuals import FONT
from matplotlib import font_manager

B="#1f6399"
I="#153b65"
O="#d66d32"
GRID="#e1e7eb"

if FONT:
    font_manager.fontManager.addfont(FONT)
    plt.rcParams["font.family"]=font_manager.FontProperties(fname=FONT).get_name()
plt.rcParams.update({"axes.unicode_minus":False,"font.size":11})


def scenario_rows(work):
    scripts=work/"lib/scripts"
    for source in (scripts,scripts/"costmodel"):
        sys.path.insert(0,str(source))
    from compute import compute
    model=json.loads((work/"project/配置/测算模型.json").read_text())
    data=[]
    for label in ("年迁移电量","综合价差"):
        for delta in (-.2,.2):
            trial=deepcopy(model)
            row=next(p for p in trial["参数"] if p["参数ID"]==label)
            row["取值"]*=1+delta
            npv=compute(trial,"默认")["结论"]["NPV"]/10000
            data.append({"变量":label,"变化率":delta,"净现值万元":round(npv,2)})
    return data


def formatted(ax,ylabel):
    ax.set_ylabel(ylabel)
    ax.grid(axis="y",color=GRID)
    ax.set_axisbelow(True)
    for side in ("top","right"):
        ax.spines[side].set_visible(False)


def save(fig,path):
    fig.tight_layout(pad=1)
    fig.savefig(path,dpi=210,facecolor="white")
    plt.close(fig)


def create(work,payload,names):
    dest=work/"project/素材库/AI生图"
    cf=payload["现金流"]
    fig,ax=plt.subplots(figsize=(7.3,3.3))
    stable=len(cf["年份"])-2
    rev=cf["收益"][stable]/10000
    cost=cf["运营成本"][stable]/10000
    amounts=[rev,cost,rev-cost]
    bars=ax.bar(["稳定年收益","固定现金支出","稳定年净现金流"],amounts,color=[B,O,I],width=.52)
    ax.bar_label(bars,labels=[f"{v:.2f}" for v in amounts],padding=4)
    ax.set_ylim(0,max(amounts)*1.22)
    formatted(ax,"稳定年金额（万元）")
    save(fig,dest/names["31"])

    fig,ax=plt.subplots(figsize=(7.3,3.3))
    years=cf["年份"]
    cumulative=[n/10000 for n in cf["累计净现金流"]]
    ax.axhline(0,color="#7d8e99",linewidth=1)
    ax.plot(years,cumulative,marker="o",markersize=4.5,linewidth=2.3,color=B)
    pay=payload["结论"]["静态回收期"]
    ax.scatter([pay],[0],s=46,color=O,zorder=3)
    ax.annotate(f"静态回收期 {pay:.2f} 年",xy=(pay,0),xytext=(5.65,-53),color=I,
                arrowprops={"color":O,"arrowstyle":"->"})
    ax.set_xlabel("测算年度（年）")
    ax.set_xticks(years)
    formatted(ax,"累计净现金流（万元）")
    save(fig,dest/names["32"])

    data=scenario_rows(work)
    fig,ax=plt.subplots(figsize=(7.3,3.3))
    base=payload["结论"]["NPV"]/10000
    offsets=[-.17,.17]
    for i,name in enumerate(("年迁移电量","综合价差")):
        for j,row in enumerate([item for item in data if item["变量"]==name]):
            value=row["净现值万元"]
            ax.barh(i+offsets[j],value-base,left=base,
                    height=.27,color=(O,B)[j],label=("-20%","+20%")[j] if i==0 else None)
            ax.text(value+(-2 if j==0 else 2),i+offsets[j],f"{value:.2f}",
                    ha="right" if j==0 else "left",va="center",color=I)
    ax.axvline(base,color="#486172",linestyle="--",label=f"基准 {base:.2f}")
    ax.set_yticks([0,1],["年迁移电量","综合价差"])
    ax.set_ylim(-.49,1.49)
    ax.set_xlabel("净现值（万元）")
    ax.legend(loc="upper center",bbox_to_anchor=(.5,-.20),frameon=False,ncol=3)
    ax.set_xlim(min(x["净现值万元"] for x in data)-13,max(x["净现值万元"] for x in data)+15)
    ax.grid(axis="x",color=GRID)
    ax.set_axisbelow(True)
    for side in ("top","right"):
        ax.spines[side].set_visible(False)
    save(fig,dest/names["41"])
    return data
