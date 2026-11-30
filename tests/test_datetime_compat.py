"""Regression for pandas 1.x ISO8601 failures and mixed timestamp precision."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd
import xarray as xr

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import datetime_compat as dates
from catalog_retrievals import scan, time_values
from dashboard_data import read_index, match_cases
from retrieval_todo import profile_index, completion_matrix, pending_retrievals, LiveInventory


@contextmanager
def old_pandas_api():
    original = pd.to_datetime
    def parse(*args, **kwargs):
        if kwargs.get('format') == 'ISO8601':
            raise ValueError("time data does not match format 'ISO8601' (match)")
        return original(*args, **kwargs)
    dates._utc_string.cache_clear()
    with patch.object(pd, 'to_datetime', side_effect=parse), \
         patch.object(pd.DatetimeIndex, 'as_unit', create=True, side_effect=AssertionError('pandas 2-only API')):
        yield


class DateCompatibilityTests(unittest.TestCase):
    def test_mixed_precision_offsets_and_series_index(self):
        values = pd.Series(['2022-06-29T11:30:00+00:00',
                            '2022-06-29T11:30:00.123456789Z',
                            '2022-06-29T06:30:00-05:00',
                            datetime(2022, 6, 29, 11, 30, tzinfo=timezone.utc),
                            '2022-06-29T11:30:00'], index=[9, 2, 7, 11, 11], name='time')
        expected = np.array([pd.Timestamp(v).tz_localize('UTC').value if pd.Timestamp(v).tzinfo is None
                             else pd.Timestamp(v).value for v in values])
        from contextlib import nullcontext
        for legacy in (False, True):
            with self.subTest(legacy=legacy), (old_pandas_api() if legacy else nullcontext()):
                result = dates.utc_times(values)
                self.assertTrue(result.index.equals(values.index))
                self.assertEqual(result.name, values.name)
                np.testing.assert_array_equal(time_values(values), expected)

    def test_coerce_raise_empty_and_native_resolution(self):
        from contextlib import nullcontext
        for legacy in (False, True):
            with self.subTest(legacy=legacy), (old_pandas_api() if legacy else nullcontext()):
                self.assertEqual(dates.utc_times(['invalid', None, '2022-06-29T11:30:00Z'], errors='coerce').isna().tolist(),
                                 [True, True, False])
                with self.assertRaises(ValueError):
                    time_values(['invalid'])
                with self.assertRaises(ValueError):
                    time_values([None])
                self.assertEqual(time_values([]).dtype, np.dtype('int64'))
                values = np.array(['2022-06-29T11:30:00.123456'], dtype='datetime64[us]')
                np.testing.assert_array_equal(time_values(values), values.astype('datetime64[ns]').astype('int64'))

    def test_scan_cached_catalog_and_completion_on_old_api(self):
        with tempfile.TemporaryDirectory() as tmp, old_pandas_api():
            root = Path(tmp)
            source = root / 'tropoeOutput_Ch2_B33.20220629.113000.nc'
            xr.Dataset({'temperature': (('time', 'height'), [[20., 15.], [21., 16.]]),
                        'waterVapor': (('time', 'height'), [[5., 4.], [6., 5.]])},
                       coords={'height': [0., 1.], 'time': np.array(['2022-06-29T11:30:00',
                                                                 '2022-06-29T11:40:00.123456'], dtype='datetime64[ns]')}).to_netcdf(source)
            targets = ['2022-06-29T11:30:00+00:00', '2022-06-29T11:40:00.123456+00:00']
            files, profiles = scan(root, targets, 600, ['Ch2_B33'])
            self.assertEqual(files[0]['status'], 'usable')
            self.assertEqual(len(profiles), 2)
            index = profile_index(profiles)
            self.assertEqual(len(index), 2)
            cases = pd.DataFrame({'case_id': ['one', 'two'], 'category': ['clear_sky', 'clear_sky'],
                                  'sounding_time': dates.utc_times(targets), 'retrieval_time': dates.utc_times(targets),
                                  'sounding_file': ['one.cdf', 'two.cdf']})
            matrix = completion_matrix(cases, index, ['Ch2_B33'], 600)
            self.assertTrue(matrix.values.all())
            self.assertTrue(pending_retrievals(cases, index, [33], root/'selection.csv', root,
                                              600, models=['Ch2_B33']).empty)
            live = LiveInventory(root, targets, ['Ch2_B33'], 600)
            self.assertEqual(len(live.refresh()), 2)
            self.assertEqual(len(live.refresh()), 2)
            catalog = root/'profiles.csv'
            pd.DataFrame(profiles).to_csv(catalog, index=False)
            loaded, errors = read_index(root, str(catalog))
            self.assertEqual(len(loaded), 2)
            matches = match_cases(cases, loaded, ['Ch2_B33'], 600)
            self.assertTrue((matches.status == 'matched').all())


if __name__ == '__main__':
    unittest.main()
