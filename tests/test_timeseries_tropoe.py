import json
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

import numpy as np
import xarray as xr

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import TIMESERIES_TROPoe as series


def output(path, timestamp, prior=1.):
    xr.Dataset({
        'temperature': (('time', 'height'), [[20., 15.]]),
        'waterVapor': (('time', 'height'), [[6., 4.]]),
        'qc_flag': ('time', [3]),
        'base_time': ((), timestamp),
        'time_offset': ('time', [0.]),
        'Xa': ('state', [prior, prior+1]),
        'Sa': (('state', 'state2'), np.eye(2)*prior),
    }, coords={'time': ('time', [timestamp], {'units': series.EPOCH_UNITS}),
               'height': [0., 1.]}, attrs={'run_detail': 'preserve me'}).to_netcdf(path)


class SeriesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.target = series.schedule('202405141859', '0010', '0010')[0]

    def record(self, target=None, prior=1.):
        target = target or self.target
        path = self.root / 'source.nc'
        output(path, target.timestamp()+5, prior)
        return series.record_from_output(path, target)

    def test_schedule_defaults_and_custom(self):
        times = series.schedule('202405141859')
        self.assertEqual(len(times), 144)
        self.assertEqual(times[0].strftime('%H%M'), '0000')
        self.assertEqual(times[-1].strftime('%H%M'), '2350')
        self.assertEqual(times[1].strftime('%H%M'), '0010')
        self.assertEqual([t.strftime('%H%M') for t in series.schedule('20240514', '18:05', '18:35', 15)],
                         ['1805', '1820', '1835'])
        for case, start, end, interval in [('20240230', '0000', '0100', 10),
                                          ('20240514', '2300', '0100', 10),
                                          ('20240514', '0000', '2400', 10),
                                          ('20240514', '0000', '0100', 0)]:
            with self.assertRaises(ValueError):
                series.schedule(case, start, end, interval)

    def test_append_preserves_times_priors_metadata_and_qc(self):
        path = self.root / 'daily.nc'
        later = series.schedule('20240514', '0020', '0020')[0]
        series.append_record(path, self.record(later, 2.), 'same', '20240514')
        series.append_record(path, self.record(), 'same', '20240514')
        ds = series.load_raw(path)
        self.assertEqual(ds.sizes['time'], 2)
        np.testing.assert_allclose(ds.base_time+ds.time_offset, ds.time)
        np.testing.assert_allclose(ds.time-ds.requested_time, [5, 5])
        np.testing.assert_allclose(ds.Xa[:, 0], [1, 2])
        self.assertEqual(ds.Sa.dims, ('time', 'state', 'state2'))
        self.assertTrue((ds.qc_flag == 3).all())
        self.assertEqual(json.loads(str(ds.source_metadata.values[0]))['run_detail'], 'preserve me')
        with xr.open_dataset(path) as decoded:
            self.assertTrue(np.issubdtype(decoded.time.dtype, np.datetime64))
        from netCDF4 import Dataset
        with Dataset(path) as nc:
            self.assertTrue(nc.dimensions['time'].isunlimited())

    def test_reject_duplicate_and_different_settings_without_touching_file(self):
        path = self.root / 'daily.nc'
        record = self.record()
        series.append_record(path, record, 'same', '20240514')
        previous = path.read_bytes()
        for fingerprint in ['same', 'different']:
            with self.assertRaises(ValueError):
                series.append_record(path, record, fingerprint, '20240514')
            self.assertEqual(path.read_bytes(), previous)

    def test_reject_wrong_time_and_partial_profile(self):
        source = self.root / 'source.nc'
        output(source, self.target.timestamp()+601)
        with self.assertRaises(ValueError):
            series.record_from_output(source, self.target)
        output(source, self.target.timestamp())
        ds = series.load_raw(source)
        ds['temperature'][0, 0] = np.nan
        ds.to_netcdf(source)
        with self.assertRaises(ValueError):
            series.record_from_output(source, self.target)

    def test_atomic_failure_preserves_old_file(self):
        path = self.root / 'daily.nc'
        series.append_record(path, self.record(), 'same', '20240514')
        before = path.read_bytes()
        later = series.schedule('20240514', '0020', '0020')[0]
        record = self.record(later)
        with patch.object(xr.Dataset, 'to_netcdf', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                series.append_record(path, record, 'same', '20240514')
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(list(self.root.glob('.daily_*')))

    def test_daily_lock(self):
        path = self.root / 'daily.nc'
        with series.daily_lock(path):
            with self.assertRaises(RuntimeError):
                with series.daily_lock(path):
                    pass
        with series.daily_lock(path):
            pass

    def test_runner_fail_continue_resume_and_exact_time(self):
        script = self.root / 'TROPoe.py'
        prior = self.root / 'prior.nc'
        script.write_text('# fake solver, executed through mock below\n')
        prior.write_bytes(b'fixed prior')
        config = types.SimpleNamespace(TIMESERIES_RETRIEVAL_DIR=str(self.root/'series'),
                                       UNIVERSAL_RETRIEVAL_DIR=str(self.root/'ordinary'),
                                       RUN_DIR=str(self.root), DATA_DIR=str(self.root),
                                       RETRIEVAL_INPUT_PADDING_MINUTES=15)
        class VIP:
            def __init__(self, **kwargs):
                self.vip_file = ''
            def write_vip(self, **kwargs):
                Path(self.vip_file).write_text('tres = 10\noutput_path = old\nlbl_temp_dir = old\nspectral_bands = 1800-2100\n')
        prepared = []
        class Preparer:
            def ensure(self, date, channel, **kwargs):
                prepared.append((date, channel, kwargs))
        calls = []
        fail_once = [True]
        def solver(command, *, cwd, check):
            hour = float(next(v.split('=')[1] for v in command if v.startswith('--shour=')))
            calls.append(hour)
            self.assertEqual(Path(command[3]).parent, cwd)
            if abs(hour-1/6) < 1e-8 and fail_once[0]:
                fail_once[0] = False
                raise subprocess.CalledProcessError(1, command)
            timestamp = series.schedule('20240514')[0].timestamp() + round(hour*3600) + 5
            output(cwd/'output'/'retrieval.nc', timestamp, prior=1+hour)
        modules = {'config': config, 'spectralBands': types.SimpleNamespace(ch2_bands={'band33': '1800-2100'}),
                   'vip_gen': types.SimpleNamespace(VIP=VIP),
                   'get_sgp_data': types.SimpleNamespace(RetrievalInputPreparer=Preparer)}
        argv = ['202405141859', '--channel', '2', '--band', '33', '--start', '0000',
                '--end', '0020', '--prior', str(prior)]
        with patch.dict(sys.modules, modules), patch.object(series.subprocess, 'run', side_effect=solver):
            self.assertEqual(series.main(argv), 1)
            self.assertEqual(series.main(argv), 0)
            self.assertEqual(series.main(argv), 0)
        np.testing.assert_allclose(calls, [0, 1/6, 1/3, 1/6], atol=1e-8)
        self.assertTrue(all(p[2]['exact_time'] for p in prepared))
        dest = self.root/'series'/'Ch2_B33'/'tropoeSeries_Ch2_B33.20240514.nc'
        ds = series.load_raw(dest)
        self.assertEqual(ds.sizes['time'], 3)
        self.assertTrue(np.all(np.diff(ds.time) > 0))
        self.assertTrue(Path(str(dest)+'.failures.jsonl').exists())
        self.assertFalse((self.root/'ordinary').exists())


if __name__ == '__main__':
    unittest.main()
