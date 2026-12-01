import numpy as np
import pytest
from pathlib import Path
import xarray as xr
import dashboard_iterations as d


def job(tmp_path, band, wn, steps=(0,1,3)):
    work=tmp_path/band;work.mkdir()
    z=np.array([0.,1.,2.]); xa=np.array([20.,14.,8.,10.,7.,4.]);n=len(xa)
    meta=dict(z=z,Xa=xa,Xop=xa+3,Akernal=np.eye(n),obs_dimension=np.array(wn),obs_flag=np.ones(len(wn)),obs_vector=np.arange(len(wn),dtype=float),version='09ab443')
    def write(name,a,step):
        a=np.asarray(a);xr.Dataset({'var':(tuple('d'+str(i) for i in range(a.ndim)),a)}).to_netcdf(work/f'debug_output.{name}.iter_{step}.cdf')
    write('Xa',xa,0);write('Y',meta['obs_vector'],0)
    for step in steps:
        write('Xn',xa+step,step);write('Akern',np.eye(n),step)
        write('Kij',np.tile(np.asarray(wn)[:,None],(1,n))+step,step)
    j=d.load_history(str(work),meta)
    return j


def test_history_missing_and_final(tmp_path):
    j=job(tmp_path,'Ch1',[600.,601.])
    assert set(j['history'])=={0,1,3}
    assert j['final']==[3]
    f,missing=d.profile_figure({'Ch1':j},['Ch1'],3,'Change from previous iteration',False,False,None,2)
    assert missing==['Ch1'] and not f.data  # never silently bridges 1 -> 3
    f,_=d.profile_figure({'Ch1':j},['Ch1'],1,'Change from previous iteration',True,False,None,2)
    np.testing.assert_allclose(f.data[0].x,1)
    limits=d.fixed_limits([f],True)
    assert all(lo==-hi for lo,hi in limits)


def test_coordinate_difference(tmp_path):
    a=job(tmp_path,'Ch2_B32',[2000.,2050.,2100.]); b=job(tmp_path,'Ch2_B33',[2050.,2100.,2200.])
    v=d.difference_view(d.matrix_view(a,'Kij',1,'q'),d.matrix_view(b,'Kij',0,'q'))
    assert v[0].shape==(2,3)
    np.testing.assert_allclose(v[0],1)
    assert v[1]==[(1,2050.),(1,2100.)]
    with pytest.raises(ValueError,match='No shared'):
        d.common_indices([(1,500.)],[(1,2000.)],'observation')
    with pytest.raises(ValueError,match='Ambiguous'):
        d.common_indices([(1,500.)],[(1,500.),(1,500.)],'observation')


def test_kernel_orientation_and_reference(tmp_path):
    j=job(tmp_path,'Ch1',[600.,601.])
    p=Path(j['work'])/'debug_output.Akern.iter_0.cdf'
    a=np.arange(36.).reshape(6,6)
    xr.Dataset({'var':(('a','b'),a)}).to_netcdf(p)
    np.testing.assert_array_equal(d.matrix_view(j,'Akern',0,'q')[0],a.T[3:,3:])
    j['meta']['obs_vector']=j['meta']['obs_vector']+100
    with pytest.raises(ValueError,match='differs'):d.load_history(j['work'],j['meta'])


def test_html_synchronized_and_escaped():
    html=d.workspace_html([dict(step=0,profiles=dict(data=[],layout={}),matrix=dict(data=[],layout={}),status='</script>')],'case')
    assert '<\\/script>' in html
    assert "Plotly.react('profiles'" in html and "Plotly.react('matrix'" in html
    assert 'window.parent.innerHeight' in html


def test_app_navigation(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    for name in ('archive','companion','load_history'):
        monkeypatch.setattr(d,name,getattr(d,name))
    for name in ('signature','companion_in_attempt'):
        monkeypatch.setattr(d.debug,name,getattr(d.debug,name))
    monkeypatch.setattr(d,'load_history_original',d.load_history,raising=False)
    a=job(tmp_path,'Ch1',[600.,601.]);b=job(tmp_path,'Ch2_B33',[2000.,2050.])
    # Real debug files; mock archive metadata discovery only.
    script=f'''
import streamlit as st
import pandas as pd
from types import SimpleNamespace
import dashboard_iterations as d
import numpy as np
root={str(tmp_path)!r}
case=pd.DataFrame([dict(case_id='case',sounding_time=pd.Timestamp('2024-01-01T00:07Z'),retrieval_time=pd.Timestamp('2024-01-01T00:00Z'),sounding_file='missing')])
meta=lambda m:dict(z=np.array([0.,1.,2.]),Xa=np.array([20.,14.,8.,10.,7.,4.]),Xop=np.array([23.,17.,11.,13.,10.,7.]),Akernal=np.eye(6),obs_dimension=np.array([600.,601.] if m=='Ch1' else [2000.,2050.]),obs_flag=np.ones(2),obs_vector=np.arange(2,dtype=float),version='09ab443')
d.archive=lambda root:(pd.DataFrame([dict(case_minute='202401010007',model=m,attempt=root+'/'+m,updated_ns=1) for m in ['Ch1','Ch2_B33']]),[])
d.debug.companion_in_attempt=lambda a,t,tol:(a+'/tropoeOutput_'+a.split('/')[-1]+'.nc',0)
d.debug.signature=lambda p:(str(p),0,0)
d.companion=lambda sig,record:meta(sig[0].split('/')[-2])
if not hasattr(d,"load_history_original"): d.load_history_original=d.load_history
# Archive layout has work/; fixture files are at attempt root.
d.load_history=lambda work,meta:d.load_history_original(work.rsplit('/work',1)[0],meta)
d.render_iterations(case,pd.DataFrame(),['Ch1','Ch2_B33'],dict(master='master.json'),SimpleNamespace(RETRIEVAL_DEBUG_DIR=root),600)
'''
    app=AppTest.from_string(script,default_timeout=30).run()
    assert not app.exception
    assert len(app.get('iframe'))==1  # sounding minute differs from rounded retrieval minute
    app.selectbox(key='iter_mode').select('Departure from prior').run()
    assert not app.exception
    app.checkbox(key='iter_diff').check().run()
    assert not app.exception
    # Different channels have no shared observation coordinates; page still renders profiles.
    assert len(app.get('iframe'))==1

    # A loader failure must be visible in the main page, not hidden in the sidebar.
    d.load_history=lambda *args: (_ for _ in ()).throw(ValueError('fixture unreadable Xn'))
    # The embedded script reassigns load_history, so fail at its underlying reader.
    monkeypatch.setattr(d, 'load_history_original', d.load_history)
    app.run()
    assert not app.exception
    assert any('fixture unreadable Xn' in str(item.value) for item in app.main.markdown)
