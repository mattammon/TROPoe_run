import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
import xarray as xr

import config
from get_sgp_data import RetrievalInputPreparer, SGP_DATA


class LocalRetrievalInputTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directories = {key: Path(tmp.name)/key for key in ('ch1', 'ch2', 'eng', 'sum', 'sfc', 'aod')}

    def write_input(self, stream, time, folder=None, file_stamp='20251019.000000'):
        directory = self.directories[stream]/(folder or config.MASTER_DATA_FOLDER)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory/f'{SGP_DATA.streams[stream]}.{file_stamp}.cdf'
        xr.Dataset({'value': ('time', [1.])}, coords={'time': [np.datetime64(time)]}).to_netcdf(path)
        return path

    def test_local_inputs_require_no_arm_client_even_with_aod_configured(self):
        for stream in ('ch1', 'eng', 'sum', 'sfc'):
            path = self.write_input(stream, '2025-10-19T17:31', 'old_group' if stream == 'eng' else None)
            if stream == 'eng':
                legacy = path
        with patch.object(config, 'AOD_DATASTREAM', 'test_aod'), patch('get_sgp_data.ARMClient') as arm:
            RetrievalInputPreparer(directories=self.directories).ensure('202510191730', 1)
        arm.assert_not_called()
        linked = self.directories['eng']/config.MASTER_DATA_FOLDER/legacy.name
        self.assertTrue(linked.is_symlink())
        self.assertEqual(linked.resolve(), legacy)

    def test_download_only_for_stream_without_observations_near_retrieval(self):
        for stream in ('ch2', 'eng', 'sum', 'sfc'):
            self.write_input(stream, '2025-10-19T13:00' if stream == 'sfc' else '2025-10-19T17:30')
        client = Mock()

        def download(stream, start, end, directory):
            self.assertEqual((stream, start, end), (SGP_DATA.streams['sfc'], '2025-10-19', '2025-10-19'))
            self.write_input('sfc', '2025-10-19T17:30')
            return [{'status': 'downloaded'}]

        client.download.side_effect = download
        RetrievalInputPreparer(directories=self.directories, client=client).ensure('202510191730', 2)
        client.download.assert_called_once()

    def test_rounded_midnight_reuses_files_from_preceding_day(self):
        for stream in ('ch1', 'eng', 'sum', 'sfc'):
            self.write_input(stream, '2025-10-19T23:59')
        client = Mock()
        RetrievalInputPreparer(directories=self.directories, client=client).ensure('202510192359', 1)
        client.download.assert_not_called()
