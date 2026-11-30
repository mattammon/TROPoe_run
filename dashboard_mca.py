"""Exploratory, sonde-anchored MCA of spectra and profile departures."""
import io
import json
import zipfile
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st
import dashboard_data as data
from datetime_compat import utc_times
from spectral_mca import load_cases, fit_mca, mode_diagnostics


def spectral_line(wn, values):
    breaks=np.flatnonzero(np.diff(wn)>1.5*np.median(np.diff(wn)))+1
    return np.insert(wn,breaks,np.nan),np.insert(values,breaks,np.nan)


def covariance_figure(wn, height, values, title):
    # Fill spectral gaps with NaN instead of stretching adjacent cells over them.
    spacing=float(np.median(np.diff(wn)))
    xx=np.arange(wn[0],wn[-1]+spacing*.5,spacing)
    if len(xx)>20000: raise ValueError('Spectral grid too irregular for a heatmap')
    zz=np.full((len(height),len(xx)),np.nan)
    ix=np.rint((wn-wn[0])/spacing).astype(int)
    if len(np.unique(ix))!=len(ix): raise ValueError('Overlapping spectral heatmap cells')
    zz[:,ix]=values.T
    bound=float(np.max(abs(values))) or 1.
    fig=go.Figure(go.Heatmap(x=xx,y=height,z=zz,colorscale='RdBu_r',zmin=-bound,zmax=bound,
                            hoverongaps=False,colorbar=dict(title='Covariance')))
    fig.update_layout(title=title,xaxis_title='Wavenumber (cm⁻¹)',yaxis_title='Height (km AGL)',
                      plot_bgcolor='#ddd',height=450)
    return fig


def export_result(result, bundle, grid, settings):
    buffer=io.BytesIO()
    arrays={k:v for k,v in result.items() if isinstance(v,np.ndarray)}
    arrays.update(height_km=grid,wavenumber=bundle['wavenumber'][result['keep']],input_wavenumber=bundle['wavenumber'],
                  input_radiance=bundle['y'],input_uncertainty=bundle['uncertainty'],
                  input_retrieved_departure=bundle['retrieved'],input_sonde_departure=bundle['sonde'])
    npz=io.BytesIO(); np.savez_compressed(npz,**arrays)
    meta=bundle['metadata'].copy(); meta['subset']=np.where(result['train'],'training','held out')
    with zipfile.ZipFile(buffer,'w',zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('settings.json',json.dumps(settings,indent=2))
        archive.writestr('cases.csv',meta.to_csv(index=False))
        archive.writestr('exclusions.csv',bundle['issues'].to_csv(index=False))
        archive.writestr('mca_arrays.npz',npz.getvalue())
    return buffer.getvalue()


def render_mca(cases,index,models,source,tolerance,chart):
    st.subheader('Spectra–profile MCA')
    st.caption('Compare how measured spectra covary with radiosonde and retrieved departures from each case’s actual prior. '
               'Modes and preprocessing are fitted only on training days. No retrievals are executed.')
    if not models or cases.empty:
        st.info('Select a collection and at least one band.'); return
    model=st.selectbox('Band',models,key='mca_band')
    variable=st.radio('Variable',['T','q'],format_func=lambda v:data.VARIABLES[v][0],horizontal=True,key='mca_variable')
    a,b,c=st.columns(3)
    bottom=a.number_input('Layer bottom (km AGL)',0.,value=0.,step=.1,key='mca_bottom')
    top=b.number_input('Layer top (km AGL)',0.,value=2.,step=.1,key='mca_top')
    dz=c.number_input('Vertical spacing (m)',10,1000,50,10,key='mca_spacing')
    meta=data.case_metadata(cases)
    seasons=st.multiselect('Seasons',list(data.GROUP_ORDERS['Season']),default=list(data.GROUP_ORDERS['Season']),key='mca_seasons')
    selected=cases.loc[cases.case_id.isin(meta.loc[meta.Season.isin(seasons),'case_id'])].copy()
    with st.expander('Analysis settings and interpretation',expanded=True):
        scaling=st.selectbox('Spectral scaling',['none','retrieval uncertainty','standard deviation'],key='mca_scale')
        adjust=st.checkbox('Remove annual and UTC-diurnal harmonics (fit on training cases)',key='mca_adjust')
        qc=st.checkbox('Require qc_flag = 0',value=True,key='mca_qc')
        holdout=st.slider('Held-out fraction of UTC days',.1,.5,.25,.05,key='mca_holdout')
        seed=st.number_input('Day-split random seed',0,1000000,42,key='mca_seed')
        st.caption('Inputs are saved observed radiances (obs_flag=1), not final residuals or prior innovations. '
                   'Uncertainty scaling uses fixed training RMS uncertainties, not full covariance whitening. '
                   'Both profile fields stay in the same physical units on uniform-height bin centers. '
                   'No independent profile standardization, spectral interpolation, or extrapolation is used.')
        st.caption('Whole UTC days are held out, but neighboring days can remain related. '
                   'Seasonal removal changes the scientific question. QC filtering may exclude difficult regimes. '
                   'Mode numbers across bands or separate MCAs do not identify the same pattern.')
    settings=dict(model=model,variable=variable,bottom=bottom,top=top,spacing_m=dz,seasons=seasons,
                  scaling=scaling,harmonics=adjust,qc_zero=qc,holdout=holdout,seed=int(seed),
                  master=source['master'],input='saved observed radiance',schema=1)
    # Any change of cohort/inventory/settings hides the old result until recomputed.
    key=json.dumps(settings,sort_keys=True)+str(pd.util.hash_pandas_object(selected.astype(str),index=True).sum())
    key+=str(pd.util.hash_pandas_object(index.astype(str),index=True).sum())
    if st.button('Compute MCA',type='primary',key='mca_compute'):
        st.session_state.pop('mca_result',None)
        progress=st.progress(0.,text='Reading paired spectra and profiles…')
        try:
            if top<=bottom or top-bottom<dz/1000:
                raise ValueError('Choose a layer at least one vertical bin thick')
            edges=np.arange(bottom,top+1e-9,dz/1000); grid=(edges[1:]+edges[:-1])/2
            bundle=load_cases(selected,index,model,source,tolerance,grid,variable,qc,
                              lambda i,n:progress.progress(i/max(n,1),text=f'Reading paired case {i}/{n}'))
            times=utc_times(bundle['metadata'].time)
            nuisance=None
            if adjust:
                year=2*np.pi*(times.dt.dayofyear-1)/365.25
                hour=2*np.pi*(times.dt.hour+times.dt.minute/60)/24
                nuisance=np.column_stack([np.sin(year),np.cos(year),np.sin(hour),np.cos(hour)])
            result=fit_mca(bundle['y'],bundle['retrieved'],bundle['sonde'],times.dt.strftime('%Y%m%d'),
                           holdout=holdout,seed=int(seed),scaling=scaling,uncertainty=bundle['uncertainty'],nuisance=nuisance)
            settings['created_utc']=pd.Timestamp.now(tz='UTC').isoformat()
            st.session_state.mca_result=dict(key=key,bundle=bundle,result=result,grid=grid,settings=settings)
        except Exception as exc:
            st.error('MCA could not be computed: '+str(exc))
        finally: progress.empty()
    saved=st.session_state.get('mca_result')
    if not saved or saved['key']!=key:
        st.info('Choose settings and Compute MCA. Changed files are reread whenever Compute MCA is pressed.'); return
    bundle,r,grid=saved['bundle'],saved['result'],saved['grid']
    wn=bundle['wavenumber'][r['keep']]; unit=data.VARIABLES[variable][1]
    st.write(f"{len(bundle['metadata'])} paired cases · {r['train'].sum()} training / {r['test'].sum()} held out · "
             f"{len(wn)} retained spectral elements · {len(r['singular'])} nonzero sonde modes")
    st.caption(f"{bundle['dropped_channels']} spectral elements excluded for missing/invalid values or sentinel forward calculations; "
               f"{int((~r['keep']).sum())} additional constant training elements excluded. "
               f"Actual uniform-bin layer: {grid[0]-dz/2000:g}–{grid[-1]+dz/2000:g} km.")
    mode=int(st.number_input('Sonde-anchored mode',1,len(r['singular']),1,key='mca_mode'))-1
    d=mode_diagnostics(r,mode)
    st.dataframe(pd.DataFrame([dict(heldout_spectral_sonde_score_correlation=d['heldout_correlation'],
        heldout_sonde_score_prediction_skill=d['heldout_skill'],heldout_departure_profile_rmse=d['heldout_profile_rmse'])]))
    st.caption('Prediction skill = 1 − held-out MSE / training-mean baseline MSE; negative is worse than baseline. '
               'Profile RMSE compares departures after the selected nuisance removal; it is not necessarily raw retrieval RMSE.')
    a,b=st.columns(2)
    with a:
        fig=go.Figure(); xx,yy=spectral_line(wn,r['spectral_modes'][:,mode])
        fig.add_scatter(x=xx,y=yy,mode='lines',name='Spectral MCA loading')
        fig.update_layout(title=f'Mode {mode+1} · spectral pattern',xaxis_title='Wavenumber (cm⁻¹)',yaxis_title='Loading in scaled spectral coordinates')
        chart(fig,'mca_spectral_mode')
    with b:
        fig=go.Figure()
        for subset,dash in [('train','dash'),('test','solid')]:
            for field,color in [('sonde','#0072B2'),('retrieved','#D55E00')]:
                fig.add_scatter(x=d[subset+'_'+field],y=grid,mode='lines',name=f'{subset} · {field}',line=dict(color=color,dash=dash))
        fig.update_layout(title='Profiles associated with the SAME spectral score',xaxis_title=f'{unit} per training spectral-score SD',yaxis_title='Height (km AGL)')
        chart(fig,'mca_shared_profiles')
    fig=make_subplots(rows=1,cols=2,subplot_titles=('Spectral score vs sonde profile-mode score','Spectral score vs retrieved profile-mode score'))
    for col,field in [(1,'sonde_score'),(2,'retrieved_score')]:
        for subset,color in [('train','#999999'),('test','#0072B2')]:
            mask=r[subset]
            fig.add_trace(go.Scatter(x=r['scores'][mask,mode],y=d[field][mask],mode='markers',name=subset,
                legendgroup=subset,showlegend=col==1,marker=dict(color=color,opacity=.65),
                text=bundle['metadata'].time[mask],hovertemplate='%{text}<br>spectral score %{x:.3f}<br>profile score %{y:.3f}<extra></extra>'),1,col)
    fig.update_xaxes(title_text='Spectral score / training SD');fig.update_yaxes(title_text=f'Common sonde profile-mode score ({unit})')
    chart(fig,'mca_scores')
    difference=d['test_retrieved']-d['test_sonde']; fig=go.Figure()
    if 'difference_ci' in d:
        lo,hi=d['difference_ci']
        fig.add_scatter(x=lo,y=grid,line=dict(width=0),showlegend=False)
        fig.add_scatter(x=hi,y=grid,line=dict(width=0),fill='tonextx',name='95% day-bootstrap interval')
    fig.add_scatter(x=difference,y=grid,mode='lines',name='Retrieved − sonde slope')
    fig.update_layout(title='Held-out relationship difference',xaxis_title=f'{unit} per training spectral-score SD',yaxis_title='Height (km AGL)')
    chart(fig,'mca_slope_difference')
    st.caption('Bootstrap resamples held-out days, conditional on the fitted mode. It does not include mode-selection uncertainty; '
               'with few days its interval is only exploratory. Positive/negative slopes are relationships, not proof of spectral causation.')
    section=st.radio('Covariance maps',['Training','Held out'],horizontal=True,key='mca_cov_subset')
    mask=r['train'] if section=='Training' else r['test']
    def cross(a,b):
        return (a-a.mean(axis=0)).T@(b-b.mean(axis=0))/(len(a)-1)
    cs=cross(r['y'][mask],r['sonde'][mask]); cr=cross(r['y'][mask],r['retrieved'][mask])
    chart(covariance_figure(wn,grid,cr-cs,section+' · spectrum-associated retrieval error'),'mca_error_covariance')
    with st.expander('Sonde and retrieved cross-covariance maps'):
        chart(covariance_figure(wn,grid,cs,'Spectra × sonde departure'),'mca_sonde_covariance')
        chart(covariance_figure(wn,grid,cr,'Spectra × retrieved departure'),'mca_ret_covariance')
    st.caption('Error covariance = Cov(scaled spectra, retrieved − sonde departure). It is signed and not a correlation; '
               'units depend on spectral scaling. Grey cells are spectral gaps. Each map has its own symmetric color range.')
    with st.expander('Independent MCA comparison (mode numbers need not correspond)'):
        fig=go.Figure()
        for values,name in [(r['singular'],'Spectra–sonde MCA'),(r['retrieval_singular'],'Spectra–retrieval MCA')]:
            frac=values**2/np.sum(values**2) if np.any(values) else values*0
            fig.add_scatter(x=np.arange(1,len(values)+1),y=frac,mode='lines+markers',name=name)
        fig.update_layout(xaxis_title='Independent mode number',yaxis_title='Fraction of squared cross-covariance',title='Training covariance concentration')
        chart(fig,'mca_independent_scv')
        ret_mode=int(st.number_input('Independent retrieval MCA mode',1,len(r['retrieval_singular']),1,key='mca_ret_mode'))-1
        ru=r['retrieval_spectral_modes'][:,ret_mode].copy()
        rv=r['retrieval_profile_modes'][:,ret_mode].copy()
        if ru@r['spectral_modes'][:,mode]<0: ru*=-1; rv*=-1
        compare=make_subplots(rows=1,cols=2,subplot_titles=('Independent spectral loadings','Independent profile loadings'))
        for label,u,v in [(f'Sonde mode {mode+1}',r['spectral_modes'][:,mode],r['profile_modes'][:,mode]),
                           (f'Retrieval mode {ret_mode+1}',ru,rv)]:
            xx,yy=spectral_line(wn,u)
            compare.add_trace(go.Scatter(x=xx,y=yy,mode='lines',name=label,legendgroup=label),1,1)
            compare.add_trace(go.Scatter(x=v,y=grid,mode='lines',name=label,legendgroup=label,showlegend=False),1,2)
        compare.update_xaxes(title_text='Wavenumber (cm⁻¹)',row=1,col=1)
        compare.update_xaxes(title_text='Unit-norm profile loading',row=1,col=2)
        compare.update_yaxes(title_text='Height (km AGL)',row=1,col=2)
        chart(compare,'mca_independent_modes')
        st.caption('Signs are aligned for display using the spectral-vector dot product. These independently optimized unit-norm '
                   'patterns can rotate or reorder; use shared-score slopes to compare physical amplitudes.')
        st.caption('A large squared-covariance fraction is not explained profile variance, DFS, or held-out skill. '
                   'Independent retrieval MCA patterns are included in the exported NPZ; shared-profile plots above always use the sonde MCA spectral basis.')
    with st.expander('Cases, exclusions and downloads'):
        metadata=bundle['metadata'].copy(); metadata['subset']=np.where(r['train'],'training','held out')
        st.dataframe(metadata);st.dataframe(bundle['issues'])
        st.download_button('Download MCA analysis bundle',export_result(r,bundle,grid,saved['settings']),
                           file_name=f'mca_{model}_{variable}.zip',mime='application/zip')
        slopes=pd.DataFrame(dict(height_km=grid,training_sonde=d['train_sonde'],training_retrieved=d['train_retrieved'],
                                 heldout_sonde=d['test_sonde'],heldout_retrieved=d['test_retrieved'],difference=difference))
        if 'difference_ci' in d: slopes['difference_lower'],slopes['difference_upper']=d['difference_ci']
        st.download_button('Download selected mode profile comparison',slopes.to_csv(index=False),'mca_mode_profiles.csv','text/csv')
        st.caption('Results stay in this browser session until replaced. Download the bundle to retain inputs, modes, preprocessing, split and provenance. '
                   'Source catalogs and retrieval files are never modified.')
