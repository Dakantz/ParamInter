import sys, time
import numpy as np, pandas as pd, torch as t
sys.path.insert(0, "/home/user/ParamInter"); sys.path.insert(0, "/tmp/claude-0/s/658043274047/scratchpad/exp")
import deps
from run_synth_helpers import make_bank
for T in (10, 50, 100):
    for K in (1000, 3000):
        rng = np.random.default_rng(0)
        df = pd.DataFrame(rng.standard_normal((4000, T)) @ rng.standard_normal((T, T)) * 0.3)
        c = make_bank(df, K)
        Xn = t.tensor((df.values - c.mins) / c.diff)[:20]
        r = {"T": T, "K": K}
        t0 = time.time(); deps.pearson_model(c); r["pearson"] = time.time() - t0
        t0 = time.time(); deps.eta2(c, n_grid=16); r["eta2_global"] = time.time() - t0
        t0 = time.time(); deps.mi_mc(c, n=300, pair_chunk=64); r["mi_mc(n=300)"] = time.time() - t0
        t0 = time.time(); deps.mb_score(c, Xn, row_chunk=1); r["mb_per_row"] = (time.time() - t0) / 20
        print(r, flush=True)
