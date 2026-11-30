# Comparing the same spectral interval across retrieval bands

In Spectral contribution lab → Across cases, include the desired bands in
**Cohort bands** and compute cohort diagnostics. Expand **Compare the same
spectral interval across bands**, choose bands, interval endpoints and T or q,
then click **Compute interval comparison**. This reads the final-state-matched
iteration for each eligible case/band. Collection metadata and gamma/QC filters
apply. Altering the interval or cohort requires recomputation; switching the
plotted diagnostic, pairing mode or reference band does not.

Only actual infrared observations whose wavenumbers lie within the inclusive
interval enter the calculation. Display spectral bin width is irrelevant. A
band without observations there is unavailable, not zero. The coverage columns
report actual element counts and minimum/maximum observed wavenumbers (in the
case-level export). Counts and grids may differ even when interval limits match.

Default pairing retains identical case IDs across every selected band. Turning
it off allows different samples for raw distributions, but reference-band
differences still use case-ID-matched pairs. No missing bands are zero-filled.

Diagnostics:
- DFS: sum of G[j,i] K[i,j] over interval observations and selected native levels.
- Signed contribution: sum of Gain × innovation contributions to the selected
  native-level mean feature.
- Absolute contribution: sum of absolute individual-element contributions to
  that mean feature. This is not the absolute value of the signed interval sum.
- Absolute share: that absolute sum divided by the absolute contributions of all
  observations, including auxiliary observations, in that retrieval.

Vertical profiles apply the same definitions separately at each native level.
Profiles are not interpolated. Means weight cases equally and sample standard
deviations use n−1; singleton variability is undefined. Hover counts help identify
height levels represented by different samples. DFS sums depend on native grid;
inspect level counts before comparing totals between differing grids.

The panel supplies layer distributions with individual cases, overlaid mean
vertical profiles, paired case differences relative to a chosen reference band,
and CSV exports. A positive difference means larger influence in the compared
band, not necessarily greater accuracy. Contributions describe the proposal at
the final-matched iteration; DFS is a partition of the averaging-kernel diagonal.
Changes in other observations, prior, noise or damping change the gain applied
to the same interval. These comparisons are descriptive, not controlled
channel-removal experiments or evidence of causal accuracy improvement.
