"""Inventory TROPoe files and compare usable T/q profiles with expected cases."""
from spectralBands import available_ch2_bands
import argparse
import csv
from shared_outputs import atomic_text, shared_output, shared_directory
import json
import logging
from pathlib import Path
import re
import signal
import subprocess
import sys
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import xarray as xr

from cloud_screening import dataset_times
from datetime_compat import utc_nanoseconds

LOG = logging.getLogger(__name__)
NAME = re.compile(r'^tropoeOutput_Ch(?P<channel>[12])(?:_B(?P<band>\d+))?\.')
FILE_FIELDS = ['file', 'channel', 'band', 'status', 'n_profiles', 'n_usable', 'size_bytes', 'modified_utc', 'error']
PROFILE_FIELDS = ['file', 'channel', 'band', 'profile_index', 'time', 'status', 'n_levels', 'n_finite_pairs', 'qc_flag', 'error']
CASE_FIELDS = ['case_id', 'sounding_time', 'retrieval_time', 'channel', 'band', 'status', 'n_matches', 'matched_file', 'profile_index', 'matched_time', 'offset_seconds', 'matching_files']


def time_values(values):
    """UTC nanoseconds explicitly: pandas may preserve us/ms input resolution."""
    return utc_nanoseconds(values)


def time_bounds(target_ns, sorted_profile_ns, tolerance):
    """Inclusive matching window shared by catalog, dashboard and to-do queue."""
    if not np.isfinite(tolerance) or tolerance < 0:
        raise ValueError('Tolerance must be finite and nonnegative')
    offset = int(tolerance * 1e9)
    return (np.searchsorted(sorted_profile_ns, target_ns-offset, side='left'),
            np.searchsorted(sorted_profile_ns, target_ns+offset, side='right'))


def profile_qc_flag(ds, time_dim, i):
    """Read scalar or time-dependent QC without changing structural completion."""
    if 'qc_flag' not in ds:
        return ''
    try:
        value = ds['qc_flag']
        if time_dim in value.dims:
            value = value.isel({time_dim: i})
        if value.size != 1:
            return ''
        number = float(value.values.item())
        return int(number) if np.isfinite(number) and number >= 0 and number.is_integer() else ''
    except (ValueError, TypeError, IndexError):
        return ''


def _file_row(path):
    ident = NAME.match(path.name).groupdict()
    return dict(file=str(path.resolve()), channel=int(ident['channel']), band=ident['band'] or '',
                status='unreadable', n_profiles=0, n_usable=0, size_bytes=0, modified_utc='', error='')


def _scan_one(path, targets, tolerance_ns):
    profiles = []
    row = _file_row(path)
    try:
        stat = path.stat()
        row.update(size_bytes=stat.st_size, modified_utc=datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat())
        with xr.open_dataset(path) as ds:
            times = dataset_times(ds)
            row['n_profiles'] = len(times)
            selected_indices = list(range(len(times)))
            if targets is not None:
                selected_indices = []
                for i, timestamp in enumerate(times):
                    if pd.isna(timestamp):
                        continue
                    value = pd.Timestamp(timestamp).value
                    pos = np.searchsorted(targets, value-tolerance_ns)
                    if pos < len(targets) and targets[pos] <= value+tolerance_ns:
                        selected_indices.append(i)
            if not selected_indices:
                row['status'] = 'outside_selection' if len(times) else 'empty'
                return row, profiles
            # Require an unambiguous time axis. Only read one profile at a time.
            time_dim = ds['time'].dims[0] if 'time' in ds and ds['time'].ndim == 1 else ds['time_offset'].dims[0]
            for i in selected_indices:
                t = times[i]
                pr = dict(file=row['file'], channel=row['channel'], band=row['band'], profile_index=i,
                          time='' if pd.isna(t) else pd.Timestamp(t).isoformat(), status='invalid',
                          n_levels=0, n_finite_pairs=0, qc_flag=profile_qc_flag(ds, time_dim, i), error='')
                try:
                    arrays = []
                    for name in ('temperature', 'waterVapor', 'height'):
                        da = ds[name]
                        if name != 'height' and time_dim not in da.dims:
                            raise ValueError(name+' lacks the time dimension')
                        if time_dim in da.dims:
                            da = da.isel({time_dim: i})
                        a = np.asarray(da.values, dtype=float)
                        if a.ndim != 1:
                            raise ValueError(name+' must be a vertical profile')
                        arrays.append(a)
                    temp, vapor, height = arrays
                    if not (temp.shape == vapor.shape == height.shape):
                        raise ValueError('T/q/height shapes differ')
                    pr['n_levels'] = len(height)
                    pr['n_finite_pairs'] = int((np.isfinite(temp) & np.isfinite(vapor) & np.isfinite(height)).sum())
                    if pd.isna(t) or len(height) < 2:
                        raise ValueError('Missing time or fewer than two levels')
                    if not np.all(np.isfinite(height)) or not np.all(np.diff(height) > 0):
                        raise ValueError('Invalid or non-increasing height grid')
                    if pr['n_finite_pairs'] == len(height):
                        pr['status'] = 'usable'
                        row['n_usable'] += 1
                    else:
                        pr['status'] = 'partial'
                        pr['error'] = 'Missing/nonfinite T or q values'
                except Exception as exc:
                    pr['error'] = '%s: %s' % (type(exc).__name__, exc)
                profiles.append(pr)
            row['status'] = ('empty' if not len(times) else 'usable' if row['n_usable'] == len(selected_indices)
                             else 'partial' if row['n_usable'] else 'no_usable_profiles')
    except Exception as exc:
        row['error'] = '%s: %s' % (type(exc).__name__, exc)
        row['status'] = 'unreadable'
        row['n_usable'] = 0
        profiles.clear()
    return row, profiles


def _scan_worker():
    """Run native NetCDF reads outside the catalog/dashboard process."""
    if sys.platform != 'win32':
        import resource
        _, hard = resource.getrlimit(resource.RLIMIT_CORE)
        resource.setrlimit(resource.RLIMIT_CORE, (0, hard))
    target_list, tolerance_ns = json.loads(sys.stdin.readline())
    targets = None if target_list is None else np.asarray(target_list, dtype=np.int64)
    print('ready', flush=True)
    for line in sys.stdin:
        path = Path(json.loads(line))
        print(json.dumps(_scan_one(path, targets, tolerance_ns)), flush=True)


def scan(root, target_times=None, tolerance_seconds=60., models=None, paths=None, progress=None):
    files, profiles = [], []
    paths = sorted(p for p in (root.rglob('*') if paths is None else paths)
                   if p.is_file() and p.suffix.lower() in ('.nc', '.cdf') and NAME.match(p.name))
    if models is not None:
        def model(path):
            ident = NAME.match(path.name).groupdict()
            return 'Ch1' if ident['channel'] == '1' else 'Ch2_B'+str(int(ident['band']))
        paths = [p for p in paths if model(p) in models]
    targets = None if target_times is None else np.sort(time_values(list(target_times)))
    if targets is not None and not len(targets):
        return files, profiles
    tolerance_ns = int(tolerance_seconds*1e9)
    LOG.info('Scanning %d retrieval files under %s', len(paths), root)
    if progress:
        progress(f'Scanning {len(paths):,} retrieval files…')
    worker = None

    def stop_worker():
        nonlocal worker
        if worker is None:
            return
        try:
            if worker.poll() is None:
                worker.terminate()
                try:
                    worker.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    worker.kill()
                    worker.wait()
        finally:
            try:
                worker.stdin.close()
            except BrokenPipeError:
                pass
            worker.stdout.close()
            worker = None

    try:
        for number, path in enumerate(paths, 1):
            if progress and (number == 1 or number % 25 == 0 or number == len(paths)):
                progress(f'Validating retrieval file {number:,}/{len(paths):,}: {path.name}')
            if worker is None:
                worker = subprocess.Popen(
                    [sys.executable, '-u', '-c', 'from catalog_retrievals import _scan_worker; _scan_worker()'],
                    cwd=Path(__file__).resolve().parent, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    text=True, encoding='utf-8')
                init = (None if targets is None else targets.tolist(), tolerance_ns)
                try:
                    worker.stdin.write(json.dumps(init)+'\n')
                    worker.stdin.flush()
                    ready = worker.stdout.readline().strip()
                except BrokenPipeError:
                    ready = ''
                if ready != 'ready':
                    raise RuntimeError('NetCDF scan worker could not start; check Python and NetCDF dependencies')
            LOG.info('[%d/%d] %s', number, len(paths), path)
            try:
                worker.stdin.write(json.dumps(str(path.absolute()))+'\n')
                worker.stdin.flush()
                response = worker.stdout.readline()
            except BrokenPipeError:
                response = ''
            if response:
                row, found = json.loads(response)
                profiles.extend(found)
                if row['status'] == 'unreadable':
                    # Give the next file a fresh reader after a native library error.
                    stop_worker()
            else:
                code = worker.wait(timeout=5)
                row = _file_row(path)
                reason = signal.Signals(-code).name if code < 0 else f'exit code {code}'
                row['error'] = f'NetCDF scan worker stopped while reading file ({reason})'
                stop_worker()
            if row['error']:
                LOG.warning('%s: %s', path, row['error'])
                if progress and row['status'] == 'unreadable':
                    progress(f'Could not read {path.name}; continuing scan ({row["error"]})')
            files.append(row)
    finally:
        stop_worker()
    return files, profiles


def expected_cases(manifest, profiles, bands, include_ch1, category, tolerance):
    from dashboard_classification import read_selection_manifest
    frame = read_selection_manifest(manifest)
    needed = {'case_id', 'sounding_time', 'retrieval_time', 'category'}
    if not needed.issubset(frame):
        raise ValueError('Manifest requires '+', '.join(sorted(needed)))
    cases = (frame.loc[frame.collection_selected.eq(True)] if 'collection_selected' in frame
             else frame.loc[frame.category == category]).to_dict('records')
    configurations = ([(1, '')] if include_ch1 else []) + [(2, str(b)) for b in sorted(set(bands))]
    index = {}
    for p in profiles:
        if p['time']:
            timestamp = pd.to_datetime(p['time'], utc=True, errors='coerce')
            if pd.notna(timestamp):
                index.setdefault((int(p['channel']), str(p['band'])), []).append((timestamp.value, p))
    for key, entries in index.items():
        entries.sort(key=lambda entry: entry[0])
        index[key] = (np.array([value for value, _ in entries], dtype=np.int64), [profile for _, profile in entries])
    rows = []
    for case in cases:
        target = pd.to_datetime(case['retrieval_time'], utc=True, errors='coerce')
        for channel, band in configurations:
            row = dict(case_id=case['case_id'], sounding_time=case['sounding_time'], retrieval_time=case['retrieval_time'],
                       channel=channel, band=band, status='missing', n_matches=0, matched_file='', profile_index='',
                       matched_time='', offset_seconds='', matching_files='[]')
            if pd.isna(target):
                row['status'] = 'invalid_target_time'
            else:
                times, records = index.get((channel, band), ([], []))
                start, stop = time_bounds(target.value, times, tolerance)
                matches = [(records[i], (times[i]-target.value)/1e9) for i in range(start, stop)]
                good = [(p, d) for p, d in matches if p['status'] == 'usable']
                row['n_matches'] = len(good)
                row['matching_files'] = json.dumps(sorted({p['file'] for p, _ in matches}))
                if good:
                    p, delta = min(good, key=lambda x: (abs(x[1]), x[0]['file'], x[0]['profile_index']))
                    row.update(status='complete' if len(good) == 1 else 'duplicate', matched_file=p['file'],
                               profile_index=p['profile_index'], matched_time=p['time'], offset_seconds=delta)
                elif matches:
                    row['status'] = 'invalid_output'
            rows.append(row)
    return rows


def completed_by_band(cases, profiles, bands, include_ch1, has_manifest):
    """Count matched cases, or distinct usable profile times without a manifest."""
    counts = {('Ch1' if channel == 1 else 'Ch2_B'+str(band)): set()
              for channel, band in (([(1, '')] if include_ch1 else []) +
                                    [(2, b) for b in sorted(set(bands))])}
    for row in (cases if has_manifest else profiles):
        key = 'Ch1' if int(row['channel']) == 1 else 'Ch2_B'+str(row['band'])
        counts.setdefault(key, set())
        if has_manifest and row['status'] in ('complete', 'duplicate'):
            counts[key].add(row['case_id'])
        elif not has_manifest and row['status'] == 'usable':
            counts[key].add(row['time'])
    return {key: len(values) for key, values in counts.items()}


def write_csv(path, fields, rows):
    with shared_output(path, catalog=True) as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def scan_inventory(root, out, progress=None):
    """Reuse structurally scanned profiles if the source file is unchanged."""
    if progress:
        progress('Checking the saved inventory and retrieval filenames…')
    summary_path = out/'summary.json'
    try:
        previous = json.loads(summary_path.read_text())
        if previous.get('scan_schema') != 2 or previous.get('retrieval_dir') != str(root.resolve()):
            raise ValueError('Different or older inventory')
        old_files = pd.read_csv(out/'files.csv', keep_default_na=False)
        old_profiles = pd.read_csv(out/'profiles.csv', keep_default_na=False)
        if not set(FILE_FIELDS).issubset(old_files) or not set(PROFILE_FIELDS).issubset(old_profiles):
            raise ValueError('Incomplete inventory fields')
        previous_files = {row['file']: row for row in old_files.to_dict('records')}
        if len(previous_files) != len(old_files) or not set(old_profiles.file).issubset(previous_files):
            raise ValueError('Inventory file rows disagree')
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        LOG.info('Full catalog scan (%s)', exc)
        files, profiles = scan(root, progress=progress)
        return files, profiles, 0
    current = sorted((p for p in root.rglob('*') if p.is_file() and p.suffix.lower() in ('.nc', '.cdf') and NAME.match(p.name)),
                     key=str)
    unchanged, changed = set(), []
    for path in current:
        resolved = str(path.resolve())
        old = previous_files.get(resolved)
        stat = path.stat()
        modified = datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat()
        # Retry previously unreadable files on refresh, even if metadata is unchanged.
        if old and old['status'] != 'unreadable' and int(old['size_bytes']) == stat.st_size and old['modified_utc'] == modified:
            unchanged.add(resolved)
        else:
            changed.append(path)
    if progress:
        progress(f'{len(unchanged):,} unchanged files; {len(changed):,} new or changed files to validate…')
    refreshed_files, refreshed_profiles = scan(root, paths=changed, progress=progress) if changed else ([], [])
    files = sorted((row for path, row in previous_files.items() if path in unchanged), key=lambda row: row['file'])+refreshed_files
    profiles = [row for row in old_profiles.to_dict('records') if row['file'] in unchanged]+refreshed_profiles
    files.sort(key=lambda row: row['file'])
    profiles.sort(key=lambda row: (row['file'], int(row['profile_index'])))
    removed = len(set(previous_files)-{str(p.resolve()) for p in current})
    LOG.info('Catalog inventory: %d unchanged files, %d rescanned, %d removed',
             len(unchanged), len(changed), removed)
    return files, profiles, len(unchanged)


def create_catalog(retrieval_dir, manifest=None, bands=None, include_ch1=True,
                   category='clear_sky', tolerance_seconds=60., output_dir=None, progress=None, reuse_inventory=False, inventory_dir=None):
    """Scan once and write the same full inventory used by the catalog CLI."""
    retrieval_dir = Path(retrieval_dir)
    if not retrieval_dir.is_dir():
        raise ValueError('Retrieval directory does not exist: '+str(retrieval_dir))
    bands = available_ch2_bands() if bands is None else list(bands)
    if not np.isfinite(tolerance_seconds) or tolerance_seconds < 0 or any(b < 1 for b in bands):
        raise ValueError('Tolerance must be finite and nonnegative; bands must be positive')
    manifest = Path(manifest) if manifest else None
    if manifest is not None and not manifest.is_file():
        raise ValueError('Manifest does not exist: '+str(manifest))
    out = Path(output_dir) if output_dir else retrieval_dir/'catalog'
    shared_directory(out, writable=True)
    inventory_time = datetime.now(timezone.utc).isoformat()
    inventory = Path(inventory_dir) if inventory_dir is not None else out
    if inventory_dir is not None and not reuse_inventory:
        raise ValueError('An external shared inventory requires reuse_inventory=True')
    if reuse_inventory:
        if progress:
            progress('Reading saved inventory; no retrieval scan…')
        previous = json.loads((inventory/'summary.json').read_text())
        if previous.get('retrieval_dir') != str(retrieval_dir.resolve()):
            raise ValueError('Saved catalog belongs to a different retrieval directory')
        file_table = pd.read_csv(inventory/'files.csv', keep_default_na=False)
        profile_table = pd.read_csv(inventory/'profiles.csv', keep_default_na=False,
                                    dtype={'band': str})
        if not set(FILE_FIELDS).issubset(file_table) or not (set(PROFILE_FIELDS)-{'qc_flag'}).issubset(profile_table):
            raise ValueError('Saved inventory is incomplete; refresh the retrieval catalog')
        files, profiles = file_table.to_dict('records'), profile_table.to_dict('records')
        reused = len(files)
        inventory_time = previous.get('inventory_updated_utc', previous['created_utc'])
    else:
        files, profiles, reused = scan_inventory(retrieval_dir, out, progress=progress)
    if progress:
        progress(f'Matching {len(profiles):,} cached profiles to the selected cases…')
    cases = expected_cases(manifest, profiles, bands, include_ch1, category, tolerance_seconds) if manifest else []
    if progress:
        progress('Writing retrieval catalog tables and summary…')
    if not reuse_inventory:
        write_csv(out/'files.csv', FILE_FIELDS, files)
        write_csv(out/'profiles.csv', PROFILE_FIELDS, profiles)
    write_csv(out/'cases.csv', CASE_FIELDS, cases)
    write_csv(out/'pending.csv', CASE_FIELDS, [r for r in cases if r['status'] not in ('complete', 'duplicate')])
    from collections import Counter
    summary = dict(created_utc=datetime.now(timezone.utc).isoformat(), retrieval_dir=str(retrieval_dir.resolve()),
                   scan_schema=previous.get('scan_schema', 1) if reuse_inventory else 2, inventory_reused_files=reused, inventory_updated_utc=inventory_time,
                   inventory_mode='saved' if reuse_inventory else 'refreshed', category=category,
                   manifest=str(manifest.resolve()) if manifest else None, bands=bands, include_ch1=include_ch1,
                   tolerance_seconds=tolerance_seconds, files=dict(Counter(r['status'] for r in files)),
                   profiles=dict(Counter(r['status'] for r in profiles)), cases=dict(Counter(r['status'] for r in cases)),
                   completed_by_band=completed_by_band(cases, profiles, bands, include_ch1, manifest is not None),
                   completed_by_band_basis=('unique matched case IDs; duplicate outputs count once per case' if manifest else
                                            'distinct usable profile times across scanned files'),
                   completion_definition='Readable time-matched profiles with finite T/q and increasing heights; not scientific QC or convergence certification.')
    if manifest:
        models = list(summary['completed_by_band'])
        complete = {model: set() for model in models}
        case_ids = {row['case_id'] for row in cases}
        for row in cases:
            if row['status'] in ('complete', 'duplicate'):
                model = 'Ch1' if int(row['channel']) == 1 else 'Ch2_B'+str(row['band'])
                complete[model].add(row['case_id'])
        any_complete = set().union(*complete.values())
        all_complete = set.intersection(*complete.values()) if complete else set()
        summary['case_completion'] = dict(total_cases=len(case_ids), models=models,
            complete_all_bands=len(all_complete), no_completed_bands=len(case_ids-any_complete))
    # Summary is the completion marker; publish it only after the CSVs succeed.
    atomic_text(out/'summary.json', json.dumps(summary, indent=2, allow_nan=False)+'\n', catalog=True)
    LOG.info('Catalog saved: %s', out.resolve())
    LOG.info('Expected retrievals: %s', summary['cases'])
    return out, summary, files


def main():
    import config
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--retrieval-dir', type=Path, default=Path(config.UNIVERSAL_RETRIEVAL_DIR))
    parser.add_argument('--manifest', type=Path, default=getattr(config, 'CLOUD_CLASSIFICATION_MANIFEST', None) or config.CLOUD_SCREEN_MANIFEST)
    parser.add_argument('--reuse-inventory', action='store_true', help='Update case matches and summary from saved inventory without scanning retrieval files')
    parser.add_argument('--inventory-only', action='store_true', help='Do not compare against a manifest')
    parser.add_argument('--bands', nargs='+', type=int, default=None,
                        help='Expected Ch2 bands; default: all')
    parser.add_argument('--no-ch1', action='store_true', help='Exclude Ch1 from expected retrievals')
    parser.add_argument('--category', default=config.CLOUD_SCREEN_CATEGORY)
    parser.add_argument('--tolerance-seconds', type=float, default=60., help='Maximum absolute profile-time offset; default: 60')
    parser.add_argument('--output-dir', type=Path, help='Output folder; default: retrieval-dir/catalog')
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    manifest = Path(args.manifest) if args.manifest and not args.inventory_only else None
    try:
        from case_collections import read_bands
        group_models = read_bands(manifest) if manifest else None
        bands = args.bands if args.bands is not None else ([int(m.split('_B')[1]) for m in group_models if m != 'Ch1'] if group_models else available_ch2_bands())
        include_ch1 = not args.no_ch1 and (not group_models or 'Ch1' in group_models)
        universal, _, _ = create_catalog(args.retrieval_dir, bands=available_ch2_bands(), reuse_inventory=args.reuse_inventory)
        if manifest:
            create_catalog(args.retrieval_dir, manifest, bands, include_ch1, args.category,
                args.tolerance_seconds, args.output_dir or manifest.parent/'catalog',
                reuse_inventory=True, inventory_dir=universal)
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()



