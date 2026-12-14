"""Generate and verify the bilingual AES figures from the archived experiments."""
import json
import logging
import os
from pathlib import Path
from shutil import copyfile
import tempfile
import warnings
from xml.etree import ElementTree

# A private writable cache also works on read-only home directories.
_cache = tempfile.TemporaryDirectory()
if "MPLCONFIGDIR" not in os.environ:
    for cache_file in (Path.home()/".matplotlib").glob("fontlist-*.json"):
        copyfile(cache_file, Path(_cache.name)/cache_file.name)
    os.environ["MPLCONFIGDIR"] = _cache.name
import matplotlib as mpl
mpl.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager, patches, ticker
from matplotlib.colors import LinearSegmentedColormap, TwoSlopeNorm
import numpy as np
from PIL import Image
from scipy.interpolate import RegularGridInterpolator
from scipy.special import ndtr
from shapely import Polygon, intersects_xy

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs/paper_aes"
BLUE, GREEN, ORANGE, GREY = "#1f5aa6", "#1b9e77", "#d95f02", "#808080"
BLACK, WHITE = "#000000", "#ffffff"
COLORS = [BLUE, GREEN, ORANGE, GREY]
STYLES = ["-", "--", "-.", ":"]
MARKERS = ["o", "^", "s", "D"]
HATCHES = ["///", "...", "\\\\"]
zh = False


def tr(en, cn):
    return cn if zh else en


def line(ax, x, y, style, label):
    return ax.plot(x, y, STYLES[style], color=COLORS[style], marker=MARKERS[style],
                   ms=5.5, mew=1.1, mec=GREY if style == 3 else WHITE,
                   mfc=WHITE if style == 3 else COLORS[style], lw=1.25, label=label)[0]


def bars(ax, x, y, width, style, label):
    return ax.bar(x, y, width, color=WHITE, edgecolor=COLORS[style], linewidth=1.2,
                  hatch=HATCHES[style], label=label)


def setup(single=False, ratios=(1, 1), top=.76, gap=.36):
    size = (8.4, 6) if single else (16.5, 6.4)
    fig, axes = plt.subplots(1, 1 if single else 2, figsize=np.array(size)/2.54,
                             width_ratios=None if single else ratios)
    fig.subplots_adjust(left=.18 if single else .087, right=.976, bottom=.26 if single else .28,
                        top=top, wspace=gap)
    for ax in np.atleast_1d(axes):
        ax.minorticks_on()
        ax.tick_params(which="both", top=True, right=True, direction="in")
        ax.tick_params(which="major", length=4.5, width=.9)
        ax.tick_params(which="minor", length=2.2, width=.65)
        ax.grid(False)
    return fig, axes


def legend(ax, cols=2, size=7, **kw):
    return ax.legend(loc="lower center", bbox_to_anchor=(.5, 1.025), ncols=cols,
                     fontsize=size, borderaxespad=0, columnspacing=.9, **kw)


def captions(fig, axes, labels):
    for i, (ax, label) in enumerate(zip(axes, labels)):
        pos = ax.get_position()
        letter = "ab"[i]
        fig.text((pos.x0+pos.x1)/2, .032, tr(f"({letter}) ", f"{letter}. ")+label,
                 ha="center", va="bottom", fontsize=8.5)


def regime(r):
    return str(r["n"]) + {"random": "R", "grid": "G"}[r["layout"]]


def architecture():
    fig = plt.figure(figsize=np.array([16.5, 6.8])/2.54)
    ax = fig.add_axes([0, 0, 1, 1], xlim=(0, 1), ylim=(0, 1))
    ax.axis("off")
    inputs = [tr("Survey & Footprint", "实测点云与凹多边形域")+"\n"+r"$(E,N,H_{obs},H_{des},\Omega)$",
              tr("Dense Cloud & Noise", "密集点云与观测噪声")+"\n"+r"$(\mathcal{P}_{raw},\tau,\sigma_m,L_c)$",
              tr("Multi-Epoch & Target", "多期高程与精度目标")+"\n"+r"$(H_1,H_2,\epsilon_{tar},\alpha)$"]
    titles = [tr("Geometry & Zero-Line Kernel", "几何内核与零线精算通道"),
              tr("Uncertainty & Adaptive Thinning", "不确定度与保精度抽稀通道"),
              tr("Closed-Loop Planning & Conformal Detection", "闭环补测与显著变化检测通道")]
    steps = [
        [tr("Local Frame & 106-bit\norient2d\n(UTM / CGCS2000)", "局部坐标与106位谓词\n(UTM / CGCS2000)"),
         tr("Boundary-Constrained\nCDT (C++20 / BRIO)", "边界约束Delaunay构网\n(C++20 / BRIO)"),
         tr("Exact Zero-Line Split", "混合三角零线剖分")+"\n"+r"$(V_+,V_-,V_{net})$"],
        [tr("Batch-Greedy Thinning", "分批贪心容差抽稀")+"\n"+r"$(|e_i|\leq\tau)$",
         tr("Richardson Bias\nCorrection", "Richardson外推纠偏\n")+r" $(\hat V_R,\sigma_{tot})$",
         tr("Half-Wave Rectification\nNoise Law", "零线半波整流传播\n")+r" $(E[V_-])$"],
        [tr("Curvature-Guided\nInfill", "曲率驱动自适应补测\n")+r" $(\epsilon_{tar})$",
         tr("Split-Conformal\nCalibration "+r"$(s_i)$", "局部残差共形校准\n"+r"$(s_i=|r_i|/\hat\sigma_i)$"),
         tr("Adaptive Significance", "空间自适应显著变化")+"\n"+r"$(|\Delta h|>q_{1-\alpha}\hat\sigma)$"]]
    def box(x, y, w, h, face, edge, lw):
        ax.add_patch(patches.FancyBboxPatch((x,y), w,h, boxstyle="round,pad=0,rounding_size=0.012",
                                           facecolor=face, edgecolor=edge, linewidth=lw))
    def arrow(x0, y0, x1, y1):
        ax.annotate("", (x1,y1), (x0,y0), arrowprops=dict(arrowstyle="-|>", color="#3a3a3a",
                    lw=.85, shrinkA=0, shrinkB=0, mutation_scale=6))
    ys = [.796, .5, .204]
    cols = [.216, .432, .648]
    w = .19
    for i, y in enumerate(ys):
        box(.195, y-.119,.658,.277, ["#e9f0fa","#e7f5ef","#fdf1e7"][i], COLORS[i], .65)
        ax.text(.211,y+.106,titles[i],color=COLORS[i],va="center",fontsize=8.5)
        box(.006,y-.079,.180,.158,"#f3f3f3","#8a8a8a",1.2)
        ax.text(.096,y,inputs[i],ha="center",va="center",fontsize=6.85)
        for j,x in enumerate(cols):
            box(x,y-.078,w,.156,WHITE,COLORS[i],1.4)
            ax.text(x+w/2,y,steps[i][j],ha="center",va="center",fontsize=7.2)
            arrow(.186 if j==0 else cols[j-1]+w,y,x,y)
        ax.plot([cols[-1]+w,.87,.87],[y,y,.5],color="#3a3a3a",lw=.85)
    # The inter-lane bus occupies the gap between nodes and avoids the titles.
    bus = .635
    ax.plot([.648,bus,bus],[ys[0]-.047,ys[0]-.047,ys[1]-.047],
            color="#3a3a3a",ls="--",lw=.8)
    arrow(bus,ys[1]-.047,cols[1]+w,ys[1]-.047)
    arrow(.87,.5,.885,.5)
    ax.add_patch(patches.Ellipse((.903,.5),.036,.036*16.5/6.8,fc=BLUE,ec=BLUE))
    ax.text(.903,.5,"+",ha="center",va="center",color=WHITE,fontsize=12)
    arrow(.922,.5,.933,.5)
    ax.text(.966,.5,"$\\hat V_R\\pm U_{95}$\n$\\Delta V_{sig}$",ha="center",va="center",fontsize=8)
    return fig


def depth_grid(geom):
    east, north, depth = np.asarray(geom["case_a_grid_en_dh"]).T
    xs, ix = np.unique(east, return_inverse=True)
    ys, iy = np.unique(north, return_inverse=True)
    field = np.full((len(ys), len(xs)), np.nan)
    field[iy, ix] = depth
    return xs, ys, field


def convergence(e):
    fig,(a,b) = setup(ratios=(1,1.05), gap=.50, top=.76)
    geom = e["corridor_geom"]
    origin = np.array([459600, 3799100])
    ring = np.asarray(geom["ring_en"]) - origin
    sites = np.asarray(geom["sites_en"]) - origin
    xs, ys, field = depth_grid(geom)
    polygon = Polygon(ring)
    xs, ys = xs-origin[0], ys-origin[1]
    inside = intersects_xy(polygon, xs[None,:], ys[:,None])
    norm = TwoSlopeNorm(0, np.floor(field[inside].min()), np.ceil(field[inside].max()))
    levels = np.r_[np.linspace(norm.vmin,0,25)[:-1], np.linspace(0,norm.vmax,25)]
    cmap = LinearSegmentedColormap.from_list("earthwork",[ORANGE,WHITE,BLUE])
    cf = a.contourf(xs,ys,field,levels,cmap=cmap,norm=norm,extend="both")
    cf.set_clip_path(patches.Polygon(ring,closed=True,transform=a.transData))
    a.plot(*polygon.convex_hull.exterior.xy, color=ORANGE, ls="--", lw=.85)
    a.plot(*polygon.exterior.xy,color=BLACK,lw=1)
    a.scatter(*sites.T,s=.34,c=BLACK,alpha=.28,linewidths=0)
    a.text(.06,.30,tr("Hull","凸包")+f" +{e['hull_excess_pct']:.1f}%",
           transform=a.transAxes,fontsize=7)
    a.set(xlabel=r"$\Delta E$ / m",ylabel=r"$\Delta N$ / m",aspect="equal")
    a.set_xlim(xs.min()-12,xs.max()+12)
    a.set_ylim(ys.min()-12,ys.max()+12)
    lo,hi=e["width_range"]
    a.set_title(f"A = {e['area']:,.1f} m², L = {e['length']:.1f} m, W = {lo:.2f}–{hi:.2f} m",
                fontsize=7.1,fontfamily="Times New Roman",pad=7)
    pos=a.get_position()
    cax=fig.add_axes([pos.x1+.015,pos.y0,.010,pos.height])
    cb=fig.colorbar(mpl.cm.ScalarMappable(norm=norm,cmap=cmap),cax=cax,
                    ticks=[norm.vmin,0,norm.vmax])
    cb.solids.set_rasterized(False)
    cb.set_label(r"$\Delta h$ / m",fontsize=7)
    cax.tick_params(direction="in",labelsize=6)
    rows=sorted(e["convergence"],key=lambda r:r["h"])
    b.set(xscale="log",yscale="log",xlabel=r"$h=\sqrt{A/N}$ / m",
          ylabel=tr("Cut/fill error (%)","挖填方平均相对误差 / %"))
    for key,style,cn in [("split",0,"约束零线 TIN"),("unsplit",2,"未剖分均高 TIN"),
                         ("grid2",1,"规则格网 2 m"),("grid5",3,"规则格网 5 m")]:
        lab=tr(e["protocol"]["methods"][key],cn)
        line(b,[r["h"] for r in rows],[r["mean_cut_fill_error_pct"][key] for r in rows],
             style,lab+fr" ($\alpha$={e['fits'][key]['alpha']:.2f})")
    b.set(xlim=(2,9),ylim=(3.5,28))
    for axis,ticks in [(b.xaxis,[2,3,4,6,8]),(b.yaxis,[4,6,10,16,25])]:
        axis.set_major_locator(ticker.FixedLocator(ticks))
        axis.set_major_formatter(ticker.FormatStrFormatter("%g"))
        axis.set_minor_formatter(ticker.NullFormatter())
    b.legend(loc="lower center",bbox_to_anchor=(.5,1.015),ncols=1,fontsize=6.35,
             labelspacing=.08,borderpad=0)
    captions(fig,(a,b),[tr("Cajon Pass corridor (Case 1A)","Cajon Pass 廊道（工况 1A）"),
                        tr("Mesh convergence (Case 1B)","网格收敛性（工况 1B）")])
    return fig


def benchmark(e):
    fig,(a,b)=setup()
    rows=e["predicates"]
    eps=[r["epsilon"] for r in rows]
    for key,style,label in [("expanded",3,tr("Global shoelace","全局鞋带公式")),
                            ("naive",2,tr("Naive differences","直接差分")),
                            ("centroid",1,tr("Centroid shifted","质心平移")),
                            ("robust",0,tr("106-bit robust_orient2d","106 位稳健谓词"))]:
        rates = [r["methods"][key]["pct"] for r in rows]
        worst = rates[np.argmin(eps)]
        tag = tr(" (no flips)", "（无误判）") if worst == 0 else f" ({worst:.2f}%)"
        line(a,eps,rates,style,f"{label}{tag}")
    a.set(xscale="log",xlim=(max(eps)*2,min(eps)/2),ylim=(-5,85),
          xlabel=tr("Perturbation","扰动量")+r" $\epsilon$ / m",ylabel=tr("Sign mismatch (%)","符号误判率 / %"))
    a.set_xticks(eps)
    a.xaxis.set_minor_locator(ticker.LogLocator(subs=(2,5),numticks=100))
    legend(a,size=6.15)
    rows=e["triangulation"]
    n=[r["n"] for r in rows]
    for key,style,name in [("qhull",2,"SciPy/Qhull"),("cpp",0,"C++20")]:
        line(b,n,[r[key]["median_ms"] for r in rows],style,name+tr(" mesh"," 构网"))
        b.fill_between(n,[r[key]["q25_ms"] for r in rows],[r[key]["q75_ms"] for r in rows],
                       color=COLORS[style],alpha=.18,linewidth=0)
    scaling=[r for r in e["scaling"] if r["threads"]==8]
    line(b,[r["n"] for r in scaling],[r["stats"]["median_ms"] for r in scaling],1,
         tr("C++20 volume (8 threads)","C++20 方量（8 线程）"))
    for r in rows:
        if r["n"] in (100000,500000):
            low,high=r["cpp"]["median_ms"],r["qhull"]["median_ms"]
            b.vlines(r["n"],low,high,linestyles=":",lw=.7,color=BLACK)
            b.annotate(f"{r['speedup']:.1f}×",(r["n"],np.sqrt(low*high)),xytext=(4,2),
                       ha="left",textcoords="offset points",va="bottom",fontsize=6.7)
    b.set(xscale="log",yscale="log",xlim=(700,1.65e6),xlabel=tr("Point count","点数")+" $N$",
          ylabel=tr("Runtime / ms","运行时间 / ms"))
    legend(b,2,6.7)
    captions(fig,(a,b),[tr("UTM 11N orientation predicates","UTM 11N 方向谓词"),
                         tr("Triangulation and volume runtime","构网与方量计算耗时")])
    return fig


def rmse(rows):
    fig,a=setup(single=True,top=.75)
    x=np.arange(len(rows))
    reductions=np.array([r["reduction_pct"] for r in rows])
    for j,label in enumerate([tr("Cut","挖方"),tr("Fill","填方"),tr("Net","净方")]):
        bars(a,x+(j-1)*.24,reductions[:,j],.24,j,label)
    for j,label in enumerate([tr("Cut mean","挖方均值"),tr("Fill mean","填方均值")]):
        avg=reductions[:,j].mean()
        a.axhline(avg,color=COLORS[j],ls=(3*j,(3,3)),lw=.85,label=f"{label} +{avg:.1f}%")
    a.axhline(0,color=BLACK,lw=.85)
    a.set(ylim=(-50,90),ylabel=tr("RMSE reduction (%)","均方根误差降幅 / %"),
          xlabel=tr("Survey size and layout","测点数与布设方式"))
    a.set_yticks([-50, -25, 0, 25, 50, 75])
    a.set_xticks(x,[regime(r) for r in rows])
    handles,labels=a.get_legend_handles_labels()
    # Group the two means together and reserve a blank third entry on the right.
    a.legend([handles[i] for i in [2,3,4,0,1]],[labels[i] for i in [2,3,4,0,1]],
             ncols=2,loc="lower center",bbox_to_anchor=(.5,1.015),fontsize=7,labelspacing=.16,borderpad=.15)
    return fig


def half_wave_curve(geom, amplitudes):
    """Integrate the Gaussian excess over the polygon on the archived depth surface."""
    xs, ys, field = depth_grid(geom)
    surface = RegularGridInterpolator((ys, xs), field)
    polygon = Polygon(geom["ring_en"])
    step = .05
    east = np.arange(xs[0]+step/2, xs[-1], step)
    north = np.arange(ys[0]+step/2, ys[-1], step)
    sigma = np.unique(np.r_[np.linspace(0,32,129),amplitudes])
    depths = []
    for strip in np.array_split(north, 100):
        iy, ix = np.nonzero(intersects_xy(polygon,east[None,:],strip[:,None]))
        h = np.abs(surface((strip[iy],east[ix])))
        assert np.isfinite(h).all()
        # Beyond twelve standard deviations the Gaussian tail is negligible.
        depths.append(h[h <= 12*sigma.max()/1000])
    h = np.concatenate(depths)
    excess = np.zeros_like(sigma)
    for i, sd in enumerate(sigma[1:]/1000, start=1):
        t = h/sd
        excess[i] = step**2 * (sd*np.exp(-.5*t*t)/np.sqrt(2*np.pi)-h*ndtr(-t)).sum()
    return sigma, excess


def rtk(e,curve,baseline):
    fig,(a,b)=setup()
    rows=e["regimes"]
    corr=[r for r in rows if r["kind"]=="correlated"]
    for mm,style in zip(sorted({r["mm"] for r in corr}),[0,2]):
        sub=[r for r in corr if r["mm"]==mm]
        line(a,[r["length"] for r in sub],[r["sd"][2] for r in sub],style,fr"$\sigma$ = {mm} mm")
    for r in [r for r in rows if r["kind"]=="datum"][:2]:
        bias=r["mean"][2]-e["noiseless_survey"][2]
        a.axhline(bias,c=GREY,ls=":",lw=.8)
        a.annotate(tr("Datum","基准")+f" +{r['mm']} mm: +{bias:.1f} m³",(.32 if r["mm"]==2 else .035,bias),
                   xycoords=("axes fraction","data"),xytext=(0,2),textcoords="offset points",
                   va="bottom",ha="left",fontsize=6.5)
    a.set(xlabel=tr("Correlation length","相关长度")+r" $L_c$ / m",
          ylabel=tr("Net volume SD / m³","净方量标准差 / m³"),ylim=(0,72))
    a.set_xticks(sorted({r["length"] for r in corr}))
    legend(a)
    b.plot(*curve,c=BLACK,lw=1.3,label=tr("1 m grid integral","1 m 网格解析积分"))
    half=e["half_wave"]
    b.plot([r["mm"] for r in half],[r["mean"]-baseline for r in half],"o",ms=4.5,zorder=4,mfc=BLUE,mec=WHITE,mew=1.1,
           label=tr("Pointwise MC","逐点蒙特卡洛"))
    iid=[r for r in rows if r["kind"]=="iid"]
    line(b,[r["mm"] for r in iid],[r["mean"][1]-e["noiseless_survey"][1] for r in iid],1,tr("i.i.d. survey TIN","独立测点 TIN"))
    b.set(xlim=(0,32),ylim=(0,None),xlabel=tr("Vertical noise","高程噪声")+r" $\sigma$ / mm",
          ylabel=tr("Excess fill","增量期望填方")+r" $\Delta E[V_-]$ / m³")
    legend(b,2,6.7)
    captions(fig,(a,b),[tr("Spatial correlation and datum bias","空间相关与基准偏移"),
                         tr("Half-wave rectification","半波整流")])
    return fig


def planning(conf, plan):
    fig,(a,b)=setup()
    rows=conf["settings"]
    x=np.arange(len(rows))
    def column(name):
        return np.array([r["mean"][conf["columns"].index(name)] for r in rows])*100
    fixed,split=column("FP fixed"),column("FP conformal")
    bars(a,x-.17,fixed,.34,2,tr("Fixed LoD","固定阈值")+r" $1.96\sqrt{2}\sigma_m$")
    bars(a,x+.17,split,.34,0,tr("Split-conformal","分割共形"))
    for i,p in enumerate(column("power conformal")):
        a.text(i,max(fixed[i],split[i])+1.2,f"$P$={p:.1f}%",fontsize=6.8,ha="center")
    a.set_xticks(x,[regime(r) for r in rows])
    a.set(ylim=(0,42),ylabel=tr("False-positive area (%)","假阳性面积占比 / %"))
    legend(a,2,6.6)
    x=np.arange(len(plan))
    for j,label in enumerate([tr("Guided adaptive infill","自适应补测"),tr("Random infill","随机补测")]):
        pts=x+(j-.5)*.4
        stats=[r["stats"][j] for r in plan]
        heights=[r["attainment_pct"] for r in stats]
        bars(b,pts,heights,.40,j,label)
    for px,r in zip(x,plan):
        guided,random = r["stats"]
        rounds = f"{guided['rounds']:.1f}" + tr(" vs ", " / ") + f"{random['rounds']:.1f}"
        b.text(px, max(guided["attainment_pct"], random["attainment_pct"])+3.5,
               rounds + tr(" rds", " 轮"), ha="center", fontsize=6.4)
    b.set_xticks(x,[regime(r)+f"\n(±{r['target']:.0%})" for r in plan])
    b.set(ylim=(0,122),ylabel=tr("Target attainment (%)","目标达成率 / %"))
    legend(b,2,6.6)
    for ax in (a,b):
        ax.axhline(0,color=BLACK,lw=.9)
    captions(fig,(a,b),[tr("Change detection","显著变化检测"),tr("Closed-loop survey planning","闭环补测规划")])
    return fig


def thinning(e):
    fig,a=setup(single=True,top=.79)
    fig.subplots_adjust(left=.20,bottom=.30)
    by_method = {k:sorted((r for r in e["means"] if r["method"]==k),key=lambda r:r["tolerance"])
                 for k in ("adaptive","grid")}
    adaptive, grid = by_method["adaptive"], by_method["grid"]
    x=np.arange(len(adaptive))
    low,high=[np.array([r["max_residual"] for r in rows]) for rows in (adaptive,grid)]
    for i,r in enumerate(grid):
        runs=[t["grid"]["max_residual"] for t in e["trials"] if t["tolerance"]==r["tolerance"]]
        assert np.isclose(np.mean(runs),high[i])
        a.errorbar(i,high[i],yerr=[[high[i]-min(runs)],[max(runs)-high[i]]],
                   fmt="none",ecolor=ORANGE,alpha=.55,capsize=3,lw=.85)
    line(a,x,low,0,tr("Batch-greedy adaptive thinning","分批贪心自适应抽稀"))
    line(a,x,high,2,tr("Equal-count grid thinning","等点数格网抽稀"))
    a.set_xticks(x,[f"{r['tolerance']:.2f} m\n({r['retention_pct']:.1f}%)" for r in adaptive])
    i=next(i for i,r in enumerate(adaptive) if r["tolerance"]==.15)
    a.vlines(i,low[i],high[i],color=GREY,ls=":",lw=.85,zorder=1)
    a.text(i+.07,np.sqrt(low[i]*high[i]),f"{high[i]/low[i]:.0f}×",fontsize=8)
    a.set(yscale="log",ylim=(.04,40),xlim=(-.16,2.16),
          xlabel=tr("Elevation tolerance","高程容差")+r" $\tau$ "+tr("(retained sites)","（保留率）"),
          ylabel=tr("Worst-case pointwise vertical residual\n","最大逐点高程残差 ")+r"$\max |e_i|$ / m")
    legend(a,1,7)
    return fig


def verify(path,fig):
    assert path.stat().st_size>0
    if path.suffix==".png":
        with Image.open(path) as im:
            assert np.allclose(im.info["dpi"],600,atol=.01)
            assert np.allclose(im.size,fig.get_size_inches()*600,atol=1)
            im.verify()
    elif path.suffix==".svg":
        svg=ElementTree.parse(path)
        for tag in ("text","image"):
            assert svg.find(".//{http://www.w3.org/2000/svg}"+tag) is None
    else:
        pdf=path.read_bytes()
        assert pdf.startswith(b"%PDF-") and b"%%EOF" in pdf[-32:] and b"/Subtype /Image" not in pdf
    print(f"{path.relative_to(ROOT)}  {path.stat().st_size:,} bytes",flush=True)


def main():
    global zh
    data=json.loads((OUT/"aes_master_experiments.json").read_text())
    yard,bench,unc,plan,conf,thin=[data[f"experiment_{i}"] for i in range(1,7)]
    half=unc["rtk"]["half_wave"]
    amplitudes=[r["mm"] for r in half]
    curve=half_wave_curve(yard["corridor_geom"],amplitudes)
    baseline=yard["A"]["reference"][1]
    reference=np.array([r["theory"]-baseline for r in half])
    mc=np.array([r["mean"]-baseline for r in half])
    np.testing.assert_allclose(mc,reference,rtol=0,atol=.003)
    integrated=np.interp(amplitudes,*curve)
    np.testing.assert_allclose(integrated,reference,rtol=.03,atol=0)
    for mm,gridded,archived in zip(amplitudes,integrated,reference):
        print(f"{mm} mm: 1 m grid integral {gridded:.5f}, fine quadrature {archived:.5f} m³")
    families=["Songti SC","Times New Roman"]
    available=[f for f in families if f in font_manager.fontManager.get_font_names()]
    assert "Times New Roman" in available and len(available)>1
    mpl.rcParams.update({"mathtext.fontset":"stix","axes.unicode_minus":False,"svg.fonttype":"path",
                         "pdf.fonttype":42,"axes.linewidth":1,"font.size":8,"axes.labelsize":8.3,
                         "xtick.labelsize":7.3,"ytick.labelsize":7.3,"axes.labelpad":2.2,
                         "legend.frameon":False,"legend.handlelength":2.1,"hatch.linewidth":.65,
                         "axes.facecolor":WHITE,"figure.facecolor":WHITE,"axes.grid":False})
    count=0
    for zh in (False,True):
        mpl.rcParams["font.family"]=available if zh else ["Times New Roman"]
        folder=OUT/tr("figures_en","figures_zh")
        folder.mkdir(exist_ok=True)
        for name,build,args in [
                ("fig1_architecture",architecture,()),("fig2_yard_convergence",convergence,(yard,)),
                ("fig3_cpp_benchmark",benchmark,(bench,)),("fig4_richardson_rmse",rmse,(unc["holdout"],)),
                ("fig5_rtk_halfwave",rtk,(unc["rtk"],curve,baseline)),
                ("fig6_conformal_planning",planning,(conf,plan["settings"])),
                ("fig7_thinning",thinning,(thin,))]:
            fig=build(*args)
            for ext in ["png","pdf","svg"]:
                path=folder/f"{name}.{ext}"
                fig.savefig(path,dpi=600)
                verify(path,fig)
                count+=1
            plt.close(fig)
    assert count==42
    print("Verified 42 files. No Matplotlib or missing-glyph warnings.")


if __name__=="__main__":
    class FailOnWarning(logging.Handler):
        def emit(self,record):
            raise RuntimeError(record.getMessage())

    logging.getLogger("matplotlib").addHandler(FailOnWarning(logging.WARNING))
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        main()
