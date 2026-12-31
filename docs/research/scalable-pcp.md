# Scalable parallel coordinates for the Conditioner: showing ALL rows

Status: research note, 2026-12-31. No source files changed. Benchmark scripts are in the
session scratchpad. They are not in the repo; see "Own measurements".

## TL;DR / recommendation

Draw **all rows as a binned line-density layer** instead of individual polylines. Use per-adjacent-axis-pair
2D histograms rendered as weighted ribbons. This is the approach of Novotný & Hauser 2006 and
Stumpfegger et al. 2022. The ribbons go into a **WebGL2 float accumulation buffer with log tone mapping**,
with a Canvas2D fallback. Put three density channels on top of each other:

1. **context**: all N rows, gray, computed once per axis order;
2. **selection**: the rows matching the current conditions, dark;
3. **posterior**: GP-VAE mixture samples binned the same way, orange, with opacity still encoding certainty.

The GP-VAE mean line, the ±σ band, the brushes, the handles and the attribution bars stay in the
existing SVG overlay, which then has fewer than about 300 elements.

Data path:
- The backend serves the context histograms first. They are small (under 1 MB gzipped), so the first
  paint is instant.
- In the background, the backend streams the full table as **column-major uint16 quantized binary**.
  For scivis that is 42 MB, against roughly 430 MB as JSON.
- A **Web Worker** holds the columns and computes the condition mask and the selection histograms on
  every brush. Measured: about 5–10 ms for the mask and about 60 ms for 69 histograms over 300k rows.
- Everything the renderer draws scales with the number of bins, not with N. The same code works for
  300k rows and, through the server-side histogram fallback, for tens of millions.

Effort: about **7–9 developer-days** for the full version. A Canvas2D-only MVP takes about 3 days.

## 1. Problem size

| | value | source |
|---|---|---|
| scivis_2025 rows | **300,000** (contest page: "more than 100,000 lines", ~100–150 MB CSV) | ParamInter paper [Kantz et al. 2025, §use case](https://arxiv.org/abs/2509.19202); [contest data page](https://sciviscontest2025.github.io/data); [Zenodo](https://zenodo.org/records/15189444) |
| columns | 70 = 6 inputs + 64 outputs (`DataConfig` defaults in `backend/datamans/config.py`; groups in `backend/col_defs.py`: 12 elements, 15 phase fractions, 17 phase temps, 4 deltas, 14 physical properties, 6 inputs) | code |
| polyline segments | 300k × 69 = **20.7 M** | |
| current PCP | 400 random rows from `GET /data/sample` (JSON), one SVG `<path>` per row, plus 48 mixture samples × 69 `<line>`s (3,312 elements) re-created on every `/conditioning/predict` | `Conditioner.vue` `init()`, `ConditionalPCP.vue` `drawData/drawPrediction` |
| plot width | ≥ 120 px per axis → **8,400 px** canvas for 70 axes (scrolls horizontally) | `drawStatic()` |

Two points matter for the design:

- **8,400 px is wider than the WebGL viewport and texture limit on some GPUs.** `MAX_VIEWPORT_DIMS` is
  often 8192. Our SwiftShader run at 8,400 px returned garbage timings. The renderer therefore has to
  **virtualize horizontally**: size the canvas to the visible scroll window and redraw on scroll. That
  redraw is cheap once rendering is binned.
- **The empirical conditional thins out fast.** `rowMatches` uses a window of at least ±3 % of the range
  per condition, i.e. 6 % of each axis. Over the uniformly sampled 6-D input hypercube, k input
  conditions leave about 300k × 0.06^k rows: k=1 → 18k, k=2 → 1.1k, k=3 → 65, k=4 → 4. This is exactly
  where the GP-VAE posterior helps, so the UI should show the empirical selection density and the model
  posterior next to each other, and fade the empirical layer when it has fewer than about 50 rows
  (see §6).

## 2. Own measurements

Setup: headless Chromium (Playwright), **software GPU (SwiftShader) on a 4-core container with no real
GPU**. The absolute GL and Canvas numbers are therefore pessimistic by one to two orders of magnitude.
Use them for ratios only. The CPU-side numbers (JS loops, numpy) are representative.

Data: synthetic, D = 70, uint16 column-major.

| experiment | result |
|---|---|
| Canvas2D, all rows as polylines (alpha 0.05), 1k / 10k / 50k rows | 136 / 1,196 / 5,802 ms per redraw (linear, ~0.12 ms per row) |
| WebGL2 instanced segments, additive into R32F, 10k / 50k / **300k** rows | 1.6 / 8.6 / **49 s** per frame (SwiftShader) |
| WebGL2 **binned ribbons** (instanced trapezoids weighted by count, R32F additive), 64 bins at 30 % fill (85k quads) / 64 bins fully dense (283k) / 128 bins at 30 % fill (339k) | **0.34 / 1.1 / 1.2 s** (SwiftShader), i.e. **~145× cheaper than raw lines** for 300k rows, independent of N |
| Canvas2D binned ribbons (Path2D bucketed into 16 alpha levels, 8,400 px wide) | 1.5 s (64 bins) / 4.0 s (128 bins). Software raster; the GPU-rasterized canvas in a desktop browser is much faster, but WebGL is still preferred |
| JS: 69 adjacent-pair 2D histograms over 300k rows (uint16 → shift to bin) | **57 ms** (same for 64, 128 or 256 bins) |
| JS: condition mask over 300k rows, 1 / 5 brushed columns | **4.2 / 9.8 ms** |
| numpy `bincount`: 69 adjacent pairs, 300k rows | ~0.3 s (≈4 ms per pair) |
| numpy: **all** 2,415 column pairs | 7.5 s → 40 MB (64 bins) / 158 MB (128) / 633 MB (256) raw u32. Precomputing all pairs is not worth it; compute a pair on demand when axes are reordered (4 ms) |
| payload: 69 adjacent pair histograms | 64 bins: 1.1 MB (0.27 MB gzipped); 128 bins: 4.5 MB (0.78 MB); 256 bins: 18 MB (2.3 MB) |
| payload: full table, 300k × 70 | float32 84 MB; **uint16 42 MB**; uint8 21 MB; **JSON ≈ 426 MB** (extrapolated from 20k rows = 28 MB). Synthetic random data doesn't compress; the real data (many zero phase fractions) should gzip much better (not verified, the dataset isn't available locally) |

Published numbers that agree with these:
- [BenchLines (TU Graz 2026)](https://courses.isds.tugraz.at/iaweb/projects/ws2025/iaweb-ws2025-g4-project-benchlines.pdf),
  10-D polylines on an M3 Pro, 10k rows: WebGPU 11 ms, **Canvas2D 14 ms**, Three-WebGL 22 ms,
  raw WebGL 27 ms, **SVG-DOM 68 ms**. Canvas2D is competitive with naive WebGL. SVG is only fine below
  about 100–1,000 lines. Extrapolating Canvas2D linearly to our 20.7M segments (≈230× their 90k)
  gives about **3 s per redraw**, which is not interactive.
- [Qarabash 2026 thesis, "GPU-Accelerated Visual Analytics for Alloy Screening"](https://www.diva-portal.org/smash/get/diva2:2079668/FULLTEXT01.pdf).
  Same domain: CALPHAD alloy data, 3M rows, 6 columns.
  - A JSON + Plotly baseline: 1M rows needs 3.7 s to initialize; **3M rows crashes the browser**.
  - A Float32Array binary transfer into a regl VBO with additive float32 accumulation and tone mapping:
    **~743 ms per full redraw on an M1**, for about 15M segments.
  - So the raw-line density approach on a laptop GPU is about 1 s per redraw at our size. That is fine
    for a cached layer, but too slow for brushing.
- [Stumpfegger et al. 2022, GPU-accelerated scalable PCP](https://www.cs.cit.tum.de/cg/research/publications/2022/gpu-accelerated-scalable-parallel-coordinates-plots/).
  Binned pairwise rendering, where cost depends on the viewport and bin count rather than N. Reported
  scales: 2.5M rows × 12 dims at about 0.5 s updates, and 2.7 billion points at about 4 s per frame.
- Novotný & Hauser 2006, binned focus+context (see §3): 0.1–0.2 s on 3M records × 16 dims in 2006
  ([slides](https://www3.cs.stonybrook.edu/~mueller/teaching/cse591_visAnalytics/Parallel%20Coordinate.pdf)).

## 3. Rendering options compared

| option | handles interactively (our 70 axes) | density / tone mapping | fit with the existing D3 overlay | notes |
|---|---|---|---|---|
| SVG, one path per row (today) | ~1k rows | none (8-bit alpha saturates) | native | DOM cost per element; plus 3.3k sample `<line>`s per predict |
| Canvas2D polylines, progressive render queue ([parcoords-es](https://github.com/BigFatDog/parcoords-es), [syntagmatic parcoords](https://syntagmatic.github.io/parallel-coordinates), [HiPlot](https://mindthemath.github.io/hiplot/parallel_plot.html), [Hermes](https://www.github.com/hkang1/hermes)) | 10k–50k with progressive drawing; 300k ≈ seconds | 8-bit alpha only, saturates | easy (canvas under SVG) | progressive rendering hides latency but not the cost; brushing redraws everything |
| [Plotly parcoords](https://plotly.com/python/performance/) (WebGL) | ~100k, with reports of freezes at 100k rows and `RangeError` above ~1M values ([plotly.js #1071](https://github.com/plotly/plotly.js/issues/1071), [forum](https://community.plotly.com/t/plotly-express-performance-of-huge-data-amount/31937)) | no | poor: closed chart, no custom posterior/attribution layers, about 3 MB bundle | built-in axis brushing is good; would mean rewriting the Conditioner interactions inside Plotly |
| WebGL2 / regl, **raw segments**, additive float buffer | all 300k: ~1 s per redraw on a laptop GPU (Qarabash), tens of ms on a discrete GPU (estimate) | yes, exact per-pixel line density | canvas under SVG | exact; per-row picking possible; brush redraw still scales with N·D. OK as a cached context layer |
| WebGL2, **binned ribbons** (recommended) | any N; draw cost ~69 × nnz(bins) ≤ 1.1M quads at 128 bins → a few ms on a real GPU | yes | canvas under SVG | cost depends on bins, not N; a bin-quantization look (128 bins ≈ 3.4 px on a 440 px axis, below perceptual resolution once tone-mapped) |
| deck.gl / three.js / [d3fc](https://github.com/d3fc/d3fc) WebGL series (three and d3fc are already dependencies) | fine for raw draw | not for float accumulation or custom tone mapping without custom layers | heavier | deck.gl's aggregation layers are map-oriented; using three only for a fullscreen quad + instanced mesh is possible but adds little over ~250 lines of raw WebGL2 |
| WebGPU compute (atomic binning on the GPU, as in Stumpfegger) | best scaling | yes | | still behind a flag on some Linux browsers (BenchLines §2); a later upgrade path, not the baseline |

## 4. Density / aggregation techniques (what to borrow)

- **Binned PCP with focus+context and outlier preservation**: [Novotný & Hauser, TVCG 2006](https://typeset.io/pdf/outlier-preserving-focus-context-visualization-in-parallel-5dh98ro97u.pdf).
  - Build a 2D histogram per adjacent axis pair and draw each non-empty bin pair as a shaded
    parallelogram.
  - Draw outliers (rows in low-count bins) as real polylines; this keeps rare alloys visible, which
    plain density hides.
  - This is the core of the recommendation. Outlier rows are cheap to pull from the worker's mask.
- **GPU accumulation + tone mapping**: high-precision textures and transfer functions
  ([Johansson et al., IV 2005](https://www.ifs.tuwien.ac.at/~mlanzenberger/teaching/ps/ws06/stuff/Johansso-IV2005.pdf);
  [Revealing structure in dense 2D](https://itn-web.it.liu.se/~jimjo94/papers/Revealing_Structure_in_Visualizations_of_Dense_2D_.pdf)).
  Accumulate in R32F (or RGBA32F for 3 channels), then map with `log1p(c)/log1p(max)` or a
  user-controlled gamma/exposure slider. Normalize per strip as well as globally, because strips with
  zero-heavy phase fractions would otherwise dominate.
- **Parallel coordinate density plots**: [Moustafa, WIREs Comp Stat 2011](https://doi.org/10.1002/wics.145)
  and Moustafa & Wegman 2006. These are kernel-smoothed versions of the same idea. A small Gaussian
  blur pass on the accumulation texture (or bilinear interpolation over bins) gets most of the visual
  benefit.
- **Continuous PCP**: [Heinrich & Weiskopf, TVCG 2009](https://pubmed.ncbi.nlm.nih.gov/19834230).
  Exact density for data defined on a continuous (meshed) domain. Not a good fit: our data are scattered
  hypercube samples with a 6-D input domain and no mesh. Mention it in the paper, don't implement it.
- **Illustrative PCP / bundling**: [McDonnell & Mueller, EuroVis 2008](https://www3.cs.stonybrook.edu/~mueller/papers/ktm-eurovis2008.pdf).
  Cluster-based bundling and halos. Readable, but it distorts the data and needs a clustering step.
  Possible later as a "simplified" mode, not for the default view.
- **Prebinned linked views at interactive rates**: [imMens](https://datavis.cs.columbia.edu/files/papers/immens.pdf)
  (50 fps brushing on billions of rows using precomputed data tiles) and
  [DenseLines](https://ar5iv.arxiv.org/html/1808.06019) (per-pixel normalized line density for a
  million series). Both show that binning + GPU stays interactive regardless of N.
- **Sampling + density hybrid** (recommended UX): density for everything, plus crisp polylines only for
  - the hovered or picked row(s),
  - outliers,
  - a small random subset of the *selection* (e.g. ≤ 200 rows), so users still see "real rows".

## 5. Data transfer

| format | scivis size | client cost | verdict |
|---|---|---|---|
| JSON `list[list[float]]` (today's `/data/`, `/data/sample`) | ≈ 426 MB | parse ≈ seconds, heavy GC; the 3M JSON baseline in Qarabash crashed the browser | ✗ for all rows |
| **raw column-major binary** (`application/octet-stream`) + small JSON meta (columns, n, per-column min/max, dtype) | f32 84 MB / **u16 42 MB** / u8 21 MB | zero-copy `new Uint16Array(buf, off, n)` per column; transferable to a worker | ✓ **recommended (u16)**. u16 quantization error is range/131,070, well below a pixel and fine for brushing. u8 (1/256 of range) is enough for display-only or for datasets over 1M rows |
| Arrow IPC (`pyarrow` + `apache-arrow` JS) | similar to f32 | zero-copy, typed, standard | ✓ alternative if more column types (strings, categories) are coming; adds a dependency on both sides (pyarrow is not in `pyproject.toml`) |
| server-side pre-binned adjacent-pair histograms | 0.3–2.3 MB gzipped (64–256 bins) | none | ✓ for **first paint** and as the **fallback for huge N** (where the client can't hold N × D) |

Compression: don't use Starlette `GZipMiddleware` for the 42 MB body. It compresses at level 9 on every
request and blocks a worker. Instead, compress once (gzip level 1–6, or brotli), cache the bytes on the
`ModelManager`, and send `Content-Encoding: gzip`. Precomputed all-pairs histograms are not worth it
(7.5 s, 40–630 MB). A single pair costs about 4 ms server-side and about 1 ms in the worker, so axis
reorder can compute pairs on demand.

## 6. Brushing and conditioning at scale

- **Worker-side bitmask filtering** (crossfilter-style without the library).
  - Conditions arrive as `[lo, hi]` in uint16 space and are compared with integer compares into a
    `Uint8Array` mask: 4–10 ms for 300k rows in JS.
  - Selection histograms take about 60 ms for 69 pairs, run off the main thread.
  - The existing 60 ms debounce in `Conditioner.vue` (`schedulePredict`) already fits.
  - Optional incremental trick: keep per-condition masks so that moving one brush only re-ANDs one column.
- **GPU-side filtering** (alternative): upload all columns as VBOs or a data texture and discard
  non-matching rows in the vertex shader. Only worth it for the raw-segment renderer. With binning, the
  CPU worker is simpler and fast enough.
- **Exact counts**: `matching_rows` becomes exact over all 300k rows, e.g. "1,132 / 300,000 rows
  match". Today it counts within the 400-row sample, which is often 0 once there are 2–3 conditions.
- **Server fallback** (N × D above ~100M cells, or before the columns have loaded):
  `POST /data/pcp-density` with the conditions returns the selection histograms (~0.3 s numpy).

## 7. Overlaying the GP-VAE posterior on the full-data density

`ConditionResult` already contains everything needed: `mean`, `std`, `samples`, `grid` + `density`
(per-column marginals), `prior_std`, `data_std` and `correlation`.

1. **Layer order** (back to front):
   - context density (all rows, light gray);
   - selection density (matching rows, dark gray / blue);
   - **posterior density** (orange): request more mixture samples, about 1–2k instead of 48, bin them
     client-side with the same bins, and draw them as a third accumulation channel. Keep the existing
     per-strip opacity = certainty (`confidenceOf`);
   - in SVG: the mean polyline + ±σ band (69 paths), conditioned handles and brushes, attribution bars.
   - Use one RGBA32F target with R = context, G = selection, B = posterior, then a composite shader
     with three tone maps. One pass, one texture per visible window.
2. **Per-axis mirrored violins** (the main UX gain):
   - left half: the empirical conditional (the 1D histogram of the selection, from the worker);
   - right half: the GP-VAE posterior marginal (`grid`/`density`).
   - Their agreement is a direct visual calibration check of the model. Where the empirical side
     thins out (fewer than about 50 rows, see §1), fade it and show "n = 23". The user then sees that
     the model is extrapolating.
3. **Sample size vs certainty**: optionally tint the selection density by the GP-VAE likelihood of each
   row under the current posterior (needs a backend scoring endpoint; it is O(N) per predict, so keep
   it optional).
4. **Posterior correlations**: `correlation[s][s+1]` per strip could drive a subtle strip-background hue.
   This is low priority; the hover panel already shows it.

## 8. Architecture sketch

### Backend (`backend/routers/data.py`, `backend/models.py`, `backend/datamans/modelman.py`)

- `GET /datasets/{set}/data/columnar/meta` → `ColumnarMeta {columns, input_cols, output_cols, n_rows,
  min[], max[], dtype, byte_order:'le', layout:'column-major', encoding}`.
- `GET /datasets/{set}/data/columnar?dtype=u16&columns=...` → `Response(media_type='application/octet-stream')`.
  The body is the column-major quantized array, built once and cached on the `ModelManager`
  (`_columnar_cache[dtype]` holding raw + gzipped bytes) from `self.cleaned` (float32 already). It does
  not need `load()`: it works from `load_data_file()` only, like `/conditioning/status`.
- `POST /datasets/{set}/data/pcp-density` with body
  `{columns: str[] (axis order), bins: 64|128|256, conditions?: ConditionSpec[], pairs?: [i,j][]}`.
  - Returns binary `u32[n_pairs][bins][bins]` plus a JSON header, or sparse COO when nnz is below
    25 %, together with the per-axis 1D histograms.
  - Without conditions the result is cached per (order, bins).
  - Implementation: quantize every column once to `uint8/uint16` bin ids (cached), then
    `np.bincount(qa*B+qb, minlength=B*B)` per pair.
- Tests in `tests/test_api.py`, in the style of the existing API tests (stubbed `get_manager`):
  - the byte length is n × d × 2;
  - dequantizing the first row reproduces it within the quantization tolerance;
  - the histogram total equals n, or the selection count with conditions.
- Then run `npm run generate-client`. Binary routes need `responseType: 'arraybuffer'` passed through
  the generated client's `RequestParams`, or one small hand-written `fetch` in `proc/columnar.ts`.

### Frontend

- `frontend/src/proc/columnar.ts` (new): fetches the meta and the binary, builds `Uint16Array` views
  per column, dequantizes (`min + q/65535*(max-min)`), and transfers the buffer to the worker.
- `frontend/src/proc/pcp-density.worker.ts` (new):
  - state: columns, axis order, bins;
  - messages: `setConditions` → `{count, mask-derived selection pair hists (Float32Array), 1D hists, outlier/sample row ids}`;
  - `setOrder` → recomputes only the changed pairs;
  - `binSamples(samples)` → posterior pair histograms;
  - everything is returned as transferables.
- `frontend/src/components/conditioning/pcp/DensityRenderer.ts` (new, about 250–350 lines of raw WebGL2):
  - instanced trapezoids `(strip, binA, binB, weight, channel)` with additive blending into RGBA32F
    (`EXT_color_buffer_float` + `EXT_float_blend`, falling back to RGBA16F);
  - a composite/tone-map pass with log or gamma, exposure, and per-strip or global normalization;
  - a viewport limited to the visible scroll window;
  - `Canvas2DDensityRenderer.ts` fallback (alpha-bucketed `Path2D`).
- `ConditionalPCP.vue` (changed):
  - a `<canvas>` absolutely positioned under the existing `<svg>`;
  - `drawData()` becomes `renderer.draw(context, selection, posterior)`;
  - mixture-sample `<line>`s move into the posterior channel; the mean/band/handles/brushes stay in SVG;
  - crisp polylines are drawn only for picked, outlier and sampled selection rows (≤ 300 paths);
  - redraw on horizontal scroll (virtualization);
  - new mirrored violins on the axes;
  - a small tone-map control (exposure slider + log/linear toggle).
- `Conditioner.vue` (changed):
  - replace `getDataSample(max_samples: 400)` with: server context histograms first, then
    `columnar.ts` loading with a progress indicator;
  - `matching_rows` comes from the worker's count;
  - `n_samples` goes from 48 to about 1,000 for the posterior density. Check `/conditioning/predict`
    latency: the samples are cheap Gaussian draws, but JSON size grows to 1,000 × 70 floats (≈ 1 MB);
    consider a `samples_dtype=binary` option or binning server-side (`posterior_hist` in the response).
- e2e (puppeteer suite): a "density layer drawn" pixel check, and "count matches after brush".

### Data flow

```
first paint:  POST pcp-density (no conds, cached)  ── ~0.3–1 MB ──▶ renderer.context
background:   GET columnar?dtype=u16              ── 42 MB (gz) ──▶ worker
brush/dblclick ─▶ worker.setConditions (5–70 ms) ─▶ renderer.selection + violins + count
              └▶ /conditioning/predict (existing)   ─▶ worker.binSamples ─▶ renderer.posterior
                                                     └▶ SVG mean/band/handles
(before columns arrive, or N·D too large: POST pcp-density with conds instead of the worker)
```

## 9. Alternatives and trade-offs

| alternative | pros | cons |
|---|---|---|
| A. Raw-segment WebGL density (Qarabash-style) | exact pixel density; per-row picking; no bin artifacts | redraw scales with N × D (≈1 s for a laptop GPU at 20.7M segments); 42 MB in VRAM; brushing needs a GPU filter and a full redraw |
| B. Server-only binned (no full transfer) | scales to any N; tiny payloads; no client memory | ~0.3 s round trip per brush move (plus network); no client-side outlier/crisp rows without extra endpoints |
| C. Better sampling only (stratified / outlier-preserving, 5–20k rows, Canvas2D) | smallest change (~1–2 days) | still not "all rows"; rare regions are still undersampled; empirical conditional counts stay wrong |
| D. Plotly parcoords | brushing comes for free | no density, can't host the posterior/attribution overlays, reported to struggle at 100k |
| E. WebGPU compute binning | fastest; histograms are built on the GPU too | browser support on Linux; more code; overkill for 300k |
| F. Arrow IPC instead of raw binary | standard and self-describing | extra dependencies (pyarrow, apache-arrow); no benefit for an all-numeric table |

Recommended path: build the binned design (sections 7–8) with the worker. Keep option B as the
automatic fallback, using the same endpoint. Option A can be a later "high-fidelity" toggle, because the
VBO upload of the u16 columns is shared.

## 10. Effort estimate (one developer)

| item | days |
|---|---|
| backend: columnar + meta + pcp-density endpoints, caching, tests, client regeneration | 1–1.5 |
| `columnar.ts` + worker (mask, pair/1D histograms, sample binning, reorder) | 1–1.5 |
| WebGL2 density renderer (instanced ribbons, RGBA32F accumulation, tone map, virtualization) | 2–2.5 |
| Canvas2D fallback | 0.5 |
| ConditionalPCP/Conditioner integration: layers, violins, crisp rows, exposure control, counts | 1.5–2 |
| e2e checks + perf validation on the real scivis file with a real GPU | 0.5–1 |
| **total** | **~7–9 days** |

MVP (about 3 days): server-side `pcp-density` (with conditions), Canvas2D binned ribbons for context and
selection, violins from the 1D histograms, exact counts. No worker or full transfer yet.

## 11. Open questions / risks

- Validate the payload, compression ratio and GPU timings on the **real** `alloy_data.txt` with a real
  GPU. All GPU numbers here come from SwiftShader or the literature.
- Zero-inflated output columns (phase fractions): a spike at 0 dominates the per-strip normalization.
  Use log tone mapping, and consider an optional "hide zeros" axis toggle or a separate zero bin
  drawn as a bar.
- Choice of bins: 128 is about the pixel resolution of a 440 px axis. Use 256 if the plot gets taller.
  Keep the bin count independent of the u16 quantization.
- Point conditions match nothing exactly in continuous data. The ±3 % window is arbitrary; expose it, or
  show the empirical layer as a kNN neighbourhood (k = 200) instead of a window.

## Sources

- SciVis Contest 2025 data: https://sciviscontest2025.github.io/data, https://zenodo.org/records/15189444
- Kantz et al., Parameter Space Analysis through Guided Visual Interpolations (300k samples): https://arxiv.org/abs/2509.19202
- BenchLines (SVG/Canvas/WebGL/WebGPU PCP benchmark): https://courses.isds.tugraz.at/iaweb/projects/ws2025/iaweb-ws2025-g4-project-benchlines.pdf
- Qarabash, GPU-Accelerated Visual Analytics for Alloy Screening (regl density PCP, 3M rows): https://www.diva-portal.org/smash/get/diva2:2079668/FULLTEXT01.pdf
- Stumpfegger et al., GPU-accelerated scalable PCP: https://www.cs.cit.tum.de/cg/research/publications/2022/gpu-accelerated-scalable-parallel-coordinates-plots/ ([PDF](https://www.cs.cit.tum.de/fileadmin/w00cfj/cg/Research/Publications/2022/scalable_parallel_coordinates/Scalable_Parallel_Coordinate_Plots_final.pdf))
- Novotný & Hauser, Outlier-preserving focus+context visualization in PC: https://typeset.io/pdf/outlier-preserving-focus-context-visualization-in-parallel-5dh98ro97u.pdf
- Heinrich & Weiskopf, Continuous parallel coordinates: https://pubmed.ncbi.nlm.nih.gov/19834230
- Johansson et al., Revealing structure within clustered PC displays (high-precision textures): https://www.ifs.tuwien.ac.at/~mlanzenberger/teaching/ps/ws06/stuff/Johansso-IV2005.pdf
- Moustafa, Parallel coordinate and parallel coordinate density plots: https://doi.org/10.1002/wics.145
- McDonnell & Mueller, Illustrative parallel coordinates: https://www3.cs.stonybrook.edu/~mueller/papers/ktm-eurovis2008.pdf
- imMens: https://datavis.cs.columbia.edu/files/papers/immens.pdf · DenseLines: https://ar5iv.arxiv.org/html/1808.06019
- Plotly performance / parcoords: https://plotly.com/python/performance/, https://github.com/plotly/plotly.js/issues/1071
- parcoords-es: https://github.com/BigFatDog/parcoords-es · HiPlot: https://mindthemath.github.io/hiplot/parallel_plot.html · Hermes: https://www.github.com/hkang1/hermes
