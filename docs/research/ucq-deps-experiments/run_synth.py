"""Synthetic table with known (marginal + direct + context-dependent) structure."""
import json
import sys
import time

import numpy as np
import pandas as pd
import torch as t
from sklearn.metrics import average_precision_score, roc_auc_score

sys.path.insert(0, "/home/user/ParamInter")
sys.path.insert(0, "/tmp/claude-0/s/658043274047/scratchpad/exp")
import deps  # noqa: E402
from ucq.conditioning import Condition, GPVAEConditioner  # noqa: E402
from ucq.models.gp_vae import GP_VAE  # noqa: E402
from ucq.utils import train_vae_noiseless  # noqa: E402

N = int(sys.argv[1]) if len(sys.argv) > 1 else 3000
EPOCHS = int(sys.argv[2]) if len(sys.argv) > 2 else 30
LATENT = int(sys.argv[3]) if len(sys.argv) > 3 else 4
BANK = 1000

rng = np.random.default_rng(0)
a = rng.uniform(0, 10, N)
b = 2 * a + rng.normal(0, 0.5, N)              # linear
c = (a - 5) ** 2 + rng.normal(0, 1.0, N)       # non-monotone: Pearson(a,c) ~ 0
e = rng.uniform(-3, 3, N)
f = np.sin(2 * e) + rng.normal(0, 0.1, N)      # oscillating
h = a * e + rng.normal(0, 1.0, N)              # interaction (a, e co-parents)
s = rng.uniform(-1, 1, N)
u = rng.uniform(-1, 1, N)
y = np.sign(s) * u + rng.normal(0, 0.05, N)    # XOR-like: s _||_ y marginally, s -> y given u
g = rng.uniform(0, 1, N)                       # isolated
df = pd.DataFrame(dict(a=a, b=b, c=c, e=e, f=f, h=h, s=s, u=u, y=y, g=g))
cols = list(df.columns)
T = len(cols)
ix = {k: i for i, k in enumerate(cols)}

def adj(pairs):
    A = np.zeros((T, T), bool)
    for p, q in pairs:
        A[ix[p], ix[q]] = A[ix[q], ix[p]] = True
    return A

marg = adj([("a","b"),("a","c"),("b","c"),("a","h"),("b","h"),("c","h"),("e","f"),("e","h"),("f","h"),("u","y")])
direct = adj([("a","b"),("a","c"),("a","h"),("e","h"),("a","e"),("e","f"),("s","y"),("u","y"),("s","u")])


def make_bank_conditioner(df, kind="kde", bank=BANK, k=30, h=None, seed=0):
    """Data-only stand-in: bank of data rows with isotropic (KDE) or local kNN covariances."""
    from sklearn.neighbors import NearestNeighbors
    c = object.__new__(GPVAEConditioner)
    c.model = None; c.columns = list(df.columns); c.T = df.shape[1]
    c.mins = df.min().values.astype(float); c.diff = (df.max() - df.min()).values.astype(float)
    c.point_jitter = 1e-6; c.min_ess = 16.0
    c.data_mean = df.mean().values; c.data_std = df.std().values
    Xn_ = (df.values - c.mins) / c.diff
    r = np.random.default_rng(seed)
    c.bank_rows = np.sort(r.choice(len(Xn_), bank, replace=False))
    B = Xn_[c.bank_rows]
    c.bank_mean = t.tensor(B, dtype=t.float64)
    if kind == "kde":
        h = h or 1.06 * Xn_.std(0) * bank ** (-1 / (c.T + 4))
        C = np.broadcast_to(np.diag(h**2), (bank, c.T, c.T)).copy()
    else:
        nn = NearestNeighbors(n_neighbors=k).fit(B)
        _, idx = nn.kneighbors(B)
        C = np.stack([np.cov(B[i].T) for i in idx]) * 0.5 + 1e-4 * np.eye(c.T)
    c.bank_cov = t.tensor(C, dtype=t.float64)
    return c

iu = np.triu_indices(T, 1)
Xn_all = None
ridx = np.random.default_rng(1).choice(N, 200, replace=False)

def evaluate(cond, label, with_model):
    Xn = t.tensor((df.values - cond.mins) / cond.diff, dtype=t.float64)
    scores, times = {}, {}
    def timed(name, fn):
        t0 = time.time(); scores[name] = fn(); times[name] = time.time() - t0
    timed("pearson_model", lambda: deps.pearson_model(cond))
    timed("partial_moment", lambda: deps.partial_moment(cond))
    if with_model:
        timed("lmc_coreg", lambda: deps.lmc_coreg(cond))
        timed("latent_cosens", lambda: deps.latent_cosens(cond))
    timed("mi_mc", lambda: deps.mi_mc(cond, n=600)[0])
    timed("eta2", lambda: deps.eta2(cond))
    timed("mb", lambda: deps.mb_score(cond, Xn[ridx]))
    rows = []
    for name, S in scores.items():
        Ssym = np.nan_to_num(np.maximum(S, S.T)[iu])
        rows.append(dict(source=label, method=name,
            auroc_marginal=roc_auc_score(marg[iu], Ssym), ap_marginal=average_precision_score(marg[iu], Ssym),
            auroc_direct=roc_auc_score(direct[iu], Ssym), ap_direct=average_precision_score(direct[iu], Ssym),
            time_s=times.get(name, np.nan)))
    E = scores["eta2"]
    extra = {"eta2 a->c": E[ix["a"], ix["c"]], "eta2 c->a": E[ix["c"], ix["a"]], "eta2 e->f": E[ix["e"], ix["f"]],
             "eta2 e->h": E[ix["e"], ix["h"]], "eta2 s->y": E[ix["s"], ix["y"]]}
    for uval in (-0.8, 0.8):
        El = deps.eta2(cond, [Condition("u", uval)])
        extra[f"eta2 s->y | u={uval}"] = El[ix["s"], ix["y"]]
    for aval in (0.5, 9.5):
        El = deps.eta2(cond, [Condition("a", aval)])
        extra[f"eta2 e->h | a={aval}"] = El[ix["e"], ix["h"]]
    S = deps.sample_mixture(cond, [], 3000).numpy()
    extra["fidelity: mean|corr err|"] = np.abs(np.corrcoef(S.T) - np.corrcoef(Xn.numpy().T))[iu].mean()
    bank_x = Xn[cond.bank_rows]
    extra["fidelity: recon R2 (mean)"] = float((1 - ((cond.bank_mean - bank_x) ** 2).mean(0) / bank_x.var(0)).mean())
    pair_tab = {name: {f"{p}-{q}": float(np.nan_to_num(max(Sm[ix[p], ix[q]], Sm[ix[q], ix[p]]))) for p, q in key_pairs} for name, Sm in scores.items()}
    return rows, extra, pair_tab

key_pairs = [("a","b"),("a","c"),("b","c"),("e","f"),("a","h"),("e","h"),("a","e"),("u","y"),("s","y"),("s","u"),("g","a")]
all_rows, extras, pairs = [], {}, {}

t.manual_seed(0)
t0 = time.time()
model = train_vae_noiseless(df, GP_VAE, epochs=EPOCHS, model_kwargs=dict(latent_size=LATENT, gp_latent_size=LATENT, n_inducing=128), device="cpu")
t_train = time.time() - t0
cond = GPVAEConditioner(model, df, bank_size=BANK, min_ess=16)
lab = f"GP-VAE(lat={LATENT},ep={EPOCHS})"
r_, e_, p_ = evaluate(cond, lab, True); all_rows += r_; extras[lab] = e_; pairs[lab] = p_
for kind in ("kde", "localcov"):
    c2 = make_bank_conditioner(df, kind)
    lab = f"data bank ({kind})"
    r_, e_, p_ = evaluate(c2, lab, False); all_rows += r_; extras[lab] = e_; pairs[lab] = p_

t0 = time.time()
ds = deps.data_scores(df)
tg, tk = ds.pop("_t_glasso"), ds.pop("_t_ksg")
for name, S in ds.items():
    Ssym = np.nan_to_num(np.maximum(S, S.T)[iu])
    all_rows.append(dict(source="raw data", method=name,
        auroc_marginal=roc_auc_score(marg[iu], Ssym), ap_marginal=average_precision_score(marg[iu], Ssym),
        auroc_direct=roc_auc_score(direct[iu], Ssym), ap_direct=average_precision_score(direct[iu], Ssym),
        time_s={"glasso_data": tg, "ksg_mi_data": tk}.get(name, np.nan)))
pairs["raw data"] = {name: {f"{p}-{q}": float(max(S[ix[p], ix[q]], S[ix[q], ix[p]])) for p, q in key_pairs} for name, S in ds.items()}

def emp_eta2(xi, xj, bins=24):
    q = np.quantile(xi, np.linspace(0, 1, bins + 1)); idx = np.clip(np.searchsorted(q, xi) - 1, 0, bins - 1)
    return 1 - np.mean([xj[idx == k].var() for k in range(bins)]) / xj.var()
extras["empirical (binned)"] = {"eta2 a->c": emp_eta2(a, c), "eta2 c->a": emp_eta2(c, a), "eta2 e->f": emp_eta2(e, f),
                                "eta2 e->h": emp_eta2(e, h), "eta2 s->y": emp_eta2(s, y),
                                "eta2 s->y | u=0.8": emp_eta2(s[u > 0.6], y[u > 0.6]), "eta2 e->h | a=9.5": emp_eta2(e[a > 9], h[a > 9]), "eta2 e->h | a=0.5": emp_eta2(e[a < 1], h[a < 1])}

print(f"N={N} epochs={EPOCHS} latent={LATENT} train {t_train:.1f}s")
print(pd.DataFrame(all_rows).round(3).to_markdown(index=False))
print(pd.DataFrame(extras).round(3).to_markdown())
for k, v in pairs.items():
    print("\n###", k); print(pd.DataFrame(v).round(2).to_markdown())
json.dump(dict(rows=all_rows, extras={k: {kk: float(vv) for kk, vv in v.items()} for k, v in extras.items()}, pairs=pairs),
          open(f"/tmp/claude-0/s/658043274047/scratchpad/exp/synth_{N}_{EPOCHS}_{LATENT}.json", "w"), indent=1)
