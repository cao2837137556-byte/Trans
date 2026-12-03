"""Same integer prefilter and single-branch fp32 distances on CUDA; groups share band endpoints."""
import numpy as np
import torch


class CudaBank:
    def __init__(self,ref,norm,geo):
        order=np.argsort(ref["h"],kind="stable")
        self.h=np.asarray(ref["h"])[order].astype(np.int64)
        assert self.h.min()>=0
        _,labels=np.unique(ref["component"],return_inverse=True)
        self.groups=int(labels.max()+1)
        self.code=torch.as_tensor(labels[order].astype(np.int64),device="cuda")
        def send(a):
            return torch.as_tensor(np.ascontiguousarray(a,dtype=np.float32),device="cuda")
        self.z,self.q,self.c=(send(ref[k][order]) for k in ("z","q","physical"))
        self.h_float=send(self.h)
        self.mean,self.sd,self.cm,self.cs=map(send,norm)
        cfg=geo["geometry"]["protocols"]["6"]
        self.rz,self.rq,self.rc=cfg["rho_z"],cfg["rho_q"],geo["context_radii"]["6"]["rho_c"]

    def match(self,query):
        dev=lambda a:torch.as_tensor(a,device="cuda",dtype=torch.float32)
        z=dev(query["z"]);q=dev(query["q"]);c=dev(query["physical"])
        z=torch.nn.functional.normalize((z-self.mean)/self.sd,dim=1)
        c=(torch.log1p(c)-self.cm)/self.cs
        hs=query["h"]; out=torch.zeros(len(hs),device="cuda")
        for h in np.unique(hs):
            membership=np.flatnonzero(hs==h)
            ix=torch.as_tensor(membership,device="cuda")
            lo,hi=self.h.searchsorted([(int(h)+1)//3,3*(int(h)+1)-1])
            if hi-lo<2:
                continue
            cut=slice(lo,hi)
            ref=torch.nn.functional.normalize((self.z[cut]-self.mean)/self.sd,dim=1)
            dz=torch.clamp(1.-z[ix]@ref.T,min=0,max=2)/self.rz
            dq=torch.mean((q[ix,None,:]-self.q[None,cut,:])**2,dim=-1).sqrt()/self.rq
            cref=(torch.log1p(self.c[cut])-self.cm)/self.cs
            dc=torch.mean((c[ix,None,:]-cref[None,:,:])**2,dim=-1).sqrt()/self.rc
            dh=torch.abs(torch.log1p(self.h_float[cut])-np.float32(np.log1p(h)))/np.float32(np.log(3.))
            dh=torch.clamp(dh,max=float(np.nextafter(np.float32(1),np.float32(0))))
            joint=torch.maximum(torch.maximum(dz,dq),torch.maximum(dc,dh[None,:]))
            low=torch.full((len(membership),self.groups),float("inf"),device="cuda")
            low.scatter_reduce_(1,self.code[None,cut].expand(len(membership),-1),joint,reduce="amin",include_self=True)
            out[ix]=torch.clamp(1.-torch.topk(low,2,dim=1,largest=False).values[:,1],min=0,max=1)
        return out

