"""Global, read-only band-definition and reference optical-depth viewer."""
from pathlib import Path
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import spectralBands
from spectral_plot_axes import compact_spectrum

GASES = {'h2o':'H₂O', 'co2':'CO₂', 'n2o':'N₂O', 'co':'CO', 'ch4':'CH₄', 'o3':'O₃'}
COLORS = ['#0072B2','#E69F00','#009E73','#CC79A7','#D55E00','#562a9d']


def intervals(model):
    definition = spectralBands.ch1_bands if model == 'Ch1' else spectralBands.ch2_bands['band'+model.split('_B')[1]]
    result=[]
    for segment in definition.split(','):
        low,high=map(float,segment.strip().split('-'))
        if not np.isfinite([low,high]).all() or low>=high:
            raise ValueError('Invalid spectral interval: '+segment)
        result.append((low,high))
    return result


def coverage_figure(models, channel, reference, gases):
    limits=(500,1800) if channel=='Ch1' else (1800,3000)
    fig=go.Figure()
    for row,model in enumerate(models):
        for low,high in intervals(model):
            fig.add_trace(go.Scatter(x=[low,high,high,low,low],y=[row-.43,row-.43,row+.43,row+.43,row-.43],
                mode='lines',fill='toself',fillcolor='rgba(80,80,80,0.28)',line=dict(color='#888',width=.5),
                name=model,showlegend=False,hoveron='fills',
                text=f'{model}: {low:g}–{high:g} cm⁻¹',hoverinfo='text'))
    ref=reference.loc[reference.wavenumber.between(*limits)]
    for gas,color in zip(GASES,COLORS):
        if gas in gases:
            fig.add_trace(go.Scatter(x=ref.wavenumber,y=ref[gas].where(ref[gas]>0),yaxis='y2',
                name=GASES[gas],mode='lines',line=dict(color=color,width=1.2),
                hovertemplate='%{x:.2f} cm⁻¹<br>τ %{y:.4g}<extra>%{fullData.name}</extra>'))
    ticks=np.arange(limits[0],limits[1]+1,100)
    fig.update_layout(template='plotly_white',height=max(420,45*len(models)+180),
        title=channel+' spectral coverage and reference zenith optical thickness',
        xaxis=dict(title='Wavenumber (cm⁻¹)',range=limits),
        xaxis2=dict(overlaying='x',matches='x',side='top',title='Wavelength (µm)',
                    tickvals=ticks,ticktext=[f'{10000/x:.2f}' for x in ticks]),
        yaxis=dict(tickvals=list(range(len(models))),ticktext=models,range=[len(models)-.5,-.5],title='Band'),
        yaxis2=dict(overlaying='y',side='right',type='log',title='Reference optical thickness τ',showgrid=False),
        legend=dict(orientation='h',y=-.22),margin=dict(t=125,b=110,r=90),uirevision=channel+str(models))
    # Bind a trace to the top axis so Plotly renders it even with no gases selected.
    fig.add_trace(go.Scatter(x=list(limits),y=[None,None],xaxis='x2',showlegend=False,hoverinfo='skip'))
    return fig


def render_spectral_coverage(group_models, active_models):
    # Called before all page-specific early returns. Closed panel does no data/plot work.
    show=st.sidebar.checkbox('Show spectral coverage & gas absorption',key='show_spectral_coverage')
    if not show:return
    with st.expander('Band spectral coverage & optical thickness',expanded=True):
        st.caption('Grey rows show configured intervals from spectralBands.py, not per-case valid channels or archived VIP overrides.')
        include_hidden=st.checkbox('Include group bands toggled off in the dashboard',key='coverage_hidden')
        models=list(group_models if include_hidden else active_models)
        if not models:
            st.info('Select at least one band.');return
        channels=[c for c in ('Ch1','Ch2') if any(m.startswith(c) for m in models)]
        channel=st.radio('Channel',channels,horizontal=True,key='coverage_channel')
        selected=[m for m in models if m.startswith(channel)]
        show_unused=st.checkbox('Show unused ranges',value=True,key='coverage_unused')
        cols=st.columns(len(GASES)); gases=[]
        for col,(gas,label) in zip(cols,GASES.items()):
            if col.checkbox(label,value=gas in ('h2o','co2'),key='coverage_gas_'+gas):gases.append(gas)
        try:
            ref=pd.read_csv(Path(__file__).parent/'reference_data'/'coverage_optical_depth.csv')
            fig=coverage_figure(selected,channel,ref,gases)
            if not show_unused:
                compact_spectrum(fig,[span for model in selected for span in intervals(model)],wavelength_axis='x2')
                st.caption('Ranges unused by every displayed band are omitted. Dotted lines separate disjoint intervals; optical-depth lines do not connect across removed gaps.')
            st.plotly_chart(fig,width='stretch',key='coverage_plot',
                config={'toImageButtonOptions':{'format':'png','filename':'spectral_coverage','scale':2}})
            st.download_button('Download interactive figure',fig.to_html(include_plotlyjs=True),
                'spectral_coverage.html','text/html',key='coverage_html')
        except (OSError,ValueError,KeyError) as exc:
            st.error('Spectral coverage unavailable: '+str(exc))
        st.caption('Oxford EODG ATLAS reference atmosphere (RFM, HITRAN 2012, US Standard Atmosphere), '
                   'approximately 1 cm⁻¹ display sampling. These curves are not case-specific, instrument-convolved, '
                   'or the simplified RADIS columns from the example scripts. No online download is needed.')
        st.markdown('[Reference spectra and source information](https://eodg.atm.ox.ac.uk/ATLAS/zenith-absorption)')
