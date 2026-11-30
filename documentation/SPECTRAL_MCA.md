# Spectra–profile MCA

Choose **MCA** in the dashboard Plot selector after opening a collection. Select
one enabled band, temperature or water vapor, a layer (default 0–2 km AGL), and
vertical bin spacing (default 50 m). Press **Compute MCA**. Computation reads
retrieval files and sondes only; no debug archives or solver execution are needed.
At least eight distinct eligible UTC days are required. Results are exploratory,
especially for small cohorts and rare vertical structures.

## Inputs

The page uses saved `obs_vector` radiances with `obs_flag=1`, actual `Xa` from each
retrieval, and its final temperature or water-vapor profile. Sonde departures and
retrieved departures subtract the same prior for each case. The default requires
QC 0; disable that option to include other structurally complete retrievals.
The exact catalog profile record/time is checked. Duplicate retrieval records
are not counted as independent cases. Exclusion reasons are displayed/exported.

Sondes are interpolated to uniform-height bin centers without extrapolation.
Each case must cover the entire selected layer. Exact T/q state ordering and
compatible physical units are required. Spectra must share the first eligible
case's grid within 0.001 cm-1; they are never spectrally interpolated. Channels
with missing radiance, invalid uncertainty or a sentinel forward calculation in
any included case are removed. The grid/validity intersection uses the entire
cohort; statistical centering/scaling/mode fitting uses training cases only.
This conservative common-channel selection can discard much of a problematic band.

Inputs are **observed radiances**, not final residuals and not prior innovations.
The final forward spectrum must not be substituted for F(Xa). The initial page
does not compute F(Xa), AK-smoothed sonde departures, or full-state MCA. T and q
are analyzed separately; associations can still reflect their physical covariance.

## Fit and validation

The seed partitions whole UTC days into training and holdout sets. The held-out
set contains at least three days. Neighboring days can still be related; this is
not a guarantee of independent synoptic episodes or a substitute for year holdout.
Optional annual and UTC-diurnal sine/cosine nuisance regressions are fitted on
training cases and applied unchanged to held-out cases, separately for each field.
All inputs are centered using training data (the intercept of that regression).

Spectral scaling options:

- **none:** covariance in radiance × profile units; large radiance variance dominates.
- **retrieval uncertainty:** divide each element by its fixed training RMS saved
  uncertainty. This is diagonal scaling, not whitening by a full error covariance.
- **standard deviation:** divide by its training spectral standard deviation.

Retrieved and sonde departures retain identical physical units. Their variances
are not independently normalized, so retrieval attenuation remains visible.
Uniform height bins receive equal weight. For a nonintegral layer/spacing ratio,
the final partial bin is omitted and the actual layer bounds are printed.

The numerical module `spectral_mca.fit_mca` computes the SVD of both training
cross-covariance matrices: spectra × sonde departures and spectra × retrieved
departures. The main plots use the **sonde MCA spectral vectors for both profile
fields**. Mode scores are divided by their training standard deviations. Modes
with numerical zero singular values are excluded. No PCA prefilter is applied.

## Plots

- Spectral loading: one sonde-anchored spectral mode; gaps are not connected.
- Shared-score profiles: separate training and held-out regression slopes for
  sonde and retrieved departures, in physical units per training spectral-score SD.
  Held-out slopes describe validation relationships; they are not trained predictions.
- Case scatterplots: the same spectral scores versus projections of both profile
  fields onto the same sonde profile vector. Hover identifies the sounding time.
- Difference profile: held-out retrieved minus sonde regression slopes, with a
  200-draw whole-day bootstrap interval conditional on the fitted mode. This does
  **not** include uncertainty from reselecting/refitting the MCA modes.
- Error covariance: Cov(scaled spectra, retrieved − sonde departures). A positive
  pixel means larger spectral anomalies accompany more positive retrieval errors.
  It is not a correlation or proof that a spectral element caused the error.
- Optional separate covariance maps, independent spectral/profile loading comparisons, and independent-MCA squared-covariance
  fractions. Independent mode numbers do not necessarily correspond. Fractions
  are not explained profile variance, DFS, or validation skill.

Held-out correlation measures spectral-score versus sonde-mode-score association.
Prediction skill uses a training-fitted scalar regression to predict the held-out
sonde mode score, relative to the training-mean baseline. Negative skill means
worse than baseline. Departure-profile RMSE is evaluated after the selected
nuisance removal; compare ordinary dashboard RMSE for absolute performance.

## Export and repeatability

Results remain in Streamlit session state; they are not automatically written to
a classification catalog. Download the ZIP to preserve `settings.json`, matched
`cases.csv` with the split and source paths, `exclusions.csv`, and `mca_arrays.npz`.
The NPZ contains paired input arrays, training/test masks, preprocessing models,
retained-channel mask, mode vectors, scores, singular values and covariance maps.
Full input wavenumbers correspond to input radiances; retained wavenumbers match
the MCA columns. A separate CSV exports selected-mode slopes and intervals.

Changing inputs/settings hides stale results. Pressing Compute MCA rereads source
files, including rerun retrievals; the page does not trust stale per-file caches.
For reproducibility in Python, import `fit_mca` and `mode_diagnostics` from
`spectral_mca`. Arrays use cases as rows and spectral elements/heights as columns.

```python
from spectral_mca import fit_mca, mode_diagnostics
result = fit_mca(radiances, retrieved_minus_prior, sonde_minus_prior,
                 utc_days, holdout=0.25, seed=42, scaling='none')
first_mode = mode_diagnostics(result, 0)
```

Agreement is a relationship diagnostic, not proof of accurate individual profiles.
Radiance noise is also propagated into retrieved profiles, and seasonal variation,
sonde drift/time mismatch, or auxiliary observations can affect the comparison.
Use held-out skill, ordinary error metrics, gain/AK diagnostics and targeted prior
or band experiments together before concluding that the prior discards information.
