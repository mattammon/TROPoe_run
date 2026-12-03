# Iteration explorer

Open **Plot → Iteration explorer**. Settings appear in the left sidebar, leaving the temperature/humidity plots, iteration arrows, and matrix plot together in a viewport-sized workspace. Each enabled collection band uses its existing dashboard color. Bands without archived debug states are listed as missing rather than shown as completed/stationary profiles.

## Data and iteration meaning

Run retrievals with debug archiving enabled. The page reads `RETRIEVAL_DEBUG_DIR`, selects a case, and defaults to the latest archived attempt for each band. Individual attempts can be changed under **Debug attempts / diagnostics**. The archived output from the same attempt supplies the state and observation coordinates; a companion is not borrowed from another retrieval. Xa and Y are checked against that output. Refresh after generating or replacing debug files.

Profiles show **Xn**, the state entering iteration n, not the proposed Xnp1. Iteration numbers are solver iteration numbers, not equivalent convergence progress between bands. The navigation uses the union of saved iterations. Missing states remain missing; no carry-forward or interpolation is performed. Final matches require both Xn and the saved kernel to match the archived final output using the existing spectral-lab tolerances.

## Profile views

- **Profiles:** native temperature (°C) and water-vapor mixing ratio (g/kg).
- **Departure from prior:** Xn − Xa, separately for each band's actual prior.
- **Change from previous iteration:** Xn − X(n−1). This is unavailable at iteration 0 and whenever n−1 is absent. It never bridges a missing iteration.

Dashed priors default on; radiosondes can be toggled independently. In difference views, all reference curves use the same subtraction as the retrieved profile: the prior is zero in prior-departure mode, and Xa − X(n−1) in previous-change mode. Radiosonde differences are band-specific dotted curves. Profile limits are fixed across available iterations. Difference axes have symmetric limits and a visible zero line. Turning off reference curves may reveal smaller iteration increments more clearly.

## Matrices

Choose Kij, Gain, Akern, Sa, SaInv, Sop, B, or SmInv and a band. Select T, q, or the full state. Matrices keep their native row/column conventions except Akern, which is transposed to output × input, consistent with upstream 09ab443 and the existing structure lab. Verify that convention for a modified solver. Constants fall back to iteration 0 only when no current-iteration file exists. Missing dynamic matrices produce an in-panel notice without suppressing profile plots.

**Difference** displays band A minus band B at the same iteration. Axes are matched using observation type and coordinate (1e-3 cm−1 tolerance for IR; 1e-8 for other coordinates) or variable and native height. Only their shared coordinates are displayed, without interpolation. Ambiguous matches and absent overlaps are rejected. Full-state differences involving unlabeled auxiliary states are disabled; choose T or q. Thus Ch1 versus Ch2 can have state-matrix differences, but generally has no overlapping IR rows for a Jacobian difference.

Matrix colors use one symmetric range across the displayed iterations. Nonfinite values and -777/-999/-9999 sentinel candidates are masked. The maximum-cells control displays a regular stride when matrices are large; it does not average matrix values, and the stride is reported below the figure. The color limit is computed from the full aligned matrices before stride sampling. Mixed-state matrices contain mixed units; their raw magnitudes are not normalized information fractions.

## Layout and navigation

The arrows and iteration selector update both plots locally without reloading files or rerunning Streamlit. Controls do not wrap at endpoints. Camera icons export the individual Plotly figures. Reset zoom restores the fixed axes. The embedded workspace adjusts to the available browser height and width; on extremely short windows or high browser zoom, enlarge the window or reduce zoom for readable axes. Large band legends scroll internally. Sidebar diagnostics do not push plots down the page.

No retrievals, classification catalogs, or source files are modified.

Archive lookup uses the sounding case minute recorded as `requested_case_time` in `run.json`, matching the spectral contribution lab. The retrieval timestamp (which may be rounded) is used only to select the companion output record within the configured tolerance. If no history loads, the main page reports the per-band lookup or reading errors.

Use **Matrix colorbar scale** to multiply the automatic symmetric limits across all iterations (including in matrix difference mode). For example, `0.1` brings out smaller values, `2` doubles the range, and `1` restores the default. Colors saturate outside the chosen limits; hover values are unchanged.
