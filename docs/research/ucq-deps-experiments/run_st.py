"""Styblinski-Tang (benchmark/datasets.py) table [x1..xd, y]: eta2(x_i -> y) vs analytic first-order Sobol."""
import sys, time
import numpy as np, pandas as pd, torch as t
from scipy.stats import spearmanr
sys.path.insert(0, "/home/user/ParamInter"); sys.path.insert(0, "/tmp/claude-0/s/658043274047/scratchpad/exp")
import deps
from benchmark.datasets import make_task
from ucq.conditioning import GPVAEConditioner
from ucq.models.gp_vae import GP_VAE
from ucq.utils import train_vae_noiseless
from sklearn.feature_selection import mutual_info_regression
d = int(sys.argv[1]) if len(sys.argv) > 1 else 6
rows = []
for seed in range(3):
    task = make_task(f"styblinski_tang:{d}", level=0.0, seed=seed)
    x, y = task.train.x, task.train.y
    df = pd.DataFrame(np.column_stack([x, y]), columns=task.feature_names + ["y"])
    # analytic first-order Sobol: y = sum_i 0.5 k_i f(x_i), independent x_i -> S_i = Var(k_i f)/sum
    rng = np.random.default_rng(seed + 20_000); k = rng.uniform(0, 1, d)
    xs = np.random.default_rng(1).uniform(-5, 5, 200000); vf = np.var(xs**4 - 16 * xs**2 + 5 * xs)
    S_true = k**2 * vf / (k**2 * vf).sum()
    t.manual_seed(seed)
    lat = d + 1
    model = train_vae_noiseless(df, GP_VAE, epochs=100, model_kwargs=dict(latent_size=lat, gp_latent_size=lat, n_inducing=128), device="cpu")
    cond = GPVAEConditioner(model, df, bank_size=1000, min_ess=16)
    E = deps.eta2(cond); Rm = deps.pearson_model(cond); MI = deps.mi_mc(cond)[1]
    eta_y = E[:d, d]; cross = E[:d, :d][~np.eye(d, dtype=bool)]
    pear_y = np.corrcoef(df.values.T)[:d, d] ** 2
    ksg = mutual_info_regression(x, y, random_state=0)
    rows.append(dict(seed=seed, spearman_eta2_vs_sobol=spearmanr(eta_y, S_true).statistic,
                     sum_eta2=eta_y.sum(), mae_eta2=np.abs(eta_y - S_true).mean(),
                     max_cross_eta2=cross.max(), spearman_pearson2=spearmanr(pear_y, S_true).statistic,
                     spearman_mi_model=spearmanr(MI[:d, d], S_true).statistic, spearman_ksg=spearmanr(ksg, S_true).statistic,
                     S_true=np.round(S_true, 2).tolist(), eta2=np.round(eta_y, 2).tolist()))
print(pd.DataFrame(rows).round(3).to_markdown(index=False))
