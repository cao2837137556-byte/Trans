"""Preregistered disjoint workloads for the WSL v2 paired measurement."""
import csv
import hashlib
import json
import os
from pathlib import Path
import random

HERE=Path(__file__).resolve().parent
RUN=HERE/"data"
NS=10**9
PROFILES=("daily","dense_retry","single_reconnect","multi_reconnect")
T5_MIN_NS=23549576246
THETA_H=4
SAFE_H=9
OLD=HERE.parents[3]/"data_external/login_pilot/formal_20261122_402788"
LIMITS=dict(start_p95_s=.25, close_gap_p95_s=.30, close_gap_pair_median_s=.25,
            request_bytes_tv=.035,response_segments_tv=.08,request_segments_tv=.08,
            response_bytes_tv=.035,close_mode_tv=.04,h_tv=.18,concurrency_tv=.20,
            span_median_gap_s=.85,hard_joint_overlap_min=.55,warm_samples_min=4,
            packet_rate_relative_p50=.30,byte_rate_relative_p50=.30)
SEED=20261129


def read(path):
    return json.loads(Path(path).read_bytes())


def save(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name(path.name+f".{os.getpid()}.tmp")
    tmp.write_bytes((json.dumps(value,indent=2,ensure_ascii=False,allow_nan=False)+"\n").encode("utf8"))
    os.replace(tmp,path)


def sha(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda:f.read(1<<20),b""):
            h.update(b)
    return h.hexdigest()


def rows_to_csv(path,rows):
    assert rows
    columns=list(dict.fromkeys(k for r in rows for k in r))
    with path.open("w",encoding="utf8",newline="") as f:
        w=csv.DictWriter(f,columns,lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def batches():
    result=[]
    def add(split,profile,rep,n,seed,condition):
        key=f"{split}_{profile}_{rep}_{condition}"
        result.append(dict(key=key,split=split,profile=profile,rep=rep,n=n,seed=seed,condition=condition))
    for side in ("legitimate","fixture"):
        add("preflight","mini",1,30,SEED+11,side)
    add("reference","enrollment",1,723,SEED+20,"legitimate")
    for rep in range(1,5):
        add("cal","daily",rep,250,SEED+40+rep,"legitimate")
    for idx,profile in enumerate(PROFILES):
        for rep,n in enumerate(((333,333,334) if profile=="daily" else (200,200,200)),1):
            # Matched sides receive identical schedules, including client, close, padding and concurrency.
            for side in ("legitimate","fixture"):
                add("test",profile,rep,n,SEED+100*(idx+1)+rep,side)
    return result


def schedule(b):
    rng=random.Random(b["seed"])
    profile=b["profile"]
    clients=[(b["rep"]-1)%3] if profile=="single_reconnect" else [0,1,2]
    period={"daily":18.,"dense_retry":4.3,"single_reconnect":7.8,"multi_reconnect":6.1,
            "mini":1.52,"enrollment":30.}[profile]
    if profile=="enrollment":
        # Exactly 241 rounds including a witnessed crossing after two wall-clock hours.
        steps=241
    else:
        steps=(b["n"]+len(clients)-1)//len(clients)
    events=[]
    rows_by_client={c:[] for c in clients}
    kept=0
    tick=1.0
    r=0
    while kept<b["n"]:
        warm=(profile!="enrollment" and r%12==3)
        for j,c in enumerate(clients):
            if kept>=b["n"] and not warm:
                break
            if profile=="enrollment":
                offset=1+r*30+(0 if r==0 else rng.uniform(-1.,1.))+.3*j+(5 if r==steps-1 else 0)
            else:
                stagger=(.035*j if profile in ("multi_reconnect","mini") else .19*period*j/len(clients))
                offset=tick+stagger+rng.uniform(0,.016)
            npost=1 if warm else (2 if (r+c)%5==1 or (profile=="dense_retry" and (r+c)%3==1) else 1)
            wrong_first=npost==2
            cross_retry=(not warm and npost==1 and (r+c)%11==5)
            expected_normal=([False,True] if wrong_first else [not cross_retry])
            outcomes=expected_normal if warm or b["condition"]=="legitimate" else [False]*npost
            # The fixture authority issues opaque one-time tickets of identical format on both sides.
            # No authentication outcome is encoded in the transport or in the scoring interface.
            item=dict(id=f"c{c+1}_{r:04d}",client=c,round=r,at=round(offset,6),score=not warm,
                      outcomes=outcomes,page=warm or (r+c)%3!=0,close="RST" if (c+r)%4 in (0,3) else "FIN",
                      close_timing="late" if (r+2*c)%2 else "early",pad=(8,16,24,32)[(r*3+c)%4])
            events.append(item)
            rows_by_client[c].append(item)
            if not warm:
                kept+=1
        tick+=period*rng.uniform(.93,1.07)
        r+=1
    for rows in rows_by_client.values():
        for i,item in enumerate(rows):
            nxt=rows[i+1]["at"] if i+1<len(rows) else None
            if item["close_timing"]=="late" and nxt is not None:
                close=nxt-.34
            else:
                close=item["at"]+.52
            item["close_at"]=round(close,6)
            item["next_gap"]=round(nxt-close,6) if nxt is not None else None
    return sorted(events,key=lambda s:s["at"])


def register():
    RUN.mkdir(parents=True,exist_ok=True)
    catalog={}
    for batch in batches():
        file=RUN/"plans"/(batch["key"]+".json")
        data=dict(**batch,events=schedule(batch))
        if file.exists():
            assert read(file)==data
        else:
            save(file,data)
        catalog[batch["key"]]=dict(**batch,sha256=sha(file))
    study=dict(version=2,seed=SEED,batches=catalog,limits=LIMITS,
        local_threshold="Strictly exceed the fifth highest of 1000 independent daily connection maxima, ties retained.",
        rhythm=dict(window_s=60,h_threshold=THETA_H,safe_max_h=SAFE_H,safe_min_span_ns=T5_MIN_NS,
            fixed_origin="28 November audit; historic calibration and 51 legitimate reconnects",
            matched_budget="Same fixed safe envelope; strictly exceed max(4, fifth highest connection maximum of h outside the envelope) on the same 1000 v2 calibration connections.",
            time="Original SYN timestamps of the last five handshakes confirmed by the POST frame and inside (t-60s,t]."),
        model="Frozen original CIC three-seed MLP plus CCNR-MS, p4 lambda .25, source raw scale and SYN abstention; v2 prior 7200 s reference.",
        fixtures="Same private service and client. Successful, retry and controlled refusal events use single-use fixture tickets. Event identity comes from preregistered role plus server and client logs.",
        information="The current POST is scored before its response. Read-only access, refusals and close are checked afterward. Background successful sessions are present on both sides.",
        exclusions="Prespecified neutral setup connections remain in packet history; only their decisions are excluded from endpoint metrics. Retain every registered test group. A formal transport/label failure is recorded with planned/available counts; no score-based repeats or deletions.",
        fixture_tiers={"low":["daily","single_reconnect"],"medium":["dense_retry","multi_reconnect"]},
        primary="Paired condition-specific connection counts; first POST alarm, connection ordinal and first time from each batch. Matched controls share an arrival schedule but are distinct connections; detector differences use identical actual connections.",
        decision="Judge incremental value profile by profile on v2 calibration and the same held-out connections. Show gained/lost counts in both classes, all replicate signs, plus fixed source and historic rhythm as transfer benchmarks.",
        capture="Per-batch fresh isolated Ethernet topology and service process; fresh private one-use tickets. Two-hour normal enrollment, separate calibration and held-out sessions. Complete unfiltered traffic on service veth.",
        pilot="Original accepted 4096-row bank for the short pipeline smoke test only; official scores use the new 7200-second v2 bank. Use a second verification on the actual v2 bank before recurring test batches.",
        balance="Match schedules without model feedback. Pilot is an engineering gate; formal imbalance is reported, not tuned.")
    dest=RUN/"PROTOCOL.json"
    if dest.exists():
        assert read(dest)==study
    else:
        save(dest,study)
    return study

