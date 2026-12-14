"""GeoTIFF sampling and alignment geometry for the Cajon Pass AES benchmark."""
from math import ceil
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.interpolate import CubicSpline
from scipy.ndimage import gaussian_filter1d
from shapely.geometry import Polygon
import shapely

SOURCE = Path(__file__).resolve().parents[1] / "docs/paper_aes/public_data/USGS_1M_11_x45y380_CA_FEMAR9Southeast_D24.tif"
ORIGIN = np.array([459624., 3799533.])
DOI = "10.5066/P13LJKFS"
URL = ("https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/1m/Projects/"
       "CA_FEMAR9Southeast_D24/TIFF/" + SOURCE.name)


class DEM:
    def __init__(self):
        # This specific 10012-square USGS tile is almost entirely nodata.
        Image.MAX_IMAGE_PIXELS = 101_000_000
        with Image.open(SOURCE) as im:
            tags = im.tag_v2
            assert im.size == (10012, 10012) and tags[33550][:2] == (1., 1.)
            keys = np.reshape(tags[34735][4:], (-1, 4))
            assert [3072, 0, 1, 26911] in keys.tolist() and [1025, 0, 1, 1] in keys.tolist()
            x, y = tags[33922][3:5]
            nodata = float(tags[42113])
            raster = np.asarray(im)
            i, j = np.nonzero(np.isfinite(raster) & (raster != nodata))
            assert len(i) == 663414
            self.x = x + j.min() + .5
            self.y = y - i.max() - .5
            self.z = raster[i.min():i.max()+1, j.min():j.max()+1][::-1].astype(float)
            self.z[self.z == nodata] = np.nan

    def points(self):
        i, j = np.nonzero(np.isfinite(self.z))
        return np.column_stack((self.x+j, self.y+i, self.z[i,j]))

    def elevation(self, en):
        x, y = (en - [self.x, self.y]).T
        i = np.clip(np.floor(y).astype(int), 0, self.z.shape[0]-2)
        j = np.clip(np.floor(x).astype(int), 0, self.z.shape[1]-2)
        u, v = x-j, y-i
        assert np.all((u>=0)&(v>=0)&(u<=1)&(v<=1))
        z = ((1-u)*(1-v)*self.z[i,j] + u*(1-v)*self.z[i,j+1] +
             (1-u)*v*self.z[i+1,j] + u*v*self.z[i+1,j+1])
        assert np.isfinite(z).all()
        return z

    def rectangle(self):
        # Pixel centres inside the specified bounds; include every intervening cell.
        j = np.where((self.x+np.arange(self.z.shape[1]) >= 459620) &
                     (self.x+np.arange(self.z.shape[1]) <= 460004))[0]
        i = np.where((self.y+np.arange(self.z.shape[0]) >= 3798870) &
                     (self.y+np.arange(self.z.shape[0]) <= 3800000))[0]
        z = self.z[np.ix_(i,j)]
        assert z.size >= 250000 and np.isfinite(z).all()
        return z, [self.x+j[0], self.y+i[0]]


class Corridor:
    def __init__(self):
        self.dem = DEM()
        way = np.array([[0,0],[94,-28],[180,-95],[275,-179],[312,-236],[347,-296],[366,-358]])
        knots = np.r_[0, np.cumsum(np.linalg.norm(np.diff(way,axis=0),axis=1))]
        initial = CubicSpline(knots, way, bc_type='natural')
        u = np.linspace(0, knots[-1], 109)
        p = initial(u)
        tangent = initial(u,1)
        normal = tangent[:,::-1]*[-1,1]/np.linalg.norm(tangent,axis=1)[:,None]
        offsets = np.arange(-5,5.1,.5)
        profiles = self.dem.elevation((p[:,None]+normal[:,None]*offsets[None,:,None]+ORIGIN).reshape(-1,2)).reshape(len(p),-1)
        # Follow the near-grade crown within the supplied alignment band. Smooth the
        # lateral displacement to avoid steering into individual elevated returns.
        grade = np.polyfit(u, np.quantile(profiles,.80,axis=1),1)
        target = np.polyval(grade,u)
        cost = gaussian_filter1d(abs(profiles-target[:,None]),2,axis=0)+.015*abs(offsets)
        displacement = gaussian_filter1d(offsets[cost.argmin(1)],3)
        snapped = CubicSpline(u,p+displacement[:,None]*normal,bc_type='natural')
        dense = snapped(np.linspace(0,u[-1],3001))
        arc = np.r_[0,np.cumsum(np.linalg.norm(np.diff(dense,axis=0),axis=1))]
        self.length = arc[-1]
        self.s = np.linspace(0,self.length,ceil(self.length/4)+1)
        self.center = np.column_stack([np.interp(self.s,arc,v) for v in dense.T])
        self.curve = CubicSpline(self.s,self.center,bc_type='natural')
        self.width = 20+3*np.sin(2*np.pi*self.s/self.length)+np.sin(4*np.pi*self.s/self.length)
        self.ring = np.vstack([self.at(self.s,-self.width/2), self.at(self.s,self.width/2)[::-1]])
        self.polygon = Polygon(self.ring)
        assert self.polygon.is_valid
        self.area = self.polygon.area
        self.boundary = np.concatenate([a+(b-a)*np.arange(k)[:,None]/k
            for a,b in zip(self.ring,np.roll(self.ring,-1,axis=0))
            for k in [int(np.ceil(np.linalg.norm(b-a)/2))]])
        self.xy = self.stratified(600,62001)
        self.coverage = {}
        for name,poly in [('corridor',self.polygon),('hull',self.polygon.convex_hull)]:
            # Any nodata pixel touching the polygon invalidates the benchmark.
            x0,y0,x1,y1=poly.bounds
            j=np.arange(int(np.floor(x0+ORIGIN[0]-self.dem.x))-1,int(np.ceil(x1+ORIGIN[0]-self.dem.x))+2)
            i=np.arange(int(np.floor(y0+ORIGIN[1]-self.dem.y))-1,int(np.ceil(y1+ORIGIN[1]-self.dem.y))+2)
            jj,ii=np.meshgrid(j,i)
            x=self.dem.x+jj-ORIGIN[0]; y=self.dem.y+ii-ORIGIN[1]
            bad=~np.isfinite(self.dem.z[ii,jj])
            # A bilinear interpolant needs neighbouring centres up to 1 m away.
            count=int(shapely.intersects(poly,shapely.box(x[bad]-1,y[bad]-1,x[bad]+1,y[bad]+1)).sum())
            assert count==0
            self.coverage[name]=dict(nodata_pixels=count,area_m2=poly.area)
        q,w=self.cells(.1)
        s,t=self.station(q)
        z=self.dem.elevation(q+ORIGIN)
        X=np.column_stack([np.ones_like(s),s,t])
        a=np.linalg.lstsq(X*np.sqrt(w[:,None]),z*np.sqrt(w),rcond=None)[0]
        residual=z-X@a
        order=np.argsort(residual)
        a[0]+=np.interp(.10*w.sum(),np.cumsum(w[order]),residual[order])
        b=np.linalg.lstsq(X[:,:2]*np.sqrt(w[:,None]),z*np.sqrt(w),rcond=None)[0]
        self.design={'A':a,'B':np.r_[b,0.]}

    def at(self,s,t):
        d=self.curve(s,1)
        return self.curve(s)+d[:,::-1]*[-1,1]*(t/np.linalg.norm(d,axis=1))[:,None]

    def station(self,q):
        axis=self.center[-1]-self.center[0]
        s=np.interp(q@axis,self.center@axis,self.s)
        for _ in range(3):
            delta=q-self.curve(s); d=self.curve(s,1)
            s+=np.sum(delta*d,axis=1)/(np.sum(d*d,axis=1)-np.sum(delta*self.curve(s,2),axis=1))
        d=self.curve(s,1)
        return s,np.sum((q-self.curve(s))*d[:,::-1]*[-1,1],axis=1)/np.linalg.norm(d,axis=1)

    def depth(self,case,q):
        s,t=self.station(q)
        a,g,c=self.design[case]
        return self.dem.elevation(q+ORIGIN)-(a+g*s+c*t)

    def stratified(self,n,seed):
        rng=np.random.default_rng(seed)
        sections=n//6
        s=(np.arange(sections)[:,None]+rng.uniform(.02,.98,(sections,6)))*self.length/sections
        t=(np.arange(6)+rng.uniform(.02,.98,s.shape))/6-.5
        q=self.at(s.ravel(),t.ravel()*np.interp(s.ravel(),self.s,self.width))
        assert shapely.contains_xy(self.polygon,*q.T).all()
        return q

    def cells(self,step,x_fraction=.5,y_fraction=.5):
        # Vertical strips break at polygon vertices and DEM interpolation knots.
        # At the strip midpoint, pair sorted edge intersections (even-odd rule).
        # Midpoint width gives exact area on each piecewise-linear strip.
        ring=self.ring
        a,b=ring,np.roll(ring,-1,axis=0)
        x0,y0,x1,y1=self.polygon.bounds
        def knots(lo,hi,origin):
            return origin+step*np.arange(np.floor((lo-origin)/step),np.ceil((hi-origin)/step)+1)
        ex=knots(x0,x1,self.dem.x-ORIGIN[0])
        ex=np.unique(np.r_[ring[:,0],ex[(ex>x0)&(ex<x1)]])
        ey=knots(y0,y1,self.dem.y-ORIGIN[1])
        points=[]; weights=[]
        for left,right in zip(ex[:-1],ex[1:]):
            x=left+(right-left)*x_fraction
            mask=(a[:,0]>x)!=(b[:,0]>x)
            v=a[mask]; d=b[mask]-v
            cross=np.sort(v[:,1]+(x-v[:,0])*d[:,1]/d[:,0])
            for lo,hi in cross.reshape(-1,2):
                edges=np.r_[lo,ey[np.searchsorted(ey,lo,'right'):np.searchsorted(ey,hi)],hi]
                points.append(np.column_stack([np.full(len(edges)-1,x),edges[:-1]+np.diff(edges)*y_fraction]))
                weights.append(np.diff(edges)*(right-left))
        w=np.concatenate(weights)
        if x_fraction == .5:
            assert np.isclose(w.sum(),self.area,rtol=1e-10)
        return np.vstack(points),w



    def gauss_cells(self,step):
        offsets=(.5-.5/np.sqrt(3),.5+.5/np.sqrt(3))
        total=0.
        for x in offsets:
            for y in offsets:
                points,weights=self.cells(step,x,y)
                weights/=4
                total+=weights.sum()
                yield points,weights
        assert np.isclose(total,self.area,rtol=1e-10)
