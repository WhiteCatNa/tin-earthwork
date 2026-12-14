"""Reproduce the AES analytical benchmarks: python3 tools/run_aes_experiments.py."""
import argparse
import contextlib
import hashlib
import io
import json
import math
import os
import platform
import re
import resource
import runpy
import subprocess
import sys
import tempfile
import time
from fractions import Fraction
from pathlib import Path

for variable in ("TIN_EARTHWORK_WORKERS", "OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    os.environ[variable] = "1"

import numpy as np
import scipy
from scipy.spatial import Delaunay

def qhull_worker(path):
    xy = np.fromfile(path,dtype=np.float64).reshape(-1,2)
    rows = []
    for _ in range(4):
        start = time.perf_counter()
        mesh = Delaunay(xy)
        elapsed = (time.perf_counter()-start)*1000
        rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        rows.append([elapsed,len(mesh.simplices),0.,rss])
        if len(rows)==4:
            q=xy[mesh.simplices]
            u,v=(q[:,1:]-q[:,:1]).transpose(1,0,2)
            area=abs(u[:,0]*v[:,1]-u[:,1]*v[:,0]).sum()/2
            for row in rows:
                row[2]=area
        del mesh
    print(json.dumps(rows))


if __name__ == "__main__" and len(sys.argv)==3 and sys.argv[1]=="--qhull":
    qhull_worker(sys.argv[2])
    sys.exit(0)

import shapely
from scipy.interpolate import LinearNDInterpolator
from scipy.spatial import ConvexHull, cKDTree, distance
from scipy.special import ndtr
from shapely.geometry import Polygon

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs/paper_aes"
from aes_usgs import Corridor, DEM, SOURCE, ORIGIN, DOI, URL
sys.path[:0] = [str(ROOT), str(ROOT / "docs")]
import validate_uncertainty as val
from utils.terrain_import import adaptive_thin, thin_cloud, THIN_CENTER


def encode(value):
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError(type(value))


def save(path, obj):
    path.with_suffix(".tmp").write_text(json.dumps(obj, default=encode, allow_nan=False, indent=1))
    path.with_suffix(".tmp").replace(path)


def validation(name, *args, transcript=False):
    old = sys.argv
    try:
        sys.argv = [name, *map(str, args)]
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            result = runpy.run_path(str(ROOT / "docs/validation" / (name + ".py")))
        return stream.getvalue() if transcript else result
    finally:
        sys.argv = old


def holdout():
    data = []
    for n, kind in [(400,"random"), (400,"grid"), (900,"grid"), (1600,"random"), (1600,"grid")]:
        trials = []
        for j in range(20):
            rng = np.random.default_rng(9000+j)
            f = val.terrain(rng)
            xy = np.vstack([val.CORNERS, val.layout(rng,n,kind)])
            z = f(*xy.T) + rng.normal(0,.02,len(xy))
            calc, result, raw = val.volumes(xy,z)
            u = val.evaluate_uncertainty(calc,result,.02,seed=j)
            trials.append(dict(seed=9000+j,truth=val.true_volumes(f),raw=raw,corrected=u.estimate,sigma=u.sigma))
        t, r, c, s = (np.array([row[key] for row in trials]) for key in ("truth","raw","corrected","sigma"))
        a,b = [np.sqrt(np.mean((x-t)**2,axis=0)) for x in (r,c)]
        data.append(dict(n=n,layout=kind,trials=trials,raw_rmse=a,corrected_rmse=b,reduction_pct=100*(1-b/a),
                         coverage_pct=100*np.mean(abs(c-t)<1.96*s,axis=0)))
    return data


def planning():
    rows = []
    for n,kind,target in [(400,"random",.03),(400,"grid",.03),(900,"grid",.02)]:
        trials = validation("plan_loop",n,kind,15,target,7000)["res_all"]
        needed = [t for t in trials if t[0]>target]
        stats = []
        for idx in (0,1):
            a = np.array([t[3][idx] for t in needed])
            eligible = [t for t in needed if t[1] is not None and t[2] is not None]
            stats.append(dict(added=a[:,0].mean(),rounds=a[:,1].mean(),attainment_pct=100*a[:,2].mean(),
                              true_success_pct=100*(a[:,3]<=target).mean(),bracket_n=len(eligible),
                              bracket_pct=100*np.mean([t[1]<=t[3][idx][0]<=t[2] for t in eligible])))
        rows.append(dict(n=n,layout=kind,target=target,needed=len(needed),trials=trials,stats=stats))
    return rows


def significance():
    rows = []
    for n in (400,1600):
        for kind in ("random","grid"):
            trials = validation("significance",n,kind,10)["R"]
            rows.append(dict(n=n,layout=kind,trials=trials,mean=trials.mean(0)))
    return rows


def equal_grid(xyz, count):
    xy = xyz[:, :2] - xyz[:, :2].min(axis=0)
    cell = np.sqrt(np.prod(np.ptp(xy,axis=0))/count)
    while True:
        representatives = thin_cloud(xyz, cell, THIN_CENTER)
        keys = np.floor(xy/cell).astype(int)
        interior = representatives[~np.any(np.all(keys[representatives,None]==keys[:4],axis=2),axis=1)]
        if len(interior) >= count-4:
            picks = ((np.arange(count-4)+.5)*len(interior)/(count-4)).astype(int)
            return np.r_[np.arange(4),interior[picks]]
        cell *= .98


def mesh_volumes(tri, z):
    triangles = tri.points[tri.simplices]
    u,v = (triangles[:,1:]-triangles[:,:1]).transpose(1,0,2)
    area = abs(u[:,0]*v[:,1]-u[:,1]*v[:,0])/2
    h = z[tri.simplices]
    def positive(h):
        a,b,c = np.sort(h,axis=1).T
        mean = (a+b+c)/3
        values = np.maximum(mean,0.)
        one = (b<=0)&(c>0)
        two = (a<0)&(b>0)
        values[one] = c[one]**3/(3*(c[one]-a[one])*(c[one]-b[one]))
        values[two] = mean[two]-a[two]**3/(3*(b[two]-a[two])*(c[two]-a[two]))
        return values@area
    return np.array([positive(h),positive(-h)])


def thinning():
    raster,origin = DEM().rectangle()
    height,width = raster.shape
    # Mean of the continuous bilinear surface: each cell integrates to its corner mean.
    a,b,c,d = raster[:-1,:-1],raster[1:,:-1],raster[:-1,1:],raster[1:,1:]
    datum = np.mean((a+b+c+d)/4)
    # Integrate the positive part exactly along each horizontal line and use
    # Gauss-Legendre over the vertical dimension in every 1 m DEM cell.
    truth=np.zeros(2)
    nodes,weights=np.polynomial.legendre.leggauss(16)
    for node,w in zip((nodes+1)/2,weights/2):
        left=(1-node)*a+node*b-datum
        right=(1-node)*c+node*d-datum
        for index,sign in enumerate([1,-1]):
            lo=np.minimum(sign*left,sign*right); hi=np.maximum(sign*left,sign*right)
            mixed=(lo<0)&(hi>0)
            value=np.where(lo>=0,(lo+hi)/2,0.)
            value[mixed]=hi[mixed]**2/(2*(hi[mixed]-lo[mixed]))
            truth[index]+=w*value.sum()
    corners = np.array([0,width-1,(height-1)*width,height*width-1])
    pool = np.setdiff1d(np.arange(raster.size),corners)
    rows=[]
    for seed in range(3):
        sample=np.r_[corners,np.sort(np.random.default_rng(seed).choice(pool,200000,replace=False))]
        i,j=np.unravel_index(sample,raster.shape)
        xy=np.column_stack([j,i]).astype(float)
        z=raster[i,j]-datum
        xyz=np.column_stack([xy,z])
        centered=xy-xy.mean(axis=0)
        full=mesh_volumes(Delaunay(centered),z)
        for tol in (.08,.15,.30):
            stats={}
            for method in ('adaptive','grid'):
                start=time.perf_counter()
                if method=='adaptive':
                    indices=adaptive_thin(xyz,tol,rounds=200)
                else:
                    indices=equal_grid(xyz,len(indices))
                elapsed=time.perf_counter()-start
                mesh=Delaunay(centered[indices])
                simplex=mesh.find_simplex(centered)
                assert simplex.min()>=0
                transform=mesh.transform[simplex]
                bary=np.einsum('nij,nj->ni',transform[:,:2],centered-transform[:,2])
                estimate=np.einsum('ni,ni->n',np.column_stack([bary,1-bary.sum(1)]),z[indices][mesh.simplices[simplex]])
                residual=abs(estimate-z)
                v=mesh_volumes(mesh,z[indices])
                stats[method]=dict(count=len(indices),retention_pct=100*len(indices)/len(z),seconds=elapsed,
                    max_residual=residual.max(),exceedances=int((residual>tol).sum()),volume=v,
                    abs_error_full=abs(v-full),pct_error_full=100*abs(v-full)/full,
                    abs_error_truth=abs(v-truth),pct_error_truth=100*abs(v-truth)/truth)
            rows.append(dict(seed=seed,tolerance=tol,full=full,truth=truth,rectangle_origin_en=origin,
                             rectangle_shape_rc=raster.shape,valid_pixels=raster.size,datum_m=datum,**stats))
    return rows


def volumes_from_depth(h,weights):
    cut = np.maximum(h,0)@weights
    fill = np.maximum(-h,0)@weights
    return np.array([cut,fill,cut-fill])


def method_volumes(yard,case,xy):
    z=yard.depth(case,xy)
    boundary_z=yard.depth(case,yard.boundary)
    coords,idx=np.unique(np.vstack([xy,yard.boundary]),axis=0,return_index=True)
    h=np.r_[z,boundary_z][idx]
    mesh=Delaunay(coords)
    calc=val.TINEarthworkCalculator(0)
    calc.add_points([val.SurveyPoint(str(i),*p,v) for i,(p,v) in enumerate(zip(coords,h))])
    calc.set_boundary(yard.ring.tolist())
    result=calc.run_full_calculation()
    assert np.isclose(result.computed_area,yard.area,rtol=1e-9)
    net=np.array([t.cut_volume-t.fill_volume for t in result.triangles if not t.is_boundary])
    def triple(c,f): return np.array([c,f,c-f])
    rows={'split':triple(result.total_cut,result.total_fill),
          'unsplit':triple(np.maximum(net,0).sum(),np.maximum(-net,0).sum()),
          'hull':triple(*mesh_volumes(mesh,h))}
    interp=LinearNDInterpolator(mesh,h)
    for step in (.5,2,5):
        x0,y0,x1,y1=yard.polygon.bounds
        x,y=np.meshgrid(np.arange(np.floor(x0/step)*step+step/2,x1,step),
                        np.arange(np.floor(y0/step)*step+step/2,y1,step))
        mask=shapely.contains_xy(yard.polygon,x,y)
        rows[f'grid{step}']=volumes_from_depth(interp(x[mask],y[mask]),np.full(mask.sum(),step**2))
    for spacing in (25,50):
        s=np.r_[np.arange(0,yard.length,spacing),yard.length]
        width=np.interp(s,yard.s,yard.width)
        t=width[:,None]*np.linspace(-.5,.5,201)
        edges=[np.column_stack([np.interp(s,yard.s,v) for v in edge.T]) for edge in (yard.ring[:len(yard.s)],yard.ring[len(yard.s):][::-1])]
        q=(edges[0][:,None,:]+(edges[1]-edges[0])[:,None,:]*np.linspace(0,1,201)[None,:,None]).reshape(-1,2)
        values=interp(q).reshape(t.shape)
        # Interpolated cross-section endpoints follow polygon edges exactly.
        missing=~np.isfinite(values.ravel())
        for loc in np.flatnonzero(missing):
            # Qhull occasionally rejects a point on the terminal hull edge by
            # roundoff. Evaluate that same linear edge interpolant explicitly.
            a=yard.boundary
            d=np.roll(a,-1,axis=0)-a
            u=np.clip(np.sum((q[loc]-a)*d,axis=1)/np.sum(d*d,axis=1),0,1)
            distance=np.linalg.norm(q[loc]-a-u[:,None]*d,axis=1)
            k=distance.argmin()
            assert distance[k]<1e-8
            values.ravel()[loc]=(1-u[k])*boundary_z[k]+u[k]*boundary_z[(k+1)%len(a)]
        c,f=[np.trapz(np.trapz(np.maximum(sign*values,0),t,axis=1),s) for sign in (1,-1)]
        rows[f'section{spacing}']=triple(c,f)
    return rows


def yard_benchmark():
    yard=Corridor()
    s=np.arange(0,yard.length,1.)
    s=np.r_[s,yard.length]
    profile=yard.dem.elevation(yard.curve(s)+ORIGIN)
    x0,y0,x1,y1=yard.polygon.bounds
    gx,gy=np.meshgrid(np.arange(np.floor(x0),x1+1),np.arange(np.floor(y0),y1+1))
    keep=shapely.intersects_xy(yard.polygon.buffer(1.5),gx,gy)
    grid=np.column_stack([gx[keep],gy[keep]])
    out=dict(area=yard.area,length=yard.length,easting_span_m=np.ptp(yard.ring[:,0]),
             width_range=[min(yard.width),max(yard.width)],survey_count=len(yard.xy),boundary_count=len(yard.boundary),
             coverage=yard.coverage,hull_excess_pct=100*(yard.polygon.convex_hull.area/yard.area-1),
             centerline_grade_permille=np.polyfit(s,profile,1)[0]*1000,
             greatest_1m_drop_m=max(-np.diff(profile)),centerline_profile_s_z=np.column_stack([s,profile]),
             corridor_geom=dict(ring_en=yard.ring+ORIGIN,centerline_en=yard.center+ORIGIN,sites_en=yard.xy+ORIGIN,
                case_a_grid_en_dh=np.column_stack([grid+ORIGIN,yard.depth('A',grid)])),
             design_coefficients=yard.design)
    samples={}
    for step in (.2,.1):
        batches=[]
        for q,w in yard.gauss_cells(step):
            ss,tt=yard.station(q)
            z=yard.dem.elevation(q+ORIGIN)
            batches.append((w,*[z-(a+g*ss+c*tt) for a,g,c in yard.design.values()]))
        samples[step]=batches
    shift=sum(w@hb for w,_,hb in samples[.1])/yard.area
    yard.design["B"][0]+=shift
    for case in 'AB':
        grids={}
        for step,batches in samples.items():
            v=np.zeros(3); cut_area=0.; cells=0
            for w,ha,hb in batches:
                h=ha if case=="A" else hb-shift
                v+=volumes_from_depth(h,w)
                cut_area+=w[h>0].sum()
                cells+=len(w)
            grids[str(step)]=dict(cells=cells//4,quadrature_nodes=cells,area=yard.area,volume=v)
        truth=v
        # Relative net error is undefined at equilibrium. Express net discrepancy
        # as a percentage of gross earthwork for the balanced design.
        denom=abs(truth).copy()
        if case=='B': denom[2]=sum(truth[:2])
        for g in grids.values():
            g['error_pct']=100*abs(g['volume']-truth)/denom
        estimates=method_volumes(yard,case,yard.xy)
        out[case]=dict(reference=truth,grids=grids,intergrid_pct=grids['0.2']['error_pct'],
            error_denominator_m3=denom,cut_area_pct=100*cut_area/yard.area,mean_abs_depth_m=sum(truth[:2])/yard.area,
            methods={k:dict(volume=v,error_pct=100*abs(v-truth)/denom) for k,v in estimates.items()})
    convergence = []
    for n in (150,300,600,1200,2400):
        trials = [method_volumes(yard,"B",yard.stratified(n,100+i)) for i in range(5)]
        errors = {k:np.array([abs(t[k]-truth)/denom for t in trials]) for k in trials[0]}
        convergence.append(dict(n=n,h=math.sqrt(yard.area/n),trials=trials,
                                component_error_pct={k:100*a.mean(0) for k,a in errors.items()},
                                mean_cut_fill_error_pct={k:100*a[:,:2].mean() for k,a in errors.items()}))
    out["convergence"] = convergence
    out["fits"] = {}
    for method in convergence[0]["mean_cut_fill_error_pct"]:
        h = np.array([r["h"] for r in convergence])
        err = np.array([r["mean_cut_fill_error_pct"][method] for r in convergence])
        alpha,intercept = np.polyfit(np.log(h),np.log(err),1)
        out["fits"][method] = dict(alpha=alpha,r_squared=np.corrcoef(np.log(h),np.log(err))[0,1]**2,
                                   monotonic=bool(np.all(np.diff(err)<0)))
    return out


def noise_study():
    from scipy.sparse import coo_matrix, eye, vstack
    yard = Corridor()
    q,w = yard.cells(1.)
    h = yard.depth("A",yard.xy)
    d,idx = cKDTree(yard.xy).query(yard.boundary,k=12)
    weights = 1/np.maximum(d,1e-12)**2
    weights /= weights.sum(axis=1)[:,None]
    idw = coo_matrix((weights.ravel(),(np.repeat(np.arange(len(weights)),12),idx.ravel())),
                     shape=(len(weights),len(h)))
    coords,first = np.unique(np.vstack([yard.xy,yard.boundary]),axis=0,return_index=True)
    mesh = Delaunay(coords)
    simplex = mesh.find_simplex(q)
    assert min(simplex)>=0
    transform = mesh.transform[simplex]
    b = np.einsum("nij,nj->ni",transform[:,:2],q-transform[:,2])
    bary = np.column_stack([b,1-b.sum(axis=1)])
    linear = coo_matrix((bary.ravel(),(np.repeat(np.arange(len(q)),3),mesh.simplices[simplex].ravel())),
                        shape=(len(q),len(coords)))
    operator = (linear @ vstack([eye(len(h)),idw]).tocsr()[first]).tocsr()
    # Each shared boundary vertex has its own real DEM mean. Propagate the
    # simulated survey error field there using the local observation weights.
    vertex_means=np.r_[h,yard.depth("A",yard.boundary)][first]
    noiseless=linear@vertex_means
    rng = np.random.default_rng(62003)
    regimes = []
    def record(kind,sigma,length,noisy):
        trials = volumes_from_depth(noiseless+(operator@(noisy-h).T).T,w).T
        regimes.append(dict(kind=kind,mm=sigma,length=length,trials=trials,mean=trials.mean(0),sd=trials.std(0,ddof=1)))
    for mm in (4,10,20,30):
        record("iid",mm,0,h+rng.normal(0,mm/1000,(300,len(h))))
    distances = distance.squareform(distance.pdist(yard.xy,"sqeuclidean"))
    for length in (0,20,50,100):
        factor = np.eye(len(h)) if length==0 else np.linalg.cholesky(np.exp(-distances/(2*length**2))+1e-12*np.eye(len(h)))
        for mm in (4,10):
            record("correlated",mm,length,h+(rng.normal(size=(300,len(h)))@factor.T)*mm/1000)
    for mm in (2,5,10):
        record("datum",mm,0,np.broadcast_to(h+mm/1000,(300,len(h))))
    amplitudes=(4,10,20,30)
    predictions=np.zeros(4)
    draws=np.zeros((4,300))
    for fine_q,fine_w in yard.gauss_cells(.1):
        mu=yard.depth("A",fine_q)
        for index,mm in enumerate(amplitudes):
            sigma=mm/1000
            t=mu/sigma
            predictions[index]+=(sigma*np.exp(-.5*t*t)/np.sqrt(2*np.pi)-mu*ndtr(-t))@fine_w
            for trial in range(300):
                draws[index,trial]+=np.maximum(-(mu+rng.normal(0,sigma,len(mu))),0)@fine_w
    half=[]
    for mm,theory,trials in zip(amplitudes,predictions,draws):
        se=trials.std(ddof=1)/np.sqrt(len(trials))
        half.append(dict(mm=mm,theory=theory,mc_grid_theory=theory,trials=trials,mean=trials.mean(),mc_se=se,
                         relative_diff_pct=100*(trials.mean()-theory)/theory,mc_z=(trials.mean()-theory)/se))
    return dict(seed=62003,quadrature_cells=len(w),noiseless_survey=volumes_from_depth(noiseless,w),regimes=regimes,half_wave=half)


BINARY = ROOT / "tools/bench_cpp_aes"
LIBRARY = ROOT / "cpp/build/libtin_earthwork_core.a"
COMPILE = ["/usr/bin/clang++","-std=c++20","-O3","-ffp-contract=off","-Icpp/src","tools/bench_cpp_aes.cpp",
           "cpp/build/libtin_earthwork_core.a","-o","tools/bench_cpp_aes"]


def peak_mb(raw):
    return raw/(1e6 if sys.platform=="darwin" else 1e6/1024)


def distribution(rows,n):
    times = rows[1:,0]
    p25,p50,p75 = np.percentile(times,[25,50,75])
    return dict(warmup_ms=rows[0,0],ms=times,median_ms=p50,q25_ms=p25,q75_ms=p75,iqr_ms=p75-p25,
                kpts_per_s=n/p50,peak_process_rss_MB=peak_mb(rows[:,-1].max()))


def kernel():
    subprocess.run(COMPILE,cwd=ROOT,check=True)
    rng = np.random.default_rng(62002)
    predicates,mesh_rows,scaling = [],[],[]
    with tempfile.TemporaryDirectory() as work:
        path = Path(work)/"inputs.bin"
        for epsilon in (1e-3,1e-5,1e-7,1e-9,1e-11,1e-13):
            a = rng.uniform(-500,500,(2000,2))+[459800.,3799350.]
            direction = rng.uniform(-1000,1000,(2000,2))
            b = a+direction
            normal = direction[:,::-1]*[-1,1]/np.linalg.norm(direction,axis=1)[:,None]
            c = a+rng.uniform(.05,.95,(2000,1))*direction+epsilon*rng.choice([-1,1],(2000,1))*normal
            # One quarter uses near-parallel binary-lattice vectors whose
            # exact integer determinant is one before the normal perturbation.
            k = rng.integers(2**27,2**31,500)
            scale = np.spacing(a[:500])*rng.choice([-128,128],(500,2))
            direction = np.column_stack([2*k+1,2*k+3])*scale
            b[:500] = a[:500]+direction
            normal = direction[:,::-1]*[-1,1]/np.linalg.norm(direction,axis=1)[:,None]
            c[:500] = a[:500]+np.column_stack([k,k+1])*scale+epsilon*rng.choice([-1,1],(500,1))*normal
            triples = np.stack([a,b,c],axis=1)
            triples.tofile(path)
            exact = []
            for ax,ay,bx,by,cx,cy in triples.reshape(-1,6):
                ax,ay,bx,by,cx,cy = map(Fraction.from_float,(ax,ay,bx,by,cx,cy))
                v = (bx-ax)*(cy-ay)-(by-ay)*(cx-ax)
                exact.append("+" if v>0 else "-" if v<0 else "0")
            lines = subprocess.check_output([BINARY,"predicate",path],text=True).splitlines()
            methods = {}
            for name,line in zip(("expanded","naive","centroid","robust"),lines,strict=True):
                ns,_,signs = line.split()
                wrong = sum(a!=b for a,b in zip(signs,exact,strict=True))
                methods[name] = dict(flips=wrong,pct=100*wrong/len(exact),ns=float(ns),signs=signs)
            predicates.append(dict(epsilon=epsilon,exact_signs="".join(exact),methods=methods))
        points=DEM().points()
        for n in (1000,5000,10000,50000,100000,250000,500000):
            cloud=points[rng.choice(len(points),n,replace=False)]
            xy=np.ascontiguousarray(cloud[:,:2])
            xy.tofile(path)
            cpp = np.loadtxt(io.StringIO(subprocess.check_output([BINARY,"mesh",path],text=True)))
            py = np.array(json.loads(subprocess.check_output([sys.executable,__file__,"--qhull",path],text=True)))
            cc,qq = distribution(cpp,n),distribution(py,n)
            hull_area = ConvexHull(xy).volume
            mesh_rows.append(dict(n=n,convex_hull_m2=hull_area,qhull_triangle_area_sum_m2=py[0,2],qhull_area_deficit_pct=100*(1-py[0,2]/hull_area),datum_m=cloud[:,2].mean(),cpp_triangle_area_sum_m2=cpp[0,2],
                                  cpp_area_deficit_pct=100*(hull_area-cpp[0,2])/hull_area,input_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),cpp=cc,qhull=qq,
                                  cpp_triangles=int(cpp[0,1]),qhull_triangles=int(py[0,1]),speedup=qq["median_ms"]/cc["median_ms"]))
            if n<100000:
                continue
            relief=cloud[:,2]-cloud[:,2].mean()
            relief.tofile(path.with_suffix(".z"))
            for threads in (1,2,4,8):
                runs = np.loadtxt(io.StringIO(subprocess.check_output([BINARY,"scale",path,str(threads),path.with_suffix(".z")],text=True)))
                stats = distribution(runs,n)
                cf = runs[:,1:3]
                v = np.column_stack([cf,cf[:,0]-cf[:,1]])
                if threads==1:
                    baseline,base_ms = v[0],stats["median_ms"]
                scaling.append(dict(n=n,threads=threads,stats=stats,speedup=base_ms/stats["median_ms"],volumes=v,
                                    diff_m3=v[1]-baseline,diff_relative=(v[1]-baseline)/abs(baseline),
                                    bitwise_equal=bool(np.all(v.view(np.uint64)==baseline.view(np.uint64)))))
    return dict(seed=62002,predicates=predicates,triangulation=mesh_rows,scaling=scaling)


JOBS = dict(yard=yard_benchmark, holdout=holdout, noise=noise_study, planning=planning,
            significance=significance, thinning=thinning, kernel=kernel)
METHODS = dict(split="Constrained zero-line TIN",unsplit="Unsplit mean-height TIN",hull="Unclipped convex-hull TIN",
               **{"grid0.5":"Regular grid 0.5 m","grid2":"Regular grid 2 m","grid5":"Regular grid 5 m",
                  "section25":"Cross-section 25 m","section50":"Cross-section 50 m"})


def assemble(parts,elapsed):
    y,k,u,noise,p,s,t = (parts[key] for key in ("yard","kernel","holdout","noise","planning","significance","thinning"))
    for row in t:
        assert row["adaptive"]["count"]==row["grid"]["count"]
    thin_means = []
    for tol in (.08,.15,.3):
        for method in ("adaptive","grid"):
            group = [row[method] for row in t if row["tolerance"]==tol]
            thin_means.append(dict(method=method,tolerance=tol,**{key:np.mean([g[key] for g in group],axis=0)
                                                                 for key in group[0]}))
    retention_hits=sum(.2<=row["adaptive"]["retention_pct"]<=15 for row in t)
    inputs = [SOURCE,ROOT/"tools/aes_usgs.py",LIBRARY,ROOT/"tools/bench_cpp_aes.cpp",Path(__file__),ROOT/"docs/validate_uncertainty.py",
              *(ROOT/"docs/validation"/f for f in ("plan_loop.py","significance.py")),
              *(ROOT/"core"/f for f in ("calculator.py","uncertainty.py","significance.py","survey_plan.py")),
              ROOT/"utils/terrain_import.py"]
    checks = dict(finite_json=True,methods_per_case=all(len(y[c]["methods"])==8 for c in "AB"),
                  full_density_suite=all(len(r['trials'])==5 and len(r['trials'][0])==8 for r in y['convergence']),
                  required_layouts=(y["survey_count"]==600 and [r["n"] for r in y["convergence"]]==[150,300,600,1200,2400]
                                    and [len(r["trials"]) for r in u]==[20]*5 and [len(r["trials"]) for r in p]==[15]*3
                                    and [len(r["trials"]) for r in s]==[10]*4 and len(t)==9),
                  required_kernel_sizes=([r["n"] for r in k["triangulation"]]==[1000,5000,10000,50000,100000,250000,500000]
                                    and sum(len(r["exact_signs"]) for r in k["predicates"])==12000
                                    and [(r["n"],r["threads"]) for r in k["scaling"]]==[(n,t) for n in (100000,250000,500000) for t in (1,2,4,8)]),
                  required_rtk_trials=(len(noise["regimes"])==15 and len(noise["half_wave"])==4
                                    and all(len(r["trials"])==300 for r in noise["regimes"]+noise["half_wave"])),
                  design_cut_and_balance=(85 <= y["A"]["cut_area_pct"] <= 93 and abs(y["B"]["reference"][2])<1e-6),
                  corridor_extent=(520<=y["length"]<=560 and 10000<=y["area"]<=13000 and y["hull_excess_pct"]>100),
                  nodata_free=all(r['nodata_pixels']==0 for r in y['coverage'].values()),
                  intergrid_below_002_pct=all(max(y[c]['intergrid_pct'])<.02 for c in 'AB'),
                  monotonic={name:fit["monotonic"] for name,fit in y["fits"].items()},
                  robust_zero_flips=all(row["methods"]["robust"]["flips"]==0 for row in k["predicates"]),
                  identical_triangle_counts=all(r["cpp_triangles"]==r["qhull_triangles"] for r in k["triangulation"]),
                  parallel_bitwise_equal=all(row["bitwise_equal"] for row in k["scaling"]),
                  half_wave_within_three_mc_se=all(abs(row["mc_z"])<3 for row in noise["half_wave"]),
                  adaptive_within_tolerance=all(row["adaptive"]["max_residual"]<=row["tolerance"] for row in t))
    meta = dict(label="USGS 3DEP 1 m Cajon Pass DEM (1, 2, 3B, 6). Independent controlled terrain suites (3A, 4, 5).",
                schema=1,dem=dict(doi=DOI,url=URL,crs="EPSG:26911",valid_pixels=663414),volume_order=["cut (+)","fill (-), unsigned","net = cut - fill"],volume_unit="m3",
                platform=platform.platform(),machine=platform.machine(),python=sys.version,interpreter=sys.executable,
                numpy=np.__version__,scipy=scipy.__version__,shapely=shapely.__version__,
                compiler=subprocess.check_output([COMPILE[0],"--version"],text=True).splitlines()[0],
                compile_command=COMPILE,repo_head=subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip(),
                sha256={str(f.resolve().relative_to(ROOT)):hashlib.sha256(f.read_bytes()).hexdigest() for f in inputs},
                elapsed_seconds=elapsed,reproduce="python3 tools/run_aes_experiments.py")
    y["protocol"] = dict(local_coordinates="EPSG:26911 easting and northing; s is arc length and t is signed lateral distance.",
        design="Area-weighted least squares; Case A intercept set to the tenth residual percentile; Case B has zero mean depth.",
        case_A="Z_lidar - (a0+g_s*s+g_t*t)",case_B="Z_lidar - (b0+g_0*s)",
        reference="0.10 m clipped Gaussian quadrature on the bilinear DEM. Net errors for the balanced case use gross cut plus fill.",
        dense_grid="Two Gaussian abscissas per direction, 0.20 and 0.10 m strip quadrature split at polygon vertices; exact fractional area.",
        methods=METHODS,boundary="Separate shared DEM perimeter elevations at spacing <=2 m. In the RTK experiment k=12 neighbouring sites transfer survey perturbations to these vertices.",
        grid="TIN interpolation at regular grid centres. End-area sections use 201 transverse samples.",
        sampling="600 DEM-sampled simulated RTK stations, seed 62001. Six transverse strata per longitudinal stratum. Convergence seeds 100..104.",
        fit="Log mean absolute cut and fill relative error versus log(sqrt(area/N)).")
    k["protocol"] = dict(predicate="1500 ordinary + 500 binary-lattice triples per epsilon. Fractions exact on six stored binary64 inputs, including genuine zeros. Wrong sign includes false zero. 250 timing sweeps.",
        methods="expanded: global shoelace; naive: difference-vector determinant; centroid: shoelace after triple-centroid shift; robust: linked adaptive predicate with FMA residual double-double fallback.",
        cloud="Exact real pixel centres sampled without replacement; identical native float64 bytes sent to both engines.",
        timing="Core timings run after the other suite workers finish. Thinning selection timings may overlap other validation workers. Elapsed wall clock. One unreported-in-median warmup plus three timed builds; linear-percentile IQR. kpts/s=N/median_ms. Peak RSS decimal MB is whole dedicated process including runtime.",
        scaling="Repeated calculate_volumes on prebuilt TIN; thread setting applied before build. No triangulation or input assembly in volume timings. Cut/fill/net compared as binary64.")
    noise["protocol"] = ("300 trials per regime at the 600 survey sites; Gaussian covariance exp(-r^2/(2L^2)), "
        "1e-12 diagonal stabilization; L=0 independent. Positive fixed datum offsets have identical replicates. "
        "Real DEM vertex means, IDW-transferred boundary errors, and linear TIN propagated to fractionally masked 1 m cells. Separate half-wave test perturbs DEM-minus-design "
        "depth independently at each 0.1 m quadrature point; compare to 0.1 m pointwise expectation and matched-grid MC SE.")
    data = dict(metadata=meta,experiment_1=y,experiment_2=k,experiment_3=dict(
        holdout_protocol="Seeds 9000..9019 per layout; 4 extra corners; sigma=0.02 m; 2000 squared midpoint truth; coverage |z|<1.96.",
        holdout=u,rtk=noise),experiment_4=dict(
        protocol="15 terrains, seeds 7000..7014 in order. Stats conditional on needing infill. Closed finite brackets only; initial plan compared with both strategies.",
        trial_order=["initial relative half-width","optimistic points","conservative points","[adaptive,random], each [added,rounds,reached,max corrected relative error,max TIN relative error]"],
        settings=p),experiment_5=dict(protocol="Seeds 3000..3009 in order per setting, sigma=0.02. Rates in JSON are fractions, still |change|<0.01 m, moved |change|>0.2 m.",
        columns=["FP conformal","FP fixed","power conformal","power fixed","true cut","true fill","TIN cut","TIN fill","significant cut","significant fill"],settings=s),
        experiment_6=dict(protocol="Three seeded 200000-pixel samples plus four corners. Continuous bilinear rectangle mean datum and whole-rectangle bilinear reference integral. All residuals evaluated on every input using the selected Delaunay triangulation.",
                          retention_target_pct=[.2,15],trials_in_retention_range=retention_hits,trials=t,means=thin_means),sanity=checks)
    json.dumps(data,default=encode,allow_nan=False)
    return data


def report(data):
    lines = ["# AES benchmark results","",
             data["metadata"]["label"] + " Positive depth is cut. Volumes are cut / fill / net in m³.",
             "",f"Reproduce with `{data['metadata']['reproduce']}`. This run took {data['metadata']['elapsed_seconds']/60:.1f} min. The JSON contains per-trial results, seeds, input hashes, build flags, environment and timing samples."]
    def paragraph(s):
        lines.extend(["",s])
    def table(headers,rows):
        lines.extend(["","| "+" | ".join(headers)+" |","|"+"---|"*len(headers)])
        for row in rows:
            lines.append("| "+" | ".join(map(str,row))+" |")
    def fmt(value,d=2):
        return " / ".join(f"{v:.{d}f}" for v in np.atleast_1d(value))
    def title(t):
        paragraph("## "+t)
    y,k,e = [data[f"experiment_{i}"] for i in (1,2,3)]
    title("1. Cajon Pass corridor and convergence")
    paragraph(f"Area {y['area']:,.2f} m², length {y['length']:.2f} m, width {fmt(y['width_range'])} m. Hull excess {y['hull_excess_pct']:.2f}%. Both footprints have zero nodata. Centerline fitted grade {y['centerline_grade_permille']:.2f}‰, largest sampled 1 m elevation drop {y['greatest_1m_drop_m']:.3f} m.")
    paragraph(f"USGS 3DEP, DOI {DOI}, EPSG:26911. Fine-grid reference uses clipped 0.10 m cells. Balanced-case net discrepancies are normalized by gross earthwork.")
    table(["Case","Reference cut / fill / net (m³)","Cut area %","Mean absolute depth (m)","0.10 vs 0.20 m (%)"],
          [[c,fmt(y[c]["reference"],5),fmt(y[c]["cut_area_pct"]),fmt(y[c]["mean_abs_depth_m"],3),fmt(y[c]["intergrid_pct"],5)] for c in "AB"])
    paragraph(f"All eight methods share {y['survey_count']} simulated stations and {y['boundary_count']} additional perimeter support points sampled from the DEM. The spline follows the supplied waypoints with a smoothed lateral adjustment. The raster alone cannot independently certify the exact physical rail crown. Case A is a grading scenario over the full right-of-way.")
    table(["600 DEM survey sites + DEM perimeter","A (m³)","A absolute error (%)","B (m³)","B absolute error (%)"],
          [[label,*[fmt(y[c]["methods"][key][metric]) for c in "AB" for metric in ("volume","error_pct")]] for key,label in METHODS.items()])
    keys=list(y["fits"])
    table(["Interior N","h (m)",*[METHODS[m]+" (%)" for m in keys]],
          [[r["n"],fmt(r["h"]),*[fmt(r["mean_cut_fill_error_pct"][m],3) for m in keys]] for r in y["convergence"]])
    table(["Method","Fitted α","R²","Strictly decreasing mean error"],[[METHODS[m],fmt(f["alpha"],3),fmt(f["r_squared"],3),
          f["monotonic"]] for m,f in y["fits"].items()])
    paragraph("Fit uses h = √(area/N) and the mean absolute relative cut and fill error over five seeds. The constrained TIN slope does not establish quadratic convergence under this sampling and boundary protocol.")
    title("2. C++ predicates, triangulation and volume scaling")
    paragraph("Each row covers 2,000 triples. Cells show sign mismatches (%) / ns per call. The exact sign uses rational arithmetic on the actual binary64 coordinates. Perturbations below the coordinate ULP can round away.")
    names=("naive","centroid","robust","expanded")
    table(["ε (m)","Naive differences","Centroid shifted","Linked robust predicate","Global shoelace"],[[f"{r['epsilon']:.0e}",
          *[fmt([r["methods"][n]["pct"],r["methods"][n]["ns"]]) for n in names]] for r in k["predicates"]])
    table(["N","C++ ms median / IQR","Qhull ms median / IQR","C++ / Qhull kpts/s","Qhull:C++ time","C++ / Qhull peak MB","C++ / Qhull triangles"],
          [[r["n"],*[fmt([r[m]["median_ms"],r[m]["iqr_ms"]]) for m in ("cpp","qhull")],
            fmt([r[m]["kpts_per_s"] for m in ("cpp","qhull")]),fmt(r["speedup"]),
            fmt([r[m]["peak_process_rss_MB"] for m in ("cpp","qhull")]),f"{r['cpp_triangles']} / {r['qhull_triangles']}"] for r in k["triangulation"]])
    def sci(values):
        return " / ".join(f"{v:.3e}" for v in values)
    deficits=[r["cpp_area_deficit_pct"] for r in k["triangulation"]]
    paragraph(f"Both engines read identical point bytes. Timing covers triangulation only. Peak RSS includes each process runtime. The C++ triangle area sum falls short of convex-hull area by {min(deficits):.6f}–{max(deficits):.6f}%. The timing ratios describe outputs with different hull coverage.")
    table(["N","Threads","Volume ms median / IQR","Speedup","Δ m³ (cut/fill/net)","Relative Δ","Bitwise equal (all runs)"],
          [[r["n"],r["threads"],fmt([r["stats"]["median_ms"],r["stats"]["iqr_ms"]]),fmt(r["speedup"]),
            sci(r["diff_m3"]),sci(r["diff_relative"]),r["bitwise_equal"]] for r in k["scaling"]])
    maximum=max(abs(z) for row in k["scaling"] for z in row["diff_m3"])
    paragraph(f"Scaling times cover volume calculation on a prebuilt mesh. Chunk-wise summation changes the floating-point reduction order. The largest absolute difference across cut, fill and net was {maximum:.3e} m³.")
    title("3. Hold-out uncertainty and RTK propagation")
    table(["Sites / layout","Raw RMSE (m³)","Richardson RMSE (m³)","Reduction (%)","95% CI coverage (%)"],
          [[f"{r['n']} {r['layout']}",fmt(r["raw_rmse"]),fmt(r["corrected_rmse"]),fmt(r["reduction_pct"]),fmt(r["coverage_pct"],0)] for r in e["holdout"]])
    paragraph("Each setting uses 20 terrains with seeds 9000–9019. Cut and fill RMSE fell in all five settings. Net RMSE increased for both random layouts. Each coverage observation changes a rate by five percentage points.")
    noise=e["rtk"]
    table(["Survey noise","Amplitude (mm)","L (m)","Mean cut / fill / net (m³)","SD cut / fill / net (m³)"],
          [[r["kind"],r["mm"],r["length"] if r["kind"]=="correlated" else "—",fmt(r["mean"],3),fmt(r["sd"],3)] for r in noise["regimes"]])
    paragraph("Each survey row propagates 300 error realizations through boundary IDW and TIN interpolation. A fixed positive datum shift is deterministic. The separate pointwise half-wave test evaluates σφ(μ/σ) − μΦ(−μ/σ) over the bilinear DEM minus the design.")
    table(["σ (mm)","Theory fill (m³)","MC fill (m³)","MC SE (m³)","Difference (%)","Matched-grid z"],
          [[r["mm"],*[fmt(r[key],4) for key in ("theory","mean","mc_se","relative_diff_pct","mc_z")]] for r in noise["half_wave"]])
    paragraph("For Z ∼ N(0,1), integrating (−μ−σZ) over Z < −μ/σ gives the pointwise expression above. Linearity of integration gives the expected fill volume. Interpolation of noisy survey vertices changes pointwise variance, so the survey rows and the direct half-wave test have distinct expectations.")
    title("4. Closed-loop survey planning")
    table(["Sites / layout","Target","Needed / 15","Strategy","Attained (%)","True error ≤ target (%)","Rounds","Added points","Bracket capture (%)","Finite brackets"],
          [[f"{r['n']} {r['layout']}",f"{100*r['target']:.0f}%",r["needed"],name,*[fmt(a[key],1) for key in
            ("attainment_pct","true_success_pct","rounds","added","bracket_pct")],a["bracket_n"]] for r in data["experiment_4"]["settings"] for name,a in zip(("Guided","Random"),r["stats"])])
    paragraph("Means and rates are conditional on needing infill at baseline. Bracket capture uses initial forecasts with both endpoints defined. True success requires both corrected cut and fill errors to meet the target.")
    paragraph("Guided sampling attained the reported interval target for every terrain needing infill. It used more points on average than random sampling in all three settings; some random runs stopped at the eight-round cap.")
    title("5. Spatial change significance")
    table(["Sites / layout","False area % conformal / fixed","Power % conformal / fixed","True cut / fill (m³)","Raw TIN (m³)","Significant (m³)"],
          [[f"{r['n']} {r['layout']}",fmt(100*np.array(r["mean"][:2])),fmt(100*np.array(r["mean"][2:4])),*[fmt(r["mean"][i:i+2]) for i in (4,6,8)]]
           for r in data["experiment_5"]["settings"]])
    paragraph("Ten paired terrains per setting. False area uses |true change| < 0.01 m and power uses |true change| > 0.2 m. The fixed threshold is 1.96√2 σₘ with σₘ = 0.02 m.")
    paragraph("Conformal detection reduced false-positive area in every setting. The power trade-off was largest at 400 random sites and narrowed at 1,600 sites.")
    title("6. Point-cloud thinning")
    table(["Tol (m)","Selection","Mean count","Retained (%)","Error vs full (m³), cut / fill","Error vs full (%)","Error vs truth (m³)","Error vs truth (%)","Seconds"],
          [[r["tolerance"],r["method"],fmt(r["count"],1),fmt(r["retention_pct"],3),*[fmt(r[k],3) for k in
            ("abs_error_full","pct_error_full","abs_error_truth","pct_error_truth","seconds")]] for r in data["experiment_6"]["means"]])
    paragraph("Three samples from the same LiDAR rectangle, each with 200,000 real pixel centres and four corners. Absolute errors are averaged per terrain. Both methods retain identical counts within each trial. Selection times include exact-budget matching for grid thinning.")
    ex6=data["experiment_6"]
    paragraph(f"The rectangle contains {ex6['trials'][0]['valid_pixels']:,} valid DEM centres. {ex6['trials_in_retention_range']} of nine adaptive trials met the requested 0.2%–15% retention range. The residual certificate is evaluated separately on every input point.")
    title("Verification")
    table(["Check","Result"],[[key,str(value)] for key,value in data["sanity"].items()])
    table(["Seed","Tolerance (m)","Adaptive max residual (m)","Adaptive retained (%)","Grid max residual (m)"],
          [[r["seed"],r["tolerance"],fmt(r["adaptive"]["max_residual"],6),fmt(r["adaptive"]["retention_pct"],3),fmt(r["grid"]["max_residual"],6)] for r in data["experiment_6"]["trials"]])
    return "\n".join(lines)+"\n"


def main():
    from concurrent.futures import ThreadPoolExecutor
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker",choices=JOBS)
    parser.add_argument("--directory",type=Path)
    args=parser.parse_args()
    if args.worker:
        save(args.directory/(args.worker+".json"),JOBS[args.worker]())
        return
    start=time.perf_counter()
    OUT.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="tin-aes-") as tmp:
        directory=Path(tmp)
        def execute(name):
            print("Running",name,flush=True)
            subprocess.run([sys.executable,__file__,"--worker",name,"--directory",tmp],check=True)
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(execute,("planning","holdout","significance","thinning","yard","noise")))
        execute("kernel")
        parts={key:json.loads((directory/(key+".json")).read_text()) for key in JOBS}
    data=assemble(parts,time.perf_counter()-start)
    print(json.dumps(data["sanity"],indent=2))
    for key,value in data["sanity"].items():
        if key not in ("monotonic","parallel_bitwise_equal","identical_triangle_counts") and value is not True:
            raise AssertionError(key)
    markdown=report(data)
    save(OUT/"aes_master_experiments.json",data)
    (OUT/"aes_experiments_summary.md").write_text(markdown)



if __name__=="__main__":
    main()
