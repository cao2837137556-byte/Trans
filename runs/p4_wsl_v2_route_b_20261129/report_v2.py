"""Lock operating points from the calibration batches and report paired held-out decisions."""
from collections import defaultdict
import csv
import json
from pathlib import Path

import numpy as np
from protocol_v2 import HERE,RUN,PROFILES,NS,THETA_H,SAFE_H,T5_MIN_NS,LIMITS,read,rows_to_csv,save,sha
from evaluate_v2 import evidence
from wire_evidence import transport_comparison

ARMS=("ms_source","ms_cal","tempo_fixed","tempo_cal")
WORKLOAD={"daily":"平稳日常","dense_retry":"合法密集重试","single_reconnect":"单客户端重连","multi_reconnect":"多客户端重连"}


def grouped(rows,field):
    by=defaultdict(list)
    for r in rows:
        by[r[field]].append(r)
    return by


def lock_calibration(folders,reference,seal):
    records=[]
    for folder in folders:
        rows=[r for r in evidence(folder) if r["scored"]]
        assert all(r["condition"]=="legitimate" for r in rows)
        for stream,unit in grouped(rows,"stream").items():
            records.append(dict(batch=rows[0]["batch"],stream=stream,ms=max(r["ms"] for r in unit),
                                tempo=max(r["tempo"] for r in unit)))
    assert len(records)==1000 and len({r["batch"] for r in records})==4
    cuts={k:sorted((r[k] for r in records),reverse=True)[4] for k in ("ms","tempo")}
    cuts["tempo"]=max(THETA_H,cuts["tempo"])
    false_counts={k:sum(r[k]>v for r in records) for k,v in cuts.items()}
    assert all(n<=4 for n in false_counts.values())
    rows_to_csv(RUN/"CALIBRATION_CONNECTIONS.csv",records)
    doc=dict(status="SEALED",sha256_protocol=sha(RUN/"PROTOCOL.json"),implementation=seal,
        bank=reference,batches={f.parent.name:sha(f/"SCORE_cal.json") for f in folders},connections=len(records),
        operator=">",rank=5,source_cut=read(folders[0]/"SCORE_cal.json")["source_cut"],ms_cal=cuts["ms"],
        tempo_fixed=THETA_H,tempo_cal=cuts["tempo"],safe_h=SAFE_H,safe_span_ns=T5_MIN_NS,
        calibration_alarms=false_counts,calibration_connection_table=sha(RUN/"CALIBRATION_CONNECTIONS.csv"))
    path=RUN/"THRESHOLD_SEAL.json"
    if path.exists():
        assert read(path)==doc,"CALIBRATION_SEAL_CONFLICT"
    else:
        save(path,doc)
    return doc


def describe(wires,folder):
    out=[]
    for key,rr in grouped(wires,"batch").items():
        for field in ("h","span_ns","concurrent","live_connections","actual_gap","request_bytes","response_bytes","pps1","bps1","pps10","bps10"):
            if field in ("pps1","bps1","pps10","bps10"):
                col={"pps1":0,"bps1":1,"pps10":4,"bps10":5}[field]
                vs=[r["physical"][col] for r in rr]
            else:
                vs=[r[field] for r in rr if r[field] is not None]
            vals=[round(float(v),6) for v in np.percentile(vs,[5,25,50,75,95])] if vs else [""]*5
            out.append(dict(batch=key,field=field,eligible=len(vs),P05=vals[0],P25=vals[1],P50=vals[2],P75=vals[3],P95=vals[4]))
    rows_to_csv(folder/"WIRE_DISTRIBUTIONS.csv",out)


def summarize(folders,seal):
    result=RUN/"results"
    result.mkdir(exist_ok=True)
    decisions,all_posts,checks,firsts=[],[],[],[]
    sources={}
    prespecified={}
    for folder in folders:
        roster=evidence(folder)
        plan=read(folder/"PLAN.json")
        sources[plan["key"]]=sha(folder/"SCORE_test.json")
        prespecified[(plan["profile"],plan["rep"],plan["condition"])]=roster
        eligible=[r for r in roster if r["scored"]]
        all_posts+=eligible
        for r in eligible:
            r["ms_cal"]=r["ms"]>seal["ms_cal"]
            r["tempo_cal"]=r["tempo"]>seal["tempo_cal"]
        for stream,posts in grouped(eligible,"stream").items():
            first=posts[0]
            d={k:first[k] for k in ("batch","profile","condition","rep","participant","stream","action","syn_frame","syn_ns")}
            d["n_posts"]=len(posts)
            d["positive_posts_agent"]=sum(not r["current_status"]==200 for r in posts)
            for arm in ARMS:
                alert=next((r for r in posts if r[arm]),None)
                d[arm]=int(alert is not None)
                d[arm+"_first_post"]=alert["ordinal"] if alert else ""
                d[arm+"_first_frame"]=alert["frame"] if alert else ""
                d[arm+"_first_ms"]=(alert["frame_ns"]-first["syn_ns"])/1e6 if alert else ""
            decisions.append(d)
        for arm in ARMS:
            first=next((r for r in eligible if r[arm]),None)
            firsts.append(dict(batch=plan["key"],method=arm,first_connection=first["action"] if first else "",
                first_post=first["ordinal"] if first else "",first_frame=first["frame"] if first else "",
                eligible_POST_position=eligible.index(first)+1 if first else "",seconds_since_batch=first["from_start_s"] if first else ""))
    assert len(decisions)==5600 and len(sources)==24
    for profile in PROFILES:
        for rep in (1,2,3):
            a,b=(prespecified[profile,rep,side] for side in ("legitimate","fixture"))
            ch=transport_comparison(a,b,LIMITS,profile=="dense_retry")
            checks.extend(dict(profile=profile,rep=rep,**r) for r in ch)
    rows_to_csv(result/"BALANCE_BY_BATCH.csv",checks)
    rows_to_csv(result/"CONNECTION_DECISIONS.csv",decisions)
    rows_to_csv(result/"FIRST_ALARM.csv",firsts)
    describe(all_posts,result)
    summary=[]
    for profile in PROFILES:
        for side in ("legitimate","fixture"):
            grp=[r for r in decisions if r["profile"]==profile and r["condition"]==side]
            for rep in (0,1,2,3):
                rows=[r for r in grp if rep==0 or r["rep"]==rep]
                item=dict(profile=profile,condition=side,rep=rep,connections=len(rows),posts=sum(r["n_posts"] for r in rows))
                for arm in ARMS:
                    item[arm]=sum(r[arm] for r in rows)
                    item[arm+"_pct"]=round(100*item[arm]/len(rows),4)
                for lft,rgt,label in (("ms_cal","tempo_fixed","published"),("ms_cal","tempo_cal","v2_local"),("ms_source","tempo_fixed","transfer")):
                    for v,w,tag in ((1,0,"ms_only"),(0,1,"tempo_only"),(0,0,"neither"),(1,1,"both")):
                        item[label+"_"+tag]=sum(r[lft]==v and r[rgt]==w for r in rows)
                summary.append(item)
    rows_to_csv(result/"SUMMARY.csv",summary)
    rows_to_csv(result/"POST_DECISIONS.csv",[{k:r[k] for k in ("batch","profile","condition","rep","stream","uid","frame","ordinal","h","span_ns","concurrent","ms","tempo",*ARMS)} for r in all_posts])
    texts=["# WSL v2 同服务受控验证","",
           f"独立正常校准 1,000 条连接。CCNR-MS 集成源阈值 {seal['source_cut']:.6f}，本地阈值 {seal['ms_cal']:.6f}。计数＋节奏的原计数阈值为 {THETA_H}，沿用正常节奏例外，同一份正常资料校准后为 {seal['tempo_cal']}。判警均取严格大于，连接内任一合格 POST 报警即计一次。", "",
           "|配平工况|正常／异常连接|MS 正常误报／异常检出|节奏基线 正常误报／异常检出|同批判读|",
           "|---|---:|---:|---:|---|"]
    verdict=[]
    for profile in PROFILES:
        n,a=[next(r for r in summary if r["profile"]==profile and r["rep"]==0 and r["condition"]==s) for s in ("legitimate","fixture")]
        fp,tp=n["ms_cal"]-n["tempo_cal"],a["ms_cal"]-a["tempo_cal"]
        bad=[r for r in checks if r["profile"]==profile and not r["pass_check"]]
        ran=[r for r in checks if r["profile"]==profile and r["measure"]=="joint_h_T5_concurrency_overlap"]
        if bad:
            finding="实测配平未全部达标，差值只作描述"
        elif tp>0 and fp<=0 or fp<0 and tp>=0:
            finding="多尺度有增益"
        elif tp<=0 and fp>=0:
            finding="未观察到多尺度额外收益"
        else:
            finding="误报与检出存在取舍"
        verdict.append(dict(profile=profile,interpretation=finding,additional_false=fp,additional_detected=tp,
            balance_failures=len(bad),T5_overlap_batches=len(ran)))
        texts.append(f"|{WORKLOAD[profile]}|{n['connections']}／{a['connections']}|{n['ms_cal']}／{a['ms_cal']}|{n['tempo_cal']}／{a['tempo_cal']}|{finding}，检出 {tp:+d}，误报 {fp:+d}|")
    texts+=["","表中比较两种方法用同一份 v2 正常数据校准后的工作点。SUMMARY.csv 另列源阈值和 11 月 28 日固定节奏规则。三批各自结果、同连接分歧和首次报警位置分别保存在 SUMMARY.csv、CONNECTION_DECISIONS.csv 和 FIRST_ALARM.csv。",
            "","认证拒绝由隔离服务的一次性测试凭据和事前登记清单产生。合法输错及受控异常都可收到 401。上述检出指对本实验指定异常序列的检出。配平审计保留了所有批次。"]
    (result/"RESULTS_FOR_PAPER.md").write_bytes(("\n".join(texts)+"\n").encode("utf8"))
    return dict(status="PASS",connections=len(decisions),post_queries=len(all_posts),batches=sources,threshold=sha(RUN/"THRESHOLD_SEAL.json"),
                formal_balance_all_pass=all(r["pass_check"] for r in checks),verdict=verdict)

