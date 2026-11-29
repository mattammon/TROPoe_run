"""Clear-sky retrieval plans and execution against live NetCDF completion evidence."""
from spectralBands import available_ch2_bands
import logging
import os
from pathlib import Path

import numpy as np
import pandas as pd

from catalog_retrievals import scan, NAME, time_values, time_bounds
from dashboard_classification import atomic_text, read_selection_manifest
from spectralBands import ch2_bands
from case_collections import selected_cases

LOG = logging.getLogger(__name__)
FIELDS = ['case_id', 'sounding_time', 'retrieval_time', 'sounding_file', 'category',
          'channel', 'band', 'model', 'reason', 'classification_manifest', 'retrieval_dir', 'tolerance_seconds']


def normalize_skip_bands(values):
    """Accept Ch1, Ch2_Bn, or n (a Ch2 band), including comma-separated input."""
    models = set()
    for value in values:
        for token in str(value).split(','):
            token = token.strip()
            if not token:
                continue
            if token.lower() == 'ch1':
                models.add('Ch1')
            else:
                number = token.lower().removeprefix('ch2_b')
                if not number.isdecimal() or 'band'+str(int(number)) not in ch2_bands:
                    raise ValueError('Unknown band to skip: '+token)
                models.add('Ch2_B'+str(int(number)))
    return models


def expected_models(bands):
    bands = sorted(set(int(b) for b in bands))
    if any('band'+str(b) not in ch2_bands for b in bands):
        raise ValueError('Unknown Ch2 band in RETRIEVAL_TODO_BANDS')
    return ['Ch1']+['Ch2_B'+str(b) for b in bands]


def profile_index(profiles):
    frame = pd.DataFrame(profiles)
    if frame.empty:
        return pd.DataFrame(columns=['file', 'time', 'status', 'model'])
    frame['time'] = pd.to_datetime(frame.time, utc=True, errors='coerce')
    frame['model'] = ['Ch1' if int(c) == 1 else 'Ch2_B'+str(int(b)) for c, b in zip(frame.channel, frame.band)]
    return frame.loc[frame.time.notna()].sort_values(['model', 'time'])


MAX_COMPLETION_TOLERANCE_SECONDS = 600.


def completion_matrix(cases, index, models, tolerance=60.):
    """Completion by clear-sky case and band, using the to-do queue's rule."""
    if not np.isfinite(tolerance) or not 0 <= tolerance <= MAX_COMPLETION_TOLERANCE_SECONDS:
        raise ValueError('Completion tolerance must be finite and between 0 and 600 seconds inclusive')
    clear = selected_cases(cases)
    targets = pd.to_datetime(clear.retrieval_time, utc=True, errors='raise')
    if targets.isna().any():
        raise ValueError('Invalid retrieval time in clear-sky cases')
    values = time_values(targets)
    result = pd.DataFrame(False, index=pd.Index(clear.case_id, name='case_id'), columns=models)
    for model in models:
        subset = index.loc[(index.model == model) & (index.status == 'usable')]
        times = pd.to_datetime(subset.time, utc=True, errors='coerce').dropna()
        if times.empty or not len(values):
            continue
        completed = np.sort(time_values(times))
        start, stop = time_bounds(values, completed, tolerance)
        result[model] = stop > start
    return result


def pending_retrievals(cases, index, bands, classification_manifest, retrieval_dir, tolerance=60., models=None):
    if not np.isfinite(tolerance) or not 0 <= tolerance <= MAX_COMPLETION_TOLERANCE_SECONDS:
        raise ValueError('Completion tolerance must be finite and between 0 and 600 seconds inclusive')
    clear = selected_cases(cases)
    rows = []
    targets = time_values(clear.retrieval_time)
    classification_manifest = str(Path(classification_manifest).resolve())
    retrieval_dir = str(Path(retrieval_dir).resolve())
    for model in (expected_models(bands) if models is None else models):
        subset = index.loc[index.model == model]
        usable = np.sort(time_values(subset.loc[subset.status == 'usable', 'time']))
        all_times = np.sort(time_values(subset.time))
        start, stop = time_bounds(targets, usable, tolerance)
        completed = stop > start
        start, stop = time_bounds(targets, all_times, tolerance)
        present = stop > start
        for n, case in enumerate(clear.itertuples()):
            if completed[n]:
                continue
            target = pd.Timestamp(targets[n], tz='UTC')
            rows.append(dict(case_id=str(case.case_id), sounding_time=pd.to_datetime(case.sounding_time, utc=True).isoformat(),
                retrieval_time=target.isoformat(), sounding_file=str(case.sounding_file), category=case.category,
                channel=1 if model == 'Ch1' else 2, band='' if model == 'Ch1' else model.split('_B')[1], model=model,
                reason='incomplete_output' if present[n] else 'missing_or_unreadable_output',
                classification_manifest=classification_manifest, retrieval_dir=retrieval_dir, tolerance_seconds=tolerance))
    return pd.DataFrame(rows, columns=FIELDS).sort_values(['sounding_time', 'case_id', 'channel', 'band']).reset_index(drop=True)


def save_todo(path, frame):
    atomic_text(path, frame.to_csv(index=False), catalog=True)


class LiveInventory:
    """Read changed files only; recheck file presence before every queued job."""
    def __init__(self, root, targets, models, tolerance):
        self.root = Path(root).resolve()
        self.targets, self.models, self.tolerance = targets, set(models), tolerance
        self.signatures, self.profiles = {}, {}

    def refresh(self):
        current = {}
        for p in self.root.rglob('*'):
            match = NAME.match(p.name)
            if not match or p.suffix.lower() not in ('.nc', '.cdf') or not p.is_file():
                continue
            ident = match.groupdict()
            model = 'Ch1' if ident['channel'] == '1' else 'Ch2_B'+str(int(ident['band']))
            if model not in self.models:
                continue
            stat = p.stat()
            current[str(p.resolve())] = (stat.st_mtime_ns, stat.st_size)
        changed = [Path(p) for p, sig in current.items() if self.signatures.get(p) != sig]
        for p in set(self.profiles)-set(current):
            self.profiles.pop(p, None)
        if changed:
            _, profiles = scan(self.root, self.targets, self.tolerance, self.models, paths=changed)
            for p in changed:
                self.profiles[str(p)] = []
            for profile in profiles:
                self.profiles[profile['file']].append(profile)
        self.signatures = current
        return profile_index([p for rows in self.profiles.values() for p in rows])


def read_todo(path, retrieval_dir):
    """Validate a saved plan before downloading inputs or running retrievals."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError('Retrieval to-do manifest is missing. Apply a classification in TROPoe_APP.py first: '+str(path))
    jobs = pd.read_csv(path, dtype=str, keep_default_na=False)
    if not set(FIELDS).issubset(jobs):
        raise ValueError('Retrieval to-do manifest lacks required columns')
    if jobs.empty:
        LOG.info('Retrieval to-do manifest is empty; nothing to run.')
        return jobs
    root = Path(retrieval_dir).resolve()
    if any(Path(value).resolve() != root for value in jobs.retrieval_dir):
        raise ValueError('To-do retrieval directory differs from the configured universal retrieval directory')
    # Validate every row before starting any expensive retrieval.
    classifications = {}
    for row in jobs.itertuples():
        if Path(row.classification_manifest).name != 'collection.csv' and row.category != 'clear_sky':
            raise ValueError('Classification queues must contain only clear-sky cases')
        if row.classification_manifest not in classifications:
            classified = read_selection_manifest(row.classification_manifest)
            classifications[row.classification_manifest] = selected_cases(classified).set_index('case_id')
        classified = classifications[row.classification_manifest]
        if row.case_id not in classified.index:
            raise ValueError('Queued case is absent or not clear in its saved classification: '+row.case_id)
        case = classified.loc[row.case_id]
        for field in ('sounding_time', 'retrieval_time'):
            if pd.to_datetime(getattr(row, field), utc=True) != pd.to_datetime(case[field], utc=True):
                raise ValueError('Queued case time differs from its classification master: '+row.case_id)
        model = 'Ch1' if row.channel == '1' and row.band == '' else 'Ch2_B'+row.band if row.channel == '2' else ''
        if model != row.model or model not in expected_models(available_ch2_bands()):
            raise ValueError('Invalid queued channel/band: '+row.model)
        from case_collections import read_bands
        group_models = read_bands(row.classification_manifest)
        if group_models is not None and row.model not in group_models:
            raise ValueError('Queued band is no longer selected for this group: '+row.model)
        sounding = pd.to_datetime(row.sounding_time, utc=True).floor('min')
        rounded = (sounding+pd.Timedelta(minutes=7, seconds=30)).floor('15min')
        if rounded != pd.to_datetime(row.retrieval_time, utc=True):
            raise ValueError('Queued target does not match SINGLE_TROPoe quarter-hour rounding: '+row.case_id)
    tolerances = pd.to_numeric(jobs.tolerance_seconds)
    if not np.isfinite(tolerances).all() or (tolerances < 0).any() or (tolerances > MAX_COMPLETION_TOLERANCE_SECONDS).any():
        raise ValueError('Invalid queued completion tolerance')
    return jobs


def pending_todo(path, retrieval_dir, skip_bands=()):
    """Return unskipped pairs that still lack a completed output on disk."""
    jobs = read_todo(path, retrieval_dir)
    skipped = normalize_skip_bands(skip_bands)
    jobs = jobs.loc[~jobs.model.isin(skipped)].copy()
    if jobs.empty:
        return jobs
    tolerance = pd.to_numeric(jobs.tolerance_seconds)
    live = LiveInventory(retrieval_dir, jobs.retrieval_time.unique(), jobs.model.unique(), float(tolerance.max()))
    index = live.refresh()
    pending = []
    for row in jobs.itertuples():
        target = pd.to_datetime(row.retrieval_time, utc=True)
        complete = bool(((index.model == row.model) & (index.status == 'usable') &
                         ((index.time-target).dt.total_seconds().abs() <= float(row.tolerance_seconds))).any()) if len(index) else False
        pending.append(not complete)
    return jobs.loc[pending].copy()


def execute_todo(path, retrieval_dir, run_one, skip_bands=(), *, only_bands=None, report_path=None):
    """Run only pending pairs. Keep the input plan and write a separate execution report."""
    selected = normalize_skip_bands(only_bands) if only_bands is not None else None
    if selected is not None and not selected:
        raise ValueError("Select at least one band")
    skipped = set() if selected is not None else normalize_skip_bands(skip_bands)
    path = Path(path)
    report_path = Path(report_path) if report_path is not None else path.with_name(path.stem+'_last_run.csv')
    if report_path.resolve() == path.resolve():
        raise ValueError('Execution report must not overwrite the input queue')
    jobs = read_todo(path, retrieval_dir)
    if selected is not None:
        jobs = jobs.loc[jobs.model.isin(selected)].copy()
        LOG.info('Selected %d queued pairs for bands: %s', len(jobs), ', '.join(sorted(selected)))
    if jobs.empty:
        return []
    root = Path(retrieval_dir).resolve()
    tolerances = pd.to_numeric(jobs.tolerance_seconds)
    live = LiveInventory(root, jobs.retrieval_time.unique(), jobs.model.unique(), float(tolerances.max()))
    results = []
    for number, row in enumerate(jobs.itertuples(), 1):
        LOG.info('To-do %d/%d: %s %s', number, len(jobs), row.case_id, row.model)
        if row.model in skipped:
            result = dict(case_id=row.case_id, model=row.model, status='skipped_band', error='')
            results.append(result)
            atomic_text(report_path, pd.DataFrame(results).to_csv(index=False), catalog=True)
            LOG.info('%s: skipped by band selection', row.model)
            continue
        def complete():
            index = live.refresh()
            target = pd.to_datetime(row.retrieval_time, utc=True)
            return bool(((index.model == row.model) & (index.status == 'usable') &
                         ((index.time-target).dt.total_seconds().abs() <= float(row.tolerance_seconds))).any()) if len(index) else False
        result = dict(case_id=row.case_id, model=row.model, status='', error='')
        try:
            from shared_outputs import shared_directory
            import fcntl
            lock_root = root/'.retrieval_locks'
            shared_directory(lock_root, writable=True)
            stamp = pd.to_datetime(row.retrieval_time, utc=True).strftime('%Y%m%dT%H%M%S')
            lock_path = lock_root/(row.model+'_'+stamp+'.lock')
            with open(lock_path, 'a+') as lock:
                os.chmod(lock_path, 0o666)
                fcntl.flock(lock, fcntl.LOCK_EX)
                if complete():
                    result['status'] = 'already_complete'
                else:
                    date = pd.to_datetime(row.sounding_time, utc=True).strftime('%Y%m%d%H%M')
                    run_one(date, int(row.channel), None if row.channel == '1' else int(row.band))
                    result['status'] = 'completed' if complete() else 'still_missing_or_incomplete'
        except Exception as exc:
            result.update(status='failed', error=str(exc))
            LOG.exception('Retrieval failed: %s %s', row.case_id, row.model)
        results.append(result)
        atomic_text(report_path, pd.DataFrame(results).to_csv(index=False), catalog=True)
        LOG.info('%s: %s', row.model, result['status'])
    return results


