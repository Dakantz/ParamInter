"""Prototype: dependency structure from a GPVAEConditioner (does not modify the repo).

Model-based scores (all in the conditioner's normalised space):
  pearson_model    |corr| of the prior mixture moments (what the Conditioner shows today)
  partial_moment   |partial corr| from the inverse of the mixture-moment covariance
  lmc_coreg        |corr| of the LMC coregionalisation matrix  B = A^T diag(outputscale) A
  latent_cosens    |cos| between decoder-mean gradients dm_i/dz, dm_j/dz averaged over the bank
  mi_mc            Monte-Carlo mutual information of the mixture's 2-D marginals (Linfoot-normalised)
  eta2             correlation ratio  1 - E_i[Var(j | x_i)] / Var(j)   (asymmetric, i -> j)
  mb               Markov-blanket score  1 - E_x[Var(j | x_-j)] / E_x[Var(j | x_-{i,j})]
                   (equals the squared partial correlation for a single Gaussian)
"""

from __future__ import annotations

import time

import numpy as np
import torch as t


# ------------------------------------------------------------------ helpers
def temper_batch(loglik: t.Tensor, min_ess: float, iters: int = 25) -> t.Tensor:
    """Vectorised version of GPVAEConditioner._temper over the leading dims (last dim = K)."""
    w = t.softmax(loglik, -1)
    K = loglik.shape[-1]
    if K <= min_ess:
        return w
    ess = 1.0 / (w**2).sum(-1)
    need = ess < min_ess
    if not need.any():
        return w
    lo = t.zeros(loglik.shape[:-1], dtype=loglik.dtype)
    hi = t.ones_like(lo)
    for _ in range(iters):
        mid = 0.5 * (lo + hi)
        e = 1.0 / (t.softmax(loglik * mid[..., None], -1) ** 2).sum(-1)
        ok = e >= min_ess
        lo = t.where(ok, mid, lo)
        hi = t.where(ok, hi, mid)
    wt = t.softmax(loglik * lo[..., None], -1)
    return t.where(need[..., None], wt, w)


def to_corr(M):
    d = np.sqrt(np.clip(np.diag(M), 1e-300, None))
    return M / d[:, None] / d[None, :]


def batched_condition(cond, o: list[int], vals: t.Tensor, r: t.Tensor):
    """Posterior mean/var of *all* columns for a batch of observation vectors on columns o.
    vals (B, |o|). Returns mean (B,T), var (B,T)."""
    m, C = cond.bank_mean, cond.bank_cov
    K, T = m.shape
    o_t = t.tensor(o)
    S = C[:, o_t][:, :, o_t] + t.diag_embed(r).unsqueeze(0)
    L = t.linalg.cholesky(S)
    resid = (vals[:, None, :] - m[None, :, o_t]).unsqueeze(-1)  # (B,K,o,1)
    alpha = t.cholesky_solve(resid, L.unsqueeze(0))
    logdet = 2 * t.log(t.diagonal(L, dim1=1, dim2=2)).sum(-1)
    loglik = -0.5 * ((resid * alpha).sum((2, 3)) + logdet[None])  # (B,K)
    w = temper_batch(loglik, cond.min_ess)
    Kxo = C[:, :, o_t]  # (K,T,o)
    mu = m[None] + (Kxo.unsqueeze(0) @ alpha).squeeze(-1)  # (B,K,T)
    X = t.cholesky_solve(Kxo.transpose(1, 2), L)  # (K,o,T)
    var_c = t.diagonal(C, dim1=1, dim2=2) - (Kxo * X.transpose(1, 2)).sum(-1)  # (K,T)
    mean = (w[..., None] * mu).sum(1)
    var = (w[..., None] * (var_c[None] + mu**2)).sum(1) - mean**2
    return mean, var.clamp(min=0)


def sample_mixture(cond, conditions, n, seed=0):
    w, means, covs, _ = cond.mixture(conditions)
    g = t.Generator().manual_seed(seed)
    comp = t.multinomial(w, n, replacement=True, generator=g)
    Lc = t.linalg.cholesky(covs[comp] + 1e-9 * t.eye(cond.T, dtype=t.float64))
    eps = t.randn(n, cond.T, 1, generator=g, dtype=t.float64)
    return means[comp] + (Lc @ eps).squeeze(-1)


# ------------------------------------------------------------ model scores
def pearson_model(cond):
    K = len(cond.bank_mean)
    w = t.full((K,), 1.0 / K, dtype=t.float64)
    _, cov = cond._moments(w, cond.bank_mean, cond.bank_cov)
    return np.abs(to_corr(cov.numpy()))


def partial_moment(cond):
    K = len(cond.bank_mean)
    w = t.full((K,), 1.0 / K, dtype=t.float64)
    _, cov = cond._moments(w, cond.bank_mean, cond.bank_cov)
    P = np.linalg.inv(cov.numpy() + 1e-9 * np.eye(cond.T))
    return np.abs(to_corr(P))


def lmc_coreg(cond):
    vs = cond.model.gp.variational_strategy
    A = vs.lmc_coefficients.detach().double()  # (Q, T)
    os_ = cond.model.gp.covar_module.outputscale.detach().double()  # (Q,)
    B = (A.T * os_) @ A
    return np.abs(to_corr(B.numpy()))


def latent_cosens(cond, n=300):
    model = cond.model
    dev = next(model.vae_model.parameters()).device
    # recompute latents of the bank rows is not stored -> use bank means re-encoded is not possible;
    # encode mixture samples instead (cheap)
    x = sample_mixture(cond, [], n).float().to(dev)
    with t.no_grad():
        _, z, _ = model.vae_model.encode(x)
    z = z.detach().float().requires_grad_(True)
    m = model.likelihood(model.gp(z)).mean  # (n, T)
    G = []
    for j in range(cond.T):
        (g,) = t.autograd.grad(m[:, j].sum(), z, retain_graph=True)
        G.append(g.detach().double())
    J = t.stack(G, 1)  # (n, T, L)
    J = J / J.norm(dim=-1, keepdim=True).clamp(min=1e-12)
    cos = (J @ J.transpose(1, 2)).abs().mean(0)
    return cos.numpy()


def mi_mc(cond, n=600, seed=0, pair_chunk=256):
    """MC estimate of I(x_i; x_j) under the prior mixture, using the exact 1-D/2-D mixture marginals.
    Returns Linfoot informational correlation sqrt(1-exp(-2 I)) and raw MI (nats)."""
    m, C = cond.bank_mean, cond.bank_cov
    K, T = m.shape
    X = sample_mixture(cond, [], n, seed)  # (n,T)
    logw = -np.log(K)
    var = t.diagonal(C, dim1=1, dim2=2)  # (K,T)
    z1 = (X[:, None, :] - m[None]) ** 2 / var[None]
    lp1 = t.logsumexp(-0.5 * (z1 + t.log(2 * np.pi * var)[None]) + logw, 1)  # (n,T)
    iu, ju = np.triu_indices(T, 1)
    MI = np.zeros((T, T))
    for s in range(0, len(iu), pair_chunk):
        I = t.tensor(iu[s : s + pair_chunk]); J = t.tensor(ju[s : s + pair_chunk])
        a, b, c = C[:, I, I], C[:, I, J], C[:, J, J]  # (K,P)
        det = (a * c - b * b).clamp(min=1e-300)
        dx = X[:, None, I] - m[None][:, :, I]  # (n,K,P)
        dy = X[:, None, J] - m[None][:, :, J]
        q = (c * dx**2 - 2 * b * dx * dy + a * dy**2) / det
        lp2 = t.logsumexp(-0.5 * (q + t.log(det)[None] + 2 * np.log(2 * np.pi)) + logw, 1)  # (n,P)
        mi = (lp2 - lp1[:, I] - lp1[:, J]).mean(0).clamp(min=0).numpy()
        MI[iu[s : s + pair_chunk], ju[s : s + pair_chunk]] = mi
    MI = MI + MI.T
    np.fill_diagonal(MI, np.inf)
    return np.sqrt(1 - np.exp(-2 * MI)), MI


def eta2(cond, conditions=(), n_grid=24, n_samples=2000, seed=0):
    """eta2[i, j] = 1 - E_{x_i}[Var(x_j | ctx, x_i)] / Var(x_j | ctx), x_i drawn at quantiles of its
    posterior marginal given the context conditions."""
    conditions = list(conditions)
    o, v, r = cond._normalise_conditions(conditions)
    _, base_var = batched_condition(cond, o, v[None], r) if o else (None, None)
    if not o:
        K = len(cond.bank_mean)
        w = t.full((K,), 1.0 / K, dtype=t.float64)
        _, cov = cond._moments(w, cond.bank_mean, cond.bank_cov)
        base_var = t.diagonal(cov)[None]
    base_var = base_var[0]
    S = sample_mixture(cond, conditions, n_samples, seed)
    qs = (np.arange(n_grid) + 0.5) / n_grid
    out = np.zeros((cond.T, cond.T))
    for i in range(cond.T):
        if i in o:
            out[i] = np.nan
            continue
        grid = t.tensor(np.quantile(S[:, i].numpy(), qs), dtype=t.float64)
        vals = t.cat([v[None].expand(n_grid, -1), grid[:, None]], 1)
        rr = t.cat([r, t.tensor([cond.point_jitter], dtype=t.float64)])
        _, var = batched_condition(cond, o + [i], vals, rr)
        out[i] = (1 - var.mean(0) / base_var.clamp(min=1e-12)).clamp(0, 1).numpy()
    np.fill_diagonal(out, 1.0)
    return out


def mb_score(cond, X_rows: t.Tensor, jitter=1e-5, row_chunk=32):
    """Markov-blanket (nonlinear partial-dependence) score via per-component precision matrices.
    X_rows: (R,T) normalised data rows (expectation over these). Returns mb[i, j] (i -> j)."""
    m, C = cond.bank_mean, cond.bank_cov
    K, T = m.shape
    Cj = C + jitter * t.eye(T, dtype=C.dtype)
    P = t.linalg.inv(Cj)  # (K,T,T)
    logdetC = t.linalg.slogdet(Cj)[1]  # (K,)
    Pd = t.diagonal(P, dim1=1, dim2=2)  # (K,T)
    V0 = t.zeros(T, dtype=t.float64)
    V1 = t.zeros(T, T, dtype=t.float64)  # [i, j]
    R = X_rows.shape[0]
    for s in range(0, R, row_chunk):
        x = X_rows[s : s + row_chunk].double()
        d = x[:, None, :] - m[None]  # (B,K,T)
        u = (P[None] @ d.unsqueeze(-1)).squeeze(-1)  # (B,K,T)
        full = -0.5 * ((d * u).sum(-1) + logdetC[None])  # (B,K)  (2pi constants dropped)
        # A = {j}
        lA = -0.5 * (u**2 / Pd[None] - t.log(Pd)[None])  # (B,K,T)
        w = temper_batch((full[..., None] - lA).transpose(1, 2), cond.min_ess)  # (B,T,K)
        mu = (x[:, None, :] - u / Pd[None]).transpose(1, 2)  # (B,T,K)
        var_c = (1 / Pd).T[None]  # (1,T,K)
        mean = (w * mu).sum(-1)
        V0 += ((w * (var_c + mu**2)).sum(-1) - mean**2).clamp(min=0).sum(0)
        # A = {i, j}: Sigma = inv([[Pii, Pij], [Pij, Pjj]])
        Pii = Pd[:, :, None]; Pjj = Pd[:, None, :]; Pij = P  # (K,T,T) indexes [k,i,j]
        det = (Pii * Pjj - Pij**2).clamp(min=1e-300)
        Sii, Sjj, Sij = Pjj / det, Pii / det, -Pij / det
        ui = u[:, :, :, None]; uj = u[:, :, None, :]  # (B,K,T,1),(B,K,1,T)
        quad = Sii[None] * ui**2 + 2 * Sij[None] * ui * uj + Sjj[None] * uj**2
        lAA = -0.5 * (quad + t.log(Sii * Sjj - Sij**2).clamp(min=-700)[None])  # (B,K,T,T)
        ll = full[:, :, None, None] - lAA  # (B,K,T,T)
        w2 = temper_batch(ll.permute(0, 2, 3, 1), cond.min_ess)  # (B,T,T,K)
        muj = (x[:, None, None, :] - (Sij[None] * ui + Sjj[None] * uj))  # (B,K,T,T) mean of j
        muj = muj.permute(0, 2, 3, 1)
        vj = Sjj.permute(1, 2, 0)[None]  # (1,T,T,K)
        mean2 = (w2 * muj).sum(-1)
        V1 += ((w2 * (vj + muj**2)).sum(-1) - mean2**2).clamp(min=0).sum(0)
    V0 /= R; V1 /= R
    mb = (1 - V0[None, :] / V1.clamp(min=1e-12)).clamp(0, 1).numpy()
    np.fill_diagonal(mb, 1.0)
    return mb


# --------------------------------------------------------------- data baselines
def data_scores(df, n_dcor=1000, seed=0):
    from scipy.stats import spearmanr
    from sklearn.covariance import GraphicalLassoCV
    from sklearn.feature_selection import mutual_info_regression

    X = df.values.astype(float)
    Z = (X - X.mean(0)) / X.std(0)
    T = X.shape[1]
    out = {}
    out["pearson_data"] = np.abs(np.corrcoef(Z.T))
    out["spearman_data"] = np.abs(spearmanr(X).statistic)
    t0 = time.time()
    gl = GraphicalLassoCV().fit(Z)
    out["glasso_data"] = np.abs(to_corr(gl.precision_))
    out["_t_glasso"] = time.time() - t0
    t0 = time.time()
    MI = np.zeros((T, T))
    for j in range(T):
        MI[:, j] = mutual_info_regression(X, X[:, j], n_neighbors=3, random_state=seed)
    MI = 0.5 * (MI + MI.T)
    out["ksg_mi_data"] = np.sqrt(1 - np.exp(-2 * np.clip(MI, 0, None)))
    out["_t_ksg"] = time.time() - t0
    rng = np.random.default_rng(seed)
    idx = rng.choice(len(X), size=min(n_dcor, len(X)), replace=False)
    out["dcor_data"] = dcor_matrix(X[idx])
    return out


def dcor_matrix(X):
    T = X.shape[1]
    Ds = []
    for j in range(T):
        D = np.abs(X[:, j][:, None] - X[:, j][None])
        D = D - D.mean(0)[None] - D.mean(1)[:, None] + D.mean()
        Ds.append(D)
    V = np.array([[(Ds[i] * Ds[j]).mean() for j in range(T)] for i in range(T)])
    d = np.sqrt(np.diag(V))
    return np.sqrt(np.clip(V / d[:, None] / d[None], 0, None))
