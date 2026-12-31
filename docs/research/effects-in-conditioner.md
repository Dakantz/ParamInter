# Bringing effect views (SHAP / gradients / sensitivity) into the Conditioner

Status: research note, no source files changed. Commit inspected: `b96d002`.
All `file:line` references are relative to the repo root.

## TL;DR

* Today **all "effect" information comes from the per-output LightGBM surrogates** (input → one
  output, `backend/datamans/modelman.py:173-203`). There is no effect computation on the GP-VAE
  apart from the uncertainty attribution panel (leave-one-out / pin-next / squared posterior
  correlation, `ucq/conditioning.py:261-351`).
* The GP-VAE conditioner already gives `E[target | any subset of columns]` and
  `Var[target | subset]` **in closed form** (`_target_moments`, `ucq/conditioning.py:226-259`).
  That makes two strong effect methods almost free: **exact Shapley values of the active
  conditions** on the posterior mean and variance (an on-manifold / observational Shapley value in
  the sense of Frye et al. and Aas et al.), and **analytic gradients of the posterior mean and std
  with respect to the condition values**.
* Recommended order: (1) condition-Shapley on mean + σ → (2) gradients and "nudge" glyphs on the
  PCP axes → (3) a surrogate-SHAP beeswarm restricted to the conditioned region, linked to the
  PCP → (4) a GP-VAE vs surrogate disagreement flag → (5, not recommended) porting SCA or
  gradient/SHAP-on-σ from `benchmark/`, which score at or below random on gas turbine.

---

## 1. Effect information that exists today

| What | Where | Model | Explains | Granularity |
|---|---|---|---|---|
| First-order SHAP beeswarm | `POST /datasets/{set}/effects/beeswarm`, `backend/routers/effects.py:201-228` | LightGBM `Booster` per output, `shap.TreeExplainer` (`effects.py:91-97`) | the surrogate's prediction of one output | per row, for a random sample (`max_samples`=200, `effects.py:83-88`); global importance = mean \|SHAP\| shown as a row label |
| SHAP interaction values (order 1, order 2 exact, order ≥3 Monte-Carlo Shapley interaction index) | `/effects/interaction`, `effects.py:231-258`; MC estimator `effects.py:105-153`; ranking `effects.py:156-198` | same LightGBM | same | per row for a sample, top-k combos by mean \|value\| |
| Interaction values on caller-supplied rows (such as an interpolation path) | `/effects/interaction-for-rows`, `effects.py:261-292` | same | same | per supplied row |
| KNN-interpolated background (prediction plus Σ\|SHAP\| on a var1×var2 grid) | `/effects/interaction-background`, `effects.py:295-354` | same | same | grid cell |
| "Sensitivity" of a data point | `POST /data-point/explanations/{idx}`, `backend/routers/datapoint.py:157-198` | LightGBM | finite difference of each output over a ±10 sweep of one input at a time, unit-normalised | per point and output. **Caveat:** the sweep is clipped to `[0, 100]` (`datapoint.py:181`), an alloy-percentage assumption that is wrong for gas turbine and other datasets |
| Sensitivity along interpolation paths | `include_explainations` in `datapoint.py:60,98-112` | LightGBM | mean of the above | per path step |
| Uncertainty attribution | `POST /conditioning/attribution`, `backend/routers/conditioning.py:58-73` → `GPVAEConditioner.attribute` (`ucq/conditioning.py:261-351`) | **GP-VAE conditioner** | posterior **std** of one target column under the current conditions: `condition_effect` (leave-one-out), `pin_gain` (expected σ after pinning, 5-point Gauss-Hermite), `explained_share` (ρ²) | per target and condition set |
| Benchmark attributors | `benchmark/attributors.py` | shallow heteroscedastic NN (`benchmark/uq_models.py:18-99`), VAE/GP-VAE | per-feature **input-noise** σ_x: SCA (`:76-110`), SmoothGrad on σ (`:138-146`), SHAP on σ (`:149-169`), GP-VAE leave-one-out conditioning (`:244-279`) | per test row, offline only |

Frontend consumers:

* `Effects.vue` → `components/panels/EffectsPanels.vue` (fetches at `:167-205`, builds rows at
  `:224`) renders `components/effects/BeeswarmChart.vue` (generic: props `rows: BeeswarmRow[]`,
  emits `hover-row(features[])` and `hover-point(index)`, `BeeswarmChart.vue:21-44`) and
  `ScatterplotMatrix.vue` (props at `:24`).
* `BeeswarmRow` (`components/effects/types.ts`) is already model-agnostic (`values`,
  `color_values`, `indices`, `features`, `mean_abs`). The beeswarm can be reused as-is.
* The Interpolator panels call `/explanations/{idx}` (`DatapointInterpolation.vue:132`,
  `DatapointGuide.vue:126`, `InterpolationSlider.vue:173`).

Gaps that matter for integration:

1. **LightGBM models exist only after a full `ModelManager.load()`** (`modelman.py:118-214`),
   which also fits UMAP/TSNE embeddings. The Conditioner deliberately avoids `load()`
   (`routers/conditioning.py:25-26`, `get_conditioner` at `modelman.py:247-257`). Any surrogate
   effect in the Conditioner needs a lazy `get_surrogates()` split out of `load()`. That is
   cheap: LightGBM trains in seconds and is cached under `lgbms/`.
2. The surrogates map **inputs → outputs only**. In the Conditioner the user can condition on
   outputs (for example the "Low NOx" preset, `Conditioner.vue:261-269`) and the target can be
   an input. Surrogate SHAP has nothing to say in that inverse direction. GP-VAE-based effects
   cover every direction.
3. The Conditioner throws away the row indices of its data sample
   (`Conditioner.vue:143-151`; `DataSample.indices` exists, `backend/routers/data.py:41-62`).
   Linking PCP lines to beeswarm dots needs those indices kept.

## 2. Maths that makes GP-VAE effects cheap

The conditioner's posterior for target column j given observed values v on columns o is a
tempered Gaussian mixture (`ucq/conditioning.py:134-155`):

```
w_k ∝ exp(β ℓ_k(v)),  ℓ_k = log N(v | m_k,o, S_k),  S_k = C_k,oo + diag(r)
μ_k(v) = m_k,j + c_kᵀ α_k,  α_k = S_k⁻¹ (v − m_k,o),  c_k = C_k,oj
σ²_k   = C_k,jj − c_kᵀ S_k⁻¹ c_k     (independent of v)
E[x_j|v] = Σ w_k μ_k,   Var = Σ w_k (σ²_k + μ_k²) − E²
```

**Gradient with respect to the condition values** (β held fixed; it is a bisection output,
`_temper` at `:121-132`), with g_k = S_k⁻¹ c_k and ∂ℓ_k/∂v = −α_k:

```
∂E/∂v   = Σ_k w_k g_k  −  β Σ_k w_k (μ_k − E) α_k
∂Var/∂v = Σ_k w_k 2 μ_k g_k − β Σ_k w_k (σ²_k + μ_k² − M₂) α_k − 2 E ∂E/∂v,   M₂ = Σ w_k(σ²_k+μ_k²)
```

The first term is the within-component regression slope. The second is the mixture moving its
mass to other latent components. All quantities are already computed inside `_target_moments`,
so it is cheaper still to set `v.requires_grad_(True)` there and call `torch.autograd.grad`
(one backward through K=3000 batched `o×o` solves, a few ms). Scale by `diff_j / diff_o` to get
physical units (`_normalise_conditions`, `:107-119`). For range conditions this is the
derivative with respect to the range centre. The derivative with respect to the width goes
through `r` and is a "what if I tighten this range" signal.

**Shapley values of the conditions.** Players are the active conditions C, and the value
function is `v(S) = E[x_j | conditions in S]` (or `Var[x_j | S]`). Because the conditioner gives
any subset in closed form, the exact Shapley value needs 2^|C| calls to `_target_moments` (one
Cholesky of K × |S|×|S| each). The current UI typically has |C| ≤ 6, which means ≤ 64 calls, on
the order of 0.1 s. Cap exact enumeration at |C| ≤ 10 and fall back to permutation sampling
above that. Efficiency gives Σφ = E[x_j|C] − E[x_j] (respectively Var[x_j|C] − Var[x_j]). The
whole shift, or the whole uncertainty reduction, is split additively and independently of order.
The existing `condition_effect` (`:314-322`) is the leave-one-out special case and is
order-dependent when conditions are redundant or interacting. This is exactly the observational,
"true to the data" Shapley value
([Chen, Janizek, Lundberg, Lee 2020](https://arxiv.org/abs/2006.16234)), computed on a learned
data manifold as advocated by
[Frye et al., ICLR 2021](https://arxiv.org/abs/2006.01272), with the closed-form Gaussian
conditionals that [Aas, Jullum & Løland 2021](https://arxiv.org/abs/1903.10464) use for
dependent features, here a Gaussian *mixture*. Using the variance or entropy as the value
function is the uncertainty-Shapley idea of
[Watson et al., NeurIPS 2023](https://arxiv.org/abs/2306.05724). For a Gaussian mixture,
variance is the natural cheap proxy for entropy.

**Per-row on-manifold SHAP (inputs → output).** The same machinery, applied per data row with
players = input columns and `v(S) = E[y | x_S = row_S]`, gives an observational SHAP beeswarm
*from the GP-VAE*. `_target_moments` already batches many observation vectors that share `o`
(`:226-259`): one Cholesky per subset, then all rows at once. For gas turbine (9 inputs, 512
subsets, 200 rows) this takes seconds and should be cached per (target, sample). For scivis-sized
input counts use permutation sampling (for example 64 permutations × d subsets).

## 3. Integration designs

Ranked by UX value per unit of cost. Costs assume gas turbine (11 columns, bank K=3000).

### #1 Condition-Shapley panel: "what did my conditions do to the target?" (mean and σ)

* **UX value: high.** It answers the question the Conditioner raises but cannot answer today:
  *why* did NOX's posterior move and shrink? Two signed bar rows per condition, "shift of mean"
  and "reduction of σ", which sum exactly to the observed change. Users can see, for example,
  that TIT accounts for 70 % of the NOX shift while AT is redundant given TIT, which
  leave-one-out hides. It works for any target (input or output), in any direction, without
  surrogates.
* **Backend:** add `GPVAEConditioner.condition_shapley(conditions, target, quantity=("mean","var"))`
  in `ucq/conditioning.py`, reusing `_normalise_conditions` and `_target_moments`. Then either
  extend `UncertaintyAttribution` with `shapley_mean: list[float|None]` and
  `shapley_var: list[float|None]` (index-aligned to `columns`, None for non-conditioned columns)
  and compute it inside `attribute()`, or add `POST /conditioning/effects`. Extending
  `attribute()` is simpler because the frontend already debounces, caches and invalidates stale
  responses for that request (`Conditioner.vue:184-231`). Cost: 2^|C| `_target_moments` calls;
  exact up to about 10 conditions. Regenerate `Api.ts`.
* **Frontend:** add a "Shapley" column (or a mode toggle "leave-one-out | Shapley") to
  `components/conditioning/UncertaintyAttribution.vue`, reusing its bar scale
  (`attributionCap`, `conditioning/types.ts:29-35`). Add a second bar to the PCP attribution
  glyph under each axis label (`ConditionalPCP.vue:159-188`). Hover linking already exists
  (`highlight`).
* **Tests:** additivity (Σφ = full change) and symmetry on the tiny synthetic GP-VAE in `tests/`.

### #2 Local gradients and "nudge" glyphs on the PCP axes

* **UX value: high.** At each condition marker (diamond or brush) on the PCP, draw a small arrow
  or tick: "moving this condition up raises / lowers E[target] by x per unit" (length = |∂E/∂v|
  times the axis span, colour = sign). A second glyph style shows ∂σ/∂v ("moving up makes the
  target more or less certain"). For free columns, the gradient of E[target] with respect to the
  column's value is the slope of the posterior regression (approximately the posterior
  correlation × σ_t/σ_k, already partly shown as `explained_share`). The arrow makes it
  actionable during a drag. Because the gradient includes the mixture-reweighting term, it
  correctly flags non-monotone regions, where the arrow flips as you brush.
* **Backend:** autograd through `_target_moments` (β detached) returns `d_mean`, `d_std` and
  optionally `d_std_dwidth` per conditioned column. Add these to the same attribution response.
  Cost is one backward pass, a few ms.
* **Frontend:** a new `drawEffectGlyphs()` in `ConditionalPCP.vue` on the existing
  `g.attr-layer` (`:84`), drawn next to the condition markers (`drawPrediction`, `:230-320`).
  Optional "ghost" preview: on hover over a glyph, draw the predicted mean line for v ± one
  gradient step, using the linearisation, so no extra request.
* **Caveat to state in the UI:** these are *observational* sensitivities (other free columns move
  with the data), not "hold everything else fixed" sensitivities.

### #3 Surrogate-SHAP beeswarm restricted to the conditioned region, linked to the PCP

* **UX value: medium-high**, but only when the target is an output. It shows the familiar SHAP
  beeswarm for the rows (or posterior samples) that satisfy the current conditions, which
  answers "inside my operating window, which inputs drive NOX on the model?". Hovering a beeswarm
  row highlights that axis on the PCP. Hovering a dot highlights its polyline. Hovering a PCP
  axis highlights the beeswarm row.
* **Backend:**
  * Split LightGBM loading out of `load()` into a lazy `ModelManager.get_surrogates()` (code moves
    from `modelman.py:173-203`) and use it from `effects.py:_tree_explainer` (`:91-97`) so the
    Conditioner never triggers UMAP.
  * Extend `EffectsRequest` (`backend/models.py:135-138`) with optional
    `filter: list[ConditionSpec]` (same tolerance rule as `rowMatches`,
    `ConditionalPCP.vue:56-65`: `|x−v| ≤ max(width/2, 3 % range)`), and/or `rows:
    list[list[float]]` for evaluating on GP-VAE posterior input samples. Samples are better when
    few real rows match, because the conditioner already returns `samples`
    (`ucq/conditioning.py:187-193`). `/interaction-for-rows` already supports arbitrary rows
    (`effects.py:261-292`). Cost: TreeSHAP on ≤ 400 rows × 9 features is tens of ms.
  * Optionally use the *full* dataset as TreeSHAP background but the filtered rows as foreground.
    Note that interventional TreeSHAP still explains relative to the global baseline.
* **Frontend:** move `BeeswarmChart.vue` and `effects/types.ts` to `components/shared/effects/`
  (or import them from `components/effects/` directly, since they have no dependency on
  `EffectsPanels`). Keep the row indices from `/data/sample` in `Conditioner.vue:143-151`. Add an
  optional `highlight_index` prop to `ConditionalPCP` for dot → line linking. Put the beeswarm
  as a fourth panel in `UncertaintyDetail.vue`, shown only when `column ∈ output_cols`.
* **Alternative (GP-VAE beeswarm):** compute the on-manifold per-row SHAP of section 2 for the
  same rows. That lifts the "outputs only" limitation and feeds #4.

### #4 Disagreement flag: surrogate vs GP-VAE

* **UX value: medium** for experts and model debugging. It is a trust signal: "the two models
  disagree about the sign or importance of TIT for NOX here, so treat the prediction with
  caution". It complements the posterior σ, which only reflects the GP-VAE's own uncertainty.
* **Getting the semantics right:** surrogate SHAP and partial derivatives are interventional
  ("true to the model"), while GP-VAE conditional effects with free inputs are observational
  ([Chen et al.](https://arxiv.org/abs/2006.16234)). A naive comparison flags correlation, not
  disagreement. For an apples-to-apples comparison:
  * Gradient flavour: pin **all** inputs at the posterior mean (or at matching rows) and compare
    `∂E_GPVAE[y | x]/∂x_i` (autograd, #2 machinery) with a central finite difference of the
    LightGBM booster. Use a step of a few percent of the range rather than the clipped ±10 sweep
    in `datapoint.py:176-182`. LightGBM is piecewise constant, so smooth it over a small window
    or use the average over the conditioned rows.
  * SHAP flavour: compare the rankings of interventional TreeSHAP (#3) and GP-VAE on-manifold
    SHAP over the same rows, using Spearman correlation per feature and sign agreement.
* **Backend:** `POST /conditioning/model-agreement` returning per-input `{surrogate, gpvae,
  sign_agree, rank_corr}`. Cost: d forward differences on LightGBM (trivial) plus one autograd
  pass, or the per-row SHAP of section 2 (seconds, so it needs caching).
* **Frontend:** a ⚠ marker beside an axis label in `ConditionalPCP.vue` plus a tooltip, and an
  "agreement" column in the attribution panel.

### #5 (not recommended now) Port SCA, SmoothGrad-on-σ or SHAP-on-σ from `benchmark/`

* These explain **input measurement noise** (σ_x) through a heteroscedastic NN, which is a
  different question from "what drives this posterior". On the app's own dataset they are at or
  below random: gas turbine at noise level 0.3 gives AUROC 0.37 / 0.48 / 0.40 / 0.51 for SCA
  Gaussian, SCA kNN, SmoothGrad on σ and SHAP on σ, against 0.68 for GP-VAE leave-one-out
  conditioning (`benchmark/results/summary.md:129-135`). The GP-VAE conditioner the Conditioner
  already uses is the best attributor in the repo's own benchmark, which argues for building
  effects on it (#1, #2) rather than importing a second model.
* Reusable pieces if needed later: `smoothgrad()` (`benchmark/attributors.py:47-54`) works
  unchanged on a differentiable `E[y | all inputs]` from the conditioner, and `sca_solve()`
  (`:57-66`) is model-agnostic.

### Further idea: counterfactual "how to get certain" suggestions (CLUE-style)

`pin_gain` already says *which* column to pin. A CLUE-like extension
([Antorán et al., ICLR 2021](https://arxiv.org/abs/2006.06848)) would use the #2 gradients to
search for the smallest change of condition values (or a new range) that lowers σ(target) below a
threshold while staying likely under the mixture (the log-likelihood term is already ℓ_k). The
result would be a suggested condition move drawn as a dashed diamond on the PCP. It builds on #2,
so it belongs later.

## 4. Ranking summary

| Rank | Design | Backend | Frontend | Compute | Value |
|---|---|---|---|---|---|
| 1 | Condition-Shapley on mean and σ | new method in `ucq/conditioning.py`, extend `UncertaintyAttribution` | extend `UncertaintyAttribution.vue` and the PCP attribution glyph | 2^\|C\| closed-form evals, ~0.1 s | answers "why did it move/shrink", any direction, additive |
| 2 | Gradients and nudge glyphs | autograd through `_target_moments` | `drawEffectGlyphs` in `ConditionalPCP.vue` | ms | direct guidance while dragging |
| 3 | Conditioned-region SHAP beeswarm with linking | lazy `get_surrogates()`, filter/rows on `/effects/beeswarm` | reuse `BeeswarmChart.vue` (move to shared), keep sample indices | tens of ms | familiar SHAP view in the operating window (outputs only) |
| 4 | Surrogate vs GP-VAE disagreement | `/conditioning/model-agreement` | ⚠ on axes | ms to seconds (cache) | trust and debugging |
| 5 | SCA / σ-SHAP from benchmark | port attributors | – | NN training | low (near random on gas turbine) |

Suggested first PR: #1 + #2 together. Both live in `GPVAEConditioner`, use the same response and
the same debounced frontend request path, and need no LightGBM or `load()`. Then #3 after
splitting the surrogates out of `load()`.

## Sources

* Chen, Janizek, Lundberg, Lee, *True to the Model or True to the Data?* (2020): https://arxiv.org/abs/2006.16234
* Frye et al., *Shapley explainability on the data manifold*, ICLR 2021: https://arxiv.org/abs/2006.01272
* Aas, Jullum, Løland, *Explaining individual predictions when features are dependent*, AIJ 2021: https://arxiv.org/abs/1903.10464
* Watson et al., *Explaining Predictive Uncertainty with Information Theoretic Shapley Values*, NeurIPS 2023: https://arxiv.org/abs/2306.05724
* Antorán et al., *Getting a CLUE: A Method for Explaining Uncertainty Estimates*, ICLR 2021: https://arxiv.org/abs/2006.06848
* Iversen et al., *Identifying Drivers of Predictive Aleatoric Uncertainty* (SHAP on the variance head; the "SHAP on σ" baseline in `benchmark/`): https://arxiv.org/abs/2312.07252
