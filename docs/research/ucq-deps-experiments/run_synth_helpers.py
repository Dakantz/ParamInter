import numpy as np, torch as t
from ucq.conditioning import GPVAEConditioner
def make_bank(df, bank, seed=0):
    c = object.__new__(GPVAEConditioner)
    c.model = None; c.columns = list(df.columns); c.T = df.shape[1]
    c.mins = df.min().values.astype(float); c.diff = (df.max() - df.min()).values.astype(float)
    c.point_jitter = 1e-6; c.min_ess = 16.0
    Xn = (df.values - c.mins) / c.diff
    c.bank_rows = np.sort(np.random.default_rng(seed).choice(len(Xn), bank, replace=False))
    c.bank_mean = t.tensor(Xn[c.bank_rows]); h = 0.05
    A = np.random.default_rng(1).standard_normal((c.T, c.T)) * 0.02
    c.bank_cov = t.tensor(np.broadcast_to(A @ A.T + h**2 * np.eye(c.T), (bank, c.T, c.T)).copy())
    return c
