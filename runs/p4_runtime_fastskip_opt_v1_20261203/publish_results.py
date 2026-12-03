"""Assemble the two requested deliverables only from verified, row-level run outputs."""
from collections import defaultdict
import csv
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parent
RUNS=ROOT.parent
PRIOR=RUNS.parents[2]/"data_external/login_pilot/reconnect_stress_20261126_000811"
ORIG=PRIOR/"performance_repair_20261126_030117"
C_NAMES=("C_CPU_B0_b1","C_CPU_B2_b1","C_CPU_B2_b16","C_GPU_B2_b1","C_GPU_B2_b16")
C_TITLE=("CPU 单查询 · 原三分支","CPU 单查询 · B2","CPU 微批 16 · B2","GPU 单查询 · B2","GPU 微批 16 · B2")
SHORT={"CIC_DEV.normal.q":"CIC 建档后正常","CIC_DEV.flood.q":"CIC 泛洪","UNSW_DEV.normal.q":"UNSW 建档后正常",
       "UNSW_DEV.flood.q":"UNSW 纯 SYN 泛洪","EDGE.normal.q":"Edge 正常","EDGE.HTTP.q":"Edge HTTP 泛洪",
       "EDGE.UDP.q":"Edge UDP 泛洪","EDGE.password.POST":"Edge 密码登录 POST","DAD.normal.mon":"DAD 周一建档后",
       "DAD.normal.sun":"DAD 周日正常","DAD.normal.all":"DAD 正常合计"}
FOR_COMPARE=("source","local")


def read(p):
    return json.loads(Path(p).read_bytes())


def write_bytes(path,data):
    tmp=path.with_name(path.name+f".{os.getpid()}.tmp");tmp.write_bytes(data);os.replace(tmp,path)


def sha(p):
    h=hashlib.sha256()
    with Path(p).open("rb") as f:
        for b in iter(lambda:f.read(1<<20),b""):h.update(b)
    return h.hexdigest()


def small(v):
    if v==0:return "0"
    return f"{v:.3g}"


def decision_errors(c):
    return sum(c["decision_differences"][t]["any_seed_or_ensemble"] for t in FOR_COMPARE)


def read_ton():
    out={}
    file=ROOT/"TON_AUDIT.json"
    if not file.exists():return out
    data=read(file)
    assert data["status"]=="PASS" and data["uid_order"]=="a301aa4d6611929c3161494a316d010f941230463adb1d206ad7f4302a5aefcc"
    assert data["source_sha256"]==["66c510716c502afaeba0cb7a9d89f89d5bfb18acc46e4f45edb0b8a0b9bdcd52","f472077fd4b6516e795f65bbae23860033a88be72dab6f02f1d5f81d75b584b7"]
    with (RUNS/"p4_ccnr_relative_handshake_v1_20261121/received/PAIRED.csv").open(encoding="utf8") as f:
        prior={r["group"]:r for r in csv.DictReader(f) if r["arm"]=="v12_H60" and r["seed"]=="ensemble"}
    for host in ("152","190","195"):
        for name,suffix in (("normal","normal"),("attack.payload","payload"),("attack.all","password")):
            label=f"ToN.{host}.{name}";r=data["cells"][label]
            oracle=prior[f"TON.{host}.{suffix}.q"]
            assert [r["n"],r["raw_alarms"],r["full_alarms"]]==[int(oracle[k]) for k in ("total","raw","alarm")]
            assert r["disagreements"]==0 and r["band"]+r["low"]+r["high"]==r["n"]
            out[label]=dict(**r,bank="ToN two-hour normal per logical target")
            SHORT[label]=f"ToN {host if host!='195' else 'Win10'} "+{"normal":"全部正常","attack.payload":"旁路外带数据攻击","attack.all":"攻击全包（补充）"}[name]
    return out


def waits():
    import numpy as np
    root=PRIOR/"evidence";accepted=read(root/"ACCEPTANCE.json");dur=[];hold=[]
    for item in accepted["batches"][:4]:
        attempt=(root/item["path"]).parent;pin=read(attempt/"BATCH_ACCEPTANCE.json")
        rows=attempt/"holdout/ALIGNMENT.jsonl"
        assert sha(rows)==pin["files"]["holdout/ALIGNMENT.jsonl"]["sha256"]
        d={r["capture_uid"]:r["frame_ns"] for r in (json.loads(s) for s in rows.read_text("utf8").splitlines()) if r["aligned"]}
        ids=read(attempt/"QUALIFIED_ROSTER.json")["uid"][:32]
        for start in (0,16):
            ns=[d[uid] for uid in ids[start:start+16]]
            assert ns==sorted(ns)
            dur.append((ns[-1]-ns[0])/1e9);hold.extend((ns[-1]-v)/1e9 for v in ns)
    return dict(full_batch_arrival_spans_s=dur,span_p50_s=float(np.median(dur)),span_p95_s=float(np.quantile(dur,.95)),
                per_query_batch_formation_wait_p50_s=float(np.median(hold)),per_query_batch_formation_wait_p95_s=float(np.quantile(hold,.95)))


def build():
    import numpy as np
    local=read(ROOT/"a_local.json")
    b={k:read(ROOT/(k+".json")) for k in ("B0","B1","B2")}
    c={k:read(ROOT/(k+".json")) for k in C_NAMES if (ROOT/(k+".json")).is_file()}
    assert set(C_NAMES[:3])<=c.keys()
    assert all(v["unique_timed"]==128 and v["timing"]["queries"]==384 for v in b.values())
    assert all(v["timing"]["queries"]==128 for v in c.values())
    assert len({v["pid"] for v in list(b.values())+list(c.values())})==len(b)+len(c)
    assert len({v["uniform_order_sha"] for v in b.values()}|{v["uid_order"] for v in c.values()})==1
    cap=local["upper"];tau=local["cut"]
    a=local["cells"];ton=read_ton();a.update(ton)
    alternate=read(ROOT/"TON_AUDIT.json").get("basebank") if ton else None
    if alternate and alternate["status"]=="PASS":
        for g,other in alternate["cells"].items():
            assert all(other[k]==a[g][k] for k in ("n","raw_alarms","low","high","band"))
            assert other["disagreements"]==0
    for r in a.values():
        assert r["n"]==r["low"]+r["high"]+r["band"] and r["full_alarms"]==r["fast_alarms"] and r["disagreements"]==0
        r["b2_p50_x_trigger_ms"]=b["B2"]["timing"]["p50_ms"]*r["trigger_rate"]
    original=read(ORIG/"ACCEPTANCE.json");oldm=read(ORIG/"MATCH.json");oldc=read(ORIG/"FULL.json")
    hardware=original["hardware"]
    current_hw=read(ROOT/"host.json")
    assert current_hw["cpu"]==hardware["cpu"] and current_hw["ram_bytes"]==hardware["ram"]
    import psutil
    assert psutil.cpu_count(logical=True)==hardware["logical"] and psutil.cpu_count(logical=False)==hardware["cores"]
    assert psutil.virtual_memory().total==hardware["ram"]
    gpu=subprocess.run(["nvidia-smi","--query-gpu=name,driver_version,memory.total","--format=csv,noheader"],capture_output=True,text=True).stdout.strip()
    setup=read(ROOT/"gpu_setup.json")
    baseline=RUNS/"reference_evidence_round1_v1_20261112/received/results/C1_SEAL.json"
    compressed=read(baseline)
    mismatches=[]
    for label,v in [*b.items(),*c.items()]:
        for k,compare in v.items():
            if isinstance(compare,dict) and "differences" in compare:
                mismatches.extend(dict(path=label,comparison=k,**row) for row in compare["differences"])
        if v.get("original18"):
            for k,cmp in v["original18"].items():
                if isinstance(cmp,dict) and "differences" in cmp:
                    mismatches.extend(dict(path=label,comparison="original18."+k,**row) for row in cmp["differences"])
    for row in mismatches:
        t=row["threshold"]
        row["baseline_margin"]=row["baseline"]-t
        row["candidate_margin"]=row["candidate"]-t
        row["delta"]=row["candidate"]-row["baseline"]
        row["transition"]="alert added" if row["candidate"]>t else "alert withdrawn"
    cols=("path","comparison","uid","head","threshold_type","threshold","candidate","baseline","baseline_margin","candidate_margin","delta","transition")
    with (ROOT/"decision_differences.csv").open("w",encoding="utf8",newline="") as f:
        w=csv.DictWriter(f,cols,lineterminator="\n");w.writeheader();w.writerows(mismatches)
    if (ROOT/"gpu_probe.json").exists():
        probe=read(ROOT/"gpu_probe.json")
    else:probe=None
    missing=[]
    if not ton:missing.append("ToN: exact per-query score/decision archives on HPC required")
    if not all(k in c for k in C_NAMES):missing.append("CUDA timing: "+read(ROOT/"benchmark_status.json")["phase"])
    verdict="COMPLETE" if not missing else "PARTIAL"
    arrival=waits()
    disk={k:dict(ref_matrix_mib=b[k]["bank_z_q_c_bytes"]/2**20,peak_rss_mib=b[k]["rss_peak_mib"],
                 b0_peak_minus_this_mib=b["B0"]["rss_peak_mib"]-b[k]["rss_peak_mib"],
                 b1_peak_minus_this_mib=b["B1"]["rss_peak_mib"]-b[k]["rss_peak_mib"],
                 speedup_p50_vs_B0=b["B0"]["timing"]["p50_ms"]/b[k]["timing"]["p50_ms"],
                 speedup_qps_vs_B0=b[k]["timing"]["qps"]/b["B0"]["timing"]["qps"]) for k in b}
    ton_denominators={}
    with (RUNS/"p4_ccnr_relative_handshake_v1_20261121/received/PAIRED.csv").open(encoding="utf8",newline="") as f:
        for rec in csv.DictReader(f):
            if rec["group"].startswith("TON.") and rec["group"].endswith(".q") and rec["arm"]=="v12_H60" and rec["seed"]=="ensemble":
                ton_denominators[rec["group"]]=int(rec["total"])
    metric=dict(status=verdict,pending=missing,generated_utc=datetime.now(timezone.utc).isoformat(),
        environment=dict(hardware=current_hw,original_hardware=hardware,os=platform.platform(),python=sys.version,numpy=np.__version__,gpu=gpu or None,
                         torch_cuda_setup=setup,gpu_probe=probe,temporary_cuda_cleanup=read(ROOT/"cuda_runtime_receipt.json") if (ROOT/"cuda_runtime_receipt.json").is_file() else None,
                         thread_configuration="OpenBLAS 4; PyTorch intra-op 4 / inter-op 14",
                         process_policy="One timing process at a time; CUDA setup transfer suspended during formal CPU timings.",
                         rss="Windows peak working set since child process startup. Includes runtime, loading and warmup; process_info captured before returning results."),
        inputs=dict(reference=original["pinned_inputs"],reference_and_cohort=read(ORIG/"PINNED_INPUTS.json"),
                    hardware_and_prior_performance=original,original_table12_performance=dict(B=oldm,C=oldc)),
        A=dict(cut=tau,max_deduction=cap,groups=a,inputs=local["inputs"],basebank_supplement=alternate,expected_ton_query_denominators=ton_denominators,
               ton_pins=read(ROOT/"TON_AUDIT.json")["source_sha256"] if ton else None,
               decision="M=RAW-tau; M<=0 normal, M>cap alarm, 0<M<=cap threshold the full matched MS score. Strict source score > cut.",
               trigger_rate="margin-only fraction; counts remaining after SYN abstention provided separately; component availability can restrict actual distance evaluations.",
               work_estimate="B2 pooled matching P50 on 4096 TCP rows times the group's margin-only trigger fraction. This is a standardized projection, not measured mean end-to-end latency.",
               scores="No continuous score is returned for skipped rows. max_raw_proxy_error measures the separate RAW-as-score convention."),
        B=dict(results=b,comparisons=disk,timing="Resident pre-encoded query and bank, timer starts immediately before matching and ends on support and component-count return. B0 native match repeats bank normalization and 3 arms; B1/B2 cached integer-sorted contiguous raw matrices, normalize admitted rows and compute distances inside each query. No margin/score skip. Three passes over identical 128 unique queries, 384 calls per worker.",
               optional_B3=dict(status="NOT_TIMED",seal_sha256=sha(baseline),archive_rows=compressed["rows"],
                       reason="No directly loadable local h60-aligned C1 representative bank or sealed 4096-row C1 control; archived original C1 was a different UNSW bank and could change alerts.")),
        C=dict(results=c,timing="From advancing the packet iterator, before reading the first required frame, through causal state, descriptor, tokenization, collation, physical E3 forward, three 790-D heads, matching and both thresholds. Offline tshark fields/anchor selection and model loading excluded. B2 single-branch integer prefilter only; score skip disabled. batch=16 operates on 16 consecutive distinct UIDs; reported per-query P50/P95 are batch service time divided by 16, with arrival waiting excluded.",
               GPU_boundary="Pinned E3 CUDA forward with its host-return embedding, 790 input normalization on host, CUDA MLP and CUDA B2 distances and component reduction. Copies, output transfer and synchronization included. TF32 off.",
               arrival_observation=arrival),
        decision_differences=dict(records=len(mismatches),file="decision_differences.csv"))
    write_bytes(ROOT/"metrics.json",(json.dumps(metric,ensure_ascii=False,indent=2,allow_nan=False)+"\n").encode())
    paper(metric)
    dynamic={"ton_status.json","benchmark_status.json","gpu_setup.json","verification.json","backup_status.json"}
    names=[p for p in ROOT.iterdir() if p.is_file() and p.suffix in (".py",".md",".csv",".json") and p.name not in dynamic]
    lines=[f"{sha(p)}  {p.name}\n" for p in sorted(names)]
    for name in ("B_inputs.npz","B_warm.npz","B0_reference.npz","C_reference.npz"):
        p=ROOT/"working"/name
        if p.is_file():lines.append(f"{sha(p)}  working/{name}\n")
    write_bytes(ROOT/"SHA256SUMS","".join(lines).encode("utf8"))
    print(verdict,"delivery files",len(lines),flush=True)
    return verdict

def paper(m):
    b=m["B"]["results"];c=m["C"]["results"];a=m["A"]["groups"];g=m["environment"]["hardware"];comp=m["B"]["comparisons"]
    legacy=m["inputs"]["original_table12_performance"]
    baseline=b["B0"]["timing"]
    speed=comp["B2"]["speedup_p50_vs_B0"]
    d0=b["B0"]["rss_peak_mib"];d1=b["B1"]["rss_peak_mib"];d2=b["B2"]["rss_peak_mib"]
    lines=["# 推理加速与双边窄带跳过实测", "",
           f"在同一台 {g['cpu']} 上，以冻结的 4,096 条 TCP 参考、393 个组件、128 条真实 HTTP 登录 POST 为基准，B2 把仅匹配 P50 从 {baseline['p50_ms']:.2f} ms 降至 {b['B2']['timing']['p50_ms']:.2f} ms，达到 {speed:.2f} 倍加速。B2 相对同批 B0 的集成分数最大绝对差为 {small(b['B2']['vs_serial64']['max_abs_ensemble'])}。", ""]
    if m["pending"]:
        items=[]
        if "ToN.152.normal" not in a:items.append("ToN 逐条缓存回执")
        if not all(key in c for key in C_NAMES):items.append("CUDA 实测")
        lines+=["**尚待补齐**　"+"、".join(items)+"。",""]
    lines+=["## 可用于表 12 的同机实测","",
            "### 参考匹配","",
            "|路径|P50（ms）|P95（ms）|查询/秒|P50 加速倍数|峰值 RSS（MiB）|集成最大分差¹|三头及集成最大分差¹|源 / 本地判决有差异的查询¹|",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for name in ("B0","B1","B2"):
        x=b[name];t=x["timing"];cc=x["vs_serial64"];diff=cc["decision_differences"]
        label={"B0":"B0 · 原 float64 三分支","B1":"B1 · MS 单支＋整数预筛","B2":"B2 · B1 的 float32 距离"}[name]
        lines.append(f"|{label}|{t['p50_ms']:.2f}|{t['p95_ms']:.2f}|{t['qps']:.3f}|{comp[name]['speedup_p50_vs_B0']:.2f}×|{x['rss_peak_mib']:.1f}|{small(cc['max_abs_ensemble'])}|{small(cc['max_abs_all_heads'])}|{diff['source']['any_seed_or_ensemble']} / {diff['local']['any_seed_or_ensemble']}|")
    lines+=["", "¹ 同一 UID 与同次运行 B0 的冻结 MS 输出配对。每个实现独占一个 CPU 子进程，OpenBLAS 为 4 线程。扩展计时先用其他批次 16 条预热，再对相同的 128 条各做三遍，共 384 次。B0 在每条查询内计算参考归一化、3D、角色及 MS 支持度。B1/B2 在计时外按参考握手数整理连续矩阵，计时从输入就绪至返回 MS 支持度与相容组件数，含带内参考的逐查询归一化和距离计算。三路均未启用分数跳过。", "",
           f"B2 的峰值 RSS 相对 B0 减少 {d0-d2:.1f} MiB（{(d0-d2)/d0:.1%}），相对 B1 减少 {d1-d2:.1f} MiB（{(d1-d2)/d1:.1%}）。B1 的连续 z/q/c 矩阵为 {comp['B1']['ref_matrix_mib']:.2f} MiB，B2 为 {comp['B2']['ref_matrix_mib']:.2f} MiB。峰值 RSS 按原口径取 Windows 子进程自启动以来的峰值工作集，包括库加载、准备和预热。", "",
           "### 全链路与真实微批","",
           "|设备与实现|逻辑 / 物理行|均摊 P50（ms）|均摊 P95（ms）|整批 P50（ms）|查询/秒|峰值 RSS（MiB）|CUDA 峰值已分配 / 已预留（MiB）|集成 / 全部头最大分差¹|源 / 本地差异查询¹|",
           "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for key,title in zip(C_NAMES,C_TITLE):
        if key not in c:continue
        x=c[key];t=x["timing"];cc=x["vs_serial64"];diff=cc["decision_differences"]
        mem=f"{x['peak_cuda_allocated_mib']:.1f} / {x['peak_cuda_reserved_mib']:.1f}" if "cuda_device" in x else "—"
        lines.append(f"|{title}|{t['logical_batch']} / 16|{t['p50_ms']:.2f}|{t['p95_ms']:.2f}|{t['batch_p50_ms']:.2f}|{t['qps']:.3f}|{x['rss_peak_mib']:.1f}|{mem}|{small(cc['max_abs_ensemble'])} / {small(cc['max_abs_all_heads'])}|{diff['source']['any_seed_or_ensemble']} / {diff['local']['any_seed_or_ensemble']}|")
    lines+=["","¹ 比较基线为同一批 128 条查询的 CPU 原始 float64 匹配与串行全链路。分差指最终 MS 分数。相对历史封存源分数的核对、各单头最大差和原 18 条子集回执均见 metrics.json。",
            "", "全链路从按顺序读取下一段 PCAP、推进因果状态开始，到对应 POST 的冻结 netFound 编码、三个 790 维检测头打分、匹配及阈值判决可读为止。离线字段提取、查询定位、模型加载与静态库准备在计时之外。单查询接口将同一条已标记、含掩码的输入复制为 16 行，取首行结果。真实微批的每个物理行均对应不同 UID，128 条查询组成 8 批。CPU 使用 PyTorch intra-op 4 / inter-op 14。", ""]
    if "C_GPU_B2_b16" in c:
        lines += [f"GPU 为 {c['C_GPU_B2_b16']['cuda_device']}。CPU 沿用 PyTorch {c['C_CPU_B0_b1']['torch_version']}，CUDA 使用隔离的 {c['C_GPU_B2_b16']['torch_version']}。编码、MLP、B2 距离及组件归约均在 CUDA 上执行；计入冻结编码接口的主机回传、后续传输与判决同步。显存取 PyTorch 子进程 CUDA 分配器的峰值。",""]
    for dev in ("CPU","GPU"):
        k1=f"C_{dev}_B2_b1";k16=f"C_{dev}_B2_b16"
        if k1 in c and k16 in c:
            gain=c[k16]["timing"]["qps"]/c[k1]["timing"]["qps"]
            cc=c[k16]["vs_logical1_same_device"]
            lines.append(f"- {dev} 同用 B2 时，真实 16 行相对逻辑单查询的吞吐为 {gain:.2f} 倍；两者集成分数最大绝对差 {small(cc['max_abs_ensemble'])}，源 / 本地任一头判决差异 {cc['decision_differences']['source']['any_seed_or_ensemble']} / {cc['decision_differences']['local']['any_seed_or_ensemble']} 条。")
    orig_rows=(("匹配 B0",legacy["B"],b["B0"]),("全链路 CPU 原版",legacy["C"],c["C_CPU_B0_b1"]))
    lines+=["","### 原 18 条子集复现","",
            "|路径|历史 P50 / P95（ms）|本轮 P50 / P95（ms）|历史 / 本轮查询每秒|历史 / 本轮峰值 RSS（MiB）|相对封存集成最大分差|源 / 本地差异查询|",
            "|---|---:|---:|---:|---:|---:|---:|"]
    for name,old,new in orig_rows:
        fixed=new["original18"];t=fixed["timing"];cc=fixed.get("vs_archive") or fixed["versus_archive"];dd=cc["decision_differences"]
        lines.append(f"|{name}|{old['p50_ms']:.2f} / {old['p95_ms']:.2f}|{t['p50_ms']:.2f} / {t['p95_ms']:.2f}|{old['per_second']:.3f} / {t['qps']:.3f}|{old['peak_rss_mib']:.1f} / {fixed['rss_peak_mib_at_end']:.1f}|{small(cc['max_abs_ensemble'])}|{dd['source']['any_seed_or_ensemble']} / {dd['local']['any_seed_or_ensemble']}|")
    for name in ("B1","B2"):
        fixed=b[name]["original18"];t=fixed["timing"];cc=fixed["vs_archive"];dd=cc["decision_differences"]
        lines.append(f"|匹配 {name}|—|{t['p50_ms']:.2f} / {t['p95_ms']:.2f}|— / {t['qps']:.3f}|— / {fixed['rss_peak_mib_at_end']:.1f}|{small(cc['max_abs_ensemble'])}|{dd['source']['any_seed_or_ensemble']} / {dd['local']['any_seed_or_ensemble']}|")
    lines+=["","原 18 条取首批原锚点中的第 4–21 条，前三条只作预热。扩展口径扩大到 128 个不同 UID。不同进程的峰值工作集会随库布局、加载顺序和扩展样本的驻留略有变化。", "",
           "## 可用于第 6 节的双边跳过率","",
           f"集成采用源阈值 τ={tau_value(m):.13f}、扣分上界 L={m['A']['max_deduction']:.15g}。令 M=RAW−τ。三列依次为 M≤0、M>L 和 0<M≤L，最后一档含 M=L。每个评价组直接对查询计数，每条 Edge 登录连接恰有一个 POST。ToN 主行取旁路外且带数据的攻击帧，按实际调用单位统计查询，并另列全部攻击关联入站帧。", "",
           "|测试床与流量|查询数|直接判正常|直接保警|窄带触发数（trigger_rate）|去 SYN 弃权后窄带数|判决差异|P50(B2) × 触发率（ms/查询）|",
           "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for key in SHORT:
        if key not in a:continue
        x=a[key];band=x["band_after_SYN_abstention"]
        def frac(count):return f"{count:,}（{count/x['n']:.2%}）"
        lines.append(f"|{SHORT[key]}|{x['n']:,}|{frac(x['low'])}|{frac(x['high'])}|{frac(x['band'])}|{band if band is not None else '—'}|{x['disagreements']}|{x['b2_p50_x_trigger_ms']:.4f}|")
    if not any(key.startswith("ToN.") for key in a):
        den=m["A"]["expected_ton_query_denominators"]
        lines+=["","ToN 三台逻辑主机的逐行分数与判决回执待回传。验收台账中各组查询分母如下。","",
                "|主机|正常入站|旁路外带数据攻击|全部攻击入站|窄带率 / 判决分歧|","|---|---:|---:|---:|---|"]
        for host in ("152","190","195"):
            counts=[den[f"TON.{host}.{name}.q"] for name in ("normal","payload","password")]
            lines.append(f"|.{host}|{counts[0]:,}|{counts[1]:,}|{counts[2]:,}|待逐条验收|")
    alt=m["A"].get("basebank_supplement")
    if alt and alt["status"]=="PASS":
        count=sum(x["n"] for x in alt["cells"].values())
        lines+=["",f"另对 P4_MAIN 开发对照库的 {count:,} 条 CIC、UNSW、Edge 正常及泛洪查询逐行复核：三档计数与对应统一主库相同，开启分数跳过后的二值分歧均为 0。两库各自的完整匹配告警数见 metrics.json。"]
    ua=a["UNSW_DEV.flood.q"];http=a["EDGE.HTTP.q"]
    lines+=["",f"UNSW 纯 SYN 组按分数落入窄带的有 {ua['band']:,} 条，执行 SYN 弃权后需匹配 0 条。Edge HTTP 的相应计数为 {http['band']:,} 与 {http['band_after_SYN_abstention']:,}。其他参考准入规则还可进一步减少几何检索。表中折算统一使用本次 4,096 条 TCP 参考、B2 的 {b['B2']['timing']['p50_ms']:.2f} ms；各设备实际库容量、协议及命中分布不同，折算只表示给定成本模型中的均摊匹配开销。", "",
            f"快速路径只返回二值告警。若把被跳过查询的 RAW 直接当作修正后连续分数，已核各组最大绝对差为 {max(x['max_raw_proxy_error'] for x in a.values()):.6f}；窄带查询使用原匹配分数，连续分数差为 0。需要完整分数排序的任务仍须计算相应的修正量。", "",
            "### 部署解释与适用范围","",
            f"- 扩展样本中 B2 每条查询平均让 {b['B2']['candidate_rows_mean']:.1f}/4,096 个参考行进入连续距离计算。B0 到 B1 的差同时包含取消两条诊断分支、整型预筛和按握手数连续存储的效果；B1 到 B2 隔离了矩阵与距离精度的变化。",
            f"- 这里的微批 P50/P95 是批服务时间除以 16。按原 PCAP 到达时刻，8 个实测批次从首条到第 16 条的跨度中位数为 {m['C']['arrival_observation']['span_p50_s']:.2f} 秒，P95 为 {m['C']['arrival_observation']['span_p95_s']:.2f} 秒。实际在线延迟还取决于何时发出未填满的批次。",
            "- 可选 B3 只查到 UNSW 43,672 行压缩库封存规模、选择和结果回执，本机未找到可直接加载并与握手数对齐的代表矩阵。表 12 的 4,096 行是另一测试床，未据存储压缩率推算加速。",""]
    if m["decision_differences"]["records"]:
        lines+=["判决差异逐 UID、种子、工作点和阈值写入 decision_differences.csv；按对应比较条目解释近阈值翻转。",""]
    write_bytes(ROOT/"RESULTS_FOR_PAPER.md",("\n".join(lines)+"\n").encode("utf8"))


def tau_value(m):
    return m["A"]["cut"]


if __name__=="__main__":
    build()


