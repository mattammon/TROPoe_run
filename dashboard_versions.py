"""Read-only comparisons of named retrieval archives on a common case cohort."""
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.colors import qualitative
from plotly.subplots import make_subplots
import streamlit as st

import dashboard_data as data
from catalog_retrievals import NAME


def parse_roots(current, entries):
    roots = {'Current': Path(current).expanduser().resolve()}
    for number, line in enumerate(entries.splitlines(), start=1):
        if not line.strip():
            continue
        label, _, folder = (part.strip() for part in line.partition('='))
        if not label or not folder or not Path(folder).expanduser().is_absolute():
            raise ValueError(f'Line {number}: use Version name = /absolute/output/path')
        root = Path(folder).expanduser().resolve()
        if label in (*roots, 'Radiosonde') or root in roots.values():
            raise ValueError(f'Line {number}: version names and folders must be unique (Current and Radiosonde are reserved).')
        roots[label] = root
    return roots


def archive_paths(root, excluded):
    """Do not mix files from a separately named archive into its parent version."""
    excluded = tuple(p for p in excluded if root in p.parents)
    for path in root.rglob('tropoeOutput_Ch*'):
        if path.suffix.lower() in ('.nc', '.cdf') and NAME.match(path.name) and path.is_file():
            resolved = path.resolve()
            if not any(p in path.parents or p in resolved.parents for p in excluded):
                yield path


@st.cache_data(ttl=600, max_entries=48, show_spinner=False)
def version_index(root, excluded, target_times, tolerance, band):
    path = Path(root)
    return data.read_index(path, target_times=target_times, tolerance_seconds=tolerance,
                           models=[band], paths=archive_paths(path, tuple(map(Path, excluded))))


def paired_errors(case_ids, versions, profiles, observations, variable, heights):
    """Match the dashboard's layer RMSE: common bin centers and no extrapolation."""
    errors = {version: [] for version in versions}
    common = []
    for case in case_ids:
        obs = observations.get(case, {})
        if variable not in obs:
            continue
        ref = data.interpolate(obs, variable, heights)
        if not np.isfinite(ref).all():
            continue
        row = {}
        for version in versions:
            profile = profiles.get((case, version), {})
            if variable not in profile:
                break
            error = data.interpolate(profile, variable, heights) - ref
            if not np.isfinite(error).all():
                break
            row[version] = error
        if len(row) == len(versions):
            common.append(case)
            for version, error in row.items():
                errors[version].append(error)
    return common, {v: np.asarray(rows) for v, rows in errors.items()}


def figure_pair(x_prefix=''):
    fig = make_subplots(rows=1, cols=2, shared_yaxes=True)
    for col, v in enumerate(('T', 'q'), 1):
        name, unit, _ = data.VARIABLES[v]
        fig.update_xaxes(title=f'{name} {x_prefix}({unit})', row=1, col=col)
    fig.update_yaxes(title='Height (km AGL)', row=1, col=1)
    fig.update_layout(height=410, margin=dict(t=20, b=45), legend=dict(orientation='h', y=1.03))
    return fig


def render_versions(cases, models, source, config, tolerance, read_profile, read_observation,
                    display_chart, download_table):
    st.subheader('Retrieval versions')
    st.caption('Compare saved output from different Jacobian or gamma configurations. '
               'Each named folder is matched independently by band and NetCDF retrieval time.')
    if cases.empty or not models:
        st.info('Select a collection with cases and enable at least one band.')
        return
    st.caption(f"Current: {source['root']}")
    defaults = getattr(config, 'RETRIEVAL_VERSION_DIRS', {})
    saved_entries = 'retrieval_version_entries'
    widget_key = '_retrieval_version_entries'
    if widget_key not in st.session_state:
        st.session_state[widget_key] = st.session_state.get(
            saved_entries, '\n'.join(f'{label} = {folder}' for label, folder in defaults.items()))
    def remember_entries():
        st.session_state[saved_entries] = st.session_state[widget_key]
    entries = st.text_area(
        'Additional version folders (one per line)',
        key=widget_key, on_change=remember_entries,
        placeholder='Original Jacobian = /data/tropoe_archive/original\nFixed gamma = /data/tropoe_archive/fixed_gamma',
        help='Use paths inside the dashboard host or container. Keep one configuration per folder.')
    try:
        roots = parse_roots(source['root'], entries)
    except (OSError, ValueError) as exc:
        st.warning(str(exc))
        return
    if len(roots) < 2:
        st.info('Add at least one archived output folder to compare with Current.')
        return

    a, b, c = st.columns(3)
    versions = a.multiselect('Versions', list(roots), default=list(roots))
    band = b.selectbox('Band', models)
    dates = c.date_input('Sounding date range (UTC)', (cases.sounding_time.min().date(),
                                                     cases.sounding_time.max().date()))
    if len(versions) < 2 or not isinstance(dates, (list, tuple)) or len(dates) != 2:
        st.info('Select at least two versions and both date endpoints.')
        return
    selected = cases.loc[cases.sounding_time.dt.date.between(*dates)]
    if selected.empty:
        st.info('No collection cases in the selected date range.')
        return
    bad = [str(roots[v]) for v in versions if not roots[v].is_dir()]
    if bad:
        st.warning('The dashboard cannot find: '+', '.join(bad))
        return
    a, b, c, d = st.columns(4)
    bottom = a.number_input('Layer bottom (km AGL)', min_value=0., value=0., step=.1)
    top = b.number_input('Layer top (km AGL)', min_value=.1, value=2., step=.1)
    spacing = c.selectbox('Vertical bin size (m)', [25, 50, 100, 200, 250, 500], index=1)
    offset = d.number_input('Maximum time offset (s)', min_value=0., value=float(tolerance), step=30.)
    if bottom >= top:
        st.warning('Layer top must exceed layer bottom.')
        return
    a, b, c = st.columns(3)
    baseline = a.selectbox('RMSE reference version', versions)
    good_only = b.checkbox('Only use QC 0 for RMSE', help='Other QC values remain visible in the profile overlays.')
    labels = dict(zip(selected.case_id, selected.sounding_time.map(data.case_label)))
    case = c.selectbox('Profile case', list(labels), format_func=labels.get)
    if st.button('Refresh version folders'):
        version_index.clear()

    profiles, observations, matches, problems = {}, {}, [], []
    times = tuple(t.isoformat() for t in selected.retrieval_time.drop_duplicates())
    with st.spinner(f'Matching {band} and loading profiles from {len(versions)} folders…'):
        for version in versions:
            root = roots[version]
            excluded = tuple(str(p) for p in roots.values() if root in p.parents)
            try:
                index, errors = version_index(str(root), excluded, times, offset, band)
                matched = data.match_cases(selected, index, [band], offset)
            except (OSError, ValueError) as exc:
                st.error(f'{version}: {exc}')
                return
            if not errors.empty:
                problems.extend(errors.assign(version=version).to_dict('records'))
            for row in matched.itertuples(index=False):
                item = dict(row._asdict(), version=version, qc_flag=np.nan, loaded=False)
                if row.file:
                    try:
                        profile = read_profile(data.signature(row.file), row.profile_index, row.matched_time,
                                               'auto', False)
                        profiles[row.case_id, version] = profile
                        item.update(qc_flag=profile.get('qc_flag', np.nan), loaded=True)
                    except (OSError, ValueError, KeyError, RuntimeError) as exc:
                        item['error'] = str(exc)
                matches.append(item)
        for row in selected.itertuples():
            if row.case_id != case and not all((row.case_id, v) in profiles for v in versions):
                continue
            try:
                path = data.sounding_path(row.sounding_file, Path(source['master']).parent, source.get('sonde_root', ''))
                observations[row.case_id] = read_observation(data.signature(path))
            except (OSError, ValueError, KeyError, RuntimeError) as exc:
                problems.append(dict(case_id=row.case_id, version='Radiosonde', error=str(exc)))

    table = pd.DataFrame(matches)
    colors = {v: qualitative.Plotly[i % len(qualitative.Plotly)] for i, v in enumerate(versions)}
    dashes = {v: ('solid', 'dash', 'dot', 'dashdot')[(i // len(qualitative.Plotly)) % 4]
              for i, v in enumerate(versions)}
    profile_fig = figure_pair()
    for col, variable in enumerate(('T', 'q'), 1):
        for version, profile in [(v, profiles.get((case, v), {})) for v in versions] + [('Radiosonde', observations.get(case, {}))]:
            if variable not in profile:
                continue
            sonde = version == 'Radiosonde'
            profile_fig.add_trace(go.Scatter(x=profile[variable], y=profile['z'], mode='lines',
                name=version, legendgroup=version, showlegend=not any(t.name == version for t in profile_fig.data),
                line=dict(color='#222' if sonde else colors[version], dash='dash' if sonde else dashes[version])),
                row=1, col=col)
    profile_fig.update_yaxes(range=[bottom, top])
    for col in (1, 2):
        visible = [float(x) for t in profile_fig.data if t.xaxis == ('x' if col == 1 else 'x2')
                   for x, z in zip(t.x, t.y) if bottom <= z <= top and np.isfinite(x)]
        if visible:
            low, high = min(visible), max(visible)
            margin = max(.05*(high-low), .05)
            profile_fig.update_xaxes(range=[low-margin, high+margin], row=1, col=col)
    st.markdown(f'**{band} profiles · {labels[case]}**')
    if profile_fig.data:
        display_chart(profile_fig, 'version_profiles')
    else:
        st.info('No readable profiles for this case.')
    st.dataframe(table.loc[table.case_id.eq(case), ['version', 'status', 'loaded', 'qc_flag',
                 'offset_seconds', 'n_matches', 'file', 'profile_index']], hide_index=True)

    used = {k: p for k, p in profiles.items() if not good_only or p.get('qc_flag') == 0}
    edges = np.linspace(bottom, top, max(2, int(np.ceil((top-bottom)*1000/spacing)))+1)
    heights = (edges[:-1]+edges[1:])/2
    result, scores = [], []
    rmse_fig = figure_pair('RMSE ')
    for col, variable in enumerate(('T', 'q'), 1):
        common, errors = paired_errors(selected.case_id, versions, used, observations, variable, heights)
        if not common:
            continue
        reference_rmse = float(np.sqrt(np.mean(errors[baseline]**2)))
        for version, error in errors.items():
            value = float(np.sqrt(np.mean(error**2)))
            result.append(dict(model=band, variable=variable, version=version, paired_cases=len(common),
                               rmse=value, delta_rmse=value-reference_rmse, bias=float(error.mean())))
            for cid, score in zip(common, np.sqrt(np.mean(error**2, axis=1))):
                scores.append(dict(case_id=cid, model=band, variable=variable, version=version, rmse=score))
            rmse_fig.add_trace(go.Scatter(x=np.sqrt(np.mean(error**2, axis=0)), y=heights,
                mode='lines', name=version, legendgroup=version, showlegend=not any(t.name == version for t in rmse_fig.data),
                line=dict(color=colors[version], dash=dashes[version])), row=1, col=col)
    st.markdown('**Paired accuracy against the radiosonde**')
    st.caption(f'Every version uses the same cases and heights for each variable. '
               f'Negative ΔRMSE means lower error than {baseline}. Temperature is in °C; water vapor is in g/kg.')
    if result:
        st.dataframe(pd.DataFrame(result), hide_index=True)
        display_chart(rmse_fig, 'version_vertical_rmse')
        download_table('Download paired case RMSE', pd.DataFrame(scores), 'version_case_rmse.csv', 'version_scores')
    else:
        st.info('No cases have valid profiles for every selected version over this layer. '
                'Check coverage, select fewer versions, or try a shallower layer.')
    with st.expander('Version coverage and matching details'):
        st.dataframe(table.groupby('version', sort=False).agg(cases=('case_id', 'size'),
                     matched=('file', lambda f: f.ne('').sum()), loaded=('loaded', 'sum'),
                     qc_0=('qc_flag', lambda q: q.eq(0).sum())).reset_index(), hide_index=True)
        if table.loc[table.loaded].groupby(['file', 'profile_index']).version.nunique().gt(1).any():
            st.warning('Some versions point to the same retrieval record. Check your folder paths and links.')
        if table.loc[table.loaded].duplicated(['version', 'file', 'profile_index']).any():
            st.warning('Some cases use the same retrieval record. Review the matches before treating cases as independent.')
        download_table('Download all matches', table, 'version_matches.csv', 'version_matches')
        if problems:
            st.dataframe(pd.DataFrame(problems), hide_index=True)
