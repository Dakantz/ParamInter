# Conditioner view — UX review and improvement options

Scope: `frontend/src/views/Conditioner.vue`, `frontend/src/components/conditioning/*`
(`ConditionalPCP.vue`, `UncertaintyDetail.vue`, `UncertaintyAttribution.vue`, `types.ts`),
`backend/routers/conditioning.py`, `ucq/conditioning.py`. Based on the code at `b96d002` and the
screenshots in `docs/screenshots/conditioner-*.png` and `frontend/e2e/screenshots/conditioner-mock-*.png`
(gas turbine, 11 columns; mock, 5 columns). No source files were modified.

Line references are `file:line` at that commit.

---

## 1. What works well

- **One view, one model, everything predicted.** Any column (input *or* output) can be conditioned,
  and every other column immediately gets a posterior. Inverse queries ("low NOx + high load → which
  inputs?") are first-class — this is the core value and should stay front and centre.
- **Cheap, rich backend payload.** `/predict` already returns per-column marginal densities on a grid,
  mixture samples, the full posterior correlation matrix, ESS and tempering β
  (`ucq/conditioning.py:164-219`). Several of the improvements below need *no backend change*.
- **Attribution is actionable.** "Most of the certainty comes from TEY … Fixing GTEP would reduce σ(NOX)
  most" (`UncertaintyAttribution.vue:3-22`) is exactly the "what should I measure/pin next" sentence
  users need. Caching + stale-dimming of attribution (`Conditioner.vue:184-231`,
  `UncertaintyAttribution.vue:224-227`) is good latency hygiene.
- **Mixture samples drawn as lines** are already a static form of Hypothetical Outcome Plots.

## 2. Current-state issues

### 2.1 Discoverability of conditioning gestures
| # | Issue | Where |
|---|---|---|
| D1 | The only explanation of brush / double-click is a paragraph of 11 px grey text in the side bar, far from the axes. Nothing on the axes themselves signals they are interactive (no cursor change, no hover affordance, no "+" or handle). | `Conditioner.vue:16-18` |
| D2 | The brush hit area is only ±11 px around the axis line, while the hover target is the full column (`step` wide). Users hover a column, the detail updates, they drag — and nothing happens because they missed the 22 px strip. | brush extent `ConditionalPCP.vue:116`, hover rect `:96-100` |
| D3 | Double click = point condition, drag diamond = move, double-click diamond = remove — three hidden gestures, only the last two documented, and only in an SVG `<title>` tooltip. A single click on the brush overlay silently *removes* an existing range condition (d3 brush clears on click). | `ConditionalPCP.vue:117-124, 135-139, 297-315` |
| D4 | Point vs range is encoded by "width = 0" and edited as "± range" number = half width. Turning a range into a point requires typing 0; turning a point into a range requires typing a half-width. Not discoverable, and `± range` shows half while the model/API uses full width. | `Conditioner.vue:23-26`, `types.ts:3-6` |
| D5 | The two presets are hard-coded to gas-turbine columns (`NOX`, `TEY`, `AT`, `TIT`) and fall back to arbitrary columns 0/1 on any other dataset, producing meaningless conditions. | `Conditioner.vue:36-38, 261-278` |

### 2.2 How conditions are shown / edited / removed
| # | Issue | Where |
|---|---|---|
| C1 | Range brushes are rendered with d3's default handle styling on top of the blue prediction error bar: in the screenshots the TEY brush appears as a purple box with grey "bracket" handles — it does not read as "this is my condition" (compare the clear red diamond for point conditions). | `ConditionalPCP.vue:131-134`; visible in `conditioner-attribution-nox.png` (TEY) and `conditioner-mock-conditioned.png` (b) |
| C2 | The axis sub-label switches from `σ 7.1` to just `conditioned` — the actual condition value/range is not shown on the axis; you have to look at the side bar. | `ConditionalPCP.vue:291-293` |
| C3 | Conditioned axes are not otherwise distinguished (no colored axis line / label), so with many columns it is hard to see which ones are fixed. | `ConditionalPCP.vue:101-109` |
| C4 | "Matching rows" uses an ad-hoc 3 %-of-range tolerance for point conditions, so with one point condition only "1 / 400 sampled rows match" — the grey data context almost vanishes (opacity 0.05) exactly when the user would like to see the nearby real data. The tolerance is not communicated. | `ConditionalPCP.vue:56-65, 216-228`, `Conditioner.vue:105-113` |
| C5 | Edits apply on `change` (blur/enter) only; no slider/stepper, no "lock" or "temporarily disable" a condition without deleting it (useful for what-if). | `Conditioner.vue:23-27` |

### 2.3 Uncertainty encoding
| # | Issue | Where |
|---|---|---|
| U1 | **Double / conflicting encoding.** Uncertainty is encoded by the *band width* (mean ± σ) **and** by the *opacity* of band, samples and mean line. Wide = uncertain = also faint, so the most uncertain columns nearly disappear (opacity floor 0.06 for the band, 0.2 for the mean). Absence reads as "no prediction" rather than "very uncertain". Opacity is also a weak channel for magnitude judgments. | `ConditionalPCP.vue:245-277` |
| U2 | **Segment opacity averages two axes.** `pair = (conf[s]+conf[s+1])/2` leaks the certainty of one column into its neighbours — a well-determined column next to a vague one looks half-certain. The encoding depends on axis order, which is arbitrary. | `ConditionalPCP.vue:249` |
| U3 | **Mean ± σ assumes unimodality.** The posterior is a Gaussian *mixture*; the mean line can run through a low-density gap between modes (e.g. the TAT axis in `conditioner-unconditioned.png`, where the data is bimodal around 550 and ~535). The density grid already returned by `/predict` is only used in the detail panel. | `ConditionalPCP.vue:241-290`, `UncertaintyDetail.vue:77-130` |
| U4 | `relUncertainty` is clipped to 1, so posterior wider than the data (e.g. CO, AP in the NOx screenshot, shown as "100 %") is indistinguishable from "exactly as uncertain as the data". | `types.ts:13-17` |
| U5 | Three different visual meanings of blue/red across panels (blue = prediction, blue = "pin gain", red = condition, red-blue diverging = correlation in `RdBu`). Correlation's `RdBu` red ≈ condition red. | `UncertaintyDetail.vue:177`, `types.ts:8-11` |
| U6 | Degenerate attribution text: when the target is itself point-conditioned (σ = 0) the panel prints "condition reduces σ by 0%", "pin next: −0%" for every row, and an axis 0–4 %. Should collapse to a single message. | `UncertaintyAttribution.vue` draw loop; `conditioner-mock-conditioned.png` |

### 2.4 Linking hover between PCP / detail / attribution
| # | Issue | Where |
|---|---|---|
| L1 | **Hover steals the detail.** The detail/attribution column follows `hover`, and every axis owns a full-height, full-step-width hover rect. Moving the mouse from the PCP down to the detail panels sweeps across axes and changes the detail column on the way — you often land on a different column than the one you wanted to inspect. There is no click-to-pin. | `Conditioner.vue:90-103, 253-256`, `ConditionalPCP.vue:94-100` |
| L2 | Two link types (`hover` changes the target, `highlight` doesn't) exist but behave differently per panel: bars panel emits `hover` (retargets), attribution emits `highlight` (doesn't), correlation panel emits nothing. | `UncertaintyDetail.vue:31-33, 147-150, 181` |
| L3 | Highlight in the PCP is only a thicker axis line + underline; hovering a row in the attribution doesn't show *what pinning that column would do* (e.g. preview the narrowed target band). | `ConditionalPCP.vue:147-157` |
| L4 | Three side-by-side 1-column-per-row lists (uncertainty bars, correlation, attribution) repeat the same column labels in the same order; with N columns that is 3×N rows of labels to scan, and they cannot be sorted. | `UncertaintyDetail.vue:21-33` |

### 2.5 Compare / undo / history
- No undo: a mis-click on a brush overlay deletes a range condition irrecoverably (D3).
- No way to keep a condition set while trying another one; no snapshot, no "A vs B" comparison.
- State is not in the URL (`route.params.setname` only, `Conditioner.vue:280`), so a configuration
  cannot be shared or bookmarked, and a reload loses it.

### 2.6 Layout at many columns (30–100+)
- Width is `max(container, 120 px × N)` → 100 columns = 12 000 px of horizontal scrolling, with the
  side bar and detail panels scrolling out of sync (`ConditionalPCP.vue:69`, `.cpcp-container
  overflow-x: auto` `:345-348`).
- Fixed axis order (conditioner column order = inputs then outputs, `Conditioner.vue:146-151`); no
  reordering, no grouping, no collapsing. The SciVis alloy set has ~70 columns in natural groups
  (`backend/col_defs.py`: elements, phase formations, phase temperatures, deltas, physical properties)
  that are not used here.
- Detail lists are `rowH = 18 × N` tall (`UncertaintyDetail.vue:135-136, 170-171`,
  `UncertaintyAttribution.vue:344-346`) → ~1.8 k px each at N = 100.
- Rendering is pure SVG with full teardown on every result: `samples × (N−1)` `<line>`s
  (48 × 99 ≈ 4.8 k) + bands + 400 data paths, all recreated per `/predict` (`ConditionalPCP.vue:230-277`).
  While brushing (one `/predict` per 60 ms debounce) this will drop frames at large N.
- Long column names (e.g. `Technical thermal expansion (1/K)(20.0-300.0°C)`) overlap at 120 px spacing;
  labels are horizontal and not truncated.

### 2.7 Latency feedback
- `/predict` progress is a tiny "updating..." line in the side bar (`Conditioner.vue:34`), nowhere near
  the plot being changed; the PCP shows the old result at full opacity, so during a brush the user
  cannot tell if what they see belongs to the current brush.
- `/predict` errors are only `console.error`ed (`Conditioner.vue:177-178`); the view silently keeps the
  last result.
- `GET /conditioning/status` trains the GP-VAE synchronously on first use (`routers/conditioning.py:23-35`)
  with only a static spinner and "can take a few minutes" — no progress, no ETA, request can time out
  behind a proxy.
- ESS / tempering β are shown as raw numbers (`Conditioner.vue:30-33`). They are the key *model
  reliability* signal ("the conditions are far outside the training data") but are not explained or
  surfaced as a warning.

### 2.8 Accessibility
- No keyboard path: brushes, diamonds and axis hover are mouse-only; no focusable elements in the SVG.
- Information in `<title>` tooltips only (attribution numbers, diamond instructions).
- Input vs output is encoded only by label colour (black vs orange `#c76b00`), and many texts are
  9–10 px grey (`#666`, `#777`) — below WCAG 1.4.3 contrast for small text in places.
- Uncertainty via opacity alone is hard for low-vision users; no textual summary / table fallback.
- Red (#d1495b) vs blue (#2f6db3) is colour-blind-safe-ish (deutan OK), but `RdBu` correlation reuses
  the same hue meanings.

---

## 3. Improvement options, ranked by impact / effort

Impact: H/M/L for how much it changes what users can do or understand. Effort: S (≤ ½ day),
M (1–3 days), L (≥ 1 week). Ordered by impact/effort ratio.

| Rank | Option | Impact | Effort | Backend change |
|---|---|---|---|---|
| 1 | Click-to-pin detail column, hover = preview only | H | S | no |
| 2 | Conditions drawn as first-class glyphs on axes + inline axis value; wider hit area; on-axis hints | H | S | no |
| 3 | Posterior density "violins" on each axis (replace σ error bar; drop segment-opacity) | H | S–M | no |
| 4 | Latency + reliability feedback (stale dimming, error toast, ESS warning) | M | S | no |
| 5 | Undo/redo + URL state | M | S | no |
| 6 | Unified, sortable per-column table (σ, corr, attribution) replacing 3 lists | H | M | no |
| 7 | Axis ordering & grouping (inputs/outputs, groups, by attribution/correlation), collapse | H | M | no (optional) |
| 8 | Snapshots & A/B compare of condition sets | H | M | no |
| 9 | Pin-preview ("what if I pin X") on hover of attribution row | M | M | small (optional) |
| 10 | Scale to 30–100+ columns: canvas layer, focus+context, top-k relevant axes | H | M–L | optional |
| 11 | HOP animation toggle | M | S | no |
| 12 | Dataset-driven presets / saved scenarios | L–M | S | optional |
| 13 | Keyboard & screen-reader support, contrast | M | M | no |
| 14 | Training progress for `/status` | M | M | yes |

### 1. Click-to-pin the detail column (H / S)
*Fixes L1, L2.* Hover sets a transient `preview` column; click on an axis label / bar row / attribution
row sets `pinned`. `detail_column = preview ?? pinned ?? mostUncertain`. Show a small pin icon on the
pinned axis label and "📌 NOX — click another axis to change, Esc to unpin" above the detail. Moving the
mouse down to the panels then no longer retargets (only preview-on-hover over the *label strip*, not the
full-height column rect).
- `Conditioner.vue`: replace `hover`/`last_hover` with `preview`/`pinned`; `detail_column` (`:90-103`).
- `ConditionalPCP.vue`: emit `select` on label click; restrict `mouseenter` to the label/header area
  (`:94-100`); draw pin marker.
- `UncertaintyDetail.vue`, `UncertaintyAttribution.vue`: unify on `preview` (hover) + `select` (click)
  events; correlation rows become interactive too.

### 2. First-class condition glyphs + affordances (H / S)
*Fixes D1–D4, C1–C3.*
- Style range brushes as a solid red bracket on the axis (fill COND_COLOR 0.25, 3 px red side bars, ‑ no
  default d3 handles), always drawn above the prediction layer; point conditions keep the diamond.
- Under the axis label show `= 6.01` or `150.7 – 163.0` in red instead of the word "conditioned"; make
  it click-to-edit (inline `<foreignObject>` input or a Vuetify `v-menu` with value / from–to fields and
  a point⇄range toggle).
- Colour the conditioned axis line red, add a small ✕ next to the label to remove.
- Widen the brush extent to e.g. `±min(step/3, 30)` px; on axis hover show a faint ghost brush handle
  and cursor `crosshair`; first-visit coach mark ("drag on an axis to condition, double-click for an
  exact value"), dismissable and stored in `localStorage`.
- Replace "click clears range" with an explicit ✕ (catch the empty `selection` in `'end'` and restore
  the brush unless Alt/✕ was used), or at least make it undoable (option 5).
- Side bar rows: replace "value / ± range" with a mode toggle (`= value` | `range [lo, hi]`) and
  `lo`/`hi` fields matching the model's full-width semantics; add a mini range slider.
- Files: `ConditionalPCP.vue` (`:96-139, 190-208, 291-316`), `Conditioner.vue` (`:15-29`),
  maybe a new `components/conditioning/ConditionEditor.vue`.

### 3. Density glyphs on the axes; drop the opacity encoding (H / S–M)
*Fixes U1–U4.* Literature: Feng et al. show that drawing uncertain values with their distribution as
density (so saliency matches confidence) works better than uniform marks in PCPs and scatterplots
([Feng et al. 2010, TVCG](https://pmc.ncbi.nlm.nih.gov/articles/PMC3179257)); Dasgupta et al.
categorise uncertainty in PCPs and warn that opacity also interacts with clutter
([Dasgupta, Chen, Kosara 2012](https://diglib.eg.org/items/f5cf2258-eee4-4b15-94eb-70a3fa957c90));
error-bar-style mean±σ is misread
([Correll & Gleicher 2014, "Error bars considered harmful"](https://doi.org/10.1109/TVCG.2014.2346298)).
Berger et al. visualise prediction uncertainty of a surrogate directly inside PCPs for parameter-space
exploration — the closest prior work to this view
([Berger, Piringer, Filzmoser, Gröller 2011](https://diglib.eg.org/items/723ad418-a766-40e7-8d8c-ca47bab1d60f/full)).

Sketch:
- On every axis draw the posterior marginal as a half-violin to the right of the axis using
  `result.grid[i]`/`result.density[i]` (already returned), width normalised per axis to e.g.
  `0.35 × step`; overlay the data histogram as a thin grey half-violin on the left — prior vs posterior
  at a glance (in the spirit of Influence Explorer's colour-coded histograms,
  [Tweedie et al. CHI '96](https://bibtex.github.io/CHI-1996-TweedieSDS.html)).
- Add 50 %/90 % HDI ticks (quantile ribbon) on the axis; drop the σ error bar.
- Between axes: keep the mixture-sample polylines (they convey joint structure), at a *constant*
  low opacity; remove the mean ± σ trapezoid band and per-segment `pair` opacity. Optionally keep the
  mean line but as a thin dashed line, or a "mode path" (argmax of density) for multi-modal posteriors.
- Show relative uncertainty in the sub-label as text + a tiny bar that can exceed 100 % (don't clip in
  `relUncertainty`, clip only the bar, add "›100 %").
- Alternative for low-numeracy audiences: quantile dot-plots on the axis (20 dots), shown to support
  better probabilistic estimates than densities
  ([Kay et al. CHI 2016](https://idl.uw.edu/papers/when-ish-is-my-bus)).
- Files: `ConditionalPCP.vue` (`drawPrediction`, `:230-318`), `types.ts` (`relUncertainty`, new
  `hdi(grid, density, q)` helper), `UncertaintyDetail.vue` bars (`:132-165`).

### 4. Latency and reliability feedback (M / S)
*Fixes §2.7.* Responsiveness matters for exploratory analysis: added latency (≥ 500 ms) measurably
reduces exploration breadth ([Liu & Heer 2014](https://idl.uw.edu/papers/latency)).
- While a `/predict` is in flight dim the prediction layer (`opacity 0.5`, CSS transition) and draw a
  thin indeterminate progress bar on top of the PCP; keep the brush itself at full opacity.
- Show `/predict` errors as a `v-snackbar` (Vuetify) with the server message.
- Turn ESS/β into a reliability badge: green (ESS ≥ 100), amber (tempered, β < 1: "conditions are
  unusual relative to the training data — posterior is widened"), red (ESS < 20). Tooltip explains.
- Consider `AbortController` on superseded requests instead of only discarding results.
- Optionally request a smaller payload while brushing (`n_samples: 24, grid_points: 60`) and the full
  one on brush `end`.
- Files: `Conditioner.vue` (`:30-35, 161-182`), `ConditionalPCP.vue` (prop `loading`).

### 5. Undo/redo + URL state (M / S)
*Fixes §2.5.* History is core to exploratory UIs
([Heer et al. 2008, Graphical histories](https://doi.org/10.1109/TVCG.2008.137)).
- Keep `history: Record<string, CondValue>[]` + cursor in `Conditioner.vue`; push on brush `end`,
  dblclick, input change, preset, clear. Ctrl+Z / Ctrl+Shift+Z and two buttons in the side bar.
- Serialise conditions + pinned column to the query string (`?c=NOX:20:10,TEY:155:0&t=NOX`) with
  `router.replace` (debounced); parse in `init`. Gives bookmarking/sharing for free.
- Files: `Conditioner.vue` only (+ route reading).

### 6. Unified per-column table (H / M)
*Fixes L4, U5, U6, and helps §2.6.* Replace the three parallel lists (`UncertaintyDetail.vue` bars +
corr, `UncertaintyAttribution.vue`) with one sortable table, one row per column:
`name | in/out | condition | σ/σ_data bar | corr with target (diverging, distinct palette e.g. PuOr) |
condition effect / pin gain bar | r²`. Sort by any column (default: pin gain for free, effect for
conditioned), filter (only free / only conditioned / top 15), row click = pin target, row hover =
highlight axis + pin-preview (option 9). Collapse the attribution to a single sentence when the target
is point-conditioned. A table lens style scales to 100 rows with sorting and a compact row height.
- New `components/conditioning/ColumnTable.vue`; `UncertaintyDetail.vue` keeps only the density panel;
  `UncertaintyAttribution.vue` keeps the summary sentences.

### 7. Axis ordering, grouping, collapsing (H / M)
Axis order dominates what a PCP reveals
([Heinrich & Weiskopf 2013 STAR](https://diglib.eg.org/handle/10.2312/conf.EG2013.stars.095-116);
dimension-reordering for clutter reduction, Peng, Ward & Rundensteiner 2004,
[doi:10.1109/INFVIS.2004.15](https://doi.org/10.1109/INFVIS.2004.15); similarity-based dimension
arrangement, Ankerst, Berchtold & Keim 1998,
[doi:10.1109/INFVIS.1998.729559](https://doi.org/10.1109/INFVIS.1998.729559)).
Options in a toolbar dropdown:
- *Inputs | Outputs* with a visible group separator and group header (current order, made explicit).
- *By dataset group* (`col_defs.py` groups for SciVis; extend `ManagerSettings` / `/data/column-types`
  which already exist for the Interpolator) with collapsible group headers: a collapsed group is drawn
  as one "summary axis" (e.g. the group's most uncertain column or a small multiple of mini-violins).
- *By relevance to target*: conditioned first, then free columns by `pin_gain` or |posterior corr| with
  the pinned target — the PCP then reads left→right as "what I fixed → what matters → the rest".
- *By correlation chain* (greedy TSP on 1 − |corr|) so neighbouring axes show coherent line bundles.
- Drag-to-reorder axis labels and per-axis invert (classic PCP interactions,
  [Siirtola 2000](https://doi.org/10.1109/IV.2000.859800)).
- Files: `ConditionalPCP.vue` (accept `order: string[]`, `groups?`; `x` domain at `:73`), `Conditioner.vue`
  (order state + toolbar), optionally `backend/routers/data.py` for group metadata.

### 8. Snapshots & A/B compare (H / M)
Users ask "what changes if I fix TIT instead of AT?". Following Gleicher's comparison taxonomy
(juxtaposition / superposition / explicit difference —
[Gleicher et al. 2011](https://doi.org/10.1177/1473871611416549)):
- "📷 Snapshot" stores `{name, conditions, result}` (result already in memory; no recompute).
- Compare mode: superpose snapshot A (grey violins + grey samples) under the current state B (blue) on
  the same axes; in the column table add Δmean and σ_B/σ_A columns (explicit difference), sortable.
- Snapshot chips in the side bar: click = restore, shift-click = set as comparison baseline.
- Files: `Conditioner.vue` (snapshots state), `ConditionalPCP.vue` (`baseline?: ConditionResult` prop,
  extra layer), `ColumnTable.vue`.

### 9. Pin-preview from attribution (M / M)
On hover of a free row in the attribution table, show on the target axis the *expected* posterior
width after pinning (`add_std` is already returned): a dashed narrower ribbon around the current mean
on the target axis + "σ 9.76 → 9.49". A "Pin at mean" button turns it into a real condition.
Exact preview of the full posterior would need a `/predict` call with the extra condition at the
column's posterior mean (cheap; reuse `predict`, can be cached like attribution).
- Files: `ConditionalPCP.vue` (preview layer), `Conditioner.vue` (`preview_pin` state),
  `UncertaintyAttribution.vue`/`ColumnTable.vue`.

### 10. Scale to 30–100+ columns (H / M–L)
- **Fit-to-width mode**: drop the 120 px minimum; with N > ~25 rotate axis labels −45° and truncate
  with ellipsis + tooltip; keep a horizontal *overview strip* (one tick per axis, coloured by
  conditioned / relative σ) as a scrollbar/minimap for focus+context.
- **Top-k relevant axes** (default when N > 30): show conditioned columns + the pinned target +
  top-k by pin gain / |corr|, with "+ 57 more" collapsed group; user can add axes from the table.
  Visual hierarchical dimension reduction is the classic reference
  ([Yang, Ward et al. 2003](https://doi.org/10.1109/INFVIS.2003.1249015)).
- **Rendering**: move data polylines and mixture samples to a `<canvas>` layer (or WebGL, e.g. regl)
  under an SVG axes/brush layer; redraw only the prediction layer on new results; draw data as a
  pre-binned density (continuous PCP, [Heinrich & Weiskopf 2009](https://doi.org/10.1111/j.1467-8659.2009.01467.x))
  so all rows can be shown, not only a 400-row sample.
- **Payload**: at N = 100 `correlation` is 10 k floats per call; send only the row of the pinned
  target (`?corr_for=NOX`) or float32/rounded values. `prior_std` is recomputed every call
  (`ucq/conditioning.py:173-175`) and can be cached on the conditioner.
- Detail table (option 6) with filtering replaces the three 1.8 k px lists.
- Files: `ConditionalPCP.vue` (split into `PCPCanvasLayer` + SVG overlay), `Conditioner.vue`
  (axis subset state), optionally `backend/models.py` / `ucq/conditioning.py` for slimmer payloads.

### 11. HOP animation toggle (M / S)
Animated draws (Hypothetical Outcome Plots) beat error bars/violins for judging joint/ordering
uncertainty across several quantities ([Hullman, Resnick, Adar 2015](https://doi.org/10.1371/journal.pone.0142444);
[Kale et al. 2019, HOPs for trends](https://doi.org/10.1109/TVCG.2018.2864909)). The 48 mixture samples
are exactly joint draws: a ▶ toggle that cycles one highlighted sample polyline every ~400 ms (others
faint) shows *co-variation* between columns that a static band cannot. No backend change.
- File: `ConditionalPCP.vue` (timer + class toggle on sample paths).

### 12. Dataset-driven presets / saved scenarios (L–M / S)
Hide the hard-coded gas-turbine presets unless the columns exist; better: generic presets
("low <first output>", "high <first output>", "median inputs") plus user-saved scenarios (snapshots,
option 8) persisted in `localStorage` per dataset, optionally per-dataset presets in the
`SETS_CONFIG_JSON` `DataConfig`.
- Files: `Conditioner.vue` (`:36-38, 261-278`); optionally `backend/datamans/config.py`.

### 13. Accessibility (M / M)
Checklist after Chartability ([Elavsky, Bennett, Moritz 2022](https://doi.org/10.1111/cgf.14522)):
- Make each axis a focusable `<g tabindex=0 role="slider">`-like control: ←/→ move between axes,
  ↑/↓ move a point condition (Shift = 10×), Enter = toggle condition at the posterior mean,
  Delete = remove, `[`/`]` widen/narrow range; announce "NOX, predicted 65.6 ± 9.8, 84 % of data spread"
  via an `aria-live` region.
- Encode input/output by shape as well as colour (e.g. "in"/"out" group header, axis label prefix),
  raise small text to ≥ 11 px and contrast ≥ 4.5:1, give the column table (option 6) proper `<table>`
  semantics as the non-visual fallback.
- Respect `prefers-reduced-motion` for HOPs.

### 14. Training progress for `/status` (M / M)
Make the conditioner build asynchronous: `POST /conditioning/build` starts a background task,
`GET /status` returns `{state: training, epoch, total_epochs}`; the frontend polls and shows a
determinate progress bar. Requires a progress callback in the training loop (`ucq/utils.py`
`train_vae_noiseless`) and a task registry in `ModelManager.get_conditioner`.
- Files: `backend/routers/conditioning.py`, `backend/datamans/modelman.py`, `ucq/utils.py`,
  `backend/models.py` (`ConditionerStatus`), regenerate `frontend/src/api/Api.ts`, `Conditioner.vue`.

---

## 4. Suggested sequencing

1. **Quick wins sprint (≈2 days):** 1 (pin), 2 (condition glyphs/affordances), 4 (latency/ESS),
   5 (undo + URL), 12 (hide wrong presets). All frontend-only, low risk, covered by the existing
   `frontend/e2e/conditioner.test.mjs` mock fixtures (extend them).
2. **Encoding sprint (≈3 days):** 3 (axis violins/HDI, remove opacity encoding), 11 (HOPs), 6 (table).
   Do a short think-aloud with 2–3 users comparing old vs new encodings on the gas-turbine set.
3. **Scale sprint (≈1–2 weeks):** 7 (ordering/grouping) + 10 (canvas, top-k, overview strip) on the
   SciVis 2025 alloy dataset (~70 columns, `col_defs.py` groups) as the driving case; 8 (compare).
4. **Backend follow-ups:** slim payload, cached `prior_std`, async training (14), optional pin-preview
   `/predict` (9).

## 5. Further references

- J. Heinrich, D. Weiskopf. *State of the Art of Parallel Coordinates.* EG STAR 2013. https://diglib.eg.org/handle/10.2312/conf.EG2013.stars.095-116
- J. Johansson, C. Forsell. *Evaluation of Parallel Coordinates: Overview, Categorizations and Guidelines.* TVCG 2016. https://doi.org/10.1109/TVCG.2015.2466992
- D. Feng, L. Kwock, Y. Lee, R. M. Taylor II. *Matching Visual Saliency to Confidence in Plots of Uncertain Data.* TVCG 2010. https://pmc.ncbi.nlm.nih.gov/articles/PMC3179257
- A. Dasgupta, M. Chen, R. Kosara. *Conceptualizing Visual Uncertainty in Parallel Coordinates.* CGF 2012. https://diglib.eg.org/items/f5cf2258-eee4-4b15-94eb-70a3fa957c90
- W. Berger, H. Piringer, P. Filzmoser, E. Gröller. *Uncertainty-Aware Exploration of Continuous Parameter Spaces Using Multivariate Prediction.* CGF 2011. https://diglib.eg.org/items/723ad418-a766-40e7-8d8c-ca47bab1d60f/full
- D. Weidele. *Conditional Parallel Coordinates.* IEEE VIS 2019 (short). https://arxiv.org/abs/1906.07716 — conditional *structure* (dimensions appearing under conditions), useful for the collapsible-group idea, not probabilistic conditioning.
- L. Tweedie, R. Spence, H. Dawkes, H. Su. *Externalising Abstract Mathematical Models* (Influence/Prosection Explorer). CHI 1996. https://bibtex.github.io/CHI-1996-TweedieSDS.html
- M. Sedlmair et al. *Visual Parameter Space Analysis: A Conceptual Framework.* TVCG 2014. https://doi.org/10.1109/TVCG.2014.2346321
- J. Hullman, P. Resnick, E. Adar. *Hypothetical Outcome Plots Outperform Error Bars and Violin Plots…* PLOS ONE 2015. https://doi.org/10.1371/journal.pone.0142444
- M. Kay, T. Kola, J. Hullman, S. Munson. *When(ish) is My Bus?* CHI 2016. https://idl.uw.edu/papers/when-ish-is-my-bus
- M. Correll, D. Moritz, J. Heer. *Value-Suppressing Uncertainty Palettes.* CHI 2018. https://doi.org/10.1145/3173574.3174216 — an alternative if colour (not opacity) must carry σ in the column table.
- L. Padilla, M. Kay, J. Hullman. *Uncertainty Visualization.* In Computational Statistics in Data Science, 2022 (review). https://osf.io/preprints/psyarxiv/ebd6r
- Z. Liu, J. Heer. *The Effects of Interactive Latency on Exploratory Visual Analysis.* TVCG 2014. https://idl.uw.edu/papers/latency
- J. Heer, J. Mackinlay, C. Stolte, M. Agrawala. *Graphical Histories for Visualization.* TVCG 2008. https://doi.org/10.1109/TVCG.2008.137
- M. Gleicher et al. *Visual Comparison for Information Visualization.* Information Visualization 2011. https://doi.org/10.1177/1473871611416549
- F. Elavsky, C. Bennett, D. Moritz. *How Accessible is My Visualization? Evaluating Visualization Accessibility with Chartability.* CGF 2022. https://doi.org/10.1111/cgf.14522

(DOIs not individually verified in this session for: Correll & Gleicher 2014, Peng et al. 2004,
Ankerst et al. 1998, Siirtola 2000, Yang et al. 2003, Heinrich & Weiskopf 2009, Kale et al. 2019,
Johansson & Forsell 2016, Sedlmair 2014, Correll et al. 2018, Padilla et al., Heer et al. 2008,
Gleicher 2011, Elavsky 2022 — titles/venues are standard; check links before citing in a paper.)
