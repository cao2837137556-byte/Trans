"""Build the common-budget table from sealed per-query scores and an independent frozen roster."""
import csv
from collections import defaultdict
import numpy as np
from audit_source import HERE, read

METHODS=("RAW","EPHAD_LOF","LOCAL_CONFORMAL","CCNR_MS")
GROUPS=("EDGE.normal.q","EDGE.HTTP.q","EDGE.UDP.q","EDGE.password.POST",
        "CIC_DEV.normal.q","CIC_DEV.flood.q","UNSW_DEV.normal.q","UNSW_DEV.flood.q")


def cut(values,weight):
    v,w=np.asarray(values,dtype="float64"),np.asarray(weight,dtype="float64")
    assert v.shape==w.shape and np.isfinite(v).all() and np.all(w>0) and abs(w.sum()-1)<1e-12
    order=np.argsort(v,kind="stable")
    x,ww=v[order],w[order]
    tail=np.r_[np.cumsum(ww[::-1])[::-1],0.]
    ends=np.r_[np.flatnonzero(x[:-1]!=x[1:]),len(x)-1]
    return float(x[ends[tail[ends+1]<=.01][0]])


def pair(roster,scores,cuts):
    expected=read(HERE/"SOURCE_AUDIT.json")["anchors"]
    assert set(roster)==set(GROUPS)
    output=[]
    for g in GROUPS:
        units=roster[g]  # frozen UID -> frozen unit (packet UID or the connection key of a login POST)
        rows=scores[g]
        assert len(units)==len(rows) and set(units)==set(rows)
        order=sorted(units)
        ids,inv=np.unique([units[u] for u in order],return_inverse=True)
        assert len(ids)==expected[g][0]
        if g!="EDGE.password.POST":
            assert len(ids)==len(order)
        flags={}
        for m in METHODS:
            values=np.asarray([rows[u][m] for u in order],dtype=float)
            assert np.isfinite(values).all()
            if m=="LOCAL_CONFORMAL":
                assert np.all((values>=0)&(values<=1))
                values=1.-values
            y=np.zeros(len(ids),bool)
            np.logical_or.at(y,inv,values>cuts[m])
            flags[m]=y
        for m,y in flags.items():
            raw=flags["RAW"]
            retain=int((raw&y).sum());withdraw=int((raw&~y).sum());add=int((~raw&y).sum())
            assert int(y.sum())==retain+add and int(raw.sum())==retain+withdraw
            output.append(dict(group=g,unit="connection_POST" if g=="EDGE.password.POST" else "packet",method=m,
                total=len(y),alarms=int(y.sum()),pct=100*y.mean(),raw_alarms=int(raw.sum()),retained=retain,
                retained_pct=100*retain/raw.sum() if raw.any() else None,withdrawn=withdraw,added=add))
    return output

