"""Join the sealed scenario, authentication logs and original TCP frames."""
from collections import Counter, defaultdict, deque
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
from protocol_v2 import HERE, RUN, LIMITS, NS, read, rows_to_csv, save, sha

sys.path.append(str(HERE.parent/"p4_login_pilot_v1_20261121"))
from audit import entries, handshake, raw_evidence, timestamp, tshark_fields


def segment_shape(messages, fields, final, size, incoming):
    end_packet=next(p for p in messages if p["frame"]==final and p["incoming"]==incoming)
    start=(end_packet["seq"]+end_packet["size"]-size)%(1<<32)
    segments={}
    for p in messages:
        if p["frame"]>final or p["incoming"]!=incoming or not p["size"]:
            continue
        pos=((p["seq"]-start+(1<<31))%(1<<32))-(1<<31)
        if 0<=pos<size:
            assert pos+p["size"]<=size
            segments.setdefault(pos,(p["size"],int(fields[p["frame"]-1]["ip.len"])))
    pos=0
    for off,(payload,_) in sorted(segments.items()):
        assert off==pos,("MESSAGE_RANGE",off,pos,final)
        pos+=payload
    assert pos==size
    return "/".join(str(v[0]) for _,v in sorted(segments.items())), "/".join(str(v[1]) for _,v in sorted(segments.items()))


def causal_prefix(pcap,fields,cap,anchors,handshakes,streams):
    from history_stream import History, decode, records
    history=History()
    owner=cap["endpoints"][0]["mac"].replace(":","")
    server=cap["endpoints"][0]["ip"]
    windows=[deque(),deque()]
    established={v[2]["frame"]:(s,v[0]["peer"][0]) for s,v in handshakes.items()}
    alive={}
    result={}
    for (i,t,body),f in zip(records(pcap),fields,strict=True):
        history.advance(t)
        now=history.clock
        if i in established:
            stream,peer=established[i]
            alive[stream]=peer
        for win,sec in zip(windows,(1,10)):
            while win and win[0][0]<=now-sec*NS:
                win.popleft()
        packet=decode(body,False)
        if packet is None or packet.proto!=6 or not f["tcp.stream"]:
            continue
        inbound=f["ip.dst"]==server
        history.observe(owner,packet,inbound)
        stream=int(f["tcp.stream"])
        if packet.flags&5:
            alive.pop(stream,None)
        if inbound:
            for win in windows:
                win.append((now,int(f["ip.len"]),f["ip.src"],(f["ip.src"],f["tcp.srcport"],f["tcp.dstport"])))
        if i in anchors:
            assert inbound and packet.data>0 and stream in alive
            key=history.group(owner,packet.endpoints)
            times=sorted(v for k,v in history.completed.items() if history.group(*k)==key)
            assert len(times)==history.handshakes[key]
            physical=[]
            for sec,win in zip((1,10),windows):
                physical.extend([len(win)/sec,sum(e[1] for e in win)/sec,len({e[2] for e in win}),len({e[3] for e in win})])
            result[i]=dict(h=len(times),span_ns=times[-1]-times[-5] if len(times)>=5 else None,
                           concurrent=len(set(alive.values())),live_connections=len(alive),physical=physical,clock=now)
    return result


def bind(folder):
    done=read(folder/"CAPTURE_DONE.json")
    assert all(sha(folder/n)==h for n,h in done["hashes"].items())
    plan,cap=read(folder/"PLAN.json"),read(folder/"CAPTURE.json")
    pcap=folder/"login.pcap"
    assert cap["capture"]["capture_kernel_drops"]==0
    fields=tshark_fields(pcap,cap["server_port"])
    streams,hs,_,_=raw_evidence(pcap,fields,cap)
    hand={s:handshake(p) for s,p in streams.items()}
    assert all(hand.values())
    requests=defaultdict(list)
    replies={}
    for line in fields:
        if line["http.request.method"]:
            requests[int(line["tcp.stream"])].append(line)
        if line["http.response.code"]:
            ref=int(line["http.request_in"])
            assert ref not in replies
            replies[ref]=line
    server=defaultdict(list)
    for s in entries(folder/"server.jsonl"):
        server[tuple(s["peer"]),s["event"],s["ordinal"]].append(s)
    evidence=[]
    frame_sha=done["hashes"]["login.pcap"]
    used=set()
    num_events=0
    for cl in range(3):
        planned=[e for e in plan["events"] if e["client"]==cl]
        logs=defaultdict(list)
        for event in entries(folder/f"client{cl}.jsonl"):
            logs[event["id"]].append(event)
        assert set(logs)=={e["id"] for e in planned}
        previous=None
        prior_business=False
        for e in planned:
            events=logs[e["id"]]
            closing=events[-1]
            assert closing["method"]=="close"
            methods=events[:-1]
            peer=tuple(closing["peer"])
            matched=[s for s,h in hand.items() if h[0]["peer"]==peer and
                     methods[0]["connect_start"]-5_000_000<=h[0]["ns"]<=methods[0]["done_ns"]]
            stream,=matched
            assert stream not in used
            used.add(stream)
            packets=streams[stream]
            syn=hand[stream][0]
            close=next(p for p in packets if p["incoming"] and p["flags"]&5)
            mode="RST" if close["flags"]&4 else "FIN"
            assert mode==e["close"] and abs(close["ns"]-closing["at"])<250_000_000
            pre_gap=((syn["ns"]-previous[0])/NS if previous else None)
            gap_goal=previous[1] if previous else None
            previous=close["ns"],e["next_gap"]
            assert len(requests[stream])==len(methods)
            assert [m["method"] for m in methods]==["POST"]*len(e["outcomes"])+(["GET"] if e["page"] else [])
            got_business=False
            for req,cli in zip(requests[stream],methods,strict=True):
                method=cli["method"]
                fid=int(req["frame.number"])
                rep=replies[fid]
                rid=int(rep["frame.number"])
                typ="auth" if method=="POST" else "read"
                events_at_peer=server[peer,typ,cli["ordinal"]]
                svc,=[v for v in events_at_peer if cli["start_ns"]-5_000_000<=v["at"]<=cli["done_ns"]+5_000_000]
                assert tuple(cli["peer"])==peer and req["http.request.method"]==method
                assert req["http.request.uri"]==("/login" if method=="POST" else "/account/read")
                assert hand[stream][2]["frame"]<=fid<rid<close["frame"]
                assert timestamp(req)-5_000_000<=svc["at"]<=timestamp(rep)+5_000_000
                assert int(rep["http.response.code"])==svc["status"]==cli["status"] and cli["expected"]==svc["authenticated"]
                num_events+=1
                if method=="GET":
                    got_business=svc["authenticated"]
                    continue
                ordinal=cli["ordinal"]
                assert svc["item"]==e["id"] and svc["authenticated"]==e["outcomes"][ordinal-1]
                qshape,qip=segment_shape(packets,fields,fid,cli["request_bytes"],True)
                rshape,rip=segment_shape(packets,fields,rid,svc["response_bytes"],False)
                uid=hashlib.sha256(json.dumps([frame_sha,fid,cap["endpoints"][0]["mac"]],separators=(",",":")).encode()).hexdigest()
                evidence.append(dict(batch=plan["key"],profile=plan["profile"],condition=plan["condition"],
                    rep=plan["rep"],participant=cl,action=e["id"],round=e["round"],ordinal=ordinal,scored=e["score"],
                    stream=stream,uid=uid,frame=fid,frame_ns=timestamp(req),response_frame=rid,response_ns=timestamp(rep),
                    syn_frame=syn["frame"],syn_ns=syn["ns"],close_frame=close["frame"],close_ns=close["ns"],close_mode=mode,
                    owner_ip=cap["endpoints"][0]["ip"],target_port=cap["server_port"],peer_ip=peer[0],peer_port=peer[1],
                    current_status=svc["status"],past_protected_read=prior_business,requested_page=e["page"],
                    close_timing=e["close_timing"],request_bytes=cli["request_bytes"],response_bytes=svc["response_bytes"],
                    request_segments=qshape,response_segments=rshape,request_ip_lengths=qip,response_ip_lengths=rip,
                    planned_start=e["at"],actual_start=(syn["ns"]-cap["capture"]["start_ns"])/NS,
                    closes_at=e["close_at"],actual_close=(close["ns"]-cap["capture"]["start_ns"])/NS,
                    planned_gap=gap_goal,actual_gap=pre_gap))
            prior_business=prior_business or got_business
    assert len(used)==len(streams)==len(plan["events"]) and num_events==len(replies)==sum(len(v) for v in server.values())
    assert sum(e["scored"] and e["ordinal"]==1 for e in evidence)==plan["n"]
    evidence.sort(key=lambda x:x["frame"])
    anchors={r["frame"] for r in evidence}
    histories=causal_prefix(pcap,fields,cap,anchors,hand,streams)
    for r in evidence:
        r.update(histories[r["frame"]])
        assert r["h"]==hs[r["frame"]][1] and r["clock"]==hs[r["frame"]][0]
    return evidence,fields,cap


def profile_tv(x,y):
    a,b=Counter(x),Counter(y)
    return .5*sum(abs(a[k]/len(x)-b[k]/len(y)) for k in a.keys()|b.keys())


def transport_comparison(a,b,limits,require_warm=False):
    a=[r for r in a if r["scored"]]
    b=[r for r in b if r["scored"]]
    results=[]
    def add(measure,planned,observed,ok):
        results.append(dict(measure=measure,registered=planned,measured=observed,pass_check=bool(ok)))
    def upper(measure,values,bound):
        x=float(np.percentile(values,95))
        add(measure,bound,x,x<=bound)
    for name,group in (("legitimate",a),("fixture",b)):
        first=[r for r in group if r["ordinal"]==1]
        upper(name+"_start_abs_err_p95_s",[abs(r["actual_start"]-r["planned_start"]) for r in first],limits["start_p95_s"])
        upper(name+"_close_abs_err_p95_s",[abs(r["actual_close"]-r["closes_at"]) for r in first],limits["start_p95_s"])
        upper(name+"_gap_abs_err_p95_s",[abs(r["actual_gap"]-r["planned_gap"]) for r in first if r["actual_gap"] is not None],limits["close_gap_p95_s"])
        add(name+"_prior_business_present_and_absent","both",sorted({r["past_protected_read"] for r in first}),
            len({r["past_protected_read"] for r in first})==2)
    def same(field,cap):
        v=profile_tv([r[field] for r in a],[r[field] for r in b])
        add(field+"_total_variation",cap,v,v<=cap)
    for field,cap in (("request_bytes","request_bytes_tv"),("response_bytes","response_bytes_tv"),
                      ("request_segments","request_segments_tv"),("response_segments","response_segments_tv"),
                      ("request_ip_lengths","request_segments_tv"),("response_ip_lengths","response_segments_tv"),
                      ("close_mode","close_mode_tv"),("h","h_tv"),("concurrent","concurrency_tv"),
                      ("live_connections","concurrency_tv"),("participant","concurrency_tv")):
        same(field,limits[cap])
    for field in ("response_ip_lengths","response_segments"):
        ok=[r[field] for r in a+b if r["current_status"]==200]
        fail=[r[field] for r in a+b if r["current_status"]==401]
        if ok and fail:
            v=profile_tv(ok,fail)
            add(field+"_accepted_vs_denied",limits["response_segments_tv"],v,v<=limits["response_segments_tv"])
    ma,mb=[float(np.median([r["actual_gap"] for r in grp if r["actual_gap"] is not None])) for grp in (a,b)]
    add("median_close_to_syn_gap_difference_s",limits["close_gap_pair_median_s"],abs(ma-mb),abs(ma-mb)<=limits["close_gap_pair_median_s"])
    for index,label in ((0,"1s_packets"),(1,"1s_bytes"),(4,"10s_packets"),(5,"10s_bytes")):
        med=[float(np.median([v["physical"][index] for v in g])) for g in (a,b)]
        frac=abs(med[0]-med[1])/max(1.,*med)
        bound=limits["packet_rate_relative_p50"] if "packets" in label else limits["byte_rate_relative_p50"]
        add(label+"_p50_relative_difference",bound,frac,frac<=bound)
    warm=[[r for r in group if r["span_ns"] is not None] for group in (a,b)]
    adequate=all(len(group)>=limits["warm_samples_min"] for group in warm)
    if require_warm:
        add("queries_in_five_handshake_overlap",limits["warm_samples_min"],[len(g) for g in warm],adequate)
    if adequate:
        t=[float(np.median([r["span_ns"]/NS for r in g])) for g in warm]
        add("T5_median_abs_difference_s",limits["span_median_gap_s"],abs(t[0]-t[1]),abs(t[0]-t[1])<=limits["span_median_gap_s"])
        # A joint bin has the same handshake count, same 2-second T5 band and same actual concurrency.
        cells=[[(r["h"],int(r["span_ns"]//(2*NS)),r["concurrent"]) for r in g] for g in warm]
        ov=1-profile_tv(*cells)
        add("joint_h_T5_concurrency_overlap",limits["hard_joint_overlap_min"],ov,ov>=limits["hard_joint_overlap_min"])
    return results

