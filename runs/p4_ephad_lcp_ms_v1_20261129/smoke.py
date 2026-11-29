"""Single-thread real source prefixes and archived Edge identity checks; not formal scoring."""
import csv
from collections import defaultdict
from itertools import islice
import os
import struct
import sys

for var in ("OPENBLAS_NUM_THREADS","MKL_NUM_THREADS","OMP_NUM_THREADS","NUMEXPR_NUM_THREADS"):
    os.environ[var]="1"
import numpy as np
from audit_source import HERE,RUNS,ASSETS,PREP,REF,H,MS,read,write,roster,sha
from scoring import ephad,localized
SRC=RUNS/"device_context_training_v2_20261105"
sys.path[:0]=[str(H),str(SRC)]
from history_stream import History,decode,records
from source_packets import decode as ingress
from stream_core import Engine


def features(rows,paths):
    groups=defaultdict(list)
    for i,r in enumerate(rows):
        groups[r["source_sha256"]].append((i,r))
    physical=np.zeros((len(rows),8))
    h=np.full(len(rows),-1)
    frames=0
    for raw,anchors in groups.items():
        by_frame=defaultdict(list)
        for i,r in anchors:
            by_frame[r["frame"]].append((i,r))
        owners={r["owner"].replace(":","") for _,r in anchors}
        last=max(by_frame)
        assert last<=12000,"pilot input budget"
        hist,dev=History(),Engine()
        for frame,ts,body in islice(records(paths[raw]),last):
            hist.advance(ts)
            p=decode(body,False)
            item,_=ingress(body)
            event=None
            if item and item[-2] in owners:
                proto,size,src,dst,sp,dp,owner,_=item
                event=owner,proto,size,src,struct.pack("!BIIHH",proto,src,dst,sp,dp)
            dev.advance(frame,ts,raw,event)
            if p:
                for j,owner in enumerate(p.macs):
                    if owner in owners and p.macs[0]!=p.macs[1]:
                        hist.observe(owner,p,j==1)
            for i,r in by_frame.get(frame,[]):
                owner=r["owner"].replace(":","")
                assert p and p.proto==r["protocol"] and owner in p.macs and abs(ts/1e9-r["timestamp"])<1e-6
                ends=p.endpoints if owner==p.macs[1] else p.endpoints[::-1]
                physical[i]=dev.features(owner,p.proto)
                h[i]=hist.handshakes[hist.group(owner,ends)] if p.proto==6 else -2
        assert frame==last
        frames+=last
    assert not np.any(h==-1)
    return physical,h,frames


def run():
    candidates=read(HERE/"SOURCE_SLICE.json")
    queries=[r for r in candidates if r["frame"]<=12000]
    audit=read(HERE/"SOURCE_AUDIT.json")
    refs=list(roster(REF/"SOURCE_REFS.jsonl.gz"))
    assert len(refs)==audit["component_disjoint_reference_rows"]==104
    paths=read(SRC/".private/local_paths.json")
    plan=read(SRC/"ASSET_PLAN.json")
    paths_raw={v["sha256"]:__import__("pathlib").Path(paths[k]) for k,v in plan.items() if v["kind"]=="raw"}
    rows=refs+queries
    c,h,frames=features(rows,paths_raw)
    idx=[r["index"] for r in queries]
    source_z=next(paths[k] for k,v in plan.items() if v["kind"]=="e3" and v["name"]=="LEARN.npy")
    with np.load(REF/"SOURCE_REFS.npz",allow_pickle=False) as a:
        assert list(a["uid"].astype("U64"))==[r["uid"] for r in refs]
        z=np.vstack([a["e3"],np.load(source_z,mmap_mode="r")[idx,:768]])
        q=np.vstack([a["q14"],np.load(PREP/"LEARN_q.npy",mmap_mode="r")[idx]])
    with np.load(PREP/"normalizer.npz") as a:
        z=((z.astype("float64")-a["mean"])/a["scale"]).astype("float32")
    with np.load(RUNS/"p4_login_pilot_v1_20261121/.private/source_context_normalizer.npz") as a:
        c=((np.log1p(c)-a["mean"])/a["scale"]).astype("float32")
    x=np.column_stack((z,q,c)).astype("float32")
    assert x.shape==(len(rows),790)
    fixture=RUNS.parents[2]/"data_external/login_pilot/formal_20261122_402788/frozen_quick_check_assets"
    pins=read(fixture/"LOCAL_RECEIPT.json")["files"]
    model=read(RUNS/"p4_ton_password_frozen_v12_20261118/FROZEN.json")
    pred=[]
    for seed in (27,127,227):
        name=f"head_{seed}.npz"
        assert sha(fixture/name)==model["extra_pins"][f"head_{seed}"]["sha256"]==pins[name]["sha256"]
        with np.load(fixture/name) as w:
            pred.append((np.maximum(x@w["0.weight"].T+w["0.bias"],0)@w["2.weight"].T+w["2.bias"]).ravel())
    raw=np.stack(pred,axis=1).astype("float64")
    v=raw.mean(1)
    geom=read(RUNS/"unified_reference_bank_k8192_v1_20261113/.private/early_183987_mo0f7h3d/GEOMETRY.json")
    z64=z.astype("float64")
    unit=z64/np.linalg.norm(z64,axis=1)[:,None]
    ctx=np.column_stack([z64/np.sqrt(768),q.astype("float64")/np.sqrt(14),c.astype("float64")/np.sqrt(8),np.log1p(np.maximum(h,0))/np.log(3)])
    out=[]
    for i,r in enumerate(queries,len(refs)):
        proto=str(r["protocol"])
        ix=np.array(sorted((j for j,k in enumerate(refs) if k["device"]==r["device"] and k["protocol"]==r["protocol"]
                    and max(k["reference_end"],k["timestamp"])<r["timestamp"] and
                    (k["source_sha256"]!=r["source_sha256"] or k["frame"]<r["frame"])),key=lambda j:refs[j]["uid"]),dtype=int)
        assert all(refs[j]["component_id"]!=r["component_id"] for j in ix)
        context=ctx if proto=="6" else ctx[:,:-1]
        p=localized(context[i],context[ix],v[i],v[ix],r["uid"])
        score=ephad(context[i],context[ix],v[i],v[ix])
        rho=geom["geometry"]["protocols"][proto]
        distance=np.maximum.reduce([np.clip(1-unit[ix]@unit[i],0,2)/rho["rho_z"],
            np.sqrt(np.mean((q[ix].astype(float)-q[i])**2,axis=1))/rho["rho_q"],
            np.sqrt(np.mean((c[ix].astype(float)-c[i])**2,axis=1))/geom["context_radii"][proto]["rho_c"]])
        if proto=="6":
            distance=np.maximum(distance,np.abs(np.log1p(h[ix])-np.log1p(h[i]))/np.log(3))
        minima={}
        for j,d in zip(ix,distance):
            key=refs[j]["component_id"]
            minima[key]=min(minima.get(key,np.inf),d)
        s=max(0.,1.-sorted(minima.values())[1]) if len(minima)>=2 else 0.
        guard=q[i,0]==1 and q[i,2]==1 and q[i,5]==0
        penalty=0. if guard else 1-(1-s)**4
        ms=float(np.mean(raw[i]-.25*np.asarray(model["method"]["scales"])*penalty))
        assert 0<=p<=1 and ms<=v[i]+1e-12 and np.isfinite(score)
        assert localized(context[i],context[ix],v[i]+1e4,v[ix],r["uid"])<=p
        assert ephad(context[i],context[ix],v[i]+1e4,v[ix])>=score
        out.append(dict(uid=r["uid"],frame=r["frame"],device=r["device"],protocol=proto,references=len(ix),
                        RAW=v[i],EPHAD_LOF=score,local_p=p,CCNR_MS=ms))
    with (HERE/"SOURCE_SLICE_SCORES.csv").open("w",newline="",encoding="utf8") as f:
        w=csv.DictWriter(f,list(out[0]),lineterminator="\n");w.writeheader();w.writerows(out)
    assert sha(fixture/"ATTACK_FIXTURE.npz")==pins["ATTACK_FIXTURE.npz"]["sha256"]
    with np.load(fixture/"ATTACK_FIXTURE.npz") as a:
        assert len(set(a["uid"]))==29 and a["post"].sum()==26
        assert np.array_equal(a["scores"]>model["method"]["cuts"],a["expected_raw"])
        with np.load(PREP/"normalizer.npz") as norm:
            fz=((a["z"].astype(float)-norm["mean"])/norm["scale"]).astype("float32")
        with np.load(RUNS/"p4_login_pilot_v1_20261121/.private/source_context_normalizer.npz") as norm:
            fc=((np.log1p(a["physical"])-norm["mean"])/norm["scale"]).astype("float32")
        f790=np.column_stack([fz,a["q"],fc]).astype("float32")
        fx=[]
        for seed in (27,127,227):
            with np.load(fixture/f"head_{seed}.npz") as w:
                fx.append((np.maximum(f790@w["0.weight"].T+w["0.bias"],0)@w["2.weight"].T+w["2.bias"]).ravel())
        fx=np.stack(fx,axis=1).astype(float)
        fx=np.column_stack([fx,fx.mean(1)])
        edge_raw_error=float(np.max(np.abs(fx-a["scores"])))
        assert edge_raw_error<=5e-4 and np.array_equal(fx>model["method"]["cuts"],a["expected_raw"])
        edge_post=int(a["post"].sum())
    write(HERE/"SMOKE.json",dict(status="PASS",scope="source real UID/prefix/score direction; Edge archived RAW engineering fixture only",
          rows=len(out),pilot_only_deferred_uids=[r["uid"] for r in candidates if r["frame"]>12000],
          source_reference_rows=len(refs),raw_prefix_frames=frames,edge_fixture_POST=edge_post,
          source_order=audit["cal_order"],slice_scores_sha256=sha(HERE/"SOURCE_SLICE_SCORES.csv"),
          edge_max_raw_delta=edge_raw_error,thresholds_fitted=False,formal_metrics=False))


if __name__=="__main__":
    run()

