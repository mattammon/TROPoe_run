"""Run one band's retrievals through a UTC day; atomically accumulate one NetCDF.

See documentation/TIMESERIES_TROPoe.md. This runner does not use the sounding
case queue, quarter-hour rounding, or the shared sounding retrieval directory.
"""
import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

LOG = logging.getLogger(__name__)
UTC = timezone.utc
EPOCH_UNITS = 'seconds since 1970-01-01 00:00:00 UTC'


def schedule(case, start='0000', end='2359', interval=10):
    """Inclusive same-day schedule, in UTC, without rounding to 15 minutes."""
    if len(case) not in (8, 12) or not case.isdecimal():
        raise ValueError('case must be YYYYMMDD or YYYYMMDDHHMM')
    day = datetime.strptime(case, '%Y%m%d' if len(case) == 8 else '%Y%m%d%H%M')
    bounds = []
    for clock in (start, end):
        clock = clock.replace(':', '').removesuffix('Z')
        if len(clock) != 4 or not clock.isdecimal():
            raise ValueError('start/end must be HHMM or HH:MM in UTC')
        t = datetime.strptime(clock, '%H%M')
        bounds.append(day.replace(hour=t.hour, minute=t.minute, tzinfo=UTC))
    if bounds[1] < bounds[0]:
        raise ValueError('end must be at or after start on the case day')
    if not isinstance(interval, int) or interval < 1:
        raise ValueError('interval must be a positive integer number of minutes')
    return [bounds[0] + timedelta(minutes=i * interval)
            for i in range(int((bounds[1] - bounds[0]).total_seconds() // (60 * interval)) + 1)]


@contextmanager
def daily_lock(path):
    """A crashed process releases the lock; never unlink a lock another process uses."""
    import fcntl
    with Path(str(path) + '.lock').open('a') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError(f'Another process is writing {path}') from exc
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def load_raw(path):
    import xarray as xr
    with xr.open_dataset(path, decode_times=False, decode_timedelta=False) as ds:
        return ds.load()


def record_from_output(path, requested, tolerance_seconds=60):
    """Preserve actual times and convert all ARM time fields to a common daily base."""
    import numpy as np
    import xarray as xr
    from netCDF4 import date2num, num2date
    ds = load_raw(path)
    if 'time' not in ds or ds.time.dims != ('time',):
        raise ValueError('Output must have a one-dimensional time coordinate')
    units = ds.time.attrs.get('units', '')
    if 'since' not in units:
        raise ValueError('Output time lacks CF units; cannot safely combine records')
    dates = num2date(ds.time.values, units, calendar=ds.time.attrs.get('calendar', 'standard'))
    actual = np.asarray(date2num(dates, EPOCH_UNITS), dtype=float).reshape(-1)
    offsets = np.abs(actual - requested.timestamp())
    match = np.flatnonzero(np.isfinite(actual) & (offsets <= tolerance_seconds))
    if len(match) != 1:
        raise ValueError(f'Expected one output within {tolerance_seconds:g}s of {requested.isoformat()}; found {len(match)}')
    i = int(match[0])
    timestamp = actual[i]
    midnight = requested.replace(hour=0, minute=0).timestamp()
    if not midnight <= timestamp < midnight + 86400:
        raise ValueError('Output belongs to a different UTC day')
    ds = ds.isel(time=[i])
    for name in ('temperature', 'waterVapor'):
        if name not in ds or 'time' not in ds[name].dims or not np.isfinite(ds[name]).all():
            raise ValueError(f'Output has missing/nonfinite {name}')
    # Recentered prior quantities can change between invocations. Keep them per
    # record instead of silently retaining the first invocation's Xa and Sa.
    fixed = {'base_time', 'obs_flag', 'obs_dimension', 'arb1', 'arb2', 'lat', 'lon', 'alt'}
    for name in list(ds.data_vars):
        if 'time' not in ds[name].dims and name not in fixed:
            ds[name] = ds[name].expand_dims(time=ds.time)
    ds = ds.assign_coords(time=('time', [timestamp], {'units': EPOCH_UNITS, 'calendar': 'standard'}))
    ds['base_time'] = xr.DataArray(midnight, attrs={'units': EPOCH_UNITS, 'long_name': 'UTC midnight'})
    ds['time_offset'] = ('time', [timestamp-midnight], {'units': 'seconds', 'long_name': 'Seconds since base_time'})
    ds['hour'] = ('time', [(timestamp-midnight)/3600], {'units': 'hours', 'long_name': 'UTC decimal hour'})
    ds['requested_time'] = ('time', [requested.timestamp()], {'units': EPOCH_UNITS, 'calendar': 'standard'})
    ds['source_metadata'] = ('time', [json.dumps(dict(ds.attrs), default=lambda x: np.asarray(x).tolist())])
    ds['source_file'] = ('time', [Path(path).name])
    # Do not reuse encodings (including old time origins and file chunk sizes).
    for variable in ds.variables.values():
        variable.encoding = {}
    return ds


def append_record(destination, record, fingerprint, case):
    """Logical time append via an atomic rewrite, never xarray mode='a'."""
    import numpy as np
    import xarray as xr
    destination = Path(destination)
    result = record
    if destination.exists():
        existing = load_raw(destination)
        if existing.attrs.get('timeseries_fingerprint') != fingerprint:
            raise ValueError('Existing series uses different settings; choose another output directory')
        if np.isin(record.requested_time.values, existing.requested_time.values).any():
            raise ValueError('Requested time is already saved')
        if np.isin(record.time.values, existing.time.values).any():
            raise ValueError('Solver returned a timestamp already saved for a different request')
        if set(existing.variables) != set(record.variables):
            raise ValueError('Output variable schema changed between retrievals')
        result = xr.concat([existing, record], dim='time', data_vars='minimal',
                           coords='minimal', compat='equals', join='exact', combine_attrs='override')
    result = result.sortby('time')
    result.attrs.update(timeseries_fingerprint=fingerprint, timeseries_case=case,
                        timeseries_updated_utc=datetime.now(UTC).isoformat(),
                        timeseries_note='Actual time retained; requested_time is the unrounded schedule. '
                        'Original global attributes are in source_metadata for each record.')
    fd, temp = tempfile.mkstemp(prefix='.daily_', suffix='.nc', dir=destination.parent)
    os.close(fd)
    try:
        result.to_netcdf(temp, engine='netcdf4', unlimited_dims=['time'])
        with open(temp, 'rb') as handle:
            os.fsync(handle.fileno())
        os.replace(temp, destination)
    finally:
        Path(temp).unlink(missing_ok=True)


def settings_fingerprint(vip_text, prior):
    # Unique worker directories are not scientific settings. Cadence only selects
    # requested times; the separately configured averaging window is in the VIP.
    ignored = {'output_path', 'output_rootname', 'output_clobber', 'lbl_temp_dir'}
    lines = []
    for line in vip_text.splitlines():
        line = line.split('#', 1)[0].strip()
        if line and line.split('=', 1)[0].strip() not in ignored:
            lines.append(line)
    digest = hashlib.sha256('\n'.join(lines).encode())
    with Path(prior).open('rb') as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def run_series(args):
    import config
    from spectralBands import ch2_bands
    times = schedule(args.case, args.start, args.end, args.interval_minutes)
    if args.channel == 2 and f'band{args.band}' not in ch2_bands:
        raise ValueError('--channel 2 requires a --band defined in spectralBands.py')
    if args.channel == 1 and args.band is not None:
        raise ValueError('--band applies only to --channel 2')
    if not math.isfinite(args.average_minutes) or args.average_minutes <= 0:
        raise ValueError('--average-minutes must be finite and positive')
    model = 'Ch1' if args.channel == 1 else f'Ch2_B{args.band}'
    root = Path(args.output_dir or config.TIMESERIES_RETRIEVAL_DIR).expanduser().resolve()
    ordinary = Path(config.UNIVERSAL_RETRIEVAL_DIR).expanduser().resolve()
    if root == ordinary or ordinary in root.parents:
        raise ValueError('Time series output must be outside UNIVERSAL_RETRIEVAL_DIR')
    destination = root / model / f'tropoeSeries_{model}.{times[0]:%Y%m%d}.nc'
    LOG.info('%s: %d requests, %s through %s, interval %dm; output %s',
             model, len(times), times[0].isoformat(), times[-1].isoformat(), args.interval_minutes, destination)
    if args.dry_run:
        for target in times:
            print(target.strftime('%Y-%m-%d %H:%M UTC'))
        return 0
    from vip_gen import VIP
    from get_sgp_data import RetrievalInputPreparer
    script = Path(args.tropoe_script or Path(config.RUN_DIR) / 'TROPoe.py').expanduser().resolve()
    prior = Path(args.prior or Path(config.DATA_DIR) / 'prior.MIDLAT.nc').expanduser().resolve()
    if not script.is_file() or not prior.is_file():
        raise FileNotFoundError(f'Need solver {script} and prior {prior}')
    destination.parent.mkdir(parents=True, exist_ok=True)
    preparer = RetrievalInputPreparer()
    failures = 0
    saved = 0
    skipped = 0
    with daily_lock(destination):
        # Write one representative VIP to establish the settings for safe resume.
        vip = VIP(clobber=1, output_dir=destination.parent)
        with tempfile.TemporaryDirectory(prefix='.settings_', dir=destination.parent) as settings:
            vip.vip_file = str(Path(settings) / 'vip.txt')
            vip.write_vip(irs_channel=args.channel, band=args.band)
            text = Path(vip.vip_file).read_text()
            text = '\n'.join(f'tres = {args.average_minutes:g}' if line.startswith('tres =') else line
                             for line in text.splitlines()) + '\n'
            fingerprint = settings_fingerprint(text, prior)
        done = set()
        if destination.exists():
            old = load_raw(destination)
            if old.attrs.get('timeseries_fingerprint') != fingerprint:
                raise ValueError('Existing series uses different settings; choose another output directory')
            done = set(old.requested_time.values.tolist())
        for number, target in enumerate(times, 1):
            if target.timestamp() in done:
                LOG.info('[%d/%d] %s already saved; skipping', number, len(times), target.isoformat())
                skipped += 1
                continue
            LOG.info('[%d/%d] Running %s %s', number, len(times), model, target.isoformat())
            attempt = None
            try:
                if not args.offline:
                    preparer.ensure(target.strftime('%Y%m%d%H%M'), args.channel, exact_time=True,
                                    padding_minutes=max(float(config.RETRIEVAL_INPUT_PADDING_MINUTES), args.average_minutes))
                attempt = Path(tempfile.mkdtemp(prefix=f'.run_{target:%H%M}_', dir=destination.parent))
                (attempt / 'output').mkdir()
                (attempt / 'work').mkdir()
                vip.vip_file = str(attempt / 'vip.txt')
                # Replace only path fields; preserve the fingerprinted settings.
                lines = text.splitlines()
                replacements = {'output_path': str(attempt / 'output'), 'lbl_temp_dir': str(attempt / 'work')}
                Path(vip.vip_file).write_text('\n'.join(
                    f'{key} = {replacements[key]}' if (key := line.split('=', 1)[0].strip()) in replacements else line
                    for line in lines) + '\n')
                hour = f'{target.hour + target.minute / 60:.10f}'
                command = [sys.executable, str(script), target.strftime('%Y%m%d'), vip.vip_file,
                           str(prior), f'--shour={hour}', f'--ehour={hour}', f'--verbose={args.verbose}']
                (attempt / 'command.json').write_text(json.dumps(command, indent=2) + '\n')
                # A unique cwd also isolates solver scratch files such as vip.npy.
                subprocess.run(command, cwd=attempt, check=True)
                outputs = sorted(p for p in (attempt / 'output').iterdir() if p.suffix.lower() in ('.nc', '.cdf'))
                if len(outputs) != 1:
                    raise ValueError(f'Expected one output NetCDF, found {len(outputs)}')
                record = record_from_output(outputs[0], target, min(60, args.interval_minutes * 30 - 1))
                append_record(destination, record, fingerprint, args.case)
                done.add(target.timestamp())
                saved += 1
                shutil.rmtree(attempt)
                LOG.info('Saved %s (actual time offset %.1fs)', target.isoformat(), float(record.time.values[0])-target.timestamp())
            except Exception as exc:
                failures += 1
                LOG.exception('Failed %s; continuing=%s; working files: %s', target.isoformat(), not args.fail_fast, attempt)
                with Path(str(destination) + '.failures.jsonl').open('a') as handle:
                    handle.write(json.dumps(dict(requested_time=target.isoformat(), error=str(exc),
                                                 attempt=str(attempt) if attempt else None,
                                                 recorded_utc=datetime.now(UTC).isoformat())) + '\n')
                if args.fail_fast:
                    break
    LOG.info('Series complete: %d saved, %d already present, %d failed. %s', saved, skipped, failures, destination)
    return 1 if failures else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case', help='Case UTC timestamp YYYYMMDDHHMM (or just YYYYMMDD)')
    parser.add_argument('--channel', type=int, choices=(1, 2), default=1)
    parser.add_argument('--band', type=int, help='One Ch2 band number from spectralBands.py')
    parser.add_argument('--start', default='0000', help='Inclusive start HHMM UTC (default 0000)')
    parser.add_argument('--end', default='2359', help='Inclusive end HHMM UTC (default 2359)')
    parser.add_argument('--interval-minutes', type=int, default=10, help='Spacing between requests (default 10)')
    parser.add_argument('--average-minutes', type=float, default=10, help='VIP tres averaging window (default 10 min), independent of spacing')
    parser.add_argument('--output-dir', type=Path, help='Override TIMESERIES_RETRIEVAL_DIR')
    parser.add_argument('--tropoe-script', type=Path, help='Override RUN_DIR/TROPoe.py')
    parser.add_argument('--prior', type=Path, help='Override DATA_DIR/prior.MIDLAT.nc')
    parser.add_argument('--offline', action='store_true', help='Use local inputs without checking/downloading ARM files')
    parser.add_argument('--dry-run', action='store_true', help='Print schedule without downloads or retrieval execution')
    parser.add_argument('--fail-fast', action='store_true', help='Stop on first failed interval (otherwise continue)')
    parser.add_argument('--verbose', choices=('0', '1', '2', '3'), default='1')
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    try:
        return run_series(args)
    except (ValueError, OSError, RuntimeError) as exc:
        LOG.error('%s', exc)
        return 1
    except KeyboardInterrupt:
        LOG.warning('Interrupted. Previously appended records are preserved; rerun to resume.')
        return 130


if __name__ == '__main__':
    sys.exit(main())
