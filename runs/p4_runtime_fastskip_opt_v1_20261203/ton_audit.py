"""Compute the ToN portion on the two immutable archives. Returns aggregates only."""
import csv
import hashlib
import json
import os
from pathlib import Path
import sys
import numpy as np

TAU=-23.2497984568278
SCALES=np.array([118.95627975463867,121.3746566772461,122.36117172241211],dtype=np.float64)
LAMBDA=.25
CAP=float(np.mean(SCALES)*LAMBDA)
RAW_PIN="66c510716c502afaeba0cb7a9d89f89d5bfb18acc46e4f45edb0b8a0b9bdcd52"
MS_PIN="f472077fd4b6516e795f65bbae23860033a88be72dab6f02f1d5f81d75b584b7"
UID_PIN="a301aa4d6611929c3161494a316d010f941230463adb1d206ad7f4302a5aefcc"


def sha(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for b in iter(lambda:f.read(4<<20),b""):h.update(b)
    return h.hexdigest()


def uidhash(uids):
    return hashlib.sha256("".join(str(s)+"\n" for s in uids).encode("ascii")).hexdigest()


def audit(raw,full,frozen=None,guard=None):
    raw=np.asarray(raw,dtype=np.float64);full=np.asarray(full,dtype=np.float64)
    assert raw.shape==full.shape and len(raw) and np.isfinite(raw).all() and np.isfinite(full).all()
    margin=raw-TAU
    low=margin<=0; high=margin>CAP; band=~(low|high)
    y=np.zeros(len(raw),bool);y[high]=True;y[band]=full[band]>TAU
    expected=full>TAU
    if frozen is not None:
        assert np.array_equal(expected,frozen)
    assert np.all(full<=raw+1e-10) and np.all(raw-full<=CAP+1e-10)
    proxy=np.where(band,full,raw)
    n=len(y)
    return dict(n=n,low=int(low.sum()),high=int(high.sum()),band=int(band.sum()),
        low_rate=float(low.mean()),high_rate=float(high.mean()),trigger_rate=float(band.mean()),
        full_alarms=int(expected.sum()),fast_alarms=int(y.sum()),raw_alarms=int((raw>TAU).sum()),
        disagreements=int(np.count_nonzero(y!=expected)),max_evaluated_score_error=float(np.max(np.abs(full[band]-proxy[band]),initial=0)),
        max_raw_proxy_error=float(np.max(np.abs(proxy-full))),score_for_skipped="decision only; RAW proxy error reported separately",
        band_after_SYN_abstention=int(np.count_nonzero(band&~guard)) if guard is not None else None)


def run(raw_path,ms_path):
    assert sha(raw_path)==RAW_PIN and sha(ms_path)==MS_PIN
    with np.load(raw_path,allow_pickle=False) as a,np.load(ms_path,allow_pickle=False) as ms:
        uids=a["uid"]
        assert np.array_equal(ms["uid"],uids) and len(set(uids))==len(uids)==357950 and uidhash(uids)==UID_PIN
        logits=a["v12"]
        assert np.array_equal(logits[:,:3].mean(1),logits[:,3])
        active,host,kind,data,off,group=[a[k] for k in ("active","activity","kind","data","off","group")]
        guard=a["guard"];assert np.array_equal(off,~guard)
        support=ms["support_handshake"][0]
        corrected=(logits[:,:3]-.25*SCALES*np.where(guard,0.,1.-(1.-support)**4)[:,None]).mean(1)
        full=ms["v12_H60"][:,3]
        assert np.array_equal(corrected>TAU,full)
        cells={}
        for addr in ("152","190","195"):
            same=(host==("192.168.1."+addr))&active
            for label,mask in (("normal",same&(kind=="normal")),("attack.all",same&(kind=="attack")),
                              ("attack.payload",same&(kind=="attack")&off&data)):
                item=audit(logits[mask,3],corrected[mask],full[mask],guard[mask])
                gids,ix=np.unique(group[mask],return_inverse=True)
                alarms=np.zeros(len(gids),bool);np.logical_or.at(alarms,ix,full[mask])
                item.update(connections=len(gids),alarming_connections=int(alarms.sum()),uid_order=uidhash(uids[mask]))
                cells[f"ToN.{addr}.{label}"]=item
        assert all(s["disagreements"]==0 for s in cells.values())
        return dict(status="PASS",job=os.environ.get("SLURM_JOB_ID"),source_sha256=[RAW_PIN,MS_PIN],uid_order=UID_PIN,cells=cells)


if __name__=="__main__":
    project,out=map(Path,sys.argv[1:3])
    r=run(project/"runs/p4_ccnr_history60_v1_20261120_r2/TON.npz",
          project/"runs/p4_ccnr_relative_handshake_v1_20261121_r0/TON_DECISIONS.npz")
    from basebank import examine
    try:
        r["basebank"]=examine(project,audit,sha,uidhash,TAU,SCALES)
    except Exception as exc:
        import traceback
        r["basebank"]=dict(status="FAILED",reason=repr(exc),traceback=traceback.format_exc())
    (out/"TON_AUDIT.json").write_text(json.dumps(r,indent=2),encoding="utf8")

