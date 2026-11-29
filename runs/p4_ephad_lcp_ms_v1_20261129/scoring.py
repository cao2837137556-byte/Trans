"""Reference kernels for single-query prequential comparison. Larger output means more anomalous."""
import hashlib
import numpy as np
from sklearn.neighbors import LocalOutlierFactor


def inlier_rank(reference, value):
    n=len(reference)
    return (n+1-int(np.count_nonzero(reference<=value)))/(n+2)


def ephad(x, ref, value, reference_scores):
    # Both historical empirical ranks use the same direction as the authors' tabular implementation.
    f=inlier_rank(reference_scores,value)
    if len(ref)<2:
        evidence=.5
    else:
        model=LocalOutlierFactor(n_neighbors=min(20,len(ref)-1),novelty=True,algorithm="brute",
                                 metric="euclidean",n_jobs=1).fit(ref)
        local_score=-model.score_samples(x[None])[0]
        evidence=inlier_rank(-model.negative_outlier_factor_,local_score)
    return float(-np.log(f)-evidence/.5)


def localized(x,ref,value,reference_scores,uid):
    def rng(role):
        seed=int.from_bytes(hashlib.sha256(("27|"+role+"|"+uid).encode("ascii")).digest()[:16],"big")
        return np.random.Generator(np.random.PCG64(seed))
    # Gaussian H with bandwidth one. Subtract the log self weight analytically.
    noise=rng("center").standard_normal(len(x))
    xi=rng("self").random()
    diff=ref-x
    log_ratio=diff@noise-.5*np.einsum("ij,ij->i",diff,diff)
    maximum=max(0.,float(np.max(log_ratio,initial=0.)))
    weights=np.exp(log_ratio-maximum)
    self_weight=np.exp(-maximum)
    return float((weights[reference_scores>=value].sum()+xi*self_weight)/(weights.sum()+self_weight))

