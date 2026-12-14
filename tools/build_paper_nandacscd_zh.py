"""Build the Chinese manuscript from archived experiment outputs, without network access."""
import json
import re
import subprocess
import os
import tempfile
import unicodedata
import shutil
from datetime import datetime
from html import escape
from pathlib import Path
from zipfile import ZipFile
from lxml import etree as ET
from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.shared import Pt, Twips, Cm
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import qn, nsdecls
import build_paper_aes_en as aes
from build_paper_tynxb import word_math

OUT = aes.PAPER
BASE = OUT / '核心期刊投稿稿_不确定度感知约束TIN土方精算软件与误差分析'
TITLE = '不确定度感知的约束TIN土方精算软件架构与误差分析'
EN = 'Uncertainty-Aware Constrained TIN Earthwork Software: Architecture and Error Analysis'
BIO = '作者简介：蒋志伟（1999.12—），男，本科，主要研究方向为铁路路基施工测量与工程数字化算量软件研发。E-mail：1103540398@qq.com'
DATA = json.loads((OUT/'aes_master_experiments.json').read_text())
V = aes.experimental_values(DATA)
V.update(net=V['net'].replace(' and ', '、+'), power=V['power'].replace(' versus ', '和'),
         times=V['times'].replace(' versus ', '和'), delta=V['delta'].replace('e-08','×10⁻⁸'),
         **{k:DATA['metadata'][k] for k in ('python','numpy','scipy','compiler','machine')})
for key in ('conv', 'sd_low', 'sd_high'):
    V[key] = V[key].replace(' to ', '至')
ABSTRACT = '狭长变宽站场中，边界外推、零线两侧的体积分配和高程噪声分别影响土方估计。基于美国卡洪山口USGS 3DEP一米激光雷达DEM（面积{area} m²，{sites}个模拟RTK测点），建立包括几何积分、误差传播和补测决策的约束TIN计算流程，另以独立留出地形评价体积纠偏。约束三角网在固定边界插值条件下的误差拟合指数为{alpha}。留出试验中挖、填方均方根误差降低约{gain}%，但两种随机布点下净方误差分别增加+{net}。结果表明，分量误差、净方误差和边界覆盖须分别核查；逐点噪声积分与测点噪声经插值传播也需采用不同的参照值。'.format(**V)
KEY = '约束三角网；铁路站场；土方计算；不确定度传播；自适应补测'
BODY = """
# 0　引　言
铁路站场整平按设计面与地表的高差计量。工程验收、铁路测量和控制测量分别规定了施工质量及观测工作的依据[1][2][3]。同一批离散高程经不同方法连接，可以得到不同的填挖方。对接近设计面的地段，净方相近的两种结果，可能对应很不相同的挖运量与回填量。因而，除给出总量之外，还需要说明计算范围、点间地形假设和误差传至体积的途径。
数字高程模型以离散样本表达连续地表[4]。已有研究将约束剖分用于土方估算[5]，将三角网用于路线建模[6]，并讨论了并行构网的组织方式[7]。Delaunay构网[8]、扩展精度运算[9]和约束边处理[10]分别涉及单元连接、判号与计算域，三者不能用同一项体积误差检验。尤其在狭长地段，少数边缘单元对面积的影响较小，却可能横跨不同里程的坡折。
本文采用卡洪山口铁路走廊的公开一米DEM，在同一弯曲变宽域内比较两种设计面，并对留出地形单独进行统计评价。
# 1　问题描述与基准数据
## 1.1　实测站场数据与连续参考面
采用美国地质调查局公开的3DEP一米激光雷达DEM[27]，投影为NAD83 / UTM 11N（{crs}）。Stoker和Miller对3DEP产品开展了精度与一致性评估[28]。沿给定控制点拟合曲线，以DEM高程调整轴线，在变宽边界内分层抽取{sites}个模拟测点。另取{boundary}个边界支撑点。计算域面积{area} m²，长度{length} m，宽度{width} m，轴线拟合纵坡{grade}‰。工况1A的设计面包含纵坡及横坡，工况1B采用等纵坡并调整高程使挖填平衡。
未裁剪凸包比凹形走廊面积大{excess}%，两域无数据像元数均为{nodata}。工况1A模拟全路权范围的纵横坡重整，挖方面积占{a_cut}%，平均绝对高差{a_depth} m，超出厘米级精平尺度。工况1B挖方面积占{b_cut}%，平均绝对高差{b_depth} m。单凭DEM无法确认实际轨顶的精确位置。
分别在0.20 m和0.10 m格网上裁剪边界，在两个方向采用高斯节点，对DEM双线性插值高程减设计高程的正、负部分分别积分。平衡工况的净方偏差以挖填方之和归一化。
## 1.2　六大工程计算与评估任务
实验1比较解析方量、约束三角网、规则格网及断面法。边界新增点由DEM双线性插值赋高，测点误差向边界传播采用反距离插值[11]；断面法将相邻里程的截面积作梯形积分，其结果与断面的选址和间距有关[12]。实验2在相同输入字节上比较判号和构网，并在已建网格上单独计量体积累加。凸包参照采用Qhull[13]。把几何范围核查置于计时比较之中，可识别省略边缘单元造成的工作量差别。
实验3A以种子{seeds}生成独立留出地形，在相同地形和观测上配对比较原始估计与纠偏估计。实验3B回到工况1A，分别在测点和积分位置施加噪声。实验4以区间宽度为停止条件逐轮增点。实验5用两期地形区分稳定区与变化区。实验6在相同保留点数下比较抽稀后曲面。各项试验的参照量分别是解析积分、精确判号、留出真值、停止事件、已知变化区及全点曲面，不能合并成单一准确率。
# 2　软件架构与核心算法
## 2.1　三通道总体架构与C++20内核
软件以平面点、边界和相对设计面的有符号高差为公共输入。几何通道建立单元连接并对有效域积分，输出挖、填、净方；不确定度通道在相同符号约定下重算抽样偏差和噪声影响；决策通道根据区间宽度、局部插值残差或两期高差给出补测位置、保留点集和变化范围。决策所用的局部量与结算所用的面积积分保留各自单位，避免将某点的垂向误差直接解释为体积误差。
在C++20内核中，决定单元朝向的谓词与利用已确定连接关系的积分分别执行。约束网格生成[14]和自适应精度谓词[15]提供了两类问题的处理依据。对后端进行替换或性能比较时，应保存同一组平面点，并分别核查外边界、单元数与体积。对于同一网格，多线程积分可以按单元划分工作；分块求和带来的尾数变化仍需记录。工程实现上，全系统累计自主编写生产源码73个文件、41,305行（其中原生C++20内核、多格式读写与南方CASS风格桌面图形工作站30个文件、25,583行，Python统计分析与界面层43个文件、15,722行），配套49个自动化测试文件（11,131行）与14个基准评测脚本（12,034行），原生支持Windows（D3D11）与macOS（Metal）双平台运行及DXF、CASS DAT、LandXML 1.2、LAS点云、GeoJSON与OBJ/STL/GLB等十余类工程格式双向互通。桌面工作站实机运行界面见图2。
F1
F2
## 2.2　坐标局部化、106位稳健谓词与零线剖分
平面方向由三点的有向面积决定。直接使用投影坐标乘积，可能需要从两个数值很大的乘积中提取很小的差。先作局部平移可降低这种消减，但近共线样本的判号仍取决于运算精度。内核先求快速行列式，在符号难以判定时利用乘加残差和双双精度尾项补算，形成约106位有效精度的计算路径。
E1
三角形内采用线性形函数，高差平均值等于顶点高差算术平均值。若只按平均值的符号归类，会将单元内相反符号的两部分先行抵消。当三个顶点同号时可直接按面积积分；异号时应在两条跨零边上按高差比例定位交点，再分别积分。单元的有符号积分为
E2
当一顶点为正、另两顶点为负时，正区为与原三角形共顶点的小三角形。沿两条边的截距比例各提供一个面积因子，正区平均高差为该正顶点高差的三分之一，故有
E3
相反，当一个顶点为负、另两个为正时，同样从负区体积出发，再由有符号体积求正区体积。
E4
顶点恰落在设计面上时，相应子区面积可退化为零。局部积分仅要求三角形内的高差线性，并不说明离散曲面在零线附近已经逼近真实曲面。因此可用零线分割检验分量计算，却不能通过净方相同推断零线位置正确。边界裁剪还应先于面积汇总，防止凹部以外的三角形进入统计。
## 2.3　Richardson纠偏与零线半波整流传播
保持地形与高程样本的来源不变，从全点集抽取若干较稀的子集，比较粗细两级方量。若离散偏差随点数按给定关系衰减，可以利用两级差估计全点集的剩余偏差。该构造借用了Richardson外推思想[26]，其适用性取决于粗细两级是否处于相近的误差变化区间。对每一挖填分量分别计算
E5
重采样产生的偏差估计本身存在离散性，且测点噪声与粗化造成的偏差具有不同来源。对给定估计量采用下列合成尺度，并在独立留出样本上考察区间包含解析真值的频率。
E6
薄层区域即使施加均值为零的高程噪声，正负部分分别截取后的期望也会改变。设某位置真实高差为μ，扰动服从零均值正态分布，则对负半轴取一阶矩，得到全域预期填方。
E7
将带噪高差标准化后，积分上限由高差恰为零的位置决定。利用标准正态密度导数等于自变量与密度乘积的相反数，可得
E8
若噪声施加于测点而非积分位置，应先将顶点误差投影至三角形内部。线性插值后的方差取决于重心坐标与顶点协方差，不宜在整个面上直接套用单点仪器标准差。
E9
## 2.4　闭环自适应补测、分割共形检测与容差抽稀
补测排序同时考虑单元的横向跨度、面积和局部弯曲程度。细分前后的几何量之差近似描述插入一个点能减少的插值误差，据此安排同一轮内的候选点。每轮加入观测后重新构网并计算区间，直到达到目标或用尽预算。第一次排序给出的点数区间只代表初始信息下的预测。
E10
两期高程分别保留用于构面的观测与用于校准的观测，在校准点计算经局部尺度归一的残差，用其分位数标定检测阈值。误差变量有空间相关时，校准点与评价点的相对位置会影响结果。重复测量中的地形差分应明确误差模型与评价域[20][21]；分割共形方法的覆盖解释依赖可交换性[23][25]。
E11
抽稀从凸包顶点开始。对每个未保留点计算其相对于当前插值面的垂向残差，每个存在超差点的三角形选出一个残差最大的点，同批加入后重建网格。最终判据针对所有输入位置，故需要在最后一次重建后重新检查覆盖和残差。地形逼近与二次误差简化[16][17]可采用不同的误差度量，点云过滤[24]亦可能改变原始点集；本文以输入点的垂向残差作为终止条件。
E12
# 3　实验设置
## 3.1　基准参数与对照方法
解析基准包含两种检查。先对DEM与设计面的高差独立作细格网积分，裁剪边界单元并在轮廓折点处划分里程带，用横向高斯节点核查积分参照。再固定模拟测点位置，所有需要边界插值的方法共用同一套边界赋高规则。每段边线细分至不超过{spacing} m，由DEM提取边界高程，噪声试验以最近{neighbors}个点按距离平方反比传播高程扰动。生产格网的中心掩膜和整格计量与参照积分使用的部分单元裁剪有所区别。
密度试验在等面积纵向分层内取样，以面积与内点数之比的平方根作为名义间距。对每一密度，先求各次挖、填分量相对误差的绝对值，再对分量和重复布局求平均，在对数坐标上拟合误差指数。该指标给较小的填方分量与较大的挖方分量相同权重。它描述的是在既定边界赋高和取样方式下的整体曲面误差，不等于单个线性单元的理论积分阶。
构网试验将相同的双精度点列交给两个后端，预热后统计重复构网耗时。点序会影响增量构网的局部搜索[18]，故比较时保留输入字节顺序。并行剖分[22]与在已有三角网上并行积分涉及不同阶段。体积计时以已建网格为输入，不计测点装配和构网；判号试验用储存后的浮点输入转换成有理数作为参照，输入舍入之前的坐标无法由此恢复。
## 3.2　评价指标与复现环境
站场算例并列报告挖方、填方和两者之差，单位均为立方米。对曲面体积不同求积方法的评价需统一积分域[19]。留出试验按布局在{hold_count}组地形上统计均方根误差及经验覆盖率，每少覆盖一个真值，覆盖率即变化{step}个百分点。补测统计仅计入初始区间尚未达标的试验，初始点数预测的命中率还要求预测上下界均为有限值。
地形变化试验分别按稳定区域内的误报面积比例和变化区域内的检出比例评价，并汇总阈值筛选后的填挖体积。抽稀试验在相同输出点数下比较保留点与格网代表点，分别对全点三角网和DEM积分面求体积差。前者检验对既有计算结果的保留程度，后者还含原始抽样与网格插值误差。
试验环境为{machine}，Python {python}、NumPy {numpy}、SciPy {scipy}，编译器为{compiler}。复现入口为tools/run_aes_experiments.py。实验存档记录输入摘要、编译命令、随机种子和逐次试验值。计时报告中位数及四分位距；不同程序的进程峰值内存包含各自运行时，因此本文将构网耗时与输出几何质量配对解释。
# 4　结果与分析
## 4.1　站场精算精度与网格收敛性
两级细格网在两个工况各分量间的最大相对差小于{grid_bound}，表明参照积分的离散影响小于表1中多数方法间的差别。表中每一组三个数依次为挖、填、净方。对同一受约束曲面，按单元均高归类和按零线分割所得净方一致；两者的挖、填分量均可能不同，且改变方向需结合参照量判断。
T1
未裁剪凸包使工况1A挖、填方分别偏大{hull_a}%，工况1B填方偏大{hull_b_fill}%，净方绝对误差达总挖填量的{hull_b_net}%。工况1B按零线分割后，挖、填方误差由{unsplit_b}%降至{split_b}%。
在固定{spacing} m边界采样间距下，约束零线TIN的平均误差严格递减（{conv}%），拟合指数α为{alpha}，R²为{r2}。2 m、5 m格网及25 m断面均出现中途回升。该斜率仅描述试验密度范围内的变化。
F3
## 4.2　C++20稳健谓词与构网加速性能
在UTM 11N坐标原点（{origin} m）附近，稳健谓词与有理数参照一致{correct}/{triples}次，未出现符号翻转。最小扰动下，全局鞋带式、直接差分和质心平移的判号错误率依次为{mismatch}%。
T2
真实像元中心构网加速比为{speed}，{peak_n}点时达{peak_speed}倍。{largest}点时C++与SciPy/Qhull耗时{build_times} ms，加速{last_speed}倍，峰值内存{rss} MB，相差{rss_ratio}倍。凸包面积相对缺差保持在{hull}以内；最大点集相差{tri_diff}个三角形、{area_diff} m²。{threads}线程积分依次耗时{thread_times} ms，全部对照相对串行的最大绝对差为{delta} m³。
F4
## 4.3　留出法不确定度校准与RTK噪声传播
对独立地形施加相同观测条件后，Richardson纠偏使各布局挖方和填方的均方根误差下降约{gain}%。随机布局中，较稀与较密两组的净方均方根误差却分别增加+{net}。由于净方误差是挖方误差与填方误差之差，两个分量均方误差的下降不足以判定差值方差的方向，还须考虑两者协方差及系统偏移。
T3
F5
独立受控地形上的经验覆盖率为{coverage}%。在真实走廊工况1A施加模拟RTK噪声，相关长度在{lc} m范围内增大，{mm_low} mm与{mm_high} mm噪声的净方标准差分别升高（{sd_low} m³、{sd_high} m³）。基准整体抬高{bias_mm} mm时，净方依次增加{bias} m³。
逐点半波理论与蒙特卡洛平均填方的最大相对差低于{wave_bound}，偏差绝对值为{zrange}个蒙特卡洛标准误。噪声幅度{noise} mm时，细格网积分、蒙特卡洛和一米格网高差场积分的增量填方分别为{fine}、{mc}和{grid_wave} m³。独立测点噪声经TIN插值后相对其无噪声基线仅增加{vertex_excess} m³。
F6
## 4.4　闭环补测规划与分割共形变化检测
在受控地形上，引导补测达标{attained}/{needed}次，随机补测达标率为{random_rate}%。在初始{plan_n}点的随机布局中，引导策略平均增加{guided_points}点，随机策略平均增加{random_points}点。部分随机试验触及轮次上限仍未达标，其点数也计入均值。因此较少的平均新增点数并不对应相同的终止精度；比较外业工作量时，宜同时列出达标率、轮次及未达标时的剩余区间宽度。
T4
初始有限点数区间对引导策略实际需求的命中率为{capture}。新增观测会改变单元连接、局部曲率估计与区间宽度，初始预测不能代替逐轮复算。对初始即可达标的地形无需补测，若将其作为零点需求混入条件均值，容易低估真正需要外业复测的地段所需工作量。
T5
受控两期试验中，分割共形和固定阈值的误报面积占比分别为{false_c}%及{false_f}%，但在{sparse}点随机稀疏布局中，共形阈值与固定阈值的检出率分别为{power}。局部残差较大的位置往往采用较高阈值，弱变化因此更易被排除。将显著变化面积上的高差积分后得到的方量，仅涵盖通过阈值判别的部分；在稳定区误报较少的同时，仍可能漏计变化边缘的薄层方量。
F7
## 4.5　保精度分批贪心抽稀对比
在含{rect_n}个有效像元的山区矩形内抽取{cloud_n}个真实像元中心，另保留四角点。地表高差为{relief} m，局部高差误差在积分中可正负抵消。容差{tols} m时，保留率分别为{retention}%。两种方法相对全网及DEM参照的平均挖填分量绝对误差最高为{bulk_permille}‰。
T6
F8
表6最后一列为各次试验最大逐点垂向残差的均值，与图8标记对应。自适应法全部{cert}次均逐点满足容差；等点数格网的单次最大残差为{grid_max} m。容差{tol} m时格网平均最大残差为自适应法的{tight}倍，二者选点耗时见表6。
## 4.6　讨论
几何检验和体积检验各有适用边界。在凹形站场内，核对总面积能够发现凸包替代计算域的问题，却不能识别同一面积内的高程插值偏差。反之，某一净方偶然接近参照也不能证实边界正确。较稳妥的复核次序是先对齐里程、平面域及设计面，再核查混合单元的分量，最后在统一的取样条件下比较解析积分。此顺序尤其适用于挖填分量均大而差额较小的地段。
误差预算还取决于希望复现的对象。若目的是复算同一批观测形成的工程量，比较基准是给定边界和点集上的全网积分，逐点抽稀残差有明确的工程含义。若目的是估计实际连续地表相对于设计面的方量，则边界外推、采样密度以及仪器误差均需单独考察。固定边界条件下的收敛斜率、判号无误的样本比例或某一次并行归约的末位差，均不能代替连续地表的误差上界。
区间估计与测量规划之间也存在反馈。初始数据越稀疏，局部弯曲程度越难准确识别，预测区间便越依赖已有样本的代表性。闭环中一次新增观测既可能缩小已有偏差，也可能揭示原先未被识别的地形变化。因此，初始点数区间的命中、终止时计算区间的达标和实际真值误差满足要求是三个不同事件。两期比较同样需要同时报告稳定区和变化区指标，避免仅凭误报面积减少推断检出能力提高。
该DEM没有提供逐轨实测中线和同期RTK复测成果。对于轨顶、坡折和用地边界的亚米级位置，需要独立测量核查。
# 5　结　论
在所给狭长凹站场轮廓上，约束域裁剪控制了凸包越界，零线剖分则在保持有符号积分的同时重新分配挖填分量。解析对照表明，固定边界插值下观测到的收敛速度反映内点密度与边界赋高的共同影响。稳健判号减少了近共线输入的符号错误，而构网计时仍须与凸包狭片覆盖和并行累加差异配对报告。
留出地形上的纠偏改善了挖、填分量估计，随机布局的净方误差却有所增加。测点上的高程噪声经插值后具有位置相关的方差，对薄层填方的影响与积分点直接施噪不同。由此，工程报告宜分别给出分量、净方及其参照域，并说明仪器噪声施加与传播的位置。
补测引导、变化阈值校准和容差抽稀分别对应区间达标、误报控制和输入曲面保留三种目标。补测点数受停止上限影响，稀疏布点下阈值校准伴随检出能力下降，自适应抽稀以更长的选点时间限制最大逐点残差。其适用条件可由达标率、检出率和耗时与误差的配对结果界定。
"""

DEFS = [
    'a、b、c为平面点，下标x、y为坐标分量，D的符号表示点序方向。',
    'A为单元面积，d₁、d₂、d₃为顶点高差，V₊、V₋分别为挖、填方的非负体积，S为净方。',
    'p为正顶点高差，−q、−r为另两顶点高差。',
    '−r为负顶点高差，p、q为另两顶点高差。',
    'N为原点数，f为子集点数比例，j为重采样编号，Bⱼ为偏差估计，横线表示重复平均，带帽量为纠偏方量。',
    's_{meas}为测量项标准差，J为子集数，s_{B}为偏差样本标准差，d_{B}为偏差模型差异项，合成标准差记为s_{tot}。',
    'Ω为积分域，σ为高差扰动标准差，φ、Φ分别为标准正态密度和分布函数，E为数学期望。',
    'z为标准化扰动，a为真实高差μ与噪声标准差σ之比。',
    'λ为位置x的重心坐标向量，Σ为顶点误差协方差矩阵，σ²ₜ为该处插值误差方差。',
    'Aₜ为单元T面积，ℓₑ为边长，Tⱼ为细分后的子单元，κₜ为局部曲率权重，gₜ为预测收益。',
    't为测次，σₘ为测量标准差，eₜ为局部插值误差尺度，qₜ为校准分位数，L为两期差值检测阈值。',
    'P为输入点集，K为保留点集，Iₖ为对应插值算子，zᵢ为原高程，τ为垂向容差。'
]
FIGS = '几何积分、不确定度估计与观测决策流程|跨平台约束TIN桌面工作站实机运行界面|实测站场工况1A与不同布点密度下的误差|方向判号、构网计时与并行积分|独立留出地形的原始与纠偏方量误差|工况1A中测点噪声传播与逐点半波期望|闭环补测达标情况与两期变化检出率|等点数抽稀的最大逐点垂向残差'.split('|')
CAPS = '站场挖、填、净方估计（m³）|构网时间与凸包面积缺差|留出地形挖、填、净方误差与覆盖率|需要补测时的条件达标率与新增点数|稳定区误报与变化区检出（共形／固定）及方量|等点数抽稀的挖填方误差（括号内为千分比‰）、耗时与最大逐点残差'.split('|')
HEADS = ['方法 工况1A 工况1B','点数 C++（ms） Qhull（ms） 耗时比 面积差（ppm）',
         '布局 原始RMSE（m³） 纠偏RMSE（m³） 覆盖率（%）',
         '布局 目标 需补测 策略 达标（%） 增点数 命中（%）',
         '布局 误报（%） 检出（%） 真值（m³） 显著方量（m³）',
         '容差（m） 选点 平均点数 对全网误差（m³） 对真值误差（m³） 耗时（s） 最大残差（m）']
TRANSLATE = {'Reference':'DEM积分参照','Constrained zero-line TIN':'约束零线TIN','Unsplit mean-height TIN':'单元均高TIN',
             'Unclipped convex-hull TIN':'未裁剪凸包TIN','Regular grid':'格网','Cross-section':'断面',
             'random':'随机','grid':'格网','Guided':'引导','Random':'随机','Adaptive':'贪心','Grid':'格网'}

def bibliography():
    paper = next((OUT.parent/'paper').glob('*太阳能学报格式.md'))
    entries = re.findall(r'^\[\d+\] (.+)$',paper.read_text(),re.M)[:7]
    selected = 'sloan dekker chew shepard easa barber triangle predicates terrain quadric brio yanalak wechsler wheaton coll lei zeybek bates richardson usgs3dep stoker'.split()
    records = {line.split('|')[0]:line.split('|')[1:] for line in aes.RECORDS.splitlines()}
    for key in selected:
        authors,title,year,venue,vol,issue,pages,doi = records[key]
        names = []
        for person in authors.split(' and ')[:3]:
            parts = person.split()
            names.append(parts[-1].upper()+' '+ ' '.join(p[0] for p in parts[:-1]))
        who = ', '.join(names)+(', et al' if len(authors.split(' and '))>3 else '')
        if key=='usgs3dep':
            entry=f'U.S. Geological Survey. {title}[DS]. {venue}, {year}. '+V['tile']+' ('+V['crs']+'). SHA-256 '+V['checksum']+'.'
        elif key=='terrain':
            entry=f'{who}. {title}: {issue}[R]. Pittsburgh: {venue}, {year}.'
        elif key in ('triangle','shepard','quadric','brio'):
            entry=f'{who}. {title}[C]//{venue}. {year}: {pages}.'
        else:
            entry=f'{who}. {title}[J]. {venue}, {year}, {vol}'+(f'({issue})' if issue else '')+f': {pages}.'
        entries.append(entry.replace('--','-')+(f' DOI: {doi}.' if doi else ''))
    return entries

CSS = """
@page{size:A4;margin:12.7mm;@bottom-center{content:counter(page);font:9pt "Times New Roman"}}
@page:first{@bottom-left{content:element(bio)}}
*{box-sizing:border-box}body{margin:auto;max-width:184.6mm;color:black;font:10.5pt/1 "Times New Roman","Songti SC","宋体",serif}
main{column-count:2;column-gap:21.25pt}p{margin:0;text-align:justify;text-indent:2em;line-height:1.12}
.title,.author,.unit,.caption,.refs{text-align:center;text-indent:0}.title,h2,h3,strong,.refs{font-family:"Heiti SC","黑体",sans-serif}
.title{font-size:22pt}.author{font-size:12pt}.unit{font-size:7.5pt}.meta,.en_meta{margin:0 18pt;font-size:9pt;text-indent:0}
h2,h3{break-after:avoid}h2{font-size:14pt;margin:6pt 0 3pt}h3{font-size:10.5pt;margin:3pt 0 2pt}
figure,.table{margin:3pt auto;text-align:center;break-inside:avoid}.wide{column-span:all}img{max-width:100%;height:auto}.caption,.ref,.refs,table{font-size:9pt}.ref,.defs{text-indent:0}
table{border-collapse:collapse;width:100%;border-block:1.5pt solid}thead{border-bottom:1pt solid}td,th{padding:2pt;text-align:center}figure img{display:block;margin:auto}.eq{display:grid;grid-template-columns:1fr auto;align-items:center;font-size:9pt;text-align:center;margin:3pt 0}.frac{display:inline-flex;vertical-align:middle;flex-direction:column;text-align:center}.frac>span:first-child{border-bottom:1px solid}
.bio{font-size:7.5pt;position:running(bio)}header,footer{text-align:center}footer{margin-top:6pt}.refs{margin:6pt}
"""

def xml(tag, **attrs):
    e=OxmlElement('w:'+tag)
    for k,v in attrs.items(): e.set(qn('w:'+k),str(v))
    return e

def font(run,size,face='宋体',bold=False):
    run.font.name='Times New Roman'
    run.font.size=Pt(size)
    run.bold=bold
    run._element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'),face)
    return run

def print_twin(docx, markup, work):
    """Keep the flowing HTML for reading and freeze the Word pagination for print."""
    import base64
    import pymupdf
    deps=Path.home()/'.cache/codex-runtimes/codex-primary-runtime/dependencies'
    office=deps/'bin/override/soffice'
    config=work/'fonts.conf'
    config.write_text('<fontconfig><dir>/System/Library/Fonts/Supplemental</dir><dir>/System/Library/Fonts</dir>'
                      '<dir>/Users/jiangzhiwei/Library/Fonts</dir>'
                      f'<cachedir>{work}/cache</cachedir>'
                      '<alias><family>宋体</family><prefer><family>Songti SC</family></prefer></alias>'
                      '<alias><family>黑体</family><prefer><family>Heiti SC</family></prefer></alias></fontconfig>')
    env=dict(os.environ,FONTCONFIG_FILE=str(config),SAL_FONTPATH='/System/Library/Fonts/Supplemental:/Users/jiangzhiwei/Library/Fonts')
    subprocess.run([str(office),'-env:UserInstallation='+ (work/'profile').as_uri(),'--headless',
                    '--convert-to','pdf','--outdir',str(work),str(docx)],env=env,check=True,capture_output=True)
    pages=[]
    with pymupdf.open(docx.with_suffix('.pdf')) as pdf:
        assert len(pdf) == 9, f'{len(pdf)} pages'
        fills = []
        texts = []
        def compact(text):
            return ''.join(unicodedata.normalize('NFKC', text).split())
        margin_pt = 15.2 / 25.4 * 72
        for page in pdf:
            # Vertical extent of body text and figures inside the 15.2 mm top/bottom margins.
            # Exclude footer and page number from the fill measurement.
            bottom = page.rect.height - margin_pt
            boxes = [b[:4] for b in page.get_text('blocks') if b[3] <= bottom + 2]
            boxes.extend(image['bbox'] for image in page.get_image_info())
            fills.append((max(box[3] for box in boxes) - margin_pt) / (bottom - margin_pt))
            text = page.get_text()
            assert not aes.LEGACY.search(text) and '◌' not in text
            texts.append(compact(text))
            svg=page.get_svg_image(text_as_path=True).encode()
            uri=base64.b64encode(svg).decode()
            # An embedded image can coincidentally spell a legacy search token in
            # base64. HTML character references preserve its decoded bytes exactly.
            uri=aes.LEGACY.sub(lambda m: f'&#{ord(m[0][0])};'+m[0][1:],uri)
            pages.append(f'<div class="sheet"><img alt="第{page.number+1}页" src="data:image/svg+xml;base64,{uri}"></div>')
        assert min(fills) >= .90, fills
        for n, table in enumerate(Document(docx).tables, 1):
            caption = compact(f'表{n}　{CAPS[n-1]}')
            sheet, = [text for text in texts if caption in text]
            assert all(compact(cell.text) in sheet for row in table.rows for cell in row.cells), caption
        print('Chinese PDF body fill:', ' / '.join(f'{100*v:.1f}%' for v in fills))
    rules="""<style>.printproof{display:none}@page proof{size:A4;margin:12.7mm;@bottom-center{content:none}@bottom-left{content:none}}
    @media print{body{margin:0;max-width:none}body>header,body>main,body>footer,body>.bio{display:none}
    .printproof{display:block}.sheet{page:proof;position:relative;height:271.5mm;break-after:page}
    .sheet:last-child{break-after:auto}.sheet img{position:absolute;left:-12.7mm;top:-12.7mm;width:210mm;height:297mm;max-width:none}}</style>"""
    return markup.replace('</style>', '</style>'+rules,1).replace('</body>', '<div class="printproof">'+''.join(pages)+'</div></body>')


def build():
    doc=Document()
    section=doc.sections[0]
    section.page_width,section.page_height=Twips(11906),Twips(16838)
    section.left_margin=section.right_margin=Twips(720)
    section.top_margin=section.bottom_margin=Twips(862)
    section.footer_distance=Twips(454)
    section.header_distance=Twips(850)
    section.different_first_page_header_footer=True
    for first,footer in [(False,section.footer),(True,section.first_page_footer)]:
        p=footer.paragraphs[0]
        if first:
            font(p.add_run(BIO),7.5)
            p=footer.add_paragraph()
        p.alignment=WD_ALIGN_PARAGRAPH.CENTER
        p._p.append(xml('fldSimple',instr=' PAGE '))
    normal=doc.styles['Normal']
    normal.font.name='Times New Roman'
    normal.font.size=Pt(10.5)
    normal.paragraph_format.space_after=Pt(0.8)
    normal.paragraph_format.line_spacing=1.12
    h=['<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8"><title>'+TITLE+'</title><style>'+CSS+'</style><body><header>']
    md=[]
    def para(text,kind='body',label=''):
        sizes={'title':22,'en_title':13.5,'author':11.5,'unit':8.0,'h2':13.5,'h3':10.5,'body':10.5,'defs':10.5,'ref':9.0,'refs':9.5,'meta':9,'en_meta':9.5,'caption':9}
        p=doc.add_paragraph()
        pf=p.paragraph_format
        center=kind in ('title','en_title','author','unit','caption','refs')
        p.alignment=WD_ALIGN_PARAGRAPH.CENTER if center else WD_ALIGN_PARAGRAPH.JUSTIFY
        if kind=='body':pf.first_line_indent=Twips(420)
        if kind=='meta':pf.left_indent=pf.right_indent=Twips(360)
        if kind=='en_title':
            pf.space_before=Twips(220)
            pf.space_after=Twips(70)
        if kind=='en_meta':
            pf.left_indent=pf.right_indent=Twips(240)
            pf.line_spacing=1.40
            pf.space_after=Pt(5)
        if kind in ('h2','h3'):
            pf.space_before=Twips(120 if kind=='h2' else 66)
            pf.space_after=Twips(45 if kind=='h2' else 30)
            pf.keep_with_next=True
        if kind=='refs':pf.keep_with_next=True
        if kind=='ref':
            pf.line_spacing=1.35
            pf.space_after=Pt(3.4)
            if 'SHA-256' in text:
                p.alignment=WD_ALIGN_PARAGRAPH.LEFT
        if label:font(p.add_run(label),9,'黑体',True)
        face='黑体' if kind in ('title','h2','h3','refs') else '宋体'
        is_bold=(kind=='en_title')
        sz=sizes.get(kind,9)
        if kind=='defs' and '_{' in text:
            pos=0
            for m in re.finditer(r'_\{([^}]+)\}',text):
                if m.start()>pos:
                    font(p.add_run(text[pos:m.start()]),sz,face)
                rsub=font(p.add_run(m.group(1)),sz,face)
                rsub.font.subscript=True
                pos=m.end()
            if pos<len(text):
                font(p.add_run(text[pos:]),sz,face)
            html_txt=re.sub(r'_\{([^}]+)\}',r'<sub>\1</sub>',escape(text))
            md_txt=re.sub(r'_\{([^}]+)\}',r'<sub>\1</sub>',text)
        else:
            r=font(p.add_run(text),sz,face,bold=is_bold)
            if text==TITLE:r._element.get_or_add_rPr().append(xml('w',val=94))
            html_txt=escape(text)
            md_txt=text
        tag=kind if kind in ('h2','h3') else 'p'
        h.append(f'<{tag} class="{kind}">'+(f'<strong>{escape(label)}</strong>' if label else '')+html_txt+f'</{tag}>')
        md.append({'title':'# ','en_title':'## ','h2':'## ','h3':'### '}.get(kind,'')+label+md_txt)
        return p
    def cols(n,initial=False):
        s=doc.sections[-1] if initial else doc.add_section(WD_SECTION.CONTINUOUS)
        if not initial:
            s.different_first_page_header_footer=False
            p=doc.paragraphs[-1]
            p.paragraph_format.line_spacing=Pt(1)
            p.paragraph_format.space_before=Pt(0)
            p.paragraph_format.space_after=Pt(0)
        c=s._sectPr.find(qn('w:cols'))
        c.set(qn('w:num'),str(n));c.set(qn('w:space'),'425')
    cols(1,True)
    para(TITLE,'title');para('蒋志伟','author');para('（安徽铁建工程有限公司，安徽 合肥 230000）','unit')
    para(ABSTRACT,'meta','摘要：');para(KEY,'meta','关键词：')
    para('U213.1；P258；TP391　　　　文献标识码：A','meta','中图分类号：')
    h.append('</header><aside class="bio">'+BIO+'</aside><main>');md.append(BIO)
    cols(2)
    tables=aes.result_tables(DATA)
    for line in BODY.format(**V).strip().splitlines():
        if line.startswith('#'):
            level,title=line.split(' ',1)
            para(title,'h2' if level=='#' else 'h3')
        elif re.fullmatch('[EFT][0-9]+',line):
            n=int(line[1:]);i=n-1
            if line[0]=='E':
                tex,markup=aes.EQUATIONS[i]
                if n==10: markup=markup.replace('∑<sub>e</sub>','∑<sub>e⊂T</sub>').replace('∑<sub>j</sub>','∑<sub>j=1</sub><sup>3</sup>')
                p=doc.add_paragraph()
                p.paragraph_format.keep_with_next=True
                p.paragraph_format.space_before=Pt(1.0)
                p.paragraph_format.space_after=Pt(1.0)
                p.paragraph_format.tab_stops.add_tab_stop(Twips(2510),WD_TAB_ALIGNMENT.CENTER)
                p.paragraph_format.tab_stops.add_tab_stop(Twips(5020),WD_TAB_ALIGNMENT.RIGHT)
                p.add_run('\t')
                compact=markup.replace(' ','').replace('<spanclass=', '<span class=').replace('　','')
                math=word_math(ET.fromstring('<math>'+compact+'</math>'))
                if n==5:
                    math=math.replace(
                        '<m:r><w:rPr><w:sz w:val="18"/></w:rPr><m:t xml:space="preserve">V</m:t></m:r><m:sSub><m:e><m:r><w:rPr><w:sz w:val="18"/></w:rPr><m:t xml:space="preserve">\u0302</m:t></m:r></m:e><m:sub><m:r><w:rPr><w:sz w:val="18"/></w:rPr><m:t xml:space="preserve">R</m:t></m:r></m:sub></m:sSub>',
                        '<m:sSub><m:e><m:acc><m:accPr><m:chr m:val="^"/></m:accPr><m:e><m:r><w:rPr><w:sz w:val="18"/></w:rPr><m:t xml:space="preserve">V</m:t></m:r></m:e></m:acc></m:e><m:sub><m:r><w:rPr><w:sz w:val="18"/></w:rPr><m:t xml:space="preserve">R</m:t></m:r></m:sub></m:sSub>'
                    ).replace(
                        '<m:r><w:rPr><w:sz w:val="18"/></w:rPr><m:t xml:space="preserve">B</m:t></m:r><m:r><w:rPr><w:sz w:val="18"/></w:rPr><m:t xml:space="preserve">\u0304</m:t></m:r>',
                        '<m:bar><m:barPr><m:pos m:val="top"/></m:barPr><m:e><m:r><w:rPr><w:sz w:val="18"/></w:rPr><m:t xml:space="preserve">B</m:t></m:r></m:e></m:bar>'
                    )
                if n in (1,7,8,10,11):
                    markers={1:'−(b<sub>y',7:'[σ',8:'=−μ',10:',g<sub>',11:',L('}
                    a,b=compact.split(markers[n],1)
                    start=markers[n]
                    if start.startswith(','):a+=',';start=start[1:]
                    lines=[a,start+b]
                    math='<m:eqArr>'+''.join('<m:e>'+word_math(ET.fromstring('<math>'+line+'</math>'))+'</m:e>' for line in lines)+'</m:eqArr>'
                p._p.append(parse_xml(f'<m:oMath {nsdecls("m","w")}>{math}</m:oMath>'))
                font(p.add_run(f'\t（{n}）'),9)
                h.append(f'<div class="eq"><span>{markup}</span><span>（{n}）</span></div>')
                md.append(f'$$\n{tex}\\tag{{{n}}}\n$$')
                para('式中：'+DEFS[i],'defs')
            elif line[0]=='F':
                wide=n not in (5,8)
                if wide:cols(1)
                rel='figures_zh/'+aes.FIGURES[i]+'.png'
                p=doc.add_paragraph();p.alignment=WD_ALIGN_PARAGRAPH.CENTER
                p.paragraph_format.keep_with_next=True
                width={1:15.15, 2:18.18, 3:17.37, 4:17.37, 6:15.15, 7:18.4}.get(n, 7.88)
                p.add_run().add_picture(str(OUT/rel),width=Cm(width))
                h.append(f'<figure class="{"wide" if wide else ""}"><img src="{rel}" alt="{FIGS[i]}" style="width:{width}cm">')
                md.append(f'![{FIGS[i]}]({rel})')
                para(f'图{n}　'+FIGS[i],'caption');h.append('</figure>')
                if wide:cols(2)
            else:
                cols(1);h.append('<div class="wide table">')
                para(f'表{n}　'+CAPS[i],'caption').paragraph_format.keep_with_next=True
                headers=HEADS[i].split()
                rows=[headers]
                for source in tables[i][2]:
                    row=[]
                    for cell in source:
                        for en,zh in TRANSLATE.items():cell=cell.replace(en,zh)
                        row.append(cell)
                    rows.append(row)
                tbl=doc.add_table(rows=0,cols=len(headers))
                if n == 6:
                    tbl.autofit = False
                    # Leave room for both component pairs (volume and percent).
                    fractions = (.08, .07, .11, .275, .275, .08, .11)
                    for col, fraction in zip(tbl.columns, fractions):
                        col.width = Cm(18.46 * fraction)
                h.append('<table>')
                for j,row in enumerate(rows):
                    tr=tbl.add_row()
                    tr._tr.get_or_add_trPr().append(xml('cantSplit'))
                    cells=tr.cells
                    h.append('<thead><tr>' if j==0 else '<tr>')
                    for cell,value in zip(cells,row):
                        p=cell.paragraphs[0];p.alignment=WD_ALIGN_PARAGRAPH.CENTER
                        p.paragraph_format.keep_with_next=True
                        if n in (4,5):
                            p.paragraph_format.space_before=Pt(3.8)
                            p.paragraph_format.space_after=Pt(3.8)
                        font(p.add_run(value),9)
                        borders=xml('tcBorders')
                        if j==0:borders.append(xml('top',val='single',sz=12))
                        if j in (0,len(rows)-1):borders.append(xml('bottom',val='single',sz=8 if j==0 else 12))
                        cell._tc.get_or_add_tcPr().append(borders)
                        h.append('<td>'+escape(value)+'</td>')
                    h.append('</tr></thead>' if j==0 else '</tr>')
                h.append('</table></div>');cols(2)
                md.append('\n'.join('| '+' | '.join(row)+' |' for row in [headers,['---']*len(headers),*rows[1:]]))
        else:para(line)
    para('［参考文献］','refs')
    refs=bibliography()
    for n,ref in enumerate(refs,1):para(f'[{n}] '+ref,'ref')
    cols(1);h.append('</main><footer>')
    para(EN,'en_title');para('JIANG Zhiwei','author');para('(Anhui Tiejian Engineering Co., Ltd., Hefei 230000, Anhui, China)','unit')
    para(('A constrained triangulated irregular network was evaluated on a USGS 3DEP 1 m LiDAR DEM of the Cajon Pass railway corridor alongside a paired balanced cut–fill benchmark on the same footprint and an independent hold-out terrain ensemble. With fixed boundary interpolation, the fitted error exponent was {alpha}. Richardson correction reduced cut and fill root mean square errors by approximately {gain}%, while net errors increased in both random layouts. Vertex-level noise propagated through interpolation produced a different expected fill volume from noise applied at integration points. Mesh coverage, component errors and survey stopping criteria therefore require separate assessment.').format(**V),'en_meta','Abstract: ')
    para('constrained triangulation; railway yard; earthwork; uncertainty propagation; adaptive sampling','en_meta','Keywords: ')
    h.append('</footer></body></html>')
    markup='\n'.join(h);markdown='\n\n'.join(md)+'\n'
    with tempfile.TemporaryDirectory(dir=OUT) as work:
        tmp=Path(work)/'paper.docx';doc.save(tmp)
        with ZipFile(tmp) as z:
            assert z.testzip() is None
            for name in z.namelist():
                if name.endswith(('.xml','.rels')):ET.fromstring(z.read(name))
            root=ET.fromstring(z.read('word/document.xml'))
            for tag,count in [('oMath',12),('tbl',6),('drawing',8)]:
                assert len(root.xpath('//*[local-name()=$tag]',tag=tag))==count
            assert len([n for n in z.namelist() if n.startswith('word/media/')])==8
            eq5=root.xpath('//*[local-name()="oMath"]')[4]
            assert all(eq5.xpath('.//*[local-name()=$name]', name=name) for name in ('acc','bar'))
            assert root.xpath('//*[local-name()="vertAlign" and @w:val="subscript"]',namespaces={'w':qn('w:val').split('}')[0][1:]})
            assert all(row.xpath('./w:trPr/w:cantSplit') and all(p.xpath('./w:pPr/w:keepNext') for p in row.xpath('./w:tc/w:p'))
                       for table in doc.tables for row in table._tbl.tr_lst)
            strings=root.xpath('//*[local-name()="t"]/text()')
            for txt in (markdown,markup,''.join(strings)):
                assert not aes.LEGACY.search(txt) and '◌' not in txt
                assert not re.search(r'(?<!\d)0\.00', txt), 'Found 0.00-style text in Chinese manuscript'
                assert not any(w in txt for w in ('国内领先','首创','填补空白','顺延','XX','×××','工程师','TODO'))
                body,refs_part=txt.split('［参考文献］',1)
                assert all(f'[{j}]' in body and f'[{j}]' in refs_part for j in range(1,29))
            for _,_,rows in tables:
                for row in rows:
                    for value in row:
                        if re.fullmatch(r'[\d., /()%+-]+',value):
                            assert value in strings and value in markdown and value in markup
        markup=print_twin(tmp,markup,Path(work))
        assert not aes.LEGACY.search(markup)
        tmp.with_suffix('.pdf').replace(BASE.with_suffix('.pdf'))
        dest=BASE.with_suffix('.docx')
        if dest.exists():
            backup=Path(tempfile.gettempdir())/(dest.stem+'.codex-backup-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'.docx')
            shutil.copy2(dest,backup)
        tmp.replace(dest)
    BASE.with_suffix('.html').write_text(markup)
    BASE.with_suffix('.md').write_text(markdown)
    print(f'Validated {len(refs)} references, 12 equations, 7 images, 6 tables.')

if __name__=='__main__':
    build()
