"""Re-evaluate the two binary shortcuts at the frozen source operating point, one UID at a time."""
from collections import defaultdict
import csv
import gzip
import json
from pathlib import Path
import sys
import numpy as np

from ton_audit import audit, TAU, SCALES, CAP, sha, uidhash

HERE=Path(__file__).resolve().parent
RUNS=HERE.parent
DATA=RUNS.parents[2]/"data_external"
OLD=RUNS/"p4_ephad_lcp_ms_v1_20261129/received"


def load(p):
    return json.loads(p.read_bytes())


def public_guards(group,ids,frames,times):
    if group=="UNSW_DEV.flood.q" or group in ("EDGE.UDP.q","EDGE.password.POST"):
        return np.full(len(ids),group=="UNSW_DEV.flood.q",bool)
    if group.startswith("EDGE"):
        from history_stream import records,decode
        key="NORMAL" if group=="EDGE.normal.q" else "HTTP"
        p=load(RUNS/"p4_ccnr_role_port_v1_20261121/ROLE_PINS.json")["edge"]["raw_inputs"][key]
        src=Path(p["path"]);assert sha(src)==p["sha256"]
        result=np.zeros(len(ids),bool);pos={f:i for i,f in enumerate(frames)}; n=0
        assert len(pos)==len(frames)
        for f,t,b in records(src):
            if f in pos:
                i=pos[f];pkt=decode(b,False)
                assert pkt and abs(t/1e9-times[i])<1e-6
                result[i]=pkt.proto==6 and pkt.syn;n+=1
                if n==len(pos):break
        assert n==len(pos)
        return result
    pool=group.split(".")[0]
    if pool not in public_guards.cache:
        base=RUNS/"device_context_training_v2_20261105"
        meta=load(base/"ASSET_PLAN.json");paths=load(base/".private/local_paths.json")
        def locate(name):
            k,=[k for k,s in meta.items() if s.get("kind")=="prepared" and s["name"]==name]
            path=Path(paths[k]);assert sha(path)==meta[k]["sha256"]
            return path
        q=np.load(locate(pool+"_q.npy"),mmap_mode="r")
        with gzip.open(locate(pool+".jsonl.gz"),"rt",encoding="utf-8-sig") as f:
            roster=[json.loads(l)["uid"] for l in f]
        assert len(set(roster))==len(roster)==len(q)
        public_guards.cache[pool]=dict(zip(roster,(q[:,0]==1)&(q[:,2]==1)&(q[:,5]==0)))
    return np.array([public_guards.cache[pool][uid] for uid in ids])
public_guards.cache={}


def run():
    sys.path.append(str(RUNS/"p4_ccnr_history60_v1_20261120"))
    sys.path.append(str(RUNS/"device_context_training_v2_20261105"))
    s=load(OLD/"LOCAL_ACCEPTANCE.json")
    assert s["status"]=="PASS" and s["return_sha"]==sha(OLD/"RETURN.json")
    pins=load(OLD/"RETURN.json")["files"]
    cfg=load(OLD/"CONFIG.json")
    assert cfg["v14"]["cuts"][3]==TAU and cfg["v14"]["scales"]==SCALES.tolist()
    with (OLD/"V14_ARCHIVED_CONTROLS.csv").open() as f:
        expected={r["group"]:[int(r[k]) for k in ("n","raw_original_cut","ms_original_cut")] for r in csv.DictReader(f)}
    cells={};provenance={};bad=[]
    for pool in ("CIC_DEV","UNSW_DEV","EDGE","EDGE_PASSWORD"):
        groups=defaultdict(list)
        for p in sorted(OLD.glob(pool+"_PAIRED_*.csv.gz")):
            assert sha(p)==pins[p.name]["sha256"]
            provenance[p.name]=pins[p.name]["sha256"]
            with gzip.open(p,"rt") as f:
                for row in csv.DictReader(f):
                    groups[row["group"]].append((row["uid"],int(row["frame"]),float(row["time"]),float(row["raw"]),float(row["ms"]),int(row["n_ref"]),int(row["components"])))
        for g,rows in groups.items():
            ids,frames,times,raw,full,nref,components=zip(*rows)
            assert len(set(ids))==len(rows)
            guard=public_guards(g,ids,frames,times)
            raw,full=np.asarray(raw),np.asarray(full)
            item=audit(raw,full,guard=guard)
            assert [item["n"],item["raw_alarms"],item["full_alarms"]]==expected[g]
            band=(raw>TAU)&((raw-TAU)<=CAP)
            item.update(uid_order=uidhash(ids),bank="P4_UNIFIED_HIST_K8192_V1",SYN=int(guard.sum()),
                        band_non_SYN_with_any_legal_reference=int((band&~guard&(np.asarray(nref)>0)).sum()),
                        band_non_SYN_with_two_legal_components=int((band&~guard&(np.asarray(components)>=2)).sum()))
            cells[g]=item
            fast=np.where(raw-TAU<=0,False,np.where(raw-TAU>CAP,True,full>TAU))
            bad.extend(dict(group=g,uid=ids[i],raw=raw[i],ms=full[i]) for i in np.flatnonzero(fast!=(full>TAU)))
    assert set(cells)==set(expected)
    dad=DATA/"dad_normal_h60/normal_20261125_7c8e71ae"
    rec=load(dad/"ACCEPTANCE.json")
    assert rec["status"]=="PASS" and sha(dad/"NORMAL_DECISIONS.npz")==rec["decisions"]["sha256"]
    provenance["DAD.NORMAL_DECISIONS.npz"]=rec["decisions"]["sha256"]
    with np.load(dad/"NORMAL_DECISIONS.npz",allow_pickle=False) as z:
        assert np.array_equal(z["raw"][:,:3].mean(1),z["raw"][:,3]) and z["cuts"][3]==TAU
        ids=z["uid"];assert len(set(ids))==17773
        for label,ix in (("mon",z["day"]=="mon"),("sun",z["day"]=="sun"),("all",np.ones(len(ids),bool))):
            raw=z["raw"][ix,3];full=z["h60"][ix,3];guard=z["guard"][ix]
            item=audit(raw,full,guard=guard)
            item.update(uid_order=uidhash(ids[ix]),bank="DAD_Monday_7200s",SYN=int(guard.sum()))
            assert item["full_alarms"]==0
            cells["DAD.normal."+label]=item
    assert not bad and all(r["disagreements"]==0 for r in cells.values())
    output=dict(status="PASS",cut=TAU,upper=CAP,inputs=provenance,cells=cells,
                mismatched_rows=bad,source_full_score="archive MS at original CIC cut; ignore common-budget newer alert columns")
    (HERE/"a_local.json").write_text(json.dumps(output,indent=2),encoding="utf8")
    print("A local:",[(k,v["n"],v["band"]) for k,v in cells.items()])


if __name__=="__main__":
    run()

