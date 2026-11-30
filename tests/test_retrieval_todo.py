import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
import pandas as pd
import xarray as xr
from catalog_retrievals import scan
from dashboard_classification import ClassificationRules, ReviewStore, save_run
from retrieval_todo import completion_matrix, pending_retrievals, profile_index, save_todo, execute_todo, normalize_skip_bands, pending_todo

class TodoTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name)
        self.outputs=self.root/'outputs'; self.outputs.mkdir()
        self.cases=pd.DataFrame(dict(case_id=['clear','cloudy'],sounding_time=pd.to_datetime(['2025-01-01T12:12Z','2025-01-01T13:12Z']),retrieval_time=pd.to_datetime(['2025-01-01T12:15Z','2025-01-01T13:15Z']),sounding_file=['sonde.cdf','other.cdf'],radiance_core_radiance_mean=[6.,8.],radiance_core_radiance_std=[.2,.4]))
        self.master=self.root/'master.csv'; self.cases.to_csv(self.master,index=False)
        self.classified,self.selection=save_run(self.master,self.cases,ClassificationRules(use_asi=False),ReviewStore(self.root/'reviews'))
        self.queue=self.root/'todo.csv'
    def tearDown(self): self.tmp.cleanup()
    def output(self,model='Ch2_B6',time='2025-01-01T12:15',partial=False,filename=None):
        path=self.outputs/(filename or ('tropoeOutput_'+model+'.20250101.115500.nc'))
        values=np.array([[10.,11.,12.]])
        if partial: values[0,1]=np.nan
        xr.Dataset({'temperature':(('time','height'),values),'waterVapor':(('time','height'),np.ones((1,3)))},coords={'height':[0.,1.,2.],'time':pd.to_datetime([time])}).to_netcdf(path)
        return path
    def plan(self,bands=(6,)):
        _,profiles=scan(self.outputs,target_times=self.classified.loc[self.classified.category=='clear_sky','retrieval_time'])
        todo=pending_retrievals(self.classified,profile_index(profiles),bands,self.selection,self.outputs)
        save_todo(self.queue,todo); return todo
    def test_clear_only_missing_bands_and_partial_outputs(self):
        self.output()
        todo=self.plan([1,6])
        self.assertEqual(set(todo.case_id),{'clear'})
        self.assertEqual(set(todo.model),{'Ch1','Ch2_B1'})
        self.output(partial=True)
        todo=self.plan([6])
        self.assertIn('Ch2_B6',todo.model.tolist())
        self.assertEqual(todo.set_index('model').loc['Ch2_B6','reason'],'incomplete_output')
        self.classified['category']='not_clear_sky'
        self.assertTrue(self.plan().empty)
    def test_completion_grid_uses_usable_records_and_selected_bands(self):
        cases=self.classified.copy()
        second=cases.loc[cases.category=='clear_sky'].iloc[0].copy()
        second['case_id']='second'
        second['retrieval_time']=pd.Timestamp('2025-01-01T14:15Z')
        cases=pd.concat([cases,pd.DataFrame([second])],ignore_index=True)
        index=pd.DataFrame({'model':['Ch2_B6','Ch1','Ch2_B6'],
                            'status':['usable','partial','usable'],
                            'time':pd.to_datetime(['2025-01-01T12:16:00Z','2025-01-01T12:15:00Z','2025-01-01T14:16:01Z'])})
        grid=completion_matrix(cases,index,['Ch1','Ch2_B6'],60.)
        self.assertEqual(grid.index.tolist(),['clear','second'])
        self.assertEqual(grid.to_numpy().tolist(),[[False,True],[False,False]])
        from dashboard_catalog import completion_summary
        table,all_complete,none_complete=completion_summary(grid[['Ch2_B6']])
        self.assertEqual((table['Completed retrievals'].tolist(),all_complete,none_complete),([1],1,1))
        _,all_complete,none_complete=completion_summary(grid)
        self.assertEqual((all_complete,none_complete),(0,1))
    def test_ten_minute_tolerance_applies_to_catalog_and_live_queue(self):
        from config import RETRIEVAL_TODO_TOLERANCE_SECONDS
        tolerance = RETRIEVAL_TODO_TOLERANCE_SECONDS
        self.assertEqual(tolerance, 600.)
        models = ['Ch2_B6']
        target = self.classified.loc[self.classified.category.eq('clear_sky'), 'retrieval_time']
        for stamp, expected in [('2025-01-01T12:24:59', True),
                                ('2025-01-01T12:05:00', True),
                                ('2025-01-01T12:25:01', False)]:
            with self.subTest(stamp=stamp):
                # Start with a queued job, then let the live checker find the output.
                plan = pending_retrievals(self.classified, profile_index([]), [6],
                                          self.selection, self.outputs, tolerance, models=models)
                save_todo(self.queue, plan)
                self.output(time=stamp)
                _, profiles = scan(self.outputs, target_times=target, tolerance_seconds=tolerance)
                index = profile_index(profiles)
                self.assertEqual(bool(completion_matrix(self.classified, index, models, tolerance).loc['clear', 'Ch2_B6']), expected)
                self.assertEqual(pending_retrievals(self.classified, index, [6], self.selection,
                                                    self.outputs, tolerance, models=models).empty, expected)
                self.assertEqual(pending_todo(self.queue, self.outputs).empty, expected)

    def test_mixed_timestamp_precision_survives_inventory_and_live_matching(self):
        from catalog_retrievals import create_catalog
        from dashboard_data import read_index

        models = ['Ch2_B6']
        # The whole-second record sorts first but is outside the matching window.
        self.output(time='2025-01-01T11:15:00', filename='tropoeOutput_Ch2_B6.20250101.111500.nc')
        fractional = self.output(time='2025-01-01T12:15:00.125',
                                 filename='tropoeOutput_Ch2_B6.20250101.121500.nc')
        out, _, _ = create_catalog(self.outputs)
        index, _ = read_index(self.outputs, catalog=out/'profiles.csv')
        self.assertIn(str(fractional), index.file.tolist())
        self.assertTrue(pending_retrievals(self.classified, index, [6], self.selection,
                                           self.outputs, 600., models=models).empty)
        _, profiles = scan(self.outputs)
        self.assertEqual(len(profile_index(profiles)), 2)

    def test_scanner_skips_profile_variables_outside_clear_times(self):
        self.output()
        # Outside the clear cohort: valid timestamp but no T/q variables at all.
        xr.Dataset(coords={'time':pd.to_datetime(['2025-01-01T13:15'])}).to_netcdf(self.outputs/'tropoeOutput_Ch1.20250101.131500.nc')
        files,profiles=scan(self.outputs,target_times=[pd.Timestamp('2025-01-01T12:15Z')])
        self.assertEqual(len(profiles),1)
        self.assertEqual(next(f['status'] for f in files if f['channel']==1),'outside_selection')
    def test_runner_rechecks_stale_plan_and_runs_only_missing_pair(self):
        todo=self.plan()
        self.assertEqual(set(todo.model),{'Ch1','Ch2_B6'})
        self.output() # Completed AFTER to-do creation, with a misleading filename time.
        calls=[]
        def run(date,channel,band):
            calls.append((date,channel,band))
            self.output('Ch1')
        results=execute_todo(self.queue,self.outputs,run)
        self.assertEqual(calls,[('202501011212',1,None)])
        self.assertEqual({r['status'] for r in results},{'completed','already_complete'})
        self.assertTrue(all(r['status']=='already_complete' for r in execute_todo(self.queue,self.outputs,run)))
        self.assertEqual(len(calls),1)
        self.assertTrue(self.queue.with_name('todo_last_run.csv').is_file())
    def test_skip_bands_keeps_todo_and_records_skipped_pairs(self):
        self.plan()
        before=self.queue.read_bytes()
        calls=[]
        def run(date,channel,band):
            calls.append((channel,band))
            self.output('Ch1')
        results=execute_todo(self.queue,self.outputs,run,['6'])
        self.assertEqual(calls,[(1,None)])
        self.assertEqual({r['model']:r['status'] for r in results},
                         {'Ch1':'completed','Ch2_B6':'skipped_band'})
        self.assertEqual(self.queue.read_bytes(),before)
        self.assertEqual(pd.read_csv(self.root/'todo_last_run.csv').status.tolist(),
                         ['completed','skipped_band'])
        self.assertEqual(normalize_skip_bands(['Ch1','3, Ch2_B6']),{'Ch1','Ch2_B3','Ch2_B6'})
        with self.assertRaisesRegex(ValueError,'Unknown band'):
            normalize_skip_bands(['Ch2_B99'])
    def test_download_plan_rechecks_completed_outputs_and_skipped_bands(self):
        self.plan([1,6])
        before=self.queue.read_bytes()
        self.output('Ch1')
        pending=pending_todo(self.queue,self.outputs,['1'])
        self.assertEqual(pending.model.tolist(),['Ch2_B6'])
        self.assertEqual(self.queue.read_bytes(),before)
    def test_group_entrypoint_uses_configured_queue(self):
        import runpy
        import types
        import config
        from unittest.mock import Mock
        self.output(); self.plan()
        fake_utils=types.ModuleType('utils')
        fake_vip=types.ModuleType('vip_gen'); fake_vip.VIP=Mock(return_value=object())
        fake_single=types.ModuleType('SINGLE_TROPoe')
        def run(date,vip,channel=None,band=None,verbose=None):
            self.assertEqual((date,channel,band),('202501011212',1,None))
            self.output('Ch1')
        fake_single.run_tropoe=Mock(side_effect=run)
        with patch.multiple(config, RETRIEVAL_TODO_MANIFEST=str(self.queue), RETRIEVAL_DIR=str(self.root), UNIVERSAL_RETRIEVAL_DIR=str(self.outputs), GROUP_NAME='outputs'), patch.dict(sys.modules, {'utils':fake_utils,'vip_gen':fake_vip,'SINGLE_TROPoe':fake_single}), patch.object(sys,'argv',['GROUP_TROPoe.py']):
            runpy.run_path(str(Path(__file__).resolve().parents[1]/'GROUP_TROPoe.py'),run_name='__main__')
        fake_single.run_tropoe.assert_called_once()
        fake_vip.VIP.assert_called_once_with(in_group=True, isolated_work=True)
        fake_single.run_tropoe.reset_mock()
        fake_vip.VIP.reset_mock()
        with patch.multiple(config, RETRIEVAL_TODO_MANIFEST=str(self.queue), RETRIEVAL_DIR=str(self.root), UNIVERSAL_RETRIEVAL_DIR=str(self.outputs), GROUP_NAME='outputs'), patch.dict(sys.modules, {'utils':fake_utils,'vip_gen':fake_vip,'SINGLE_TROPoe':fake_single}), patch.object(sys,'argv',['GROUP_TROPoe.py','--skip-bands','Ch1,6']):
            runpy.run_path(str(Path(__file__).resolve().parents[1]/'GROUP_TROPoe.py'),run_name='__main__')
        fake_single.run_tropoe.assert_not_called()
        fake_vip.VIP.assert_not_called()

    def test_only_bands_overrides_skip_and_isolates_reports(self):
        self.plan([1,6])
        original = self.queue.read_bytes()
        calls=[]
        def run(date, channel, band):
            calls.append((channel, band))
            self.output('Ch1' if channel == 1 else 'Ch2_B'+str(band))
        report = self.root/'worker.csv'
        results=execute_todo(self.queue, self.outputs, run, skip_bands=['6'], only_bands=['6'], report_path=report)
        self.assertEqual(calls, [(2,6)])
        self.assertEqual([r['model'] for r in results], ['Ch2_B6'])
        self.assertTrue(report.exists())
        self.assertFalse((self.root/'todo_last_run.csv').exists())
        self.assertEqual(self.queue.read_bytes(),original)
        with self.assertRaises(ValueError):
            execute_todo(self.queue,self.outputs,run,only_bands=[])

    def test_cli_only_bands_ignores_config(self):
        import runpy, types, config
        from unittest.mock import Mock
        self.plan([1,6])
        fake_utils=types.ModuleType('utils')
        fake_vip=types.ModuleType('vip_gen'); fake_vip.VIP=Mock()
        fake_single=types.ModuleType('SINGLE_TROPoe')
        def run(date,vip,channel=None,band=None,verbose=None):
            self.output('Ch1' if channel == 1 else 'Ch2_B'+str(band))
        fake_single.run_tropoe=Mock(side_effect=run)
        with patch.multiple(config, RETRIEVAL_TODO_MANIFEST=str(self.queue), RETRIEVAL_DIR=str(self.root), UNIVERSAL_RETRIEVAL_DIR=str(self.outputs),
                            GROUP_NAME='outputs', GROUP_TROPOE_SKIP_BANDS=[6]), \
             patch.dict(sys.modules, {'utils':fake_utils,'vip_gen':fake_vip,'SINGLE_TROPoe':fake_single}), \
             patch.object(sys,'argv',['GROUP_TROPoe.py','--bands','6']):
            runpy.run_path(str(Path(__file__).resolve().parents[1]/'GROUP_TROPoe.py'),run_name='__main__')
        fake_single.run_tropoe.assert_called_once()
        self.assertEqual(fake_single.run_tropoe.call_args.kwargs['band'],6)
        fake_vip.VIP.assert_called_once_with(in_group=True, isolated_work=True)
        self.assertEqual(len(list(self.root.glob('todo_run_Ch2_B6_*.csv'))),1)

    def test_worker_vip_paths_are_distinct(self):
        import vip_gen
        with patch.object(vip_gen,'DATA_DIR',str(self.root)), patch.object(vip_gen,'VIP_DIR',str(self.root)), patch.object(vip_gen,'SHARED_RETRIEVAL_OUTPUT_DIR',str(self.root/'shared')):
            first=vip_gen.VIP(in_group=True,isolated_work=True)
            second=vip_gen.VIP(in_group=True,isolated_work=True)
            self.assertNotEqual(first.vip_file,second.vip_file)
            self.assertNotEqual(first.lbl_temp_dir,second.lbl_temp_dir)
            self.assertTrue(Path(first.lbl_temp_dir).is_dir())
            first.write_vip(irs_channel=2,band=6)
            self.assertIn('lbl_temp_dir = '+first.lbl_temp_dir,Path(first.vip_file).read_text())

    def test_failure_empty_and_invalid_plans(self):
        self.output(); self.plan()
        def fails(*args): raise RuntimeError('retrieval failure')
        results=execute_todo(self.queue,self.outputs,fails)
        self.assertEqual(results[0]['status'],'failed')
        # No output created must not be reported as completed.
        self.assertEqual(execute_todo(self.queue,self.outputs,lambda *args:None)[0]['status'],'still_missing_or_incomplete')
        frame=pd.read_csv(self.queue).fillna(''); frame['category']='not_clear_sky'; save_todo(self.queue,frame)
        with self.assertRaisesRegex(ValueError,'only clear-sky'): execute_todo(self.queue,self.outputs,fails)
        save_todo(self.queue,frame.iloc[:0])
        self.assertEqual(execute_todo(self.queue,self.outputs,fails),[])
        with self.assertRaises(FileNotFoundError): execute_todo(self.root/'absent.csv',self.outputs,fails)

if __name__=='__main__': unittest.main()

