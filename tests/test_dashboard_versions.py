from pathlib import Path
import tempfile
import unittest

import numpy as np
import xarray as xr
from streamlit.testing.v1 import AppTest


class VersionDashboardTests(unittest.TestCase):
    def test_real_archives_with_identical_names_are_compared_on_common_cases(self):
        with tempfile.TemporaryDirectory() as tmp:
            current = Path(tmp)
            archived = current/'old'
            archived.mkdir()

            def save(directory, day, offset):
                xr.Dataset({
                    'temperature': (('time', 'height'), [[10.+offset]*3], {'units': 'degC'}),
                    'waterVapor': (('time', 'height'), [[4.+offset]*3], {'units': 'g/kg'}),
                    'qc_flag': ('time', [0]),
                }, coords={'time': [np.datetime64(f'2025-03-{day}T19:00:00')],
                           'height': ('height', [0., 1., 2.], {'units': 'km'})}).to_netcdf(
                    directory/f'tropoeOutput_Ch2_B33.202503{day}.190000.nc')

            save(current, '16', 1.)
            save(archived, '16', 2.)
            save(archived, '17', 10.)  # Never used for Current or the paired RMSE.
            script = f"""
from types import SimpleNamespace
import numpy as np
import pandas as pd
from dashboard_versions import render_versions
from dashboard_data import load_retrieval
times = pd.to_datetime(['2025-03-16T19:00:00Z', '2025-03-17T19:00:00Z'])
cases = pd.DataFrame(dict(case_id=['a', 'b'], sounding_time=times, retrieval_time=times,
                          sounding_file=['dummy', 'dummy']))
source = dict(root={str(current)!r}, master={str(current/'master.csv')!r}, sonde_root='')
import dashboard_versions as dv
dv.data.sounding_path = lambda *args: {str(current/'dummy')!r}
(dv.Path({str(current/'dummy')!r})).touch()
render_versions(cases, ['Ch2_B33'], source,
                SimpleNamespace(RETRIEVAL_VERSION_DIRS={{'Original': {str(archived)!r}}}), 60.,
                load_retrieval,
                lambda sig: dict(z=np.array([0.,1.,2.]), T=np.full(3,10.), q=np.full(3,4.)),
                lambda fig, name: None, lambda *args: None)
"""
            from unittest.mock import patch
            import dashboard_versions as dv
            with patch.object(dv.data, 'sounding_path', dv.data.sounding_path):
                app = AppTest.from_string(script, default_timeout=20).run()
            self.assertFalse(app.exception, str(app.exception))
            self.assertFalse(app.error, str(app.error))
            summary = app.dataframe[1].value
            self.assertEqual(set(summary.paired_cases), {1})
            np.testing.assert_allclose(summary.rmse, [1., 2., 1., 2.])
            np.testing.assert_allclose(summary.delta_rmse, [0., 1., 0., 1.])
            counts = app.dataframe[2].value.set_index('version')
            self.assertEqual(counts.loaded.to_dict(), {'Current': 1, 'Original': 2})
