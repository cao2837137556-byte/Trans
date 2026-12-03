"""Same query rosters at the separately accepted P4_MAIN operating point (Table 13 cross-check)."""
from pathlib import Path
import numpy as np

PINS={
    "CIC_DEV":("0f033ad683aac170ed9f9223536f2dd34778625038f61592d53da03a4d8028f6","10d6f5f032bf7ccfe60b4ba7f2d758ec931679aa7b8ee9cc0b8d0e707b679296"),
    "UNSW_DEV":("03164527dc016b21b13f3fb555cd283eb7485382ac0cc441ac5d1b245ac07da5","d0c649e41126f283a78e7413e3dc4ac0d497651e4e0e847c5b2cb7344e222026"),
    "EDGE":("efed1de674e70a873781677139a364083d97e1d504561d135038066d60b04665","17dfac335bb25daf8193e786c0f80d04a69091d68b0d37126199c39cbb634aa2")}

def examine(project,audit,sha,uidhash,tau,scales):
    runs=Path(project)/"runs";cells={}
    expected={"CIC_DEV.normal.q":(96041,99,18),"CIC_DEV.flood.q":(79056,79056,79052),
        "UNSW_DEV.normal.q":(74444,40121,218),"UNSW_DEV.flood.q":(72553,72543,72543),
        "EDGE.normal.q":(20000,16699,18),"EDGE.HTTP.q":(20000,19966,19965),"EDGE.UDP.q":(20000,19732,19732)}
    for pool,(rawpin,supportpin) in PINS.items():
        rp=runs/"p4_password_aug_v1_20261120_r4"/(pool+".npz")
        sp=runs/"p4_win10_table14_hpc_v1_20261126_r1"/(pool+"_MS_SUPPORT.npz")
        assert sha(rp)==rawpin and sha(sp)==supportpin
        with np.load(rp,allow_pickle=False) as a,np.load(sp,allow_pickle=False) as b:
            ids=a["uid"];index={u:i for i,u in enumerate(b["uid"])}
            assert len(index)==len(set(ids))==len(ids) and set(index)==set(ids)
            support=b["support"][np.fromiter((index[u] for u in ids),np.int64,count=len(ids))]
            raw=a["v12"];guard=a["guard"]
            full=(raw[:,:3]-.25*scales*np.where(guard,0.,1.-(1.-support)**4)[:,None]).mean(1)
            normal=a["active"]&(a["kind"]=="normal");flood=a["active"]&(a["kind"]=="attack")
            masks={pool+".normal.q":normal}
            if pool=="EDGE":
                masks.update({f"EDGE.{x}.q":flood&(a["activity"]==x) for x in ("HTTP","UDP")})
            else:
                masks[pool+".flood.q"]=flood
            for key,use in masks.items():
                item=audit(raw[use,3],full[use],guard=guard[use])
                assert (item["n"],item["raw_alarms"],item["full_alarms"])==expected[key]
                assert item["disagreements"]==0
                item.update(bank="P4_MAIN",uid_order=uidhash(ids[use]))
                cells[key]=item
    return dict(status="PASS",cells=cells,sha256=PINS)

