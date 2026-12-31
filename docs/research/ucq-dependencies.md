# Getting column dependencies out of the UCQ GP-VAE

Status: research note with prototype experiments. No app code was changed.
Prototype code and scripts: `docs/research/ucq-deps-experiments/` (`deps.py` holds the estimators;
`run_synth.py`, `run_st.py` and `run_scale.py` are the experiments; `out_100_8.txt` is the raw output).

> **Scope.** I read "retrieve the ucq deps better" as getting the *column dependency structure* the
> UCQ model has learned. The other reading is Python dependency management for `ucq/`; Appendix B
> covers it briefly.

## TL;DR

* **Model quality limits everything else.** A GP-VAE with too few latents (latent 4, 30 epochs,
  10 columns, 5 independent sources) produced dependency scores **at chance level (AUROC 0.37–0.55)**.
  It also showed spurious correlations, such as |r| = 0.6 between two independent columns. With
  latent 8 and 100 epochs, the same estimators reach AUROC 0.92–0.99. Any dependency view needs a
  **fidelity check** next to it.
* For **marginal (possibly nonlinear) dependence**, use the **correlation ratio
  η²(i→j) = 1 − E[Var(x_j | x_i)] / Var(x_j)**, computed with the existing closed-form conditioner.
  It is cheap (0.04 s for 10 columns, about 2–6 s for 100 columns), directed (a→c = 0.54 vs c→a = 0.04
  for c = (a−5)²), equal to ρ² in the Gaussian case, and the same quantity as the first-order Sobol
  index. Add **Monte-Carlo mixture MI** as a symmetric companion. It also catches dependence through
  the variance (|y| = |u|), which η² misses, but it is about 15× more expensive.
* For **direct dependence (graph edges)**, use the new **Markov-blanket score**
  MB(i→j) = 1 − E_x[Var(x_j | x_−j)] / E_x[Var(x_j | x_−{i,j})]. It is a nonlinear generalisation of
  squared partial correlation, computed in O(1) per pair from per-component precision matrices.
  It is the only score that found the XOR-type edge s–y (y = sign(s)·u), and it had the best AUROC
  for direct edges: 0.87 with the GP-VAE and 0.99 with a local-covariance bank. Its cost is offline:
  about 7 min on CPU for 100 columns.
* **Local (conditioned) η²** shows context-dependent dependencies. With the GP-VAE, η²(s→y) is 0.003
  globally but 0.77 given u = ±0.8. Compute it on demand for the hovered column and show it as a
  difference from the global graph.
* What the app shows today, and the cheap structural readouts, are poor dependency detectors:
  Pearson from mixture moments, moment partial correlations, and the LMC coregionalisation matrix.
  Direct-edge AUROC is 0.51–0.61, and they miss every non-monotone relation.

---

## 1. Current state

`ucq/conditioning.py` (`GPVAEConditioner`) holds a bank of K (default 3000) encoded rows. For each
row it stores the GP-VAE's multitask predictive Gaussian N(m_k, C_k): T columns, LMC cross-column
covariance plus task noise. The model's joint density is the uniform mixture Σ_k N(m_k, C_k).
Conditioning is closed-form per component, with mixture weights from the observed-column likelihood
and tempering when the effective sample size (ESS) falls below `min_ess`.

What the Conditioner exposes today:

| Output | How | Limits for dependency retrieval |
|---|---|---|
| `predict().correlation` | Pearson correlation of the mixture's first two moments | Linear and symmetric only. Misses non-monotone (a→c: 0.05), oscillating and variance-only (u–y: 0.10) relations. Marginal, so indirect links look like direct ones (b–c). |
| `attribute().explained_share` | squared posterior correlation of target with each column | Same as above, and computed for one target at a time. |
| `attribute().pin_gain` | expected drop in target std when a free column is pinned (5-point Gauss–Hermite over a Gaussian approximation of the column's posterior) | Close to η² (see §2.3), but only one target per call, and the Gauss–Hermite nodes assume a unimodal column marginal. |
| `attribute().condition_effect` | target std change when one condition is removed | Depends on the current condition set, and nothing is aggregated into a structure. |

Two structural facts matter:

1. **Per-component covariances C_k are the GP's *predictive uncertainty* at one latent point.** They
   are not the data dependency. Most of the dependency is carried by how the component *means* m_k
   move across the bank. The mixture covariance is E[C_k] + Cov(m_k). For this reason, partial
   correlations of a single component (or the averaged C_k) describe the model's residual-noise
   structure. In the experiments, "partial_moment" and "lmc_coreg" are close to useless for direct
   edges.
2. Components are broad in normalised space (mean per-component std ≈ 0.08–0.17 against a std of
   ≈ 0.29 for a uniform column). The mixture is therefore a smoothed density, and every model-based
   strength is **attenuated**. For example, model η²(e→f) = 0.28 where the binned empirical value
   is 0.96. Rankings hold up much better than magnitudes.

## 2. Methods compared

Notation: i, j are columns, x_−A is all columns except A. All quantities are in the conditioner's
min-max normalised space.

### 2.1 Mixture mutual information (MI / conditional MI)

The model's 1-D and 2-D marginals are *exact* Gaussian mixtures, with the components' sub-blocks
of m_k and C_k. That gives two options:

* **Monte Carlo (implemented):** draw N samples from the mixture and average
  log p(x_i,x_j) − log p(x_i) − log p(x_j), using exact log-sum-exp mixture densities. The estimate
  is unbiased for the model's MI apart from MC noise. Report it as the Linfoot "informational
  correlation" √(1−e^{−2I}), which is on the |ρ| scale.
* **Pairwise-distance bounds:** Kolchinsky & Tracey give closed-form upper (KL) and lower
  (Bhattacharyya/Chernoff) bounds on mixture entropy. They need K² component pairs per column pair,
  which is worse than MC for K = 3000 unless the bank is first reduced (k-means to about 200
  components).
* **Conditional MI** I(x_i; x_j | ctx) is the same estimator applied to the *conditioned* mixture
  (`mixture(conditions)`), with samples drawn from it.

Cost: O(N·K·T²). Measured on 4 CPU cores with N = 300: 0.4 s for T = 10, 8 s for T = 50, 32 s for
T = 100 (K = 1000), and 3× that for K = 3000. Good for precomputation. Too slow for hover-time use
at T = 100 unless the bank is pruned to the high-weight components.

Pros: symmetric, catches any kind of dependence, including variance-only (u–y: 0.64 where Pearson
gives 0.10). Cons: marginal only (b–c scores as high as a–b), no direction, MC noise on weak pairs,
and a bias that follows the component width.

### 2.2 Partial correlations / precision matrix (graphical-model view)

* **Global:** invert the mixture-moment covariance (or run graphical lasso on model samples or on
  the data) to get partial correlations −P_ij/√(P_ii P_jj). This is exact for a single Gaussian.
  Under a mixture it is only a linear summary, and it misses everything non-monotone. Measured
  direct-edge AUROC: 0.51 (GP-VAE moments), 0.60 (glasso on raw data).
* **Per component:** the C_k precision describes residual noise (§1). It is meaningful only when
  the mixture is collapsed onto a few components, i.e. strongly conditioned.
* **Mixture-of-GGM literature:** Hill & Mukherjee, and Lotsi & Wit, fit sparse precision per
  cluster. The equivalent here would be "local partial correlations under context", which the MB
  score below covers more directly.

### 2.3 Variance-based sensitivity (Sobol / correlation ratio) via the conditioner — recommended

First-order index of j with respect to i, using the conditioner's closed-form single-column
conditioning:

    η²(i→j | ctx) = 1 − E_{x_i ~ p(x_i|ctx)} [ Var(x_j | ctx, x_i) ] / Var(x_j | ctx)

The prototype evaluates x_i on G = 24 quantiles of its (conditioned) model marginal, so
multimodal marginals are handled. One call to the batched conditioner gives **all T targets at
once**: conditioning on x_i at G values gives a (G, K, T) posterior. The full matrix is T such calls.

* Generalises ρ² (exact in the Gaussian case) and is **directed**: for c = (a−5)², the model gives
  a→c = 0.54 and c→a = 0.04 (empirical 0.97 / 0.006). An arrow in the graph can therefore mean
  "j is a function of i".
* It is the first-order Sobol index. For the independent inputs of the Styblinski–Tang benchmark it
  is exactly the Sobol index. With dependent columns it is the "first-order index under dependence"
  of the Owen / Song–Nelson–Staum Shapley-effects literature. Shapley effects, which add up correctly
  under dependence, would need conditioning on subsets. That is affordable here for a single target
  (closed form, with permutation sampling of the subsets) but not for the full T×T matrix.
* `pin_gain` in `attribute()` is the std version of the same quantity for one target, under a
  Gaussian approximation. η² can replace `explained_share` at no extra cost, and it ranks better.
* Blind spot: dependence only through variance or higher moments (u–y: 0.03). Pair η² with MI.
* Cost (4-core CPU, G = 16): 0.05 s at T = 10, 0.3–1.6 s at T = 50, 2–6 s at T = 100 (K = 1000 or
  3000). One source row (i → all j) takes T× less time, so local η² for the hovered axis is
  interactive.

### 2.4 Markov-blanket score (nonlinear partial dependence) — new, recommended for edges

To separate direct from indirect links (b–c through a), we need "does i still help predict j once
*everything else* is known?":

    MB(i→j) = 1 − E_x[ Var(x_j | x_−j) ] / E_x[ Var(x_j | x_−{i,j}) ]

For a single Gaussian this is exactly the squared partial correlation. With the mixture it is
computed **without any per-pair Cholesky**:

* Per component, precompute P_k = (C_k + εI)⁻¹ once: O(K·T³).
* Per data row x, compute u_k = P_k(x − m_k) and the full log-likelihood: O(K·T²).
* Conditioning on everything but A (|A| ≤ 2) uses Schur complements of the precision:
  Σ_A|−A = (P_k,AA)⁻¹, μ_A|−A = x_A − Σ_A|−A u_k,A, and
  log p_k(x_−A) = log N(x; m_k, C_k) − log N(x_A; μ_A|−A, Σ_A|−A).
  That is **O(1) per pair and component**. Mixture weights use the same ESS tempering as `mixture()`.

Results: AUROC for direct edges is 0.87 with the GP-VAE (best model-based score) and 0.99 with a
local-covariance data bank. It is the only method that recovers the **XOR edge s–y**
(y = sign(s)·u: s and y are pairwise independent but s is a direct cause). The values were 0.30 with
the GP-VAE and 0.53 with the local-covariance bank, against ≤ 0.13 for every marginal method. It
recovers the moral (co-parent) edges unevenly: s–u gets 0.29 (GP-VAE) and 0.51 (local cov.), a–e gets 0–0.05, and correctly suppresses
the indirect b–c (0.01–0.12 against 0.54–0.69 for η² and MI).

Cost: O(R·K·T²) for R data rows. Measured at 0.3 s per row (T = 50, K = 1000), 2.2 s per row
(T = 100, K = 1000) and 8.5 s per row (T = 100, K = 3000) on CPU. R = 200 gives 1–30 min, so this
is an **offline / background job**. On a GPU, or with the bank pruned to the ~200 highest-weight
components per row (the weights are very peaked when conditioning on T−1 columns), it should drop by
10–100×. I estimated that speed-up and did not measure it.

### 2.5 Decoder Jacobians / latent co-sensitivity

The GP mean m(z) acts as the decoder. Its Jacobian J = ∂m/∂z (T × latent) at the bank latents gives
"co-sensitivity" |cos(J_i, J_j)|: do two columns move along the same latent directions? A cheaper
global readout is the LMC coregionalisation matrix B = Aᵀ diag(outputscale) A (Álvarez et al.,
§4.2).

Measured: latent co-sensitivity scored well (marginal AUROC 0.95, direct 0.91) because it captures
local, signed co-variation along the manifold. It inflates weak pairs, though (u–y 0.51, s–u 0.21),
it is not a probabilistic quantity, and with an under-fitted model it was at chance (0.40). LMC B was
poor (0.76 / 0.58), because the LMC latents are mixed nonlinearly through the RBF over z.
Jacobians are still useful as a **local explanation** ("at this point, nudging the latent moves a
and h together"), and they link naturally to the existing gradient effect views. They are not a
substitute for η² or MB.

Related global measure: derivative-based global sensitivity measures (DGSM, Sobol & Kucherenko)
bound the total Sobol index by E[(∂f/∂x_i)²]. Here there is no explicit x_i → x_j function,
because the model is a joint density, so DGSM would have to go through the conditional mean
E[x_j | x_i]. That makes it equivalent to an η² variant and is not worth building separately.

### 2.6 Local (conditioned) vs global graphs

Every measure above can be evaluated under the current conditions (the context) instead of the
prior. Results with the GP-VAE (truth: s and y are globally independent, and y depends on s
strongly given u):

| quantity | global | given ctx | binned empirical |
|---|---|---|---|
| η²(s→y), ctx u = 0.8 | 0.003 | **0.77** | 0.96 |
| η²(s→y), ctx u = −0.8 | 0.003 | **0.79** | – |
| η²(e→h), ctx a = 0.5 | 0.78 | 0.65 | 0.45 |
| η²(e→h), ctx a = 9.5 | 0.78 | **0.85** | 0.99 |

The sign of the context effect is right in every case. Magnitudes are attenuated, as noted in §1.
This is the "context-dependent dependency" the user asked about, and it is cheap: one row of η²
takes 1/T of the global cost.

### 2.7 Data-only baselines (sanity check, no model)

KSG mutual information (`sklearn.feature_selection.mutual_info_regression`) and distance
correlation on the raw table recover marginal structure perfectly here (AUROC 1.0). For direct
edges they reach 0.80 / 0.74. They are cheap and model-free, so they are a good **fidelity
reference**. If model-η² and data-KSG disagree strongly on a pair, flag the model. A "data bank"
version of the conditioner (bank = data rows with KDE or kNN-local covariances) runs every
estimator above without any model. Its local-covariance variant was the best overall (MB direct
AUROC 0.99). This is worth keeping as a fallback for datasets whose GP-VAE fits poorly.

## 3. Experiment results

### 3.1 Synthetic table with known structure (`run_synth.py`)

N = 3000 rows, 10 columns. a ~ U(0,10); b = 2a + ε (linear); c = (a−5)² + ε (non-monotone);
e ~ U(−3,3); f = sin 2e + ε; h = a·e + ε (interaction); s, u ~ U(−1,1); y = sign(s)·u + ε (XOR);
g independent.
Ground truth: *marginal* = the 10 pairs that are dependent. *Direct* = the moral graph (a–b, a–c,
a–h, e–h, a–e, e–f, s–y, u–y, s–u). Scores are symmetrised with max(S_ij, S_ji). GP-VAE settings:
latent 8, `gp_latent_size` 8, 128 inducing points, 100 epochs, bank 1000, 46 s training on CPU.

| source | method | AUROC marg. | AP marg. | AUROC direct | AP direct | time |
|---|---|---|---|---|---|---|
| GP-VAE | Pearson (current) | 0.917 | 0.826 | 0.614 | 0.552 | <0.01 s |
| GP-VAE | partial corr (moments) | 0.660 | 0.616 | 0.512 | 0.474 | <0.01 s |
| GP-VAE | LMC coregionalisation | 0.760 | 0.545 | 0.583 | 0.413 | <0.01 s |
| GP-VAE | latent co-sensitivity | 0.946 | 0.866 | 0.907 | 0.781 | 0.03 s |
| GP-VAE | MC mixture MI | 0.971 | 0.924 | 0.843 | 0.697 | 0.7 s |
| GP-VAE | **η² (conditioner)** | **0.989** | **0.965** | 0.833 | 0.681 | 0.04 s |
| GP-VAE | **MB score** | 0.801 | 0.658 | 0.867 | **0.808** | 1.7 s |
| data bank (local cov.) | η² | 1.000 | 1.000 | 0.741 | 0.635 | 0.05 s |
| data bank (local cov.) | **MB score** | 0.934 | 0.786 | **0.991** | **0.963** | 1.7 s |
| raw data | Pearson | 0.683 | 0.633 | 0.648 | 0.558 | – |
| raw data | graphical lasso | 0.634 | 0.586 | 0.596 | 0.562 | 0.25 s |
| raw data | KSG MI | 1.000 | 1.000 | 0.798 | 0.721 | 1.0 s |
| raw data | distance corr. | 1.000 | 1.000 | 0.738 | 0.669 | – |

Same table, **under-fitted GP-VAE** (latent 4, 30 epochs): every model-based method scored 0.37–0.55
AUROC. The mean |corr error| between model samples and data was 0.51, and the mean reconstruction
R² was about 0.15 (that run also used the default `gp_latent_size` of 2). Spurious |r| ≈ 0.6 appeared for the independent pairs g–a and s–u. With the latent
8 model these fidelity numbers were 0.04 and 0.94.

Key pairs (GP-VAE, latent 8):

| pair | truth | Pearson | MI | η² | MB |
|---|---|---|---|---|---|
| a–c (non-monotone) | direct | 0.05 | 0.67 | 0.54 | 0.11 |
| b–c | indirect | 0.06 | 0.69 | 0.54 | 0.12 |
| u–y (variance only) | direct | 0.10 | 0.64 | 0.03 | 0.30 |
| s–y (XOR) | direct, marginally independent | 0.02 | 0.13 | 0.00 | 0.30 |
| a–e (co-parents of h) | moral edge only | 0.01 | 0.25 | 0.06 | 0.00 |
| g–a | none | 0.04 | 0.07 | 0.01 | 0.00 |

### 3.2 Styblinski–Tang (benchmark generator, `run_st.py`)

`benchmark.datasets.make_task("styblinski_tang:6", level=0)` gives the table [x1..x6, y]. The
inputs are independent, so the analytic first-order Sobol index is
S_i = k_i² Var f / Σ k_j² Var f. GP-VAE: latent 7, 100 epochs. Three seeds:

| seed | Spearman(η², S) | Σ η² (truth 1.0) | MAE | max η² between inputs (truth 0) | Spearman(Pearson², S) | Spearman(model MI, S) | Spearman(data KSG, S) |
|---|---|---|---|---|---|---|---|
| 0 | 1.00 | 0.38 | 0.10 | 0.010 | 0.89 | 0.94 | 1.00 |
| 1 | 1.00 | 0.34 | 0.11 | 0.011 | 0.89 | 1.00 | 1.00 |
| 2 | 0.83 | 0.37 | 0.11 | 0.009 | 0.77 | 0.94 | 0.94 |

η² ranks the inputs correctly and creates no false input–input edges. Its magnitudes are about
2.7× too small (the smoothing from §1). Present η² as a **ranking or relative strength**, or
calibrate it (§5).

### 3.3 Scaling (`run_scale.py`, 4-core CPU, no GPU)

| T | K | Pearson | η² full matrix (G = 16) | MC MI (N = 300) | MB, per data row |
|---|---|---|---|---|---|
| 10 | 1000 | 0.01 s | 0.05 s | 0.4 s | 0.014 s |
| 50 | 1000 | 0.08 s | 0.33 s | 8 s | 0.32 s |
| 50 | 3000 | 0.06 s | 1.6 s | 25 s | 2.1 s |
| 100 | 1000 | 0.10 s | 2.1 s | 32 s | 2.2 s |
| 100 | 3000 | 0.13 s | 5.9 s | 102 s | 8.5 s |

## 4. Recommendation

**Global dependency structure, precomputed per dataset and cached:**

1. η² matrix (directed). This is the main "strength" layer.
2. MC mixture MI (symmetric). It catches variance and higher-order dependence and is used for the
   pairs where MI is high but η² is low.
3. MB matrix (direct edges) as a background job with R ≈ 200 rows and the bank pruned to the top
   components.
4. Fidelity report: corr error between model samples and data, reconstruction R², and KSG-MI
   against model MI per pair. If fidelity is poor, the UI must say so. Optionally fall back to the
   local-covariance data bank.

Cache to `models/<short_data_name>/ucq_deps_<hash>.npz`, keyed on the UCQ model file mtime/hash,
`bank_size` and the seed, in the same style as the cached embeddings.

**Local structure, on demand:** η² of the hovered or selected column under the current conditions:
one row (as source) or one column (as target), with the bank pruned to components with
w > 1e-4 · max. Show it as Δ against the global value.

### 4.1 Backend sketch

```python
# ucq/dependencies.py  (new; pure functions on a GPVAEConditioner, as in docs/.../deps.py)
def eta2_matrix(cond, conditions=(), n_grid=16, sources=None) -> np.ndarray   # [i, j], i -> j
def mixture_mi(cond, n=300, conditions=()) -> np.ndarray                      # Linfoot-normalised
def markov_blanket(cond, rows, prune=1e-4) -> np.ndarray                      # [i, j]
def fidelity(cond, data) -> dict                                             # corr_err, recon_r2, per-col KS

# backend/routers/conditioning.py
@conditioning_router.get("/dependencies")
def get_dependencies(set_name: str, measures: list[DepMeasure] = Query(["eta2", "mi"])) -> DependencyResult:
    """Global matrices, computed once per (model, bank) and cached on disk; `mb` may come back
    status='pending' while a background task computes it."""

@conditioning_router.post("/dependencies/local")
def local_dependencies(set_name: str, req: LocalDependencyRequest) -> LocalDependencyResult:
    """req: conditions, focus column, direction ('source' | 'target'). Returns η² of focus -> all
    (or all -> focus) under the conditions, plus the global values for diffing."""

# backend/models.py
class DependencyMatrix(BaseModel):
    measure: Literal["pearson", "eta2", "mi", "mb"]
    directed: bool
    values: list[list[float | None]]        # [source][target], None on the diagonal
class DependencyResult(BaseModel):
    columns: list[str]; input_cols: list[str]; output_cols: list[str]
    matrices: list[DependencyMatrix]
    fidelity: dict[str, float]; status: Literal["ready", "pending"]
```

Also: switch `attribute().explained_share` to η² (conditioned on the current context, same
cost). Optionally replace the 5-point Gauss–Hermite in `pin_gain` with marginal quantiles, which
handles multimodal columns.

### 4.2 Frontend sketch (linked with the PCP in `Conditioner.vue`)

* **Axis ordering:** seriate the PCP axes so that strongly dependent columns are adjacent (optimal
  leaf ordering on 1 − max(η², MI)). This is the dimension-similarity ordering of Ankerst et al.,
  and the Blumenschein et al. study gives guidance on choosing an ordering strategy. Offer it as an
  "order by dependency" toggle that keeps the input/output split.
* **Dependency strip / matrix:** a compact T×T heatmap (reorderable, same order as the axes) in a
  side panel. Cell colour shows strength (η²). An MB "direct" outline or dot marks graph edges.
  Asymmetry shows as triangle halves. Hovering a cell highlights both axes in the PCP.
* **Axis-hover neighbourhood:** hovering an axis draws thin arcs above the PCP to its top-k partners,
  with width = η² and solid for MB-direct, dashed for indirect. While conditions are active, arcs
  show the **local** value and a ghost shows the global one, so dependencies that appear or vanish
  under the current conditions stand out (the s–y example).
* **Node-link view (optional tab):** force or radial layout of the MB graph, coloured by
  input/output. Clicking a node sets it as the attribution target.
* **Fidelity badge:** when corr error > 0.1 or reconstruction R² < 0.7, grey out the dependency
  layer with the tooltip "the UCQ model does not reproduce the data's dependencies well; values
  are unreliable".

## 5. Validation plan

1. **Unit tests** on the existing `tests/conftest.py` table (b, c depend on a; d is independent):
   η²(a→b) > 0.5, η²(d→·) < 0.05, MB(b–c | a) < MB(a–b). For a single-component bank, η² must equal
   ρ² and MB must equal the squared partial correlation exactly (closed-form check).
2. **Synthetic structure suite:** the `run_synth.py` table (linear, non-monotone, oscillating,
   interaction, XOR, isolated) scored by AUROC/AP against the marginal truth and the moral graph.
   Add a T = 50 version with a random sparse DAG and nonlinear links to test scaling.
3. **Benchmark generators:** for Styblinski–Tang and the polynomial sets with independent inputs,
   compare η²(x_i→y) to the analytic or MC Sobol indices (Spearman, plus calibration slope), and
   check that η² between inputs stays ≈ 0. `polynomial_gmm` has dependent, clustered inputs, which
   tests the mixture. The iUCAM harness (`benchmark/run.py`) could get a `--task dependencies` mode
   reusing `make_task` and `metrics.rank_metrics`.
4. **Model fidelity gate:** report model-vs-data corr error, reconstruction R² and model MI vs KSG MI
   with every run. The latent 4 result shows that without this gate the dependency layer can be
   confidently wrong.
5. **Calibration** (optional): magnitudes are attenuated by component width. Fit a per-dataset
   monotone map from model η² to binned empirical η² on the data, or shrink the bank covariances by
   a factor tuned on held-out reconstruction. Then show calibrated values.

## Appendix A — sources

* Kolchinsky & Tracey, *Estimating Mixture Entropy with Pairwise Distances*, Entropy 2017 —
  <https://arxiv.org/abs/1706.02419> (closed-form upper and lower bounds for Gaussian-mixture entropy
  and MI; the arXiv v4 corrects Sec. V of the journal version)
* Kraskov, Stögbauer, Grassberger, *Estimating Mutual Information*, PRE 2004 —
  <https://arxiv.org/abs/cond-mat/0305641> (KSG estimator used for the data baseline)
* Ince et al., *Gaussian-copula MI*, HBM 2017 — <https://pmc.ncbi.nlm.nih.gov/articles/PMC5324576>
  (cheap lower bound; misses strongly nonlinear structure — <https://github.com/robince/gcmi>)
* Friedman, Hastie, Tibshirani, *Sparse inverse covariance estimation with the graphical lasso*,
  Biostatistics 2008 — <https://arxiv.org/abs/0708.3517>
* Hill & Mukherjee, *Network-based clustering with mixtures of L1-penalized GGMs* —
  <https://arxiv.org/abs/1301.2194>; Lotsi & Wit, *High-dimensional sparse Gaussian graphical
  mixture model* — <https://arxiv.org/abs/1308.3381>
* Marrel, Iooss, Laurent, Roustant, *Calculations of Sobol indices for the Gaussian process
  metamodel* — <https://arxiv.org/abs/0802.1008>; Oakley & O'Hagan 2004 (probabilistic SA with GPs),
  as discussed in <https://arxiv.org/abs/1606.04273>
* Song, Nelson, Staum, *Shapley effects for global sensitivity analysis* (SIAM/ASA JUQ 2016);
  Iooss & Prieur, *Shapley effects for sensitivity analysis with correlated inputs* —
  <https://arxiv.org/abs/1707.01334>; Benoumechiara & Elie-Dit-Cosaque, kriging-based Shapley
  effects — <https://arxiv.org/abs/1801.03300>
* Sobol & Kucherenko / Kucherenko & Iooss, *Derivative-based global sensitivity measures* —
  <https://arxiv.org/abs/1412.2619>
* Álvarez, Rosasco, Lawrence, *Kernels for Vector-Valued Functions: a Review* (LMC) —
  <https://arxiv.org/abs/1106.6251>
* Zheng et al., *DAGs with NO TEARS* (if directed causal structure is ever wanted) —
  <https://arxiv.org/abs/1803.01422>
* Reshef et al., MIC equitability vs distance correlation — <https://arxiv.org/abs/1301.6314>
* Ankerst, Berchtold, Keim, *Similarity clustering of dimensions for an enhanced visualization of
  multidimensional data* (InfoVis 1998) — <https://bib.dbvis.de/uploadedFiles/180.pdf>; Peng et al.,
  *Clutter reduction in multi-dimensional data visualization using dimension reordering* (InfoVis
  2004) — <https://davis.wpi.edu/xmdv/docs/infovis04_clutter.pdf>; Blumenschein et al., *Evaluating
  reordering strategies for cluster identification in parallel coordinates* (CGF 2020) —
  <https://diglib.eg.org/handle/10.1111/cgf14000>

## Appendix B — "ucq deps" as Python dependencies

This reading is unlikely to be what was meant, but here is what I observed. On a fresh CPU-only
container, `uv sync --index-strategy unsafe-best-match` worked first time in about 2 min. It
installed `torch 2.10.0+cu128` and its CUDA wheels (triton and others; `.venv` is 8 GB) even though
no GPU is present. The test extras (`pytest`, `httpx`) are not in the lock, as `CLAUDE.md` notes,
and `tabulate` was needed only by my scripts. Two oddities in `ucq/models/gp_vae.py` would be cheap
to clean up:

* `from numba import np` should be `import numpy as np`.
* `from umap.layouts import tqdm` should come from `tqdm` directly.

Both make the UCQ package import numba and umap for no reason. An optional `[cpu]` extra pointing
torch at the PyTorch CPU index would cut the install size for CPU-only deployments. There is no
evidence of a real installation problem.
