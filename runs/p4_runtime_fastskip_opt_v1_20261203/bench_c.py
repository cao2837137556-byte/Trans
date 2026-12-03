"""End-to-end timing from the previous scored anchor through causal parsing, E3, heads and MS verdict."""
import argparse
from pathlib import Path
from time import perf_counter_ns
import sys

from bench_common import HERE,WORK,ROOT,ORIGINAL,read,write,np,original,cohort,stats_diff,process_info,quant
from fast_match import Bank


def run(mode,batch,gpu,pilot=False):
    import torch
    torch.set_num_threads(4);torch.set_num_interop_threads(14)
    torch.use_deterministic_algorithms(True)
    assert torch.get_num_threads()==4 and torch.get_num_interop_threads()==14
    if gpu:
        assert torch.cuda.is_available() and torch.__version__=="2.5.1+cu124"
        torch.backends.cuda.matmul.allow_tf32=False
        torch.backends.cudnn.allow_tf32=False
        torch.backends.cudnn.benchmark=False
        torch.cuda.reset_peak_memory_stats()
        if pilot:
            trial=torch.tensor([[1.,2.],[3.,4.]],device="cuda")
            assert torch.equal((trial@trial).cpu(),torch.tensor([[7.,10.],[15.,22.]]))
            write(HERE/"gpu_probe.json",dict(device=torch.cuda.get_device_name(),capability=list(torch.cuda.get_device_capability()),
                  torch=torch.__version__,runtime=torch.version.cuda,torch_path=torch.__file__,driver_verified_by_cuda_matmul=True,
                  wheel=read(HERE/"runtime/READY.json")))
    key=f"C_{'GPU' if gpu else 'CPU'}_{mode}_b{batch}"
    pin,selected,rpath=cohort()
    ref=original.get_array(rpath)
    assert len(ref["uid"])==4096 and len(set(ref["component"]))==393
    original.load_history()
    with original.scoring_runtime(WORK) as (cfg,pins):
        from constrained_onboarding_reference_v2 import query_descriptor
        from continuous_features_v3 import tokenize,verify_batch,tensor_hash
        from ton_recent import verify_tokenized
        from hnr.encoding import new_encoder,physical_batch
        norm=original.calibration(pins)
        nets=original.models(ROOT.parent/original.REFERENCE/"frozen_quick_check_assets")
        method=cfg["method"];cuts=np.asarray(method["cuts"])
        local=selected[0][2]["local_cuts"][-1]
        config=dict(runtime_root=str(original.MODEL),normalizer=str(original.NORM),
            normalizer_sha256=pins["e3_normalizer"]["sha256"],
            runtime_files_manifest=dict(path=str(original.RUNTIME_MANIFEST),sha256=pins["history_runtime_manifest"]["sha256"]))
        (embed,_,model,tokenizer,collator),identity=new_encoder(config)
        geo=read(Path(sys.modules["frozen_score"].FROZEN)/"GEOMETRY.json")
        dev="cuda" if gpu else "cpu"
        if gpu:
            from cuda_match import CudaBank
            model=model.to(dev).eval()
            for n in nets:n.to(dev)
            b=CudaBank(ref,norm,geo)
            gscale=torch.tensor(method["scales"],dtype=torch.float64,device=dev)
            gsrc=torch.tensor(cuts,dtype=torch.float64,device=dev)
            glocal=torch.tensor(local,dtype=torch.float64,device=dev)
        elif mode=="B2":
            b=Bank(ref,norm,geo,np.float32)
        def replay(entry,count,logical,save_fixture=False):
            name,folder,old=entry
            cap=read(folder/"holdout/CAPTURE.json"); pc=folder/"holdout/login.pcap"
            fields=original.tshark_fields(pc,cap["server_port"])
            it=original.packet_stream(pc,cap,fields,None)
            times=[];values=[];support=[];fixtures=[];shapes=[]
            assert count%logical==0
            for first in range(0,count,logical):
                if gpu:torch.cuda.synchronize()
                t=perf_counter_ns()
                examples=[];points=[]
                for ix in range(first,first+logical):
                    end=int(old["frame"][ix])
                    while True:
                        row,ctx,x,h,role,port,_,inbound=next(it)
                        if row["frame"]>=end:break
                    assert row["frame"]==end and row["uid"]==old["uid"][ix] and h==old["h"][ix] and inbound
                    flow,state,proof=ctx.snapshot()
                    q,_=query_descriptor(dict(flow=flow,state=state,provenance=proof,source_sha256=row["source_sha256"]),row)
                    token=tokenize(tokenizer,flow)
                    verify_tokenized(flow,proof,token)
                    examples.append(token)
                    points.append((q,x,h,role,port))
                packed=collator(examples)
                verify_batch(examples,packed)
                physical,physical_n=physical_batch(packed,logical,tensor_hash)
                assert physical_n==16 and physical["input_ids"].shape[0]==16
                if logical==16:
                    assert physical is packed and len(set(old["uid"][first:first+16]))==16
                z=embed.core.e3_forward_batches(model,[physical],dev)
                assert z.shape==(16,768)
                if logical==1:
                    if mode=="B0":
                        assert float(np.max(np.abs(z-z[:1])))<=64*np.finfo(np.float32).eps
                    z=z[:1]
                q,x,hs,roles,ports=map(np.asarray,zip(*points))
                query=dict(q=q.astype(np.float32),z=z,physical=x,h=hs,role=roles,port=ports)
                inputs=original.inputs790(z,query["q"],x,norm)
                if gpu:
                    with torch.inference_mode():
                        xt=torch.as_tensor(inputs,device=dev)
                        logits=torch.stack([net(xt).flatten() for net in nets],dim=1).double()
                        s=b.match(query).double()
                        corrected=logits-.25*gscale[None,:]*(1.-(1.-s[:,None])**4)
                        final=torch.cat((corrected,corrected.mean(1,keepdim=True)),dim=1)
                        ds=(final>gsrc).cpu().numpy();dl=(final>glocal).cpu().numpy()
                        ms=final.cpu().numpy();sv=s.cpu().numpy()
                    torch.cuda.synchronize()
                else:
                    raw=original.scores(nets,inputs)
                    if mode=="B0":
                        all_s,_,_=original.match(query,ref,cfg,norm)
                        all_vals=original.correct(raw,all_s,method)
                        all_local=all_vals>old["local_cuts"][:,None,:]
                        handshake=hs>original.HANDSHAKE_CUT
                        sv,ms=all_s[2],all_vals[-1]
                    else:
                        sv=np.array([b.match(z[j],q[j],x[j],h)[0] for j,h in enumerate(hs)])
                        ms=original.adjusted(raw,sv,np.zeros(len(raw),bool),method)
                    ds=ms>cuts;dl=ms>local
                elapsed=perf_counter_ns()-t
                times.append(elapsed)
                if mode=="B0":
                    assert np.array_equal(all_local,old["local_decisions"][:,first:first+logical]) and np.array_equal(handshake,old["handshake_only"][first:first+logical])
                values.extend(ms);support.extend(sv)
                if save_fixture:fixtures.append(query)
                shapes.append(list(packed["input_ids"].shape))
                assert np.array_equal(ds,ms>cuts) and np.array_equal(dl,ms>local)
            if hasattr(it,"close"):it.close()
            return times,np.array(values),np.array(support),fixtures,shapes
        if pilot:
            n=16 if batch==16 else 3
            durations,val,sup,_,packed_shapes=replay(selected[0],n,batch)
            old=selected[0][2]
            cert=stats_diff(val,old["scores"][-1,:n],cuts,local,old["uid"][:n])
            assert not cert["differences"],cert
            write(HERE/(key+"_preflight.json"),dict(status="PASS",queries=n,comparison=cert,
                  shapes=packed_shapes,device=dev,torch_version=torch.__version__,
                  seconds=sum(durations)/1e9,uid_order=original.digest_order(old["uid"][:n])))
            return
        old18=None
        if batch==1:
            times,score,_,_,_=replay(selected[0],21,1)
            old18=dict(timing=quant(times[3:]),rss_peak_mib_at_end=process_info()["rss_peak_mib"],
                       vs_archive=stats_diff(score[3:],selected[0][2]["scores"][-1,3:21],cuts,local,selected[0][2]["uid"][3:21]))
        _,warmvals,warmsup,warmfixtures,_=replay(selected[4],16,batch,mode=="B0")
        times=[];values=[];supports=[];expect=[];uids=[];fixtures=[];frames=[];shapes=[];orig_support=[]
        for entry in selected[:4]:
            write(WORK/"worker_progress.json",dict(stage=key,capture=entry[0],timed_queries_finished=len(uids),total=128))
            lat,sc,sup,part,packed_shapes=replay(entry,32,batch,mode=="B0")
            old=entry[2]
            times+=lat;values.extend(sc);supports.extend(sup);shapes+=packed_shapes
            expect.extend(old["scores"][-1,:32]);uids.extend(old["uid"][:32])
            orig_support.extend(old["support"][-1,:32]);frames.extend(old["frame"][:32]);fixtures+=part
        uid=np.asarray(uids);val=np.asarray(values);sup=np.asarray(supports)
        assert len(uid)==len(set(uids))==128
        f=WORK/"C_reference.npz"
        if mode=="B0":
            def join(rows):return {k:np.concatenate([q[k] for q in rows]) for k in rows[0]}
            blob=join(fixtures)
            np.savez_compressed(WORK/"B_inputs.npz",uid=uid,frame=frames,**blob)
            np.savez_compressed(WORK/"B_warm.npz",uid=selected[4][2]["uid"][:16],**join(warmfixtures))
            np.savez_compressed(f,uid=uid,ms=val,support=sup)
            base=val
        else:
            with np.load(f) as v:
                assert np.array_equal(v["uid"],uid);base=v["ms"]
        details=dict(timing=quant(times,batch),original18=old18,vs_archive=stats_diff(val,np.array(expect),cuts,local,uid),
                     vs_serial64=stats_diff(val,base,cuts,local,uid),
                     support_max_abs_vs_archive=float(np.max(np.abs(sup-orig_support))),
                     legacy18_from_core=stats_diff(val[3:21],base[3:21],cuts,local,uid[3:21]),
                     torch_version=torch.__version__,cuda_build=torch.version.cuda,torch_intraop=torch.get_num_threads(),
                     torch_interop=torch.get_num_interop_threads(),physical_batch=16,unique_real_rows_per_physical_batch=batch,
                     shapes=shapes,encoder_identity=identity,uid_order=original.digest_order(uid),
                     cohort=[x[0] for x in selected[:4]],warmup=dict(batch=selected[4][0],real_rows=16),
                     **process_info())
        if gpu:
            details.update(cuda_device=torch.cuda.get_device_name(),device_capability=list(torch.cuda.get_device_capability()),
                peak_cuda_allocated_mib=torch.cuda.max_memory_allocated()/2**20,
                peak_cuda_reserved_mib=torch.cuda.max_memory_reserved()/2**20,
                tf32_enabled=torch.backends.cuda.matmul.allow_tf32)
        np.savez_compressed(WORK/(key+".npz"),uid=uid,ms=val,support=sup)
        if batch==16:
            ref1=original.get_array(WORK/(key.replace("b16","b1")+".npz"))
            assert np.array_equal(uid,ref1["uid"])
            details["vs_logical1_same_device"]=stats_diff(val,ref1["ms"],cuts,local,uid)
        write(HERE/(key+".json"),details)
        print(key,details["timing"]["p50_ms"],details["timing"]["qps"],flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--mode",choices=["B0","B2"],required=True)
    p.add_argument("--batch",type=int,choices=[1,16],required=True)
    p.add_argument("--gpu",action="store_true")
    p.add_argument("--preflight",action="store_true")
    args=p.parse_args();run(args.mode,args.batch,args.gpu,args.preflight)

