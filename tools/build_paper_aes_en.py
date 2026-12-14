"""Build the English AES submission and offline review proof."""
from pathlib import Path
from html import escape
import hashlib
import json
import re
import shutil
import struct

ROOT = Path(__file__).resolve().parents[1]
PAPER = ROOT / 'docs/paper_aes'
PACKAGE = PAPER / 'elsarticle_manuscript'
PROOF = PAPER / 'Advances_in_Engineering_Software_Manuscript.html'
TITLE = 'Uncertainty-Aware Constrained TIN Earthwork Computation Software: High-Precision C++20 Geometry, Analytical Noise Propagation, and Adaptive Survey Planning'
AUTHOR = 'Zhiwei Jiang'
AFFILIATION = 'Anhui Tiejian Engineering Co., Ltd., Hefei 230000, Anhui, China'
EMAIL = '1103540398@qq.com'
HIGHLIGHTS = [
    'C++ built meshes {speed_short} faster on up to {largest} USGS LiDAR pixel centres.',
    'UTM 11N orientation matched all {triples} rational signs with zero flips.',
    'Pointwise half-wave fill agreed with Monte Carlo within {wave_bound}.',
    'Richardson correction reduced hold-out cut and fill RMSE by {gain_short}%.',
    'At {tol} m, mean worst-case grid residual was {tight}× the adaptive residual.',
]
KEYWORDS = ['Earthwork volume', 'Constrained triangulation', 'Robust predicates',
            'Elevation uncertainty', 'Conformal prediction', 'Adaptive survey planning']
FIGURES = ['fig1_architecture', 'fig_software_ui', 'fig2_yard_convergence', 'fig3_cpp_benchmark',
           'fig4_richardson_rmse', 'fig5_rtk_halfwave', 'fig6_conformal_planning', 'fig7_thinning']

# One record per line. Proceedings, books and standards use the field overrides below.
RECORDS = """sloan|S. W. Sloan|A fast algorithm for constructing Delaunay triangulations in the plane|1987|Advances in Engineering Software|9|1|34--55|10.1016/0141-1195(87)90043-X
dekker|T. J. Dekker|A floating-point technique for extending the available precision|1971|Numerische Mathematik|18|3|224--242|10.1007/BF01397083
chew|L. Paul Chew|Constrained Delaunay triangulations|1989|Algorithmica|4|1-4|97--108|10.1007/BF01553881
shepard|Donald Shepard|A two-dimensional interpolation function for irregularly-spaced data|1968|Proceedings of the 1968 23rd ACM National Conference|||517--524|10.1145/800186.810616
easa|Said M. Easa|Estimating Earthwork Volumes of Curved Roadways: Mathematical Model|1992|Journal of Transportation Engineering|118|6|834--849|10.1061/(ASCE)0733-947X(1992)118:6(834)
barber|C. Bradford Barber and David P. Dobkin and Hannu Huhdanpaa|The Quickhull Algorithm for Convex Hulls|1996|ACM Transactions on Mathematical Software|22|4|469--483|10.1145/235815.235821
triangle|Jonathan Richard Shewchuk|Triangle: Engineering a 2D Quality Mesh Generator and Delaunay Triangulator|1996|Applied Computational Geometry: Towards Geometric Engineering|1148||203--222|10.1007/BFb0014497
predicates|Jonathan Richard Shewchuk|Adaptive Precision Floating-Point Arithmetic and Fast Robust Geometric Predicates|1997|Discrete & Computational Geometry|18|3|305--363|10.1007/PL00009321
terrain|Michael Garland and Paul S. Heckbert|Fast Polygonal Approximation of Terrains and Height Fields|1995|Carnegie Mellon University||CMU-CS-95-181||
quadric|Michael Garland and Paul S. Heckbert|Surface Simplification Using Quadric Error Metrics|1997|Proceedings of SIGGRAPH 97|||209--216|10.1145/258734.258849
brio|Nina Amenta and Sunghee Choi and Günter Rote|Incremental constructions con BRIO|2003|Proceedings of the Nineteenth Annual Symposium on Computational Geometry|||211--219|10.1145/777819.777824
yanalak|M. Yanalak|Computing Pit Excavation Volume|2005|Journal of Surveying Engineering|131|1|15--19|10.1061/(ASCE)0733-9453(2005)131:1(15)
wechsler|S. P. Wechsler|Uncertainties associated with digital elevation models for hydrologic applications: a review|2007|Hydrology and Earth System Sciences|11|4|1481--1500|10.5194/hess-11-1481-2007
wheaton|Joseph M. Wheaton and James Brasington and Stephen E. Darby and David A. Sear|Accounting for uncertainty in DEMs from repeat topographic surveys: improved sediment budgets|2010|Earth Surface Processes and Landforms|35|2|136--156|10.1002/esp.1886
coll|Narcís Coll and Marité Guerrieri|Parallel constrained Delaunay triangulation on the GPU|2017|International Journal of Geographical Information Science|31|7|1467--1484|10.1080/13658816.2017.1300804
lei|Jing Lei and Max G'Sell and Alessandro Rinaldo and Ryan J. Tibshirani and Larry Wasserman|Distribution-Free Predictive Inference for Regression|2018|Journal of the American Statistical Association|113|523|1094--1111|10.1080/01621459.2017.1307116
zeybek|Mustafa Zeybek and İsmail Şanlıoğlu|Point cloud filtering on UAV based point cloud|2019|Measurement|133||99--111|10.1016/j.measurement.2018.10.013
scipy|Pauli Virtanen and Ralf Gommers and Travis E. Oliphant and others|SciPy 1.0: fundamental algorithms for scientific computing in Python|2020|Nature Methods|17||261--272|10.1038/s41592-019-0686-2
kim|Jeonghwan Kim and Soomin Lee and Jongwon Seo and Dong-Eun Lee and Hee Seon Choi|The Integration of Earthwork Design Review and Planning Using UAV-Based Point Cloud and BIM|2021|Applied Sciences|11|8|3435|10.3390/app11083435
ma|Yang Ma and Yubing Zheng and Shuyi Wang and Yiik Diew Wong and Said M. Easa|Point cloud-based optimization of roadside LiDAR placement at constructed highways|2022|Automation in Construction|144||104629|10.1016/j.autcon.2022.104629
wang|Qian Wang and Jiajun Li and Xiaoying Tang and Xinchen Zhang|How data quality affects model quality in scan-to-BIM: A case study of MEP scenes|2022|Automation in Construction|144||104598|10.1016/j.autcon.2022.104598
bates|Anastasios N. Angelopoulos and Stephen Bates|Conformal Prediction: A Gentle Introduction|2023|Foundations and Trends in Machine Learning|16|4|494--591|10.1561/2200000101
bowyer|A. Bowyer|Computing Dirichlet tessellations|1981|The Computer Journal|24|2|162--166|10.1093/comjnl/24.2.162
watson|D. F. Watson|Computing the n-dimensional Delaunay tessellation with application to Voronoi polytopes|1981|The Computer Journal|24|2|167--172|10.1093/comjnl/24.2.167
lawson|C. L. Lawson|Software for C1 Surface Interpolation|1977|Mathematical Software III|||161--194|10.1016/B978-0-12-587260-7.50011-X
richardson|L. F. Richardson|The approximate arithmetical solution by finite differences of physical problems involving differential equations, with an application to the stresses in a masonry dam|1911|Philosophical Transactions of the Royal Society of London, Series A|210||307--357|10.1098/rsta.1911.0009
tb|{National Railway Administration of China}|Standard for Acceptance of Railway Subgrade Works|2018|TB 10414-2018||||
gb|{Ministry of Housing and Urban-Rural Development of the People's Republic of China}|Standard for Engineering Surveying|2020|GB 50026-2020||||
usgs3dep|{U.S. Geological Survey}|USGS 3D Elevation Program (3DEP) 1-Meter Digital Elevation Model|2024|ScienceBase Catalog||||10.5066/P13LJKFS
stoker|Jason Stoker and Barry Miller|The Accuracy and Consistency of 3D Elevation Program Data: A Systematic Analysis|2022|Remote Sensing|14|4|940|10.3390/rs14040940"""
URLS = {'terrain': 'https://www.cs.cmu.edu/~garland/scape/scape.pdf',
        'tb': 'https://www.nra.gov.cn/xwzx/xwxx/gdxw/202403/t20240320_344871.shtml',
        'gb': 'https://www.mohurd.gov.cn/gongkai/zc/wjk/art/2021/art_17339_761396.html'}


LEGACY = re.compile(r"lu['’]?an|六安|451365|3504974|15,?289|816\.70|57\.298|58\.110|(?<!\d)585(?!\d)", re.I)


def dataset_info(data):
    dem = data['metadata']['dem']
    tile = Path(dem['url']).name
    path = next(k for k in data['metadata']['sha256'] if Path(k).name == tile)
    return dict(tile=tile, crs=dem['crs'], checksum=data['metadata']['sha256'][path])


def references(values):
    bib, entries = [], {}
    for line in RECORDS.splitlines():
        key, author, title, year, venue, volume, issue, pages, doi = line.split('|')
        kind, field = 'article', 'journal'
        if key in {'shepard', 'brio', 'quadric', 'triangle'}:
            kind, field = 'inproceedings', 'booktitle'
        elif key == 'lawson':
            kind, field = 'incollection', 'booktitle'
        elif key == 'usgs3dep':
            kind, field = 'misc', 'howpublished'
        elif key == 'terrain':
            kind, field = 'techreport', 'institution'
        elif key in {'tb', 'gb'}:
            kind, field = 'manual', 'note'
        fields = dict(author=author, title='{'+title+'}', year=year, volume=volume,
                      number=issue, pages=pages, doi=doi)
        fields[field] = venue
        if key == 'triangle':
            fields.update(series='Lecture Notes in Computer Science', publisher='Springer')
        if key == 'lawson':
            fields['publisher'] = 'Academic Press'
        if key == 'usgs3dep':
            fields['note'] = r'Tile \path{' + values['tile'] + '}, ' + values['crs'] + r', SHA-256 \path{' + values['checksum'] + '}'
        if key in URLS:
            fields['url'] = URLS[key]
        data = ',\n'.join('  '+k+' = {'+v.replace('&',r'\&')+'}' for k,v in fields.items() if v)
        bib.append('@'+kind+'{'+key+',\n'+data+'\n}')
        loc = volume + (f'({issue})' if issue else '')
        display = ', '.join(filter(None,[author.strip('{}').replace(' and others', ' et al.'),
            title, venue, loc, pages.replace('--','–'), year]))
        if key == 'usgs3dep':
            display += '. Tile {tile}, {crs}, SHA-256 {checksum}'.format(**values)
        link = URLS.get(key,'https://doi.org/'+doi)
        entries[key] = escape(display)+f'. <a href="{escape(link)}">Source</a>'
    return '\n\n'.join(bib)+'\n', entries


def summary(data):
    y, k, u, p, s, t = (data[f'experiment_{i}'] for i in range(1, 7))
    speeds = [r['speedup'] for r in k['triangulation']]
    deficits = [r['cpp_area_deficit_pct'] for r in k['triangulation']]
    false = [r['mean'][1] / r['mean'][0] for r in s['settings']]
    gains = [v for r in u['holdout'] for v in r['reduction_pct'][:2]]
    random_net = [-r['reduction_pct'][2] for r in u['holdout'] if r['layout'] == 'random']
    mid = {r['method']: r for r in t['means'] if r['tolerance'] == .15}
    ratios = [b/a for a,b in zip(mid['adaptive']['abs_error_full'], mid['grid']['abs_error_full'])]
    capture = [r['stats'][0]['bracket_pct'] for r in p['settings']]
    sparse = next(r for r in s['settings'] if (r['n'],r['layout']) == (400,'random'))
    return dict(flip=f"{max(r['methods']['robust']['pct'] for r in k['predicates']):.2f}",
        speed=f'{min(speeds):.2f}×–{max(speeds):.2f}×',
        wave_bound='5×10⁻⁴%',
        grid_bound='5×10⁻⁵%',
        gain=f'{min(gains):.2f}–{max(gains):.2f}', ratio=f'{min(false):.1f}–{max(false):.0f}×',
        thin=f'{min(ratios):.2f}–{max(ratios):.2f}×', area=f"{y['area']:,.2f}",
        length=f"{y['length']:.2f}", width='–'.join(f'{w:.2f}' for w in y['width_range']),
        span=f"{y['easting_span_m']:.3f}", sites=str(y['survey_count']),
        alpha=f"{y['fits']['split']['alpha']:.3f}", hull=f'≤ {max(deficits)*10000:.1f} ppm',
        delta=f"{max(abs(v) for r in k['scaling'] for v in r['diff_m3']):.3e}",
        net=' and '.join(f'{v:.2f}%' for v in random_net),
        capture=f'{min(capture):.1f}%–{max(capture):.1f}%',
        power=' versus '.join(f'{100*v:.2f}%' for v in sparse['mean'][2:4]),
        times=' versus '.join(f"{mid[m]['seconds']:.2f} s" for m in ('adaptive','grid')))


def result_tables(d):
    y,k,u,p,s,t = (d[f'experiment_{i}'] for i in range(1,7))
    def seq(a, places=2):
        return ' / '.join('0' if round(v,places)==0 else f'{v:,.{places}f}' for v in a)
    def bulk_error(row, reference):
        volume = seq(row['abs_error_'+reference])
        permille = ' / '.join(f'{v*10:.3f}' for v in row['pct_error_'+reference])
        return f'{volume} ({permille}‰)'
    def deficit_ppm(pct):
        ppm = pct * 10000.0
        return '<0.1' if abs(ppm) < 0.05 else f'{ppm:.1f}'
    def setting(r):
        return f"{r['n']} {r['layout']}"
    return [
        (f"Corridor estimates on {y['survey_count']} DEM-sampled stations. Entries give cut, fill and net in m³ against clipped DEM quadrature.",
         ['Method', 'Case 1A', 'Case 1B'],
         [['Reference', *[seq(y[c]['reference']) for c in 'AB']]] +
         [[label,*[seq(y[c]['methods'][key]['volume']) for c in 'AB']] for key,label in y['protocol']['methods'].items()]),
        ('Triangulation only. Times are medians with interquartile ranges in parentheses. Deficit is C++ triangle area shortfall relative to the convex hull in parts per million (ppm).',
         ['Sites','C++ (ms)','Qhull (ms)','Ratio','Deficit (ppm)'],
         [[str(r['n']),*[f"{r[m]['median_ms']:.2f} ({r[m]['iqr_ms']:.2f})" for m in ('cpp','qhull')],f"{r['speedup']:.2f}",deficit_ppm(r['cpp_area_deficit_pct'])] for r in k['triangulation']]),
        ('Independent hold-out terrains. RMSE in m³ and empirical coverage in percent, ordered cut / fill / net.',
         ['Layout','Raw RMSE','Corrected RMSE','Coverage (%)'],
         [[setting(r),seq(r['raw_rmse']),seq(r['corrected_rmse']),seq(r['coverage_pct'],0)] for r in u['holdout']]),
        ('Closed-loop planning among trials requiring infill. Capture is conditional on a finite initial bracket. Attainment measures the interval criterion.',
         ['Layout','Target','Needed','Policy','Attained (%)','Points','Capture (%)'],
         [[setting(r),f"{r['target']:.0%}",f"{r['needed']}/{len(r['trials'])}",policy,
           f"{a['attainment_pct']:.1f}",f"{a['added']:.1f}",f"{a['bracket_pct']:.1f}"] for r in p['settings'] for policy,a in zip(('Guided','Random'),r['stats'])]),
        ('Paired surveys. Rates are conformal / fixed in percent. Volumes are cut / fill in m³ over the evaluation domain.',
         ['Layout','False area','Power','True volume','Significant volume'],
         [[setting(r),seq([100*v for v in r['mean'][:2]]),seq([100*v for v in r['mean'][2:4]]),seq(r['mean'][4:6]),seq(r['mean'][8:10])] for r in s['settings']]),
        ('Equal-count thinning. Errors are mean absolute cut / fill differences in m³ against the full sampled mesh and bilinear DEM, with relative errors in permille (‰) in parentheses. Max |dz| is the mean of the trial maxima over all input points.',
         ['Tol. (m)','Selection','Mean sites','Error vs full','Error vs DEM','Time (s)','Mean max residual (m)'],
         [[f"{r['tolerance']:.2f}",r['method'].title(),f"{r['count']:.1f}",bulk_error(r,'full'),bulk_error(r,'truth'),f"{r['seconds']:.2f}",f"{r['max_residual']:.3f}"] for r in t['means']])
    ]


CAPTIONS = [
    'Three computational channels share the survey geometry. Arrows distinguish the volume estimate, its uncertainty and decisions about additional observations.',
    'Native cross-platform desktop workstation (tin_earthwork_cass) executing Case 1B on the Cajon Pass corridor: (a) 2D constrained TIN CAD, zero-line decomposition, depth histogram and per-triangle table; (b) 3D cut/fill viewport and uncertainty-guided infill recommendations.',
    'Cajon Pass LiDAR corridor (Case 1A) and mesh convergence. The real concave footprint and longitudinal sampling frame define the integration domain under a fixed DEM perimeter rule.',
    'Kernel benchmark on identical binary64 inputs. Predicate signs, mesh construction and threaded volume reductions test different stages of the calculation.',
    'Cut, fill and net RMSE across independent hold-out terrains. Each comparison pairs the raw and bias-corrected estimates on the same observations.',
    'Noise propagation on Case 1A. Noise sampled at survey vertices passes through interpolation; the pointwise experiment applies noise directly at quadrature locations.',
    'Closed-loop infill and spatial change detection. Conditional attainment and detection power use different events and different groups of terrains.',
    'Maximum pointwise vertical residual at matched retained counts. Markers show trial means. Grid whiskers span the trial extrema.'
]

ALGORITHM = [
    ('Input', 'Finite sites with unique planar positions, observed heights and a positive vertical tolerance.'),
    ('Initialise', 'Retain the convex hull vertices. Build a triangulation of the retained sites.'),
    ('Evaluate', 'Locate each omitted site and interpolate its height on its containing triangle. Compute its absolute residual.'),
    ('Select', 'In each triangle with a violation, mark one omitted site with the largest residual.'),
    ('Update', 'Insert all marked sites together, rebuild the mesh and reassess the omitted sites.'),
    ('Certify', 'Check the final interpolant at every input site. Accept a tolerance claim only if all sites are covered and the maximum residual meets the tolerance.')
]

# TeX and accessible, offline HTML representations of the same numbered displays.
def frac(a,b):
    return f'<span class="frac"><span>{a}</span><span>{b}</span></span>'


EQUATIONS = [
    (r'D=(b_x-a_x)(c_y-a_y)-(b_y-a_y)(c_x-a_x).',
     'D = (b<sub>x</sub> − a<sub>x</sub>)(c<sub>y</sub> − a<sub>y</sub>) − (b<sub>y</sub> − a<sub>y</sub>)(c<sub>x</sub> − a<sub>x</sub>).'),
    (r'S=V_+-V_-=\frac{A}{3}(d_1+d_2+d_3).',
     'S = V<sub>+</sub> − V<sub>−</sub> = '+frac('A','3')+'(d₁ + d₂ + d₃).'),
    (r'V_+=\frac{A p^3}{3(p+q)(p+r)},\qquad V_-=V_+-S.',
     'V<sub>+</sub> = '+frac('Ap³','3(p + q)(p + r)')+',　V<sub>−</sub> = V<sub>+</sub> − S.'),
    (r'V_-=\frac{A r^3}{3(r+p)(r+q)},\qquad V_+=S+V_-.',
     'V<sub>−</sub> = '+frac('Ar³','3(r + p)(r + q)')+',　V<sub>+</sub> = S + V<sub>−</sub>.'),
    (r'B_j=\frac{V_{fN,j}-V_N}{f^{-1}-1},\qquad \widehat V_R=V_N-\overline B.',
     'B<sub>j</sub> = '+frac('V<sub>fN,j</sub> − V<sub>N</sub>','f⁻¹ − 1')+',　V̂<sub>R</sub> = V<sub>N</sub> − B̄.'),
    (r's_{\rm tot}^2=s_{\rm meas}^2+(1+1/J)s_B^2+d_B^2.',
     's²<sub>tot</sub> = s²<sub>meas</sub> + (1 + 1/J)s²<sub>B</sub> + d²<sub>B</sub>.'),
    (r'\mathbb E[V_-]=\iint_\Omega [\sigma\phi(\mu/\sigma)-\mu\Phi(-\mu/\sigma)]\,\mathrm dA.',
     'E[V<sub>−</sub>] = ∬<sub>Ω</sub> [σφ(μ/σ) − μΦ(−μ/σ)] dA.'),
    (r'\int_{-\infty}^{-a}(-\mu-\sigma z)\phi(z)\,\mathrm dz=-\mu\Phi(-a)+\sigma\phi(a),\quad a=\mu/\sigma.',
     '∫<sub>−∞</sub><sup>−a</sup> (−μ − σz)φ(z) dz = −μΦ(−a) + σφ(a),　a = μ/σ.'),
    (r'\sigma_T^2(x)=\boldsymbol\lambda(x)^{\mathsf T}\Sigma\boldsymbol\lambda(x).',
     'σ²<sub>T</sub>(x) = λ(x)<sup>T</sup>Σλ(x).'),
    (r'G(T)=\frac{A_T}{12}\sum_{e\subset T}\ell_e^2,\qquad g_T=\kappa_T\left[G(T)-\sum_{j=1}^3G(T_j)\right].',
     'G(T) = '+frac('A<sub>T</sub>','12')+' ∑<sub>e</sub> ℓ²<sub>e</sub>,　g<sub>T</sub> = κ<sub>T</sub>[G(T) − ∑<sub>j</sub> G(T<sub>j</sub>)].'),
    (r'u_t(x)=\sqrt{\sigma_m^2+e_t(x)^2},\quad L(x)=\sqrt{\sum_t q_t^2 u_t(x)^2}.',
     'u<sub>t</sub>(x) = √(σ²<sub>m</sub> + e²<sub>t</sub>(x)),　L(x) = √(∑<sub>t</sub> q²<sub>t</sub> u²<sub>t</sub>(x)).'),
    (r'R(K)=\max_{i\in P}|z_i-I_Kz(x_i)|\leq\tau.',
     'R(K) = max<sub>i∈P</sub> |z<sub>i</sub> − I<sub>K</sub>z(x<sub>i</sub>)| ≤ τ.')
]

ABSTRACT = """Railway earthwork estimates must distinguish excavation from embankment on narrow sites where shallow changes in elevation can reverse the sign of the work. We describe software that integrates a piecewise-linear height difference over a constrained triangulated irregular network and uses the resulting geometry to guide uncertainty assessment and survey design. Six experiments isolate errors arising from domain representation, numerical predicates, interpolation, measurement noise, change detection and point selection. Evaluation uses a public-domain USGS 3DEP 1 m LiDAR DEM in Cajon Pass (@sites@ stations across a @area@ m² concave footprint), paired with a balanced cut–fill comparison field on the same footprint, enabling independent reference integration for cut and fill. On identical binary64 inputs, the filtered double-double orientation predicate agreed with every rational reference sign, and the Qhull to native triangulation time ratio ranged from @speed@. On independent hold-out terrains, Richardson correction reduced component RMSE by @gain@%, although net RMSE increased on random layouts. A Gaussian half-wave law predicts the expected fill introduced near grade and explains why direct pointwise perturbations and noisy survey vertices give different results. Guided infill attained the interval target in every trial requiring additional observations, at higher mean point counts than capped random runs. Spatial calibration reduced false-positive area while sacrificing power on sparse surveys. At equal retained counts and @tol@ m tolerance, the mean maximum vertical residual was @tight@ times larger for grid thinning. These comparisons identify which improvements transfer to reported quantities and which depend on the sampling design."""

# One paragraph per block. Section, equation, table and figure markers are shared
# by both formats so the proof cannot silently omit a result or use a new order.
BODY = """
# Introduction

A railway yard can have almost the same elevation as its design for hundreds of metres. In such a reach, moving the design surface by a few millimetres can convert a shallow strip of excavation into embankment. An estimate used to balance material therefore has to answer two questions. How much ground lies on each side of the design, and how confidently can the survey distinguish the two sides? Agreement on the signed balance answers only part of the first question. Two estimators can return the same balance even if they assign quite different quantities of material to excavation and placement. The distinction matters whenever haulage, disposal and imported fill are costed separately.

The plan boundary matters as much as the vertical reference. A convex hull stretched across a bend admits ground beyond the works even when all survey sites themselves lie inside the contract limits. Conversely, a regular grid can omit strips along a concave edge through its choice of cell centres. These effects are particularly visible where a platform is long relative to its width. Curved-roadway models and comparisons of pit excavation methods identify how geometry and sampling enter volume estimation [@easa,yanalak]. Railway subgrade acceptance and engineering surveying standards provide the field context for the quantities considered here [@tb,gb]. The experiments concern computational estimates on specified domains. They do not constitute acceptance testing of completed works.

Triangulation offers a direct connection between a survey observation and an element of the terrain model. Local edge transformations and incremental insertion provide established constructions for Delaunay meshes [@lawson,bowyer,watson,sloan]. Constrained triangulation permits a boundary segment to survive even where the unconstrained tessellation would choose another diagonal [@chew,triangle]. The order in which sites enter a mesh affects the work spent finding their containing faces. Biased randomized insertion orders exploit this dependence [@brio]. Parallel constrained triangulation addresses another part of the construction cost [@coll]. None of these choices alone specifies how to integrate a face whose interpolated depth changes sign, or which height to assign to a required boundary vertex that has no measured elevation.

Arithmetic introduces a second distinction. A coordinate transform can reduce the magnitude of intermediate products, while a sign filter can identify decisions that require additional precision. Dekker's arithmetic and adaptive geometric predicates supply foundations for these operations [@dekker,predicates]. Quickhull and the SciPy implementation environment provide an independently developed comparison path [@barber,scipy]. Timing two libraries on a nominal point count leaves open whether both received the same rounded coordinates and returned a mesh covering the same area. The relevant evidence includes the sign of the determinant on the actual stored inputs, the sum of the areas of the returned faces, and the stage of the computation included in the clock.

Elevation processing introduces errors at a much larger physical scale. Distance weighting supplies a practical boundary interpolant [@shepard], but a densely sampled boundary polyline can still depend on very few independent elevations. Studies of digital elevation model uncertainty and repeat topographic surveys distinguish instrument error from errors introduced by interpolation and differencing [@wechsler,wheaton]. UAV ground filtering, point-cloud earthwork design review, roadside sensor placement and scan-to-model data quality illustrate the dependence of downstream engineering estimates on acquisition and preprocessing [@zeybek,kim,ma,wang]. Terrain approximation and quadric simplification provide ways to reduce geometric detail [@terrain,quadric]. For earthwork, the operational comparison is the change in separate integrated quantities at a given retained count, together with a vertical tolerance that can be checked at the original observations.

Three gaps motivate the experiment design. First, a matched-input timing result needs an independent geometric check before it can support an accuracy claim. Second, relative accuracy for cut, fill and their difference requires evaluation on terrains independent of the correction procedure. Richardson extrapolation provides a bias model [@richardson], yet its effect on the difference of two correlated estimates cannot be inferred from its effect on each one alone. Third, a detection limit based on instrument precision omits spatially variable interpolation error. Distribution-free regression inference and split-conformal calibration give a basis for scaling held-out residuals [@lei,bates]. Their sampling assumptions require particular care when the same terrain supplies neighbouring residuals. The following four contributions connect these questions to measurements that can be repeated.

!1 We separate domain, interpolation and integration effects on the Cajon Pass LiDAR corridor and a paired balanced cut–fill field on the same footprint, comparing signed and unsigned quantities against independent integrals.

!2 We evaluate a native triangulation and volume kernel against rational predicate signs, matched input bytes and measured hull coverage, and quantify the effect of threaded summation.

!3 We derive the expected negative volume of a Gaussian depth field, test it separately from vertex-noise propagation, and evaluate component-wise bias correction on independent terrains.

!4 We evaluate survey decisions through conditional interval attainment, spatial false-positive area and equal-count thinning error, recording the point demand, detection power and runtime accompanying each result.

# Software Architecture and Computational Kernel

## Three channels share a survey model

The geometric input consists of planar positions, observed elevations, a comparison surface and a boundary. Positive depth means that the observed ground lies above the comparison elevation. In a two-epoch calculation the first survey takes the place of the observed surface and the second takes the place of the design. Thus material removed between epochs has the same sign as excavation against a design. The common output is an ordered triple consisting of cut, unsigned fill and their signed difference. This convention also fixes the meaning of a negative net estimate when the terrain contains both operations.

Figure 1 follows three paths from observations to decisions. The geometry channel builds the surface and partitions volume by sign. The uncertainty channel can first reduce a dense cloud to a tolerance, then assess how the estimate changes under survey thinning or a specified noise law. The planning and change-detection channel uses spatial error information either to rank additional measurements or to distinguish change from plausible interpolation residuals. These paths answer different questions with common input conventions. A revised estimate obtained by bias correction belongs with its uncertainty information. Replacing the original triangle volumes with that estimate would obscure the geometry from which the correction was derived.

The C++20 library exposes the triangulation and reduction kernels to native command-line and graphical front ends. The Python calculator, command-line experiment drivers and graphical workflow provide the survey and statistical operations. Their coupling in the evaluation is through the survey representation, signed quantity convention and recorded numerical outputs. At the software-engineering level, the repository comprises 73 production source files totaling 41,305 lines of code—including 30 native C++20 files (25,583 lines covering the robust geometry core, multi-format I/O, CLI, and Win32/D3D11 and macOS/Metal graphical workstation) and 43 Python files (15,722 lines for statistical uncertainty estimation, adaptive survey planning, and analysis workflows)—supported by 49 automated test files (11,131 lines covering unit, headless-UI, and stress verification) and 14 reproducible benchmark scripts (12,034 lines). The workstation exchanges more than ten engineering formats (CSV, Excel, CASS DAT, DXF, LandXML 1.2, Esri ASCII DEM, LAS, GeoJSON, OBJ, STL, and GLB) and integrates interactive 2D constrained CAD, 3D cut/fill visualization, depth histograms, per-triangle breakdowns, and uncertainty-guided infill recommendations, as illustrated in Figure 2. The kernel benchmark links the compiled library directly without charging either engine for interactive drawing, file selection, or statistical fits.

%FIG1

%FIG2

## Local coordinates, filtered predicates and constrained meshing

For projected UTM 11N data the leading digits identify a position in the mapping frame. They convey little about the small separation of neighbouring observations. Computing an area by expanding coordinate products about the global origin can subtract terms many orders of magnitude larger than the final area. The kernel translates the mesh coordinates and normalizes by a common planar scale for insertion. The original coordinate frame still determines the physical area and reported position. Translation and uniform scaling preserve orientation in real arithmetic. In finite precision there is a separate question about whether an almost collinear triple can be distinguished from a genuinely collinear one.

%EQ1

The sign of (1) selects the side of the directed edge from a to b containing c. The fast evaluation subtracts products of coordinate differences and compares the magnitude of the result with a roundoff bound proportional to the sum of the product magnitudes. For an ambiguous subtraction, tin::robust_orient2d takes a Dekker-style double-double path. High and low parts retain a product and its residual, using a fused multiply-add for the latter. A pair of binary64 significands carries approximately 106 significant bits under favourable scaling. This finite expansion and its filter differ from arbitrary-length exact arithmetic. We use a rational reference to test the signs actually encountered, including inputs for which a nominal geometric perturbation disappeared when stored in binary64.

Construction uses a deterministic BRIO ordering with a Hilbert key to group nearby points within insertion levels. The Hilbert ordering favours local walks through neighbouring triangles, while the successive levels distribute early insertions through the domain. Cavity updates and circumcircle decisions maintain the triangulation. In a constrained problem the boundary edges must then appear in the connectivity, and only faces belonging to the specified domain may contribute material. This last condition matters at a re-entrant corner. Testing the exterior outline of a convex point set cannot distinguish the corner from the chord that bridges it. A boundary vertex needed for topology may receive an interpolated elevation, which must be counted as inferred information in the accuracy assessment.

Once the mesh and elevation differences are fixed, the contribution of each face can be computed independently. The parallel volume path partitions faces into chunks, accumulates local quantities, then combines the partial sums. No face needs a neighbouring face's volume to evaluate its own integral. The final additions nevertheless depend on how the partition is made. A comparison of parallel and serial results should therefore retain the absolute difference in cubic metres as well as the thread count. A bitwise comparison is a useful reproducibility diagnostic even when the physical difference lies far below the resolution of an input elevation.

## Exact zero-line decomposition

Let A be the plan area of a face and let its vertex depths be d₁, d₂ and d₃. The piecewise-linear surface is affine on that face. Its mean depth equals the arithmetic mean of the three vertex depths; integration gives the signed result in (2). If all depths have the same sign, the absolute signed volume belongs entirely to the corresponding component. If both signs occur, assigning the whole face by the sign of its mean preserves the signed balance but loses equal amounts of excavation and embankment. The lost amount can be significant even on a face with exactly zero signed volume.

%EQ2

For one positive vertex p and two negative vertices of magnitudes q and r, the zero-depth intersections lie at fractions p/(p+q) and p/(p+r) of the edges issuing from p. The triangular positive patch occupies the product of these two fractions of A, because scaling the two edge vectors scales their planar determinant by their product. Its affine depth has a single nonzero vertex value, so its mean is p/3. Multiplication and conservation of signed volume yield both components without constructing the quadrilateral on the opposite side.

%EQ3

For two positive depths p and q and one negative depth of magnitude r, the negative patch is the small triangle. Reversing the signs in the same argument yields (4). Zero-valued vertices are handled by continuity or directly as a same-sign face when the other values permit it. An identically zero face contributes zero to both sums. These expressions are exact for the interpolated depth, which is the relevant qualification when two surfaces have different breaklines. If a face spans a change in slope of the comparison surface, it must be partitioned into regions of common affinity for this argument to apply to their difference.

%EQ4

# Uncertainty Quantification, Adaptive Planning, and Thinning Algorithms

## Hold-out Richardson correction and total variance

Repeatedly removing a fraction of the interior observations produces a coarser estimate while retaining the hull. If the leading volume bias varies inversely with interior point count N on a two-dimensional domain, retaining a fraction f multiplies that leading term by the reciprocal of f. The coarse-minus-fine difference thus estimates the bias already present at full density after division by the known scale difference. Equation (5) is applied component by component. Here j indexes a successful subsample and the bar averages its bias estimates. The implementation retains half the interior points. The held-out terrains in Section 4 evaluate the procedure as a whole and play no role in these within-survey subsamples.

%EQ5

The sign in (5) is important. A coarse mesh that systematically misses the peaks can underestimate excavation still further than the full mesh. In this situation the inferred bias is negative and subtraction increases the reported excavation. If coarse meshes disagree strongly about features between observations, the same calculation also generates a large spread. The variance estimate uses both sorts of information. In (6), J is the number of successful subsamples, the sample variance of their inferred biases is denoted by s² with subscript B, and the final term accounts for uncertainty about the bias model itself. The measurement term contains an area-weighted random contribution and a coherent datum contribution for each uncertain survey.

%EQ6

For a component the model-doubt term uses the squared mean bias multiplied by a layout-dependent squared inflation factor. The factor is one half for irregular layouts and one for nearly regular layouts, since random deletion disrupts the spacing pattern of a regular survey. For net volume the code uses the sum of the squared cut and fill biases in this term. Using the squared net bias alone could give a narrow interval precisely when two large, uncertain biases cancel. Reported half-widths use a normal multiplier with the estimated total scale. The resulting intervals are engineering estimates whose empirical coverage can be checked on known terrains; the leading bias need not obey the assumed density law at every spacing.

## Analytical half-wave rectification law

%PROP

Let the plan domain be measurable with finite area. Suppose the depth field is jointly measurable and has Gaussian marginal distribution at almost every position x, with mean μ(x) and standard deviation σ(x). Assume that the integral of the absolute mean plus the standard deviation is finite. Write φ and Φ for the standard normal density and distribution function. Define fill as the integral of the negative part of the depth, taken as a positive quantity. Its expectation is given by (7), with the integrand interpreted as the negative part of the mean wherever the standard deviation vanishes.

%EQ7

%ENDPROP

%PROOF

Fix a location with positive standard deviation and write its depth as μ plus σ times a standard normal variable. A fill contribution occurs only below zero, equivalently when the normal variable is below minus the standardized mean. Integrating minus the depth on that half-line gives (8). The first term follows from the definition of the normal distribution function. For the second, the derivative of the normal density is minus its argument times the density, and the density tends to zero at minus infinity. Symmetry gives the density at the positive standardized mean. At zero variance the height is deterministic and its negative part has the stated value.

%EQ8

The random integrand defining fill is measurable and nonnegative, so Tonelli's theorem interchanges spatial integration and expectation. The assumed integral bound makes the result finite because the negative part is bounded by the absolute depth and a standard normal has finite first absolute moment. Applying the preceding marginal calculation under the spatial integral proves (7). No independence between locations was used. Spatial dependence becomes necessary when calculating the variance of the integrated volume, which contains covariances between pairs of locations.

%ENDPROOF

At grade the mean contribution per unit area is the standard deviation divided by the square root of twice pi. This predicts a positive expected fill even though the expected signed depth vanishes. Far on the cut side the probability of crossing zero decreases; far on the fill side the expected negative part approaches the deterministic fill depth. The same argument applied to the opposite sign gives expected cut. Subtracting the two returns the integrated mean signed depth. Thus increased mean excavation and increased mean placement can accompany little change in expected net material. A positive datum shift acts differently because it moves the mean everywhere in the same direction.

For a fixed mesh, let λ collect the barycentric weights of the vertex elevations and let Σ be their covariance matrix. Interpolation gives the variance in (9). For independent vertices of equal variance, the variance multiplier is the sum of the squared weights. Inside a nondegenerate triangle that sum is less than one and reaches one third at its centroid. With perfectly correlated equal-amplitude noise the multiplier is one everywhere. Boundary IDW vertices derived from the same observations are correlated even when the underlying instrument errors are independent. Their interpolation weights can instead be composed back to the source survey before applying (9). Both the interpolated mean and the local standard deviation must enter (7) to predict survey-based fill.

%EQ9

## Curvature-driven closed-loop infill

The survey planner associates a curvature scale with each region from local interpolation residuals. In a smooth region an affine interpolant's height error increases with curvature and squared edge length. Multiplication by area turns this height proxy into a volume proxy. Equation (10) gives the geometric term and predicted gain from replacing a parent triangle by three children meeting at a candidate centroid. A long thin triangle and a compact triangle of equal area can therefore receive different scores. The curvature weight gives priority to faces where this geometric opportunity coincides with evidence of unresolved relief. The calculation ranks observation locations without presuming to know the sign of the missing height.

%EQ10

The initial plan projects a target relative half-width under two assumptions. The optimistic projection uses the fraction of estimated interpolation error remaining after the recommended insertions. A conservative density projection reduces the interpolation scale in proportion to the original count divided by the enlarged count. The random measurement scale decreases more slowly, with the square root of that ratio. A bracket formed from the two forecasts is a planning estimate. Once a batch is measured, the observed elevations may reveal greater curvature or change the estimated quantities against which relative widths are measured. Rebuilding the mesh and recalculating the interval after each batch allows either effect to alter the next recommendation.

## Split-conformal spatial change significance

In a two-epoch comparison, independent instrument noise with a common standard deviation gives the familiar fixed detection limit of 1.96 times the square root of two times the instrument standard deviation. This limit assigns the same threshold to an unsampled ridge as to a flat, densely observed surface. The spatial rule in (11) adds a local interpolation scale e to the instrument scale for each epoch t. It calibrates a multiplier q using absolute held-out residuals divided by the estimated scale at the omitted locations. Each epoch contributes its squared calibrated scale to the threshold. A fixed design has no survey-noise term. The classification uses the sign of the measured difference where its magnitude exceeds the local limit.

%EQ11

The implementation withholds ten percent of interior observations in each of three random splits. For each split it rebuilds the interpolant and error map on retained sites, then scores the withheld observations. The pooled multiplier uses the ordered score at the ceiling of the confidence level times the number of scores plus one, with the rank clipped to the available range. With insufficient scores the implementation falls back to the normal multiplier. The single-split exchangeable construction motivates this rank choice. Reusing sites across splits, evaluating spatially dependent grid cells and combining two separately calibrated scales in quadrature do not establish a distribution-free simultaneous guarantee for a change map. False area and power are therefore measured directly on paired terrains.

## Tolerance-guaranteed batch-greedy thinning

An import workflow can contain many more elevations than the volume calculation needs in smooth regions. Tolerance-based thinning selects a subset K and evaluates its piecewise-linear interpolant at the original observations P. The finite-set test in (12) gives an operational meaning to the vertical tolerance. It differs from a tolerance on average residual, since a single failing point prevents certification. Starting from the convex hull retains support at the perimeter. In each round the largest violating residual in each affected triangle supplies a candidate, allowing distant regions to be refined together. Rebuilding after a batch is necessary because the connectivity, and hence the errors even at previously satisfactory omitted sites, can change.

%EQ12

%ALG

The stopping certificate applies at measured positions. It cannot bound an unsampled break in slope or distinguish an isolated observation error from a physical feature of the same height. In exact arithmetic, with distinct positions and no resource limits, every unsuccessful round inserts at least one new site, so the finite process terminates. The implementation has point and iteration limits. An iteration stop or a failure of point location requires a separate final residual check before claiming the tolerance. The experiment reconstructs the final mesh and checks the original sites. It measures the volume effect separately because different triangulations can cross between observations even if they agree closely at all observation coordinates.
"""

RESULTS_BODY = """
# Experimental design

## Cajon Pass LiDAR corridor and reference integration

Experiments 1 and 3B use the USGS 3DEP one-metre elevation tile [@usgs3dep]. Stoker and Miller evaluated consistency and accuracy across 3DEP products [@stoker]. The source tile @tile@ (@crs@, SHA-256 in the dataset citation) contains @valid@ valid elevations in NAD83 / UTM zone 11N. A cubic spline follows the specified corridor waypoints with a smoothed lateral adjustment using near-grade elevations. The measured centerline grade is @grade@‰. The calculations represent a designed right-of-way envelope and @sites@ reproducible simulated survey positions sampled directly from the bilinear terrain interpolation. The domain covers @area@ m² over @length@ m, with widths of @width@ m. Both footprints contain @nodata@ nodata pixels. The convex hull adds @excess@% to the corridor area.

Station is measured in metres along the fitted curve, and the transverse coordinate is signed distance from the curve. In Case 1A a fitted longitudinal grade and cross-slope define the design plane in those coordinates. Full right-of-way regrading puts @a_cut@% of the area in cut with mean absolute depth @a_depth@ m, well beyond centimetre-scale leveling. Case 1B uses only a constant longitudinal grade, with an intercept that balances the integrated excavation and placement. Case 1B has @b_cut@% cut area and @b_depth@ m mean absolute depth. Neither design represents an approved track alignment.

The reference integrates each sign of bilinear terrain elevation minus design separately. Each integration uses clipped strips with breakpoints at polygon vertices and two Gaussian nodes per direction. Agreement between the 0.10 m and 0.20 m evaluations measures numerical sensitivity independently of the survey triangulation. For Case 1B the reference net approaches zero, so net discrepancies are expressed relative to the sum of cut and fill. Component discrepancies retain their own reference volumes as denominators.

Experiment 1 also varies interior density on Case 1B. The sampling design assigns six randomized transverse strata within each longitudinal stratum. Each density is repeated across layouts drawn by the same rule. Boundary edges are subdivided at a maximum spacing of @spacing@ m, and all methods use the same bilinearly sampled perimeter elevations. Holding this rule fixed permits a reproducible comparison across densities. These additional perimeter samples (@boundary@) supplement the interior count. The fitted slope consequently reflects both the interior sampling law and the treatment of the perimeter.

## Independent terrains, numerical controls and decision outcomes

Experiment 2 separates predicate timing, triangulation timing and volume reduction. A rational determinant evaluates the sign of each stored input triple, including triples that become collinear on conversion to binary64. Both triangulators receive the same point bytes. Core time is measured after warm-up and process memory includes the runtime that hosts the library. The comparison records triangle counts and summed triangle area because an engine can finish sooner if its output omits small peripheral faces. The reduction benchmark starts with an existing mesh, holds its face contributions fixed, and changes the requested number of threads.

Experiment 3A uses independent hold-out terrains generated with seeds @seeds@, with each terrain evaluated under each designated density and layout. Within a setting, raw and corrected estimates use the same observations. Their errors are measured against independent numerical terrain integrals before squaring and averaging across terrains. This pairing avoids attributing a favourable terrain draw to the correction. Interval coverage counts the terrains whose reference lies within the estimated limits. In contrast, Experiment 3B returns to Case 1A on the corridor. The nearest @neighbors@ interior observations propagate their perturbations to each DEM perimeter sample using inverse squared distance weights. A single observation can consequently influence several faces. A separate Monte Carlo calculation perturbs the DEM depth directly at quadrature points to test Proposition 1 under its specified marginal law.

The planning experiment records which terrains already meet their interval target at baseline. For those requiring infill, both policies begin with the same information, acquire observations and recompute their estimates. The table reports average effort over all such runs, including runs stopped at the round limit. Spatial change detection instead uses paired surveys and an assigned change field. False area is evaluated on nearly stationary ground and power on appreciably changed ground. Finally, three seeded samples cover the same fully valid rectangular DEM patch. The reference mesh connects all sampled pixel centres plus the four corners. The terrain reference integrates every bilinear raster cell in the rectangle. Comparing both quantifies the effects of terrain sampling and subsequent thinning.

# Results

## Boundary treatment and component accuracy

Table 1 reports all methods on the supplied sites. The unclipped hull overestimates Case 1A cut and fill by @hull_a@%, respectively. In Case 1B the fill overestimate is @hull_b_fill@% and the absolute gross-normalized net error is @hull_b_net@%. Splitting mixed faces reduces Case 1B cut/fill errors from @unsplit_b@% to @split_b@%. In Case 1A a small absolute discrepancy in fill carries substantial relative weight because the reference fill occupies little of the profile. In Case 1B the component estimates are closer to one another in magnitude. The unconstrained hull integrates additional terrain across the bend. Its signed balance and separate component volumes must therefore be interpreted alongside its footprint. Splitting mixed faces leaves the signed balance unchanged on a given triangulation, as required by (2). Comparison with the analytical integral shows that a more faithful decomposition of the interpolant need not improve both component errors against the terrain on every layout.

%TAB1

Figure 3 summarizes the density experiment. The five-seed mean errors and fitted slopes quantify the observed density dependence. The split TIN error decreases strictly from @conv@% (α = @alpha@, R² = @r2@). The 2 m and 5 m grids and the 25 m sections each reverse direction at an intermediate density. The dense reference grids differ by less than @grid_bound@ across the two cases and three reported quantities. This provides a scale for interpreting the larger differences among survey-based estimates. Regular evaluation grids also introduce a finite cell-size error. Refining the survey alone cannot remove error introduced during the subsequent raster evaluation.

%FIG3

## Arithmetic, coverage and reduction order

At UTM 11N origin (@origin@ m), the robust predicate matched all @correct@/@triples@ reference signs with zero sign flips. At the smallest perturbation, global shoelace, naive differences and centroid shifting gave @mismatch@% mismatches, respectively. Subtracting coordinates before taking products already removes many failures of the global shoelace expression, but ambiguous triples remain in the smallest perturbation regimes. Table 2 gives construction times for the complete point sets. The Qhull to C++20 median time ratio spans @speed@. At @peak_n@ points the ratio reaches @peak_speed@×. At @largest@ real USGS pixel centres it is @last_speed@× (@build_times@ ms, C++ then SciPy/Qhull). Peak process RSS is @rss@ MB in that order, a @rss_ratio@× ratio. The two outputs differ by @tri_diff@ triangle and @area_diff@ m² at that size. The C++20 area shortfall relative to the hull remains @hull@. These narrow peripheral slivers account for a difference in covered area, so the times compare constructions with measurably different output. The sign experiment checks one predicate and cannot certify all topological decisions during insertion.

%TAB2

At @largest@ points, @threads@ threads took @thread_times@ ms respectively. Across the threaded comparisons the largest absolute departure from the serial cut, fill or net is @delta@ m³. Parallel chunking changes the order of floating-point additions, including the subtraction used to report net. A small balance formed from large component sums may amplify a relative difference even when the absolute difference is small. Figure 4 therefore treats throughput and numerical agreement as separate observations. Memory comparisons likewise describe complete benchmark processes, including the Python runtime on the SciPy side. Neither the construction timer nor the reduction timer measures elapsed time from survey import to a delivered quantity report.

%FIG4

## Hold-out correction and noise propagation

Empirical interval coverage ranges from @coverage@%. Component RMSE falls by @gain@% across the hold-out settings in Table 3. Net RMSE falls for the regular layouts and increases by @net@ for the two random layouts in ascending order of size. Squaring the difference between component errors introduces a cross term. Corrections that remove a common component of bias from excavation and embankment can also remove a cancellation present in the raw balance. Figure 5 shows the resulting reversal directly. Each coverage proportion is based on @hold_count@ terrains per setting, so one missed interval changes the reported proportion by @step@ percentage points. High observed coverage in this experiment gives limited resolution for assessing calibration in a particular layout.

%TAB3

%FIG5

In Experiment 3B, the largest absolute relative difference between predicted and simulated pointwise mean fill remains below @wave_bound@ (@zrange@ Monte Carlo standard errors across amplitudes). As correlation length increases across @lc@ m, net SD rises from @sd_low@ m³ at @mm_low@ mm noise and from @sd_high@ m³ at @mm_high@ mm noise. Datum shifts of @bias_mm@ mm increase net volume by @bias@ m³. At @noise@ mm, excess fill is @fine@ m³ by fine quadrature, @mc@ m³ by Monte Carlo and @grid_wave@ m³ using the interpolated one-metre depth grid in Fig. 6. Independent vertex noise yields @vertex_excess@ m³ above its own noiseless TIN baseline. Figure 6 compares that test with perturbations of survey elevations. At the largest independent vertex-noise amplitude, @noise@ mm, mean survey fill is @vertex_fill@ m³ compared with @direct_fill@ m³ predicted for direct pointwise noise of the same amplitude. Averaging vertex errors in triangle interiors reduces local variance. Positive spatial correlation weakens this averaging and can increase the spread of the integrated quantity even where the marginal instrument scale is unchanged. A coherent positive datum shift additionally displaces the mean depth towards excavation and removes shallow fill.

%FIG6

## Infill, significant change and retained observations

On controlled terrains, guided infill met the interval target in @attained@/@needed@ runs requiring additional observations. Random attainment ranged from @random_rate@%. It used more points on average than the capped random runs in every setting in Table 4. For example, starting from @plan_n@ random sites, guided and random runs added means of @guided_points@ and @random_points@ sites, respectively. The random policy sometimes exhausted its allowed rounds with its interval still above target. Its lower mean point count consequently includes incomplete runs. Guided bracket capture ranged from @capture@ among finite initial forecasts. A bracket can fail even when subsequent guided observations attain the target because new elevations change both the estimated curvature and the relative width. The interval stopping event and the error against analytical truth are distinct outcomes, and only the simulated evaluator can observe the latter.

%TAB4

On the controlled paired terrains in Table 5, false-positive area ranges from @false_c@% under split-conformal calibration and @false_f@% under a fixed threshold. At the sparse @sparse@-site random setting, detection power is @power@ for the calibrated and fixed rules respectively. At higher density the power difference narrows. Thresholding removes many small changes assigned to nominally stable ground, but it can also exclude the shallow margins of genuine earthworks. Significant cut and fill thus measure the portion supported by the chosen threshold. Figure 7 presents the planning and classification outcomes together because both depend on spatial interpolation error, while their denominators and uses remain distinct.

%TAB5

%FIG7

Table 6 compares @cloud_n@ real USGS pixel centres plus corner support from a @rect_n@-pixel mountain rectangle with @relief@ m of relief. Adaptive retention is @retention@% at tolerances of @tols@ m. Signed local errors can cancel across the mountain: the largest mean bulk component error across both methods and references is @bulk_permille@‰. All @cert@/@runs@ adaptive runs satisfy the pointwise tolerance at every input site. At matched counts, individual grid maxima span @grid_max@ m; at @tol@ m the mean grid maximum is @tight@ times the adaptive mean maximum (Fig. 8). At @tol@ m tolerance the ratio of grid to adaptive mean absolute component error against the full mesh ranges from @thin@. Selection takes @times@ for adaptive and grid thinning respectively. The comparison includes the work of matching the grid budget. Figure 8 shows trial-mean maximum residuals with the grid trial range. The finite-site residual criterion was met in the adaptive trials. Matching the number of retained sites puts the methods on a common storage budget, although it leaves their computational budgets unequal.

%TAB6

%FIG8

# Discussion and limitations

The LiDAR DEM resolves terrain at one-metre spacing. Simulating survey positions on its bilinear interpolant preserves the measured elevation relief and permits reproducible comparisons across designs. Independent field surveying would be needed to verify the exact rail crown, individual tracks, perimeter breaklines and reference elevations at subpixel scale.

The boundary rule places a practical limit on the observed convergence, with α = @alpha@ under fixed @spacing@ m DEM perimeter spacing. The experiment estimates that slope jointly with interior interpolation. It does not isolate a causal ceiling due solely to spacing, nor establish an asymptotic rate for a survey with measured perimeter levels. A boundary sensitivity study would vary elevation support independently of geometric subdivision. Similarly, the @hull@ hull sliver shortfall matters most when omitted peripheral faces contain material of one sign. Area agreement alone gives no volume bound without information about depth on the omitted region. The @delta@ m³ reduction-order difference, by contrast, was measured on fixed geometry and cannot explain a difference in coverage.

For quantity reporting, the random-layout net RMSE increases of @net@ qualify the component improvements. A procurement decision based on cut and fill separately can value a correction differently from a decision based on material balance. Interval coverage on independent terrains answers a further question. It gives the observed frequency of covering a reference under the chosen generator and sample sizes. It cannot account for an unmodelled datum error shared by a project survey. Proposition 1 provides the expected contribution from crossings of grade, but estimating a project-specific risk of excess placement also requires a covariance model and a credible estimate of the local mean depth.

The planning and change experiments illustrate two different costs of acting on interpolation uncertainty. Guided infill used more points than capped random runs, and initial brackets captured @capture@ of guided counts where both endpoints existed. Field cost can also depend on access and travel between stations, neither of which is represented by a count. On the sparse random layout, calibration reduced false area at the cost of detection power. Power was @power@ for the calibrated and fixed rules, respectively. Ground near the threshold can be consequential when spread over a long reach. The binary classification and the unthresholded component volumes should therefore be retained together when judging how much material a detection rule suppresses.

Thinning also exchanges one resource for another. At @tol@ m tolerance the measured selection times of @times@ can be compared with the component errors for each method. The timing protocol permits overlap with other validation work, and only selection is timed. Savings in downstream storage or repeated triangulation were not timed end to end. A narrow unsampled ditch remains invisible to the residual test regardless of the tolerance entered. Where breaklines or boundary elevations carry independent engineering significance, preserving those observations is a separate constraint on the selection problem. The equal-count comparison evaluates the specified sampling policies on the recorded terrains and leaves that constrained comparison open.

# Conclusions

Separating domain coverage, signed integration and survey error changes the interpretation of an earthwork benchmark. Exact integration on an affine face preserves the cut and fill represented by that face. Independent terrain integrals then reveal what the sampled surface missed. On the railway corridor footprint the boundary treatment and the balance between excavation and embankment affected how strongly a discrepancy appeared in the reported quantities. In the native kernel, matched inputs permitted a direct timing comparison, while the hull audit and the serial reduction supplied distinct checks on the resulting geometry and arithmetic.

On independent terrains, component correction reduced excavation and embankment RMSE across the tested settings. The random-layout balance results qualify its use for estimating net material. For shallow fill, the Gaussian calculation links a local elevation scale to an expected quantity and clarifies how interpolation alters that scale. Survey planning, change classification and thinning each gained accuracy on a specified outcome at a measurable cost in observations, power or time. Recording those costs alongside the separate volume estimates gives a reviewer the information needed to decide which outcome matters for the survey at hand.
"""

BACK_MATTER = [
    ('CRediT authorship contribution statement',
     AUTHOR + ': Conceptualization, methodology, software, validation, formal analysis, visualization, writing – original draft, writing – review and editing.'),
    ('Declaration of competing interest', 'The author declares no competing interests.'),
    ('Data and code availability',
     'The repository contains the trial-level data and experimental protocols in docs/paper_aes/aes_master_experiments.json. Input hashes, the source revision, compiler settings and software versions are recorded in its metadata. The experiment driver is tools/run_aes_experiments.py. The figures and manuscript are generated by tools/generate_aes_figures.py and tools/build_paper_aes_en.py, respectively.')
]


def experimental_values(data):
    y, _, u, _, s, t = (data[f'experiment_{i}'] for i in range(1, 7))
    protocol = y['protocol']
    spacing, neighbors = re.search(r'<=([\d.]+) m.*?k=(\d+)', protocol['boundary']).groups()
    seeds = sorted(r['seed'] for r in u['holdout'][0]['trials'])
    assert all(sorted(r['seed'] for r in row['trials']) == seeds for row in u['holdout'])
    noise = max((r for r in u['rtk']['regimes'] if r['kind'] == 'iid'), key=lambda r: r['mm'])
    direct = next(r for r in u['rtk']['half_wave'] if r['mm'] == noise['mm'])
    sparse = min(r['n'] for r in s['settings'] if r['layout'] == 'random')
    tol = sorted({r['tolerance'] for r in t['means']})[1]
    plan = next(r for r in data['experiment_4']['settings'] if r['layout'] == 'random')
    values = summary(data)
    values.update(plan_n=plan['n'], guided_points=f"{plan['stats'][0]['added']:.1f}",
                  random_points=f"{plan['stats'][1]['added']:.1f}")
    values.update(grade=f"{y['centerline_grade_permille']:.2f}",
                  spacing=spacing, neighbors=neighbors, coordinates=protocol['local_coordinates'].split('. ')[0],
                  seeds=f'{min(seeds)}–{max(seeds)}', hold_count=len(seeds), step=f'{100/len(seeds):g}',
                  noise=noise['mm'], vertex_fill=f"{noise['mean'][1]:.2f}", direct_fill=f"{direct['theory']:.2f}",
                  sparse=sparse, tol=tol)
    k = data['experiment_2']
    def span(numbers, precision):
        numbers = list(numbers)
        return f'{min(numbers):.{precision}f}–{max(numbers):.{precision}f}'
    def sequence(numbers, precision):
        return ' / '.join(f'{v:,.{precision}f}' for v in numbers)
    dem = data['metadata']['dem']
    info = dataset_info(data)
    hashes = data['metadata']['sha256']
    raster_path = next(key for key in hashes if Path(key).name == info['tile'])
    # Relief and the predicate origin are absent from the result schema. Use the
    # hash-pinned raster and experiment driver identified by the archive.
    driver = 'tools/run_aes_experiments.py'
    for key in (raster_path, driver):
        if hashlib.sha256((ROOT/key).read_bytes()).hexdigest() != hashes[key]:
            raise ValueError(f'Archived input hash mismatch: {key}')
    origin = re.search(r'rng.uniform\([^\n]+?\)\+\[([\d.]+),([\d.]+)\]', (ROOT/driver).read_text()).groups()
    from aes_usgs import DEM
    from generate_aes_figures import half_wave_curve
    rectangle, en = DEM().rectangle()
    trial = t['trials'][0]
    assert list(rectangle.shape) == trial['rectangle_shape_rc'] and list(en) == trial['rectangle_origin_en']
    amplitudes, curve = half_wave_curve(y['corridor_geom'], [noise['mm']])
    rows = k['triangulation']
    largest = max(rows, key=lambda r:r['n'])
    peak = max(rows, key=lambda r:r['speedup'])
    cpp, qh = largest['cpp'], largest['qhull']
    scale = sorted((r for r in k['scaling'] if r['n']==largest['n']),key=lambda r:r['threads'])
    pred = min(k['predicates'],key=lambda r:r['epsilon'])['methods']
    total = sum(len(r['exact_signs']) for r in k['predicates'])
    rtk = u['rtk']
    corr = [r for r in rtk['regimes'] if r['kind']=='correlated']
    levels = sorted({r['mm'] for r in corr})
    datum = [r for r in rtk['regimes'] if r['kind']=='datum']
    plans = data['experiment_4']['settings']
    adaptive = [r for r in t['means'] if r['method']=='adaptive']
    mid = {r['method']:r for r in t['means'] if r['tolerance']==tol}
    values.update(**info, valid=f"{dem['valid_pixels']:,}",
        boundary=y['boundary_count'], excess=f"{y['hull_excess_pct']:.2f}",nodata=max(r['nodata_pixels'] for r in y['coverage'].values()),
        hull_a=sequence(y['A']['methods']['hull']['error_pct'][:2],2),
        hull_b_fill=f"{y['B']['methods']['hull']['error_pct'][1]:.2f}",hull_b_net=f"{y['B']['methods']['hull']['error_pct'][2]:.2f}",
        conv=' to '.join(f"{r['mean_cut_fill_error_pct']['split']:.2f}" for r in (y['convergence'][0],y['convergence'][-1])),
        r2=f"{y['fits']['split']['r_squared']:.3f}",origin=sequence(map(float,origin),0).replace(' / ', ', '),
        triples=f'{total:,}',correct=f"{total-sum(r['methods']['robust']['flips'] for r in k['predicates']):,}",
        mismatch=sequence((pred[k]['pct'] for k in ('expanded','naive','centroid')),2),
        speed_short=span((r['speedup'] for r in rows),1)+'×', peak_n=f"{peak['n']:,}",peak_speed=f"{peak['speedup']:.2f}",
        largest=f"{largest['n']:,}",last_speed=f"{largest['speedup']:.2f}",build_times=sequence([cpp['median_ms'],qh['median_ms']],2),
        rss=sequence([cpp['peak_process_rss_MB'],qh['peak_process_rss_MB']],2),rss_ratio=f"{qh['peak_process_rss_MB']/cpp['peak_process_rss_MB']:.1f}",
        tri_diff=largest['qhull_triangles']-largest['cpp_triangles'],area_diff=f"{largest['qhull_triangle_area_sum_m2']-largest['cpp_triangle_area_sum_m2']:.2f}",
        threads=sequence((r['threads'] for r in scale),0),thread_times=sequence((r['stats']['median_ms'] for r in scale),2),
        coverage=span((v for r in u['holdout'] for v in r['coverage_pct']),0),gain_short=span((v for r in u['holdout'] for v in r['reduction_pct'][:2]),0),
        wave_exact=f"{max(abs(r['relative_diff_pct']) for r in rtk['half_wave']):.5f}",zrange=span((abs(r['mc_z']) for r in rtk['half_wave']),2),
        lc=span((r['length'] for r in corr),0),bias_mm=sequence((r['mm'] for r in datum),0),
        bias=sequence((r['mean'][2]-rtk['noiseless_survey'][2] for r in datum),1),
        fine=f"{direct['theory']-y['A']['reference'][1]:.3f}",mc=f"{direct['mean']-y['A']['reference'][1]:.3f}",
        grid_wave=f"{curve[amplitudes==noise['mm']].item():.3f}",vertex_excess=f"{noise['mean'][1]-rtk['noiseless_survey'][1]:.3f}",
        needed=sum(r['needed'] for r in plans),attained=sum(round(r['stats'][0]['attainment_pct']*r['needed']/100) for r in plans),
        random_rate=span((r['stats'][1]['attainment_pct'] for r in plans),1),
        false_c=span((100*r['mean'][0] for r in s['settings']),2),false_f=span((100*r['mean'][1] for r in s['settings']),2),
        rect_n=f"{trial['valid_pixels']:,}",cloud_n=f"{int(re.search('([0-9]+)-pixel',t['protocol'])[1]):,}",relief=f'{rectangle.max()-rectangle.min():.2f}',
        retention=sequence((r['retention_pct'] for r in adaptive),2),tols=sequence((r['tolerance'] for r in adaptive),3),
        bulk_permille=f"{10*max(v for r in t['means'] for key in ('pct_error_full','pct_error_truth') for v in r[key]):.3f}",
        runs=len(t['trials']),cert=sum(r['adaptive']['exceedances']==0 for r in t['trials']),grid_max=span((r['grid']['max_residual'] for r in t['trials']),2),
        tight=f"{mid['grid']['max_residual']/mid['adaptive']['max_residual']:.0f}")
    for label, mm in zip(('low','high'), levels):
        group = sorted((r for r in corr if r['mm']==mm),key=lambda r:r['length'])
        values['mm_'+label] = mm
        values['sd_'+label] = ' to '.join(f"{r['sd'][2]:.2f}" for r in (group[0],group[-1]))
    for c in 'AB':
        values[c.lower()+'_cut'] = f"{y[c]['cut_area_pct']:.2f}"
        values[c.lower()+'_depth'] = f"{y[c]['mean_abs_depth_m']:.3f}"
    for method in ('split','unsplit'):
        values[method+'_b'] = sequence(y['B']['methods'][method]['error_pct'][:2],2)
    return values


def latex_text(value):
    replacements = {'&': r'\&', '%': r'\%', '_': r'\_', '#': r'\#', '–': '--',
                    '²': r'\ensuremath{^{2}}', '³': r'\ensuremath{^{3}}', '⁴': r'\ensuremath{^{4}}',
                    '⁵': r'\ensuremath{^{5}}', '⁻': r'\ensuremath{^{-}}', '≤': r'\ensuremath{\le}',
                    '×': r'\ensuremath{\times}',
                    '‰': r'\textperthousand{}', '·': r'\ensuremath{\cdot}', '−': r'\ensuremath{-}'}
    for c, name in zip('αΣΦλμσφπ', ('alpha', 'Sigma', 'Phi', 'lambda', 'mu', 'sigma', 'phi', 'pi')):
        replacements[c] = r'\ensuremath{' + '\\' + name + '}'
    replacements.update({c: r'\ensuremath{_{'+str(i)+'}}' for i, c in enumerate('₀₁₂₃')})
    return ''.join(replacements.get(ch, ch) for ch in str(value))


def render_table(number, table):
    caption, headings, rows = table
    lines = [r'\begin{table}[htbp]', r'\centering\small', r'\caption{'+latex_text(caption)+'}',
             r'\resizebox{\linewidth}{!}{\begin{tabular}{l'+'r'*(len(headings)-1)+'}', r'\toprule']
    html = [f'<div class="scroll"><table><caption>Table {number}. {escape(caption)}</caption><thead><tr>']
    html.extend(f'<th scope="col">{escape(h)}</th>' for h in headings)
    html.append('</tr></thead><tbody>')
    for i, row in enumerate([headings, *rows]):
        assert len(row) == len(headings)
        lines.append(' & '.join(map(latex_text, row)) + r' \\')
        if i == 0:
            lines.append(r'\midrule')
        else:
            html.append('<tr>'+''.join(f'<td>{escape(cell)}</td>' for cell in row)+'</tr>')
    lines.extend([r'\bottomrule', r'\end{tabular}}', r'\end{table}'])
    html.append('</tbody></table></div>')
    return '\n'.join(lines), ''.join(html)


def render_algorithm():
    steps = [ALGORITHM[0][1], ALGORITHM[1][1], 'Repeat until certified or a resource limit is reached:',
             '    '+ALGORITHM[2][1], '    Stop refinement if no omitted site violates the tolerance.',
             '    '+ALGORITHM[3][1], '    '+ALGORITHM[4][1], ALGORITHM[5][1],
             'Return the retained sites and the result of the final check.']
    title = 'Algorithm 1. Batch-greedy vertical-tolerance thinning'
    tex = [r'\begin{figure}[htbp]', r'\hrule\medskip', r'\textbf{'+title+r'}\par\medskip\hrule',
           r'\begin{enumerate}']
    html = [f'<aside class="algorithm"><strong>{title}</strong><ol>']
    for step in steps:
        tex.append(r'\item '+(r'\hspace*{1em}' if step.startswith(' ') else '')+latex_text(step.strip()))
        html.append('<li'+(' class="indent"' if step.startswith(' ') else '')+'>'+escape(step.strip())+'</li>')
    return '\n'.join(tex+[r'\end{enumerate}\hrule', r'\end{figure}']), ''.join(html+['</ol></aside>'])


CITATION = re.compile(r'\[@([a-z0-9,]+)\]')


def render_body(body, tables, citation_order):
    tex, html = [], []
    section = sub = 0
    box = {'%PROP': (r'\begin{proposition}', '<section class="theorem"><strong>Proposition 1.</strong>'),
           '%ENDPROP': (r'\end{proposition}', '</section>'),
           '%PROOF': (r'\begin{proof}', '<section class="proof"><strong>Proof.</strong>'),
           '%ENDPROOF': (r'\end{proof}', '<span aria-label="End of proof">□</span></section>')}
    for block in body.strip().split('\n\n'):
        if block.startswith('# '):
            section += 1
            sub = 0
            title = block[2:]
            a, b = r'\section{'+latex_text(title)+'}', f'<h2>{section}. {escape(title)}</h2>'
        elif block.startswith('## '):
            sub += 1
            title = block[3:]
            a, b = r'\subsection{'+latex_text(title)+'}', f'<h3>{section}.{sub}. {escape(title)}</h3>'
        elif block in box:
            a, b = box[block]
        elif block == '%ALG':
            a, b = render_algorithm()
        elif block.startswith('%EQ'):
            n = int(block[3:])
            eq, display = EQUATIONS[n-1]
            a = r'\begin{equation}'+'\n'+eq+'\n'+r'\end{equation}'
            b = f'<div class="equation"><span>{display}</span><span>({n})</span></div>'
        elif block.startswith('%FIG'):
            n = int(block[4:])
            name, caption = FIGURES[n-1], CAPTIONS[n-1]
            a = (r'\begin{figure}[htbp]\centering'+'\n'+r'\includegraphics[width=\linewidth]{figures/'
                 +name+'.pdf}\n'+r'\caption{'+latex_text(caption)+r'}\end{figure}')
            b = (f'<figure><img src="figures_en/{name}.png" alt="{escape(caption)}">'
                 f'<figcaption>Figure {n}. {escape(caption)}</figcaption></figure>')
        elif block.startswith('%TAB'):
            n = int(block[4:])
            a, b = render_table(n, tables[n-1])
        else:
            assert not block.startswith('%'), block
            block = re.sub(r'^!(\d+) ', r'(\1) ', block)
            a = CITATION.sub(lambda m: r'\cite{'+m[1]+'}', latex_text(block))
            def html_citation(match):
                return '['+', '.join(f'<a href="#ref-{k}">{citation_order.index(k)+1}</a>'
                                     for k in match[1].split(','))+']'
            b = '<p>'+CITATION.sub(html_citation, escape(block))+'</p>'
        tex.append(a)
        html.append(b)
    assert section == 7
    return '\n\n'.join(tex), '\n'.join(html)


STYLE = """
@page { size: A4; margin: 14.3mm 16.5mm; }
body{margin:1.5rem auto;padding:0 1.2rem;max-width:52rem;color:#222;font:17px/1.5 Georgia,serif}
h1,h2,h3{line-height:1.2}h2{margin-top:1.2rem;border-top:1px solid #888;padding-top:.55rem}
a{color:#184b78}figure{margin:.52rem 0}p{margin:.48em 0}img{max-width:100%;max-height:6.32cm;width:auto;height:auto;display:block;margin:0 auto}
figcaption,caption{margin:.4rem 0;text-align:left}table{border-collapse:collapse;width:100%;font-size:.88em}
th,td{padding:.35em;text-align:right}td:first-child,th:first-child{text-align:left}
thead,tbody{border-block:1px solid #444}.scroll,.equation{overflow-x:auto}
.equation{display:flex;align-items:center;justify-content:space-between;gap:1em;padding:.55em 1em}
.frac{display:inline-flex;vertical-align:middle;flex-direction:column;text-align:center}
.frac>span:first-child{border-bottom:1px solid}.algorithm{border-block:2px solid;padding:.5em}
.indent{margin-left:1.4em}.theorem,.proof{padding-left:1em;border-left:2px solid #888}
@media print{body{margin:0;padding:0;max-width:none;font-size:9.48pt;line-height:1.385}figure,table,.algorithm,.equation{break-inside:avoid}
h2,h3,caption{break-after:avoid}.scroll,.equation{overflow:visible}a{color:inherit}}
"""


def manuscript(data):
    values = experimental_values(data)
    def fill(source):
        return re.sub(r'@(\w+)@', lambda m: str(values[m[1]]), source)
    abstract = fill(ABSTRACT)
    body = fill(BODY.strip()+'\n\n'+RESULTS_BODY.strip())
    order = list(dict.fromkeys(k for group in CITATION.findall(body) for k in group.split(',')))
    bib, entries = references(values)
    tables = result_tables(data)
    main_tex, main_html = render_body(body, tables, order)
    highlights = [s.format(**values) for s in HIGHLIGHTS]
    tex = '\n'.join([
        r'\documentclass[review,12pt]{elsarticle}', r'\usepackage[T1]{fontenc}',
        r'\usepackage{amsmath,amssymb,amsthm,booktabs,graphicx,textcomp,url}',
        r'\newtheorem{proposition}{Proposition}', r'\journal{Advances in Engineering Software}',
        r'\begin{document}', r'\begin{frontmatter}', r'\title{'+latex_text(TITLE)+'}',
        r'\author{'+AUTHOR+'}', r'\ead{'+EMAIL+'}', r'\address{'+AFFILIATION+'}',
        r'\begin{abstract}', latex_text(abstract), r'\end{abstract}', r'\begin{highlights}',
        *[r'\item '+latex_text(h) for h in highlights], r'\end{highlights}',
        r'\begin{keyword}', r' \sep '.join(KEYWORDS), r'\end{keyword}', r'\end{frontmatter}',
        main_tex, *[r'\section*{'+heading+'}\n'+latex_text(content) for heading, content in BACK_MATTER],
        r'\bibliographystyle{elsarticle-num}', r'\bibliography{references}', r'\end{document}', ''])
    html = '\n'.join([
        '<!doctype html><html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f'<title>{escape(TITLE)}</title><style>{STYLE}</style></head><body><main>',
        f'<header><i>Advances in Engineering Software · Review manuscript</i><h1>{TITLE}</h1>',
        f'<p>{AUTHOR}<br>{AFFILIATION}<br>{EMAIL}</p></header>',
        f'<h2>Abstract</h2><p>{escape(abstract)}</p><p><b>Keywords</b> · '+', '.join(KEYWORDS)+'</p>',
        '<h2>Highlights</h2><ul>', *['<li>'+escape(h)+'</li>' for h in highlights], '</ul>', main_html,
        *[f'<h2>{heading}</h2><p>{escape(content)}</p>' for heading, content in BACK_MATTER],
        '<h2>References</h2><ol>', *[f'<li id="ref-{k}">{entries[k]}</li>' for k in order],
        '</ol></main></body></html>', ''])
    words = sum(len(re.findall(r"\b[\w]+(?:[-’'][\w]+)*\b", CITATION.sub('', block)))
                for block in body.split('\n\n') if not block.startswith(('#', '%')))
    return tex, bib, html, highlights, words


README = """# English review manuscript

Compile from this directory using a TeX distribution with elsarticle, the elsarticle-num bibliography style and the packages named in manuscript.tex.

    pdflatex manuscript
    bibtex manuscript
    pdflatex manuscript
    pdflatex manuscript

Dataset provenance: {tile}, {crs}, SHA-256 {checksum}.

The submission sources are manuscript.tex, references.bib and the eight PDFs in figures/. Preserve the relative paths when packaging them. The build requires the project scientific Python environment, the hash-verified input GeoTIFF and the archived experiment driver. The public-domain Cajon Pass USGS 3DEP tile supplies experiments 1, 2, 3B and 6. Experiments 3A, 4 and 5 use independent controlled terrain suites. Table 6 and Figure 8 report mean trial-wise maximum vertical residuals. All 30 bibliography entries are cited. The separate offline review proof is ../Advances_in_Engineering_Software_Manuscript.html and loads the PNGs from ../figures_en/.

From the repository root, run python3 tools/build_paper_aes_en.py to rebuild both editions from docs/paper_aes/aes_master_experiments.json and the English figure assets. The build checks the bibliography, section and display counts, highlights, figure files and structural balance. Regenerating experimental data is a separate operation documented by the reproduction command in the JSON metadata.
"""


def verify(tex, bib, html, highlights, words):
    assert 5500 <= words <= 6500, words
    assert len(highlights) == 5 and all(0 < len(h) <= 85 for h in highlights)
    keys = [r.split('|')[0] for r in RECORDS.splitlines()]
    bibkeys = re.findall(r'^@\w+\{([\w-]+),', bib, re.M)
    cited = {k for group in re.findall(r'\\cite\{([^}]+)\}', tex) for k in group.split(',')}
    assert len(keys) == len(bibkeys) == len(cited) == 30 and set(keys) == set(bibkeys) == cited
    assert set(re.findall(r'id="ref-([^"]+)"', html)) == cited
    assert set(re.findall(r'href="#ref-([^"]+)"', html)) == cited
    stack = []
    for action, env in re.findall(r'\\(begin|end)\{([^}]+)\}', tex):
        if action == 'begin':
            stack.append(env)
        else:
            assert stack and stack.pop() == env, env
    assert not stack, stack
    for source in (tex, bib):
        depth = 0
        for brace in re.findall(r'(?<!\\)[{}]', source):
            depth += 1 if brace == '{' else -1
            assert depth >= 0
        assert depth == 0
    assert tex.count(r'\section{') == 7 and tex.count(r'\begin{equation}') == 12
    assert tex.count(r'\begin{table}') == html.count('<table>') == 6
    assert tex.count(r'\begin{proposition}') == tex.count(r'\begin{proof}') == 1
    assert tex.count('Algorithm 1.') == html.count('Algorithm 1.') == 1
    assert re.findall(r'\\includegraphics\[[^]]+\]\{([^}]+)\}', tex) == ['figures/'+n+'.pdf' for n in FIGURES]
    assert re.findall(r'<img src="([^"]+)"', html) == ['figures_en/'+n+'.png' for n in FIGURES]
    forbidden = r'\b(TODO|XXX|FIXME|groundbreaking|revolutionary|unprecedented|game[- ]changing|cutting[- ]edge|state[- ]of[- ]the[- ]art|world[- ]class|breakthrough)\b'
    for source in (tex, bib, html, README):
        assert not LEGACY.search(source)
        assert not re.search(forbidden, source, re.I)
        assert not re.search(r'@\w+@|\[@', source)
        assert not re.search(r'(?<!\d)0\.00', source), 'Found 0.00-style text in English manuscript'
    for name in FIGURES:
        png = (PAPER/'figures_en'/f'{name}.png').read_bytes()
        assert png.startswith(b'\x89PNG\r\n\x1a\n')
        start = 8
        while start < len(png):
            size, chunk = struct.unpack_from('>I4s', png, start)
            if chunk == b'pHYs':
                x, y, unit = struct.unpack_from('>IIB', png, start+8)
                assert unit == 1 and round(x*.0254) == round(y*.0254) == 600, name
                break
            start += size+12
        else:
            raise ValueError(f'Missing PNG resolution: {name}')
        assert (PAPER/'figures_en'/f'{name}.pdf').read_bytes().startswith(b'%PDF-')


def main():
    data = json.loads((PAPER/'aes_master_experiments.json').read_text(encoding='utf-8'))
    tex, bib, html, highlights, words = manuscript(data)
    verify(tex, bib, html, highlights, words)
    figures = PACKAGE/'figures'
    figures.mkdir(parents=True, exist_ok=True)
    for name in FIGURES:
        source = PAPER/'figures_en'/f'{name}.pdf'
        target = figures/source.name
        shutil.copyfile(source, target)
        assert source.read_bytes() == target.read_bytes()
    for path, content in [(PACKAGE/'manuscript.tex', tex), (PACKAGE/'references.bib', bib),
                          (PACKAGE/'README_SUBMISSION.md', README.format(**dataset_info(data))), (PROOF, html)]:
        path.write_text(content, encoding='utf-8')
        assert path.read_text(encoding='utf-8') == content
    print(f'Built and verified {words:,} main-text words, 30 cited references, 12 equations, '
          f'6 tables, 8 PDF/600-DPI PNG pairs and highlights of {list(map(len, highlights))} characters.')


if __name__ == '__main__':
    main()
