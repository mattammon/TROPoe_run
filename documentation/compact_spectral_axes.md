# Compact spectral axes

Recent spectral lab heatmaps, the two DFS panels, spectral-element contribution
and residual plots, and the global coverage panel include **Show unused ranges**
(on by default). Disable it to remove unused intervals horizontally. Physical
wavenumber labels and hover values remain; dotted separators mark discontinuous
joins. Remaining intervals retain their relative widths. Gas overlays are clipped
and split, never connected across removed gaps. The global coverage panel keeps
the union of all displayed band intervals and updates its wavelength labels.

Heatmap support comes from included spectral bins, not finite diagnostic values.
Included zeros and undefined correlations remain; partially populated bins retain
their full width. Coverage definitions come from spectralBands.py; observation
plots use actual wavenumbers. Calculations and CSV exports are unchanged. Image
and HTML exports reflect the selected display. Plots without a wavenumber axis
(such as interval-comparison boxplots and vertical profiles) need no such toggle.
