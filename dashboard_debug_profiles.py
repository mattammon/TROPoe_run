"""Overlay the final retrieval saved by an archived debug attempt."""
from pathlib import Path

import numpy as np
import pandas as pd
import streamlit as st

import dashboard_data as data


def select_debug_profile(case, row, config, tolerance, read_profile, source, no_model):
    if not st.checkbox('Overlay a debug retrieval solution', key='profile_debug_enabled'):
        return None

    from dashboard_spectral_lab import scan_archive
    from spectral_debug import companion_in_attempt

    root = st.text_input('Debug archive directory', value=str(getattr(config, 'RETRIEVAL_DEBUG_DIR', '')),
                         key='profile_debug_root')
    if not root.strip():
        st.info('Enter the debug archive directory.')
        return None
    if st.button('Refresh debug attempts', key='profile_debug_refresh'):
        scan_archive.clear()
    try:
        inventory, issues = scan_archive(root)
    except OSError as exc:
        st.warning(str(exc))
        return None
    if issues:
        with st.expander('Debug archive discovery issues'):
            st.dataframe(pd.DataFrame(issues), hide_index=True)

    # The folder is keyed by requested sounding minute. The output record
    # inside it is keyed by retrieval time.
    minute = pd.to_datetime(row.sounding_time, utc=True).strftime('%Y%m%d%H%M')
    choices = inventory.loc[inventory.case_minute.eq(minute)].sort_values('updated_ns', ascending=False)
    if choices.empty:
        st.info('No archived debug attempts for this case.')
        return None
    labels = {a.attempt: f'{a.model} · {Path(a.attempt).name} · {a.status}'
              for a in choices.itertuples()}
    attempt = st.selectbox('Debug attempt', list(labels), index=None, format_func=labels.get,
                           key='profile_debug_attempt_'+str(case))
    if attempt is None:
        return None
    model = choices.set_index('attempt').loc[attempt, 'model']
    try:
        file, record, timestamp = companion_in_attempt(attempt, row.retrieval_time, tolerance, with_time=True)
        if not Path(file).name.startswith('tropoeOutput_'+model+'.'):
            raise ValueError('Archived output band does not match the selected attempt.')
        profile = read_profile(data.signature(file), record, timestamp, source, no_model)
        missing = [v for v in ('T', 'q') if v not in profile or not np.isfinite(profile[v]).any()]
        if missing:
            variables = ' and '.join(data.VARIABLES[v][0].lower() for v in missing)
            st.warning(f'No usable {variables} profile in this archived output.')
            if len(missing) == 2:
                return None
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        st.warning('Debug solution unavailable: '+str(exc))
        return None
    st.caption(f'Dash-dot lines show the saved solution from {Path(attempt).name}. '
               f'Output: {file} (record {record}).')
    return model, profile
