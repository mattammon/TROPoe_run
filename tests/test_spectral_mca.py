import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile
import numpy as np
import pandas as pd
import xarray as xr
from spectral_mca import fit_mca, mode_diagnostics, load_cases


class MCATests(unittest.TestCase):
    def inputs(self):
        rng=np.random.default_rng(4); t=rng.normal(size=80)
        y=t[:,None]*np.array([1.,2.,-1.])[None,:]
        s=t[:,None]*np.array([2.,-3.,1.])[None,:]
        return y,s*.4,s,np.repeat(np.arange(40),2).astype(str)

    def test_recovers_attenuated_relationship_and_day_holdout(self):
        y,r,s,days=self.inputs(); a=fit_mca(y,r,s,days)
        self.assertFalse(set(days[a['train']])&set(days[a['test']]))
        self.assertEqual(len(a['singular']),1)
        d=mode_diagnostics(a,0,bootstrap=20)
        np.testing.assert_allclose(d['test_retrieved'],.4*d['test_sonde'],rtol=1e-10)
        self.assertAlmostEqual(d['heldout_skill'],1.)
        self.assertAlmostEqual(abs(d['heldout_correlation']),1.)
        e=a['retrieved']-a['sonde']; yy=a['y']; train=a['train']
        np.testing.assert_allclose(a['covariance_error'],yy[train].T@e[train]/(train.sum()-1),atol=1e-12)

    def test_heldout_changes_cannot_change_modes_or_preprocessing(self):
        y,r,s,days=self.inputs(); a=fit_mca(y,r,s,days,scaling='standard deviation')
        test=a['test']; y[test]+=1000; s[test]*=-50
        b=fit_mca(y,r,s,days,scaling='standard deviation')
        for key in ('spectral_modes','profile_modes','scale','spectral_center_model','sonde_center_model'):
            np.testing.assert_allclose(a[key],b[key])
        self.assertLess(mode_diagnostics(b,0,bootstrap=0)['heldout_skill'],0)

    def test_nuisance_training_fit_and_constants(self):
        y,r,s,days=self.inputs(); n=np.linspace(-1,1,len(y))[:,None]
        y=np.column_stack([y+4*n,np.ones(len(y))]);s=s+2*n;r=r+2*n
        a=fit_mca(y,r,s,days,nuisance=n)
        self.assertFalse(a['keep'][-1]);self.assertEqual(a['design'].shape[1],2)
        np.testing.assert_allclose(a['design'][a['train']].T@a['sonde'][a['train']],0,atol=1e-10)
        with self.assertRaises(ValueError):fit_mca(y[:6],r[:6],s[:6],days[:6])

    def test_loader_actual_prior_grid_sentinels_and_duplicate_records(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);ret=root/'ret.nc';sonde=root/'sonde.cdf'
            z=np.array([0.,1.,2.]);time=np.array(['2025-01-01T00:00'],dtype='datetime64[ns]')
            xr.Dataset({'temperature':(('time','height'),[[20.,15.,10.]],{'units':'degC'}),
                'waterVapor':(('time','height'),[[5.,4.,3.]],{'units':'g/kg'}),
                'Xa':('state',[18.,14.,9.,4.,3.,2.]),'arb1':('state',[1,1,1,2,2,2]),
                'obs_vector':(('time','obs'),[[1.,2.,3.]]),
                'obs_vector_uncertainty':(('time','obs'),[[.1,.1,.1]]),
                'forward_calc':(('time','obs'),[[1.,2.,-777.]]),
                'obs_flag':('obs',[1,1,1]),'obs_dimension':('obs',[2000.,2001.,2200.]),
                'qc_flag':('time',[0])},coords={'height':('height',z,{'units':'km'}),'time':time}).to_netcdf(ret)
            xr.Dataset({'alt':('level',z*1000,{'units':'m'}),'tdry':('level',[19.,14.,8.],{'units':'degC'}),
                        'pres':('level',[1000.,900.,800.],{'units':'hPa'}),'rh':('level',[50.,50.,50.])}).to_netcdf(sonde)
            cases=pd.DataFrame(dict(case_id=['a','b'],sounding_file=str(sonde),sounding_time=pd.Timestamp('2025-01-01',tz='UTC'),
                                    retrieval_time=pd.Timestamp('2025-01-01',tz='UTC')))
            index=pd.DataFrame(dict(file=[str(ret)],profile_index=[0],model=['Ch2_B33'],time=[pd.Timestamp('2025-01-01',tz='UTC')],status=['usable']))
            b=load_cases(cases,index,'Ch2_B33',{'master':str(root/'master.csv')},60,np.array([.5,1.5]),'T')
            np.testing.assert_allclose(b['retrieved'],[[1.5,1.]])
            np.testing.assert_allclose(b['sonde'],[[.5,-.5]])
            self.assertEqual(b['dropped_channels'],1);self.assertEqual(len(b['issues']),1)
            self.assertEqual(b['y'].shape,(1,2))

    def test_dashboard_and_export(self):
        from streamlit.testing.v1 import AppTest
        from dashboard_mca import export_result
        y,r,s,days=self.inputs(); times=pd.date_range('2025-01-01',periods=len(y),tz='UTC')
        metadata=pd.DataFrame(dict(case_id=[str(i) for i in range(len(y))],time=times.astype(str),file='fake.nc'))
        bundle=dict(y=y,retrieved=r,sonde=s,uncertainty=np.ones_like(y),wavenumber=np.array([2000.,2001.,2002.]),
                    metadata=metadata,issues=pd.DataFrame(columns=['case_id','reason']),dropped_channels=0)
        result=fit_mca(y,r,s,days)
        payload=export_result(result,bundle,np.array([.5,1.,1.5]),{'model':'Ch2_B33'})
        with zipfile.ZipFile(io.BytesIO(payload)) as z:
            self.assertEqual(json.loads(z.read('settings.json'))['model'],'Ch2_B33')
            arrays=np.load(io.BytesIO(z.read('mca_arrays.npz')))
            self.assertEqual(arrays['input_radiance'].shape,y.shape)
        script='''
import streamlit as st
import pandas as pd
from dashboard_mca import render_mca
times=pd.date_range('2025-01-01',periods=80,tz='UTC')
cases=pd.DataFrame(dict(case_id=[str(i) for i in range(80)],sounding_time=times,retrieval_time=times,category='clear_sky',asi_state='clear_sky',radiance_state='clear_sky'))
index=pd.DataFrame(dict(model=['Ch2_B33']))
render_mca(cases,index,['Ch2_B33'],{'master':'master.csv'},600,lambda fig,name:st.plotly_chart(fig,key=name))
'''
        with patch('dashboard_mca.load_cases',return_value=bundle):
            app=AppTest.from_string(script).run()
            self.assertFalse(app.exception)
            # Match the synthetic three-level vertical grid to the mocked loader.
            app.number_input(key='mca_top').set_value(.15)
            app.button(key='mca_compute').click().run(timeout=30)
            self.assertFalse(app.exception)
            self.assertGreater(len(app.get('plotly_chart')),4)


if __name__=='__main__':unittest.main()
