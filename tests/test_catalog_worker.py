from pathlib import Path
import signal
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import xarray as xr

import catalog_retrievals as catalog


class CatalogWorkerTests(unittest.TestCase):
    def test_unreadable_and_native_crash_do_not_stop_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            corrupt, crashes, valid = [
                root/f'tropoeOutput_Ch2_B33.2022020{i}.173005.nc' for i in (1, 2, 3)
            ]
            corrupt.write_bytes(b'invalid NetCDF')
            crashes.touch()
            xr.Dataset({
                'temperature': (('time', 'height'), [[20., 18.]]),
                'waterVapor': (('time', 'height'), [[8., 7.]]),
                'qc_flag': ('time', [0]),
            }, coords={'time': [np.datetime64('2022-02-03T17:30:05')], 'height': [0., 1.]}).to_netcdf(valid)
            start_worker = subprocess.Popen

            def inject_crash(command, **kwargs):
                code = f"""
import os
import signal
import catalog_retrievals as catalog
original = catalog._scan_one

def scan_one(path, *args):
    if path.name == {crashes.name!r}:
        os.kill(os.getpid(), signal.SIGSEGV)
    return original(path, *args)

catalog._scan_one = scan_one
catalog._scan_worker()
"""
                return start_worker(command[:-1]+[code], **kwargs)

            with patch.object(catalog.subprocess, 'Popen', side_effect=inject_crash):
                files, profiles = catalog.scan(root, target_times=['2022-02-03T17:30:00Z'])
            self.assertEqual([f['status'] for f in files], ['unreadable', 'unreadable', 'usable'])
            self.assertIn(signal.SIGSEGV.name, files[1]['error'])
            self.assertEqual(len(profiles), 1)
            self.assertEqual(profiles[0]['file'], str(valid))
            self.assertEqual(profiles[0]['qc_flag'], 0)
