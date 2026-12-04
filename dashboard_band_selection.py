"""Channel-2 band design in a common archived atmosphere."""
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from dashboard_spectral_coverage import intervals
from dashboard_spectral_lab import metadata_controls, scan_archive, single_attempt
from spectral_selection import experiment, gain, greedy, modes, uniform_rows


def configured_comparison(d, models, source_model):
    st.subheader('What does another configured band add?')
    baseline = st.multiselect('Bands already selected', models, key='selection_baseline')
    wn = d['wn']
    masks = {m: np.logical_or.reduce([(wn >= lo) & (wn <= hi) for lo, hi in intervals(m)])
             for m in models}
    selected = np.zeros(len(wn), dtype=bool)
    for m in baseline:
        selected |= masks[m]
    base = gain(d, np.flatnonzero(selected))
    source_ranges = intervals(source_model)
    rows = []
    for m in models:
        mask = masks[m]
        # Compare nominal range coverage separately from the observed row count.
        outside = any(not any(a <= lo and hi <= b for a, b in source_ranges)
                      for lo, hi in intervals(m))
        combined = selected | mask
        improvement = gain(d, np.flatnonzero(combined)) - base if np.any(mask & ~selected) else 0.
        rows.append({'Band': m, 'Usable elements': int(mask.sum()),
                     'Shared with selection': int((mask & selected).sum()),
                     'New elements': int((mask & ~selected).sum()),
                     'Extends beyond source definition': outside,
                     'Added variance reduction (pp)': 100 * improvement})
    st.dataframe(pd.DataFrame(rows).sort_values('Added variance reduction (pp)', ascending=False),
                 hide_index=True)
    st.caption('Values use only usable archived elements. A band extending beyond the source definition has a partial score. Identical wavenumber selections share one score even if their retrieval configurations use different cloud settings.')


def render_design(d, budget, models, model, chart):
    wn = d['wn']
    greedy_rows, increments = greedy(d, budget)
    order = np.arange(len(wn))
    selections = {'Greedy information gain': greedy_rows, 'Uniform wavenumber rank': uniform_rows(order, budget)}
    reference = pd.read_csv(Path(__file__).parent/'reference_data'/'oxford_zenith_optical_depth.csv')
    tau = np.interp(wn, reference.wavenumber, reference.H2O, left=np.nan, right=np.nan)
    if np.isfinite(tau).all():
        selections['Uniform H₂O optical-depth rank'] = uniform_rows(np.argsort(tau, kind='stable'), budget)
    selections['All usable elements'] = order
    scores, curves = [], []
    for name, rows in selections.items():
        s, fractions = modes(d, rows)
        scores.append({'Selection': name, 'Elements': len(rows),
                       'Target variance reduction (%)': 100 * gain(d, rows),
                       'IR full-state DFS': fractions.sum()})
        curves.extend({'Selection': name, 'Mode': i, 'Singular value': val, 'Modal DFS': f}
                      for i, (val, f) in enumerate(zip(s, fractions), 1))
    st.dataframe(pd.DataFrame(scores), hide_index=True)
    st.caption('Variance reduction is the additional reduction beyond shared auxiliary observations, averaged over native target levels as a percentage of each level’s original prior variance. IR DFS spans the full state and uses infrared observations alone. The absorption comparison samples ranks in the Oxford reference atmosphere.')
    configured_comparison(d, models, model)
    st.subheader('Greedy element selection')
    table = pd.DataFrame({'Pick': np.arange(1, budget+1), 'Wavenumber (cm⁻¹)': wn[greedy_rows],
                          'Reference H₂O τ': tau[greedy_rows], 'Added reduction (pp)': 100*increments,
                          'Cumulative reduction (%)': 100*np.cumsum(increments)})
    chart(px.bar(table, x='Pick', y='Added reduction (pp)', hover_data=['Wavenumber (cm⁻¹)', 'Cumulative reduction (%)']),
          'selection_gains')
    st.dataframe(table, hide_index=True)
    st.download_button('Download selected elements', table.to_csv(index=False), 'ch2_selected_elements.csv', 'text/csv')
    st.subheader('Vertical sensitivity overlap')
    choice = st.selectbox('Compare sensitivity profiles for', list(selections))
    available = selections[choice]
    rows = st.multiselect('Elements in cosine similarity matrix (cm⁻¹)', available.tolist(),
                          default=available[:min(12, len(available))].tolist(),
                          format_func=lambda j: f'{wn[j]:.2f}', max_selections=50)
    if rows:
        profiles = d['profiles'][rows]
        norms = np.linalg.norm(profiles, axis=1)
        unit = profiles / np.where(norms > 0, norms, np.nan)[:, None]
        labels = [f'{wn[j]:.2f}' for j in rows]
        chart(go.Figure(go.Heatmap(z=unit @ unit.T, x=labels, y=labels, zmin=-1, zmax=1,
                                   colorscale='RdBu_r')).update_xaxes(type='category').update_yaxes(type='category'),
              'selection_similarity')
    st.caption('Cosine similarity uses signed target-layer Jacobian profiles scaled by each level’s prior standard deviation. Magnitudes near one indicate parallel or opposite sensitivity to the same vertical contrast. Blank cells indicate zero sensitivity. Independent noisy measurements of a similar profile can still reduce uncertainty.')
    st.subheader('Independent infrared modes')
    chart(px.line(pd.DataFrame(curves), x='Mode', y='Modal DFS', color='Selection',
                  hover_data=['Singular value']), 'selection_modes')
    st.caption('Singular values s come from the observation-error and prior-whitened full-state Jacobian. Each mode contributes s²/(1+s²) DFS.')


def render_band_selection(cases, index, models, source, config, tolerance, chart):
    st.header('Channel-2 band selection')
    st.write('Choose the target layer and element budget to find wavenumbers that add independent information in a common atmosphere.')
    models = [m for m in models if m.startswith('Ch2_B')]
    if cases.empty or not models:
        st.info('Select cases and at least one Channel-2 band in the sidebar.')
        return
    root = st.text_input('Debug archive directory', value=getattr(config, 'RETRIEVAL_DEBUG_DIR', ''),
                         key='selection_root')
    if st.button('Refresh debug inventory', key='selection_refresh'):
        scan_archive.clear()
    try:
        inventory, issues = scan_archive(root)
    except OSError as exc:
        inventory = pd.DataFrame(columns=['attempt','work','case_minute','model','status','updated_ns'])
        issues = [{'error': str(exc)}]
    if issues:
        with st.expander('Debug discovery issues'):
            st.dataframe(pd.DataFrame(issues))
    frame = metadata_controls(cases, source, config)
    if frame.empty:
        st.info('No cases pass the filters.')
        return
    model = st.selectbox('Source Channel-2 retrieval', models, key='selection_source')
    selected = single_attempt(frame, inventory, index, model, tolerance)
    if selected is None:
        return
    analysis, _, _, _ = selected
    cols = st.columns(3)
    target = cols[0].selectbox('Target variable', ['Water vapor', 'Temperature'])
    lo = cols[1].number_input('Layer bottom (km AGL)', min_value=0., value=0.)
    hi = cols[2].number_input('Layer top (km AGL)', min_value=0., value=3.)
    z = analysis['meta']['z']
    levels = np.flatnonzero((z >= lo) & (z <= hi))
    if not levels.size or hi <= lo:
        st.info('Choose an increasing layer containing native retrieval levels.')
        return
    if target == 'Water vapor':
        levels += len(z)
    st.caption('All comparisons freeze the Jacobian, prior, cloud configuration and observation errors at the chosen iteration. Unit prior weight (γ = 1) measures local information. Validate promising subsets with retrievals and held-out soundings.')
    try:
        d = experiment(analysis, levels)
        budget = st.number_input('Element budget', min_value=1, max_value=len(d['wn']),
                                 value=min(12, len(d['wn'])))
        render_design(d, budget, models, model, chart)
    except (ValueError, np.linalg.LinAlgError, OSError) as exc:
        st.error('Band selection unavailable: '+str(exc))
