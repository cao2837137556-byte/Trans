"""Default multiscale support on a contiguous bank, filtered by the exact integer radius first."""
import numpy as np


class Bank:
    def __init__(self,ref,norm,geo,dtype):
        self.dt=np.dtype(dtype).type
        self.norm=tuple(np.asarray(a,dtype=dtype) for a in norm)
        h=np.asarray(ref["h"],dtype=np.int64)
        assert h.min()>=0
        order=np.argsort(h,kind="stable")
        self.h=h[order]
        _,code=np.unique(ref["component"],return_inverse=True)
        self.ncomp=int(code.max()+1)
        self.comp=code[order].astype(np.int32)
        self.z=np.ascontiguousarray(ref["z"][order],dtype=dtype)
        self.q=np.ascontiguousarray(ref["q"][order],dtype=dtype)
        self.c=np.ascontiguousarray(ref["physical"][order],dtype=dtype)
        radii=geo["geometry"]["protocols"]["6"]
        self.rho=tuple(self.dt(v) for v in (radii["rho_z"],radii["rho_q"],geo["context_radii"]["6"]["rho_c"]))
        assert min(self.rho)>0
        self.log3=self.dt(np.log(3.))
        self.bytes=sum(a.nbytes for a in (self.h,self.comp,self.z,self.q,self.c,*self.norm))

    def bounds(self,h):
        # For integer reference h_r, (h+1)/3 < h_r+1 < 3*(h+1).
        low=(h+1)//3;upper=3*(h+1)-1
        return int(self.h.searchsorted(low)),int(self.h.searchsorted(upper))

    def verify_band(self,hs):
        for k in np.unique(np.r_[hs,self.h,3*(self.h+1)-1,0]):
            a,b=self.bounds(int(k))
            expected=np.maximum(k+1,self.h+1)<3*np.minimum(k+1,self.h+1)
            assert np.array_equal(np.flatnonzero(expected),np.arange(a,b))

    def match(self,z,q,c,h):
        first,end=self.bounds(int(h))
        if end-first<2:
            return 0.,0,end-first
        cut=slice(first,end)
        m,s,cm,cs=self.norm
        rz=(self.z[cut]-m)/s
        rz/=np.linalg.norm(rz,axis=1)[:,None]
        qz=(np.asarray(z,dtype=self.dt)-m)/s
        qz/=np.linalg.norm(qz)
        dz=np.clip(self.dt(1)-rz@qz,self.dt(0),self.dt(2))/self.rho[0]
        dq=self.q[cut]-np.asarray(q,dtype=self.dt)
        dq=np.sqrt(np.mean(dq*dq,axis=1))/self.rho[1]
        # The archived matcher rounds log-context coordinates to float32 before the float64 RMS.
        rc=((np.log1p(self.c[cut])-cm)/cs).astype(np.float32,copy=False)
        qc=((np.log1p(np.asarray(c,dtype=self.dt))-cm)/cs).astype(np.float32,copy=False)
        dc=rc.astype(self.dt,copy=False)-qc.astype(self.dt,copy=False)
        dc=np.sqrt(np.mean(dc*dc,axis=1))/self.rho[2]
        dh=np.abs(np.log1p(self.h[cut].astype(self.dt))-np.log1p(self.dt(h)))/self.log3
        dh=np.minimum(dh,np.nextafter(self.dt(1),self.dt(0)))
        maximum=np.maximum.reduce([dz,dq,dc,dh])
        distinct=np.full(self.ncomp,np.inf,dtype=self.dt)
        np.minimum.at(distinct,self.comp[cut],maximum)
        compatible=int(np.count_nonzero(distinct<1))
        support=float(self.dt(1)-np.partition(distinct,1)[1]) if compatible>=2 else 0.
        return support,compatible,end-first

