"""Serial, single-query matching benchmark. All variants use identical pre-encoded rows."""
import argparse
from time import perf_counter_ns
from bench_common import HERE,WORK,ORIGINAL,original,cohort,np,npz,read,write,quant,process_info,stats_diff
from fast_match import Bank


def run(mode,pilot=False):
    pins,selected,ref_path=cohort()
    ref=npz(ref_path)
    assert len(ref["uid"])==4096 and len(set(ref["component"]))==393
    assert np.all(ref["h"]>=0)
    frozen=npz(ORIGINAL/"QUERY_FIXTURE.npz")
    old=selected[0][2]
    assert np.array_equal(old["uid"][:21],frozen["uid"])
    with original.scoring_runtime(WORK) as (cfg,assets):
        from frozen_score import FROZEN
        norm=original.calibration(assets)
        geo=read(FROZEN/"GEOMETRY.json")
        ref_size=ref["z"].nbytes+ref["q"].nbytes+ref["physical"].nbytes
        prep_t=perf_counter_ns()
        opt=None
        if mode!="B0":
            opt=Bank(ref,norm,geo,np.float64 if mode=="B1" else np.float32)
            opt.verify_band(np.arange(0,3*(int(ref["h"].max())+1)+4))
            del ref
        prep_ms=(perf_counter_ns()-prep_t)/1e6
        def sequence(fixture,indices):
            durations=[];sup=[];counts=[];kept=[]
            for i in indices:
                one={k:fixture[k][i:i+1] for k in ("z","q","physical","h","role","port")}
                if opt is None:
                    t=perf_counter_ns()
                    s,_,c=original.match(one,ref,cfg,norm)
                    dt=perf_counter_ns()-t
                    support,matched=s[-1,0],c[-1,0]
                    allowed=4096
                else:
                    inputs=(one["z"][0],one["q"][0],one["physical"][0],int(one["h"][0]))
                    t=perf_counter_ns()
                    support,matched,allowed=opt.match(*inputs)
                    dt=perf_counter_ns()-t
                durations.append(dt);sup.append(support);counts.append(matched);kept.append(allowed)
            return durations,np.asarray(sup),np.asarray(counts),np.asarray(kept)
        def adjusted(raw,s):
            return original.adjusted(raw,s,np.zeros(len(s),bool),cfg["method"])
        source=np.array(cfg["method"]["cuts"]);local=old["local_cuts"][-1]
        durations,s,c,k=sequence(frozen,range(21))
        gold=adjusted(old["scores"][0,:21],frozen["full_support"][-1])
        test=adjusted(old["scores"][0,:21],s)
        old18=dict(timing=quant(durations[3:]),rss_peak_mib_at_end=process_info()["rss_peak_mib"],
             vs_serial64=stats_diff(test[3:],gold[3:],source,local,frozen["uid"][3:]),
             vs_archive=stats_diff(test[3:],old["scores"][-1,3:21],source,local,frozen["uid"][3:]),
             support_max_abs_vs_serial64=float(np.max(np.abs(s-frozen["full_support"][-1]))),
             compatible_count_mismatches=int(np.sum(c!=old["compatible"][-1,:21])))
        if pilot:
            assert not old18["vs_archive"]["differences"]
            write(HERE/(mode+"_preflight.json"),dict(status="PASS",**old18))
            return
        x=npz(WORK/"B_inputs.npz")
        warm=npz(WORK/"B_warm.npz")
        base_raw=np.concatenate([v["scores"][0,:32,:] for _,_,v in selected[:4]])
        archived=np.concatenate([v["scores"][-1,:32,:] for _,_,v in selected[:4]])
        expected_counts=np.concatenate([v["compatible"][-1,:32] for _,_,v in selected[:4]])
        uid=np.concatenate([v["uid"][:32] for _,_,v in selected[:4]])
        assert np.array_equal(x["uid"],uid) and len(set(uid))==len(uid)==128
        sequence(warm,range(16))
        times=[];rounds=[]
        first=None
        for repeat in range(3):
            lat,s,c,k=sequence(x,range(128))
            if first is None:first=s.copy()
            else:np.testing.assert_array_equal(s,first)
            times+=lat;rounds.append(quant(lat))
        vals=adjusted(base_raw,s)
        if mode=="B0":
            np.savez_compressed(WORK/"B0_reference.npz",uid=uid,support=s,values=vals,counts=c)
        base=npz(WORK/"B0_reference.npz")
        assert np.array_equal(base["uid"],uid)
        cov={str(int(h)):dict(queries=int((x["h"]==h).sum()),reference_rows_reaching_distance=int(k[x["h"]==h][0])) for h in np.unique(x["h"])}
        result=dict(method=mode,original18=old18,timing=quant(times),rounds=rounds,unique_timed=128,
              warmup_queries_before_extended=16,uniform_order_sha=original.digest_order(uid),
              precision="native float64" if mode=="B0" else ("float64" if mode=="B1" else "float32"),
              static_preprocess_ms=prep_ms,resident_numeric_bank_bytes=int(ref_size if opt is None else opt.bytes),
              resident_numeric_bytes_definition="B0 z/q/physical only; B1/B2 z/q/physical, h, component codes, normalizers",
              bank_z_q_c_bytes=int(ref_size if opt is None else opt.z.nbytes+opt.q.nbytes+opt.c.nbytes),
              candidate_rows_mean=float(k.mean()),candidate_rows_min=int(k.min()),candidate_rows_max=int(k.max()),strata=cov,
              support_max_abs_vs_serial64=float(np.max(np.abs(base["support"]-s))),
              compatible_count_mismatches_vs_serial64=int(np.sum(base["counts"]!=c)),
              compatible_count_mismatches_vs_archive=int(np.sum(expected_counts!=c)),
              vs_serial64=stats_diff(vals,base["values"],source,local,uid),
              vs_archive=stats_diff(vals,archived,source,local,uid),**process_info())
        assert all(t["num_threads"]==4 for t in result["threadpools"] if t["internal_api"]=="openblas")
        np.savez_compressed(WORK/(mode+"_scores.npz"),uid=uid,values=vals,support=s,compatible=c,kept=k)
        write(HERE/(mode+".json"),result)
        print(mode,result["timing"]["p50_ms"],result["rss_peak_mib"],flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("mode",choices=("B0","B1","B2"))
    parser.add_argument("--preflight",action="store_true")
    args=parser.parse_args();run(args.mode,args.preflight)

