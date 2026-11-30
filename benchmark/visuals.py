"""Create project-specific diagrams from the approved architecture and locked cashflow."""
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

FONT="/System/Library/Fonts/STHeiti Medium.ttc"
if Path(FONT).is_file():
    font_manager.fontManager.addfont(FONT)
    plt.rcParams["font.family"]=font_manager.FontProperties(fname=FONT).get_name()
plt.rcParams["axes.unicode_minus"]=False


def make(work,payload):
    assets=work/"project/素材库"
    assets.mkdir(exist_ok=True)
    navy,teal,gray="#183743","#216d67","#41636a"
    fig,ax=plt.subplots(figsize=(8.7,3.3),dpi=160)
    ax.set_xlim(0,1); ax.set_ylim(0,1); ax.axis("off")
    nodes=[("现场资源","甲站先只读采集\n乙站先仿真"),("数据与证据","点表与量测校验\n基线回放和差异登记"),
           ("策略与审批","生成可审计划\n现场保留控制权"),("执行与对账","保存批复与执行记录\n将量测结果回填")]
    for j,(head,detail) in enumerate(nodes):
        x=.12+j*.25
        ax.text(x,.61,head,ha="center",va="center",fontsize=14,color="white",
                bbox=dict(boxstyle="round,pad=.59",facecolor=navy,edgecolor="none"))
        ax.text(x,.35,detail,ha="center",va="center",fontsize=10,color=gray)
        if j<3:
            ax.annotate("",xy=(x+.16,.61),xytext=(x+.09,.61),
                        arrowprops=dict(arrowstyle="->",color=teal,lw=1.8))
    ax.text(.5,.11,"中断、点位争议或生产冲突 → 冻结策略 → 人工复核",ha="center",fontsize=12,color=teal)
    fig.savefig(assets/"协同闭环.png",bbox_inches="tight",pad_inches=.14,facecolor="white")
    plt.close(fig)
    fig,ax=plt.subplots(figsize=(8.7,3.3),dpi=160)
    cf=payload["现金流"]
    x=cf["年份"]
    y=[n/10000 for n in cf["累计净现金流"]]
    ax.axhline(0,color="#92a7a5",lw=1)
    ax.plot(x,y,marker="o",color=teal,lw=2.2)
    ax.fill_between(x,y,0,where=[n>=0 for n in y],alpha=.12,color=teal)
    ax.set_xlabel("测算年度")
    ax.set_ylabel("累计净现金流（万元）")
    ax.set_xticks(x)
    ax.grid(axis="y",color="#dce6e4")
    ax.spines[["top","right"]].set_visible(False)
    ax.annotate("累计现金流首次转正",xy=(x[4],y[4]),xytext=(x[5],y[4]-30),
                color=navy,arrowprops=dict(arrowstyle="->",color=navy))
    fig.tight_layout()
    fig.savefig(assets/"累计现金流.png",bbox_inches="tight",pad_inches=.15,facecolor="white")
    plt.close(fig)
    return {
        "architecture":"平台分层与异常回退的关系如下图所示。\n[IMAGE_ASSET: 素材库/协同闭环.png | 现场资源、策略审批和执行对账闭环]",
        "cashflow":"锁定试算参数下的累计净现金流年度走势如下图所示。\n[IMAGE_ASSET: 素材库/累计现金流.png | 试算期累计净现金流走势]",
    }
