"""Synchronized, read-only iteration viewer; no solver or catalog mutations."""
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from plotly.offline import get_plotlyjs
from plotly.utils import PlotlyJSONEncoder
import streamlit as st
import streamlit.components.v1 as components
import spectral_debug as debug
import dashboard_data as data
from dashboard_plots import band_color

MATRICES = ('Kij', 'Gain', 'Akern', 'Sa', 'SaInv', 'Sop', 'B', 'SmInv')


def file_at(work, name, step):
    p = Path(work)/f'debug_output.{name}.iter_{step}.cdf'
    if not p.is_file() and name in debug.CONSTANTS:
        p = Path(work)/f'debug_output.{name}.iter_0.cdf'
    if not p.is_file():
        raise ValueError(f'{name} not saved at iteration {step}')
    return p


@st.cache_data(show_spinner=False, max_entries=512)
def read_value(sig):
    return debug.read_iteration((('value', sig),))['value']


def value(work, name, step):
    return read_value(debug.signature(file_at(work, name, step)))


@st.cache_data(show_spinner=False, max_entries=128)
def companion(sig, record):
    return debug.read_companion(sig, record)


@st.cache_data(show_spinner=False, ttl=30)
def archive(root):
    return debug.inventory(root)


def load_history(work, meta):
    """Missing Xn states remain missing. Check constants against this attempt's output."""
    if not np.isfinite(meta['Xa']).all() or np.isin(meta['Xa'], [-777,-999,-9999]).any():
        raise ValueError('Invalid companion prior state')
    for name in ('Xa', 'Y'):
        actual = value(work, name, 0).reshape(-1)
        expected = np.asarray(meta['Xa' if name == 'Xa' else 'obs_vector']).reshape(-1)
        if actual.shape != expected.shape or not np.allclose(actual, expected, rtol=2e-5, atol=2e-4, equal_nan=True):
            raise ValueError(f'{name} differs from archived companion; cannot label these debug states')
    paths = Path(work).glob('debug_output.Xn.iter_*.cdf')
    steps = sorted({int(re.search(r'\.iter_(\d+)\.cdf$', p.name).group(1)) for p in paths
                    if re.search(r'\.iter_(\d+)\.cdf$', p.name)})
    history, issues, final = {}, [], []
    for step in steps:
        try:
            x = value(work, 'Xn', step).reshape(-1)
            if x.shape != meta['Xa'].shape or not np.isfinite(x).all() or np.isin(x, [-777,-999,-9999]).any():
                raise ValueError('Invalid state vector')
            history[step] = x
            try:
                if debug.final_match(dict(Xn=x, Akern=value(work,'Akern',step)), meta): final.append(step)
            except (ValueError, OSError): pass
        except (ValueError, OSError) as exc: issues.append(f'iteration {step}: {exc}')
    return dict(work=work, meta=meta, history=history, final=final, issues=issues)


def state_keys(meta):
    n = len(meta['z']); m = len(meta['Xa'])
    return [('T', float(h)) for h in meta['z']] + [('q', float(h)) for h in meta['z']] + [('aux', i) for i in range(m-2*n)]


def obs_keys(meta):
    return list(zip(np.asarray(meta['obs_flag']).astype(int).tolist(), np.asarray(meta['obs_dimension']).tolist()))


def matrix_view(job, name, step, block='Full state'):
    meta = job['meta']; states = state_keys(meta); observations = obs_keys(meta)
    raw = np.asarray(value(job['work'],name,step), float)
    if name == 'Kij': rows, cols = observations, states; kinds = ('observation','state')
    elif name == 'Gain': rows, cols = states, observations; kinds = ('state','observation')
    elif name == 'SmInv': rows, cols = observations, observations; kinds = ('observation','observation')
    else:
        rows, cols = states, states; kinds = ('state','state')
        # Display kernel with rows=output and columns=input, consistent with G @ K.
        if name == 'Akern': raw = raw.T
    if raw.shape != (len(rows),len(cols)): raise ValueError('Matrix shape does not match companion coordinates')
    ri = [i for i,k in enumerate(rows) if kinds[0]!='state' or block=='Full state' or k[0]==block]
    ci = [i for i,k in enumerate(cols) if kinds[1]!='state' or block=='Full state' or k[0]==block]
    raw = raw[np.ix_(ri,ci)].copy()
    raw[np.isin(raw, [-777,-999,-9999]) | ~np.isfinite(raw)] = np.nan
    return raw, [rows[i] for i in ri], [cols[i] for i in ci], kinds


def common_indices(a, b, kind):
    """Coordinate matching, never positional subtraction or interpolation."""
    left, right = [], []
    for i, key in enumerate(a):
        tol = 1e-3 if kind=='observation' and key[0]==1 else 1e-8
        hits = [j for j,k in enumerate(b) if key[0]==k[0] and np.isclose(key[1],k[1],atol=tol,rtol=0)]
        if len(hits)>1: raise ValueError('Ambiguous repeated coordinates; difference is disabled')
        if hits: left.append(i); right.append(hits[0])
    if len(set(right)) != len(right): raise ValueError('Nonunique coordinate correspondence')
    if not left: raise ValueError('No shared coordinates for this matrix axis')
    return left, right


def difference_view(a, b):
    av,ar,ac,ak = a; bv,br,bc,bk = b
    if ak!=bk: raise ValueError('Incompatible matrix axes')
    # Auxiliary indices have no physical labels in companion metadata: do not subtract them.
    if any(k=='state' and any(x[0]=='aux' for x in axis) for k,axis in zip(ak,(ar,ac))):
        raise ValueError('Choose T or q for differences; auxiliary state identity cannot be verified')
    ai,bi = common_indices(ar,br,ak[0]); aj,bj = common_indices(ac,bc,ak[1])
    return av[np.ix_(ai,aj)]-bv[np.ix_(bi,bj)], [ar[i] for i in ai], [ac[i] for i in aj], ak


def profile_figure(jobs, models, step, mode, prior, sonde, sounding, top, limits=None):
    fig = make_subplots(rows=1,cols=2,subplot_titles=('Temperature','Water vapor mixing ratio'),horizontal_spacing=.1)
    absent=[]
    for model in models:
        if model not in jobs: absent.append(model); continue
        job=jobs[model]; meta=job['meta']; history=job['history']; z=meta['z']; n=len(z)
        x=history.get(step)
        baseline = meta['Xa'] if mode=='Departure from prior' else history.get(step-1) if mode=='Change from previous iteration' else np.zeros_like(meta['Xa'])
        if x is None or baseline is None: absent.append(model)
        if baseline is None: continue
        for j in (0,1):
            sl=slice(j*n,(j+1)*n); use=(z>=0)&(z<=top); base=baseline[sl]
            col=band_color(model)
            if x is not None:
                fig.add_trace(go.Scatter(x=(x[sl]-base)[use],y=z[use],mode='lines',name=model,
                    legendgroup=model,showlegend=j==0,line=dict(color=col,width=2)),1,j+1)
            if prior:
                fig.add_trace(go.Scatter(x=(meta['Xa'][sl]-base)[use],y=z[use],mode='lines',name=model+' prior',
                    legendgroup=model,showlegend=x is None and j==0,line=dict(color=col,dash='dash',width=1),opacity=.6),1,j+1)
            if sonde and sounding is not None and mode!='Profiles':
                observed=np.interp(z,sounding['z'],sounding['T' if j==0 else 'q'],left=np.nan,right=np.nan)
                fig.add_trace(go.Scatter(x=(observed-base)[use],y=z[use],mode='lines',name=model+' sonde − reference',
                    legendgroup=model,showlegend=False,line=dict(color=col,dash='dot',width=1)),1,j+1)
    if sonde and sounding is not None and mode=='Profiles':
        use=(sounding['z']>=0)&(sounding['z']<=top)
        for j,var in enumerate(('T','q')):
            fig.add_trace(go.Scatter(x=sounding[var][use],y=sounding['z'][use],name='Radiosonde',legendgroup='sonde',
                showlegend=j==0,line=dict(color='black',width=3)),1,j+1)
    for j,unit in enumerate(('°C','g/kg'),1):
        fig.update_xaxes(title_text=('Δ ' if mode!='Profiles' else '')+unit,row=1,col=j)
        if mode!='Profiles': fig.add_vline(x=0,line_width=1.5,line_color='#333',row=1,col=j)
        if limits: fig.update_xaxes(range=limits[j-1],row=1,col=j)
    fig.update_yaxes(range=[0,top],title_text='km AGL',col=1); fig.update_yaxes(range=[0,top],col=2)
    fig.update_layout(margin=dict(l=45,r=120,t=30,b=35),legend=dict(orientation='v',x=1.02,y=1,yanchor='top',font=dict(size=10)),
                      template='plotly_white',uirevision='iteration_profiles')
    return fig, absent


def fixed_limits(figures, delta):
    result=[]
    for axis in ('x','x2'):
        values=[]
        for fig in figures:
            for t in fig.data:
                if (t.xaxis or 'x')==axis: values.extend(np.asarray(t.x,float)[np.isfinite(np.asarray(t.x,float))])
        if not values: result.append([-1,1]);continue
        lo,hi=min(values),max(values)
        if delta: span=max(abs(lo),abs(hi),.01)*1.08; result.append([-span,span])
        else: pad=max((hi-lo)*.07,.1);result.append([lo-pad,hi+pad])
    return result


def matrix_figure(view, name, title, max_points):
    a,rows,cols,kinds=view
    rs=max(1,int(np.ceil(len(rows)/max_points))); cs=max(1,int(np.ceil(len(cols)/max_points)))
    a=a[::rs,::cs]; rows=rows[::rs];cols=cols[::cs]
    def label(k,kind):
        if kind=='state': return f'{k[0]} {k[1]:g}'+(' km' if k[0]!='aux' else '')
        return f'{debug.FLAGS.get(k[0],str(k[0]))} {k[1]:g}'
    fig=go.Figure(go.Heatmap(z=a,x=[label(k,kinds[1]) for k in cols],y=[label(k,kinds[0]) for k in rows],
        colorscale='RdBu_r',zmid=0,colorbar=dict(thickness=12),hovertemplate='%{y}<br>%{x}<br>%{z:.5g}<extra></extra>'))
    fig.update_layout(title=dict(text=title,font=dict(size=13)),margin=dict(l=100,r=40,t=30,b=55),
        xaxis=dict(title=kinds[1]+' coordinate',type='category',nticks=8),
        yaxis=dict(title=kinds[0]+' coordinate',type='category',nticks=7),template='plotly_white')
    return fig, f'{len(rows)} × {len(cols)} displayed; stride {rs} × {cs} (no averaging)'


def workspace_html(frames, identity):
    # Embed Plotly locally: the viewer works without CDN/network access. Escape JSON script delimiters.
    payload=json.dumps(frames,cls=PlotlyJSONEncoder).replace('</','<\\/')
    return '''<!doctype html><html><head><meta charset="utf-8"><style>
html,body{height:100%;margin:0;font-family:system-ui;background:white;color:#333;overflow:hidden}
#workspace{height:100%;display:grid;grid-template-rows:minmax(0,1fr) 42px minmax(0,1fr) 28px;gap:3px}
#profiles,#matrix{min-height:0;width:100%}#nav{display:flex;align-items:center;justify-content:center;gap:12px}
button,select{font:inherit;padding:4px 12px;border:1px solid #aaa;border-radius:5px;background:white}
button:disabled{opacity:.35}#status{font-size:11px;overflow:auto;padding:0 6px}
</style><script>'''+get_plotlyjs()+'''</script></head><body><div id="workspace">
<div id="profiles"></div><div id="nav"><button id="back" aria-label="Previous iteration">◀</button>
<label>Iteration <select id="step"></select></label><button id="next" aria-label="Next iteration">▶</button>
<button id="reset">Reset zoom</button></div><div id="matrix"></div><div id="status"></div></div><script>
const frames='''+payload+''';const identity='''+json.dumps(identity)+''';
const chooser=document.getElementById('step');let pos=0;let busy=false;
try{const old=sessionStorage.getItem(identity);const found=frames.findIndex(f=>String(f.step)===old);if(found>=0)pos=found;}catch(e){}
frames.forEach((f,i)=>{const option=document.createElement('option');option.value=i;option.textContent=f.step;chooser.appendChild(option);});
const config={responsive:true,displaylogo:false,toImageButtonOptions:{format:'png',scale:2}};
async function draw(){busy=true;chooser.value=pos;const f=frames[pos];
 document.getElementById('back').disabled=pos===0;document.getElementById('next').disabled=pos===frames.length-1;
 await Promise.all([Plotly.react('profiles',f.profiles.data,f.profiles.layout,config),Plotly.react('matrix',f.matrix.data,f.matrix.layout,config)]);
 document.getElementById('status').textContent=f.status;try{sessionStorage.setItem(identity,String(f.step));}catch(e){}busy=false;}
document.getElementById('back').onclick=()=>{if(!busy&&pos>0){pos--;draw();}};
document.getElementById('next').onclick=()=>{if(!busy&&pos<frames.length-1){pos++;draw();}};
chooser.onchange=()=>{pos=Number(chooser.value);draw();};
document.getElementById('reset').onclick=()=>{Plotly.purge('profiles');Plotly.purge('matrix');draw();};
function fit(){try{if(window.frameElement){const rect=window.frameElement.getBoundingClientRect();
 const h=Math.max(280,window.parent.innerHeight-Math.max(0,rect.top)-14);window.frameElement.style.height=h+'px';}}
 catch(e){}if(document.getElementById('profiles').data){Plotly.Plots.resize('profiles');Plotly.Plots.resize('matrix');}}
window.addEventListener('resize',fit);try{window.parent.addEventListener('resize',fit);}catch(e){}
new ResizeObserver(()=>{if(document.getElementById('profiles').data){Plotly.Plots.resize('profiles');Plotly.Plots.resize('matrix');}}).observe(document.getElementById('workspace'));
fit();draw().then(fit);setTimeout(fit,300);
</script></body></html>'''


def render_iterations(cases, index, models, source, config, tolerance):
    if cases.empty or not models: st.info('Select cases and bands.');return
    st.markdown('<style>section.main > div.block-container, [data-testid="stMainBlockContainer"] {padding-top:1rem;padding-bottom:0;}</style>',unsafe_allow_html=True)
    notes=[]
    with st.sidebar.expander('Iteration explorer controls',expanded=True):
        root=st.text_input('Debug archive',value=str(getattr(config,'RETRIEVAL_DEBUG_DIR','')),key='iter_root')
        if st.button('Refresh debug files',key='iter_refresh'): archive.clear();read_value.clear();companion.clear()
        case=st.selectbox('Case',cases.case_id.tolist(),format_func=lambda c:data.case_label(cases.set_index('case_id').loc[c,'sounding_time']),key='iter_case')
        mode=st.selectbox('Profile view',['Profiles','Departure from prior','Change from previous iteration'],key='iter_mode')
        prior=st.checkbox('Show priors (dashed)',value=True,key='iter_prior')
        sonde=st.checkbox('Show radiosonde',value=True,key='iter_sonde')
        top=st.number_input('Profile top (km AGL)',min_value=.1,value=2.,step=.1,key='iter_top')
        matrix=st.selectbox('Debug matrix',MATRICES,key='iter_matrix')
        band=st.selectbox('Matrix band',models,key='iter_band')
        diff=st.checkbox('Matrix difference: band A − band B',key='iter_diff')
        other=st.selectbox('Subtract band B',models,index=min(1,len(models)-1),key='iter_other') if diff else None
        block=st.selectbox('Matrix state coordinates',['q','T','Full state'],key='iter_block')
        max_points=st.select_slider('Maximum displayed cells per axis',options=[100,200,400],value=200,key='iter_resolution')
        color_scale=st.number_input(
            'Matrix colorbar scale', min_value=0.000001, max_value=1000.0,
            value=1.0, step=0.1, format='%.6f', key='iter_color_scale',
            help='Multiplier on the automatic symmetric limits. Use 0.1 for one tenth of the range, '
                 '2 to double it, or 1 to restore the default. Values outside the limits saturate in color; '
                 'hover still shows the original matrix value.',
        )
        st.caption('Xn is the state entering each iteration, not the proposed Xnp1. Previous-change uses iteration n−1 exactly. Priors and sondes use the same subtraction as the retrieved lines; dotted sonde differences are band-specific.')
    row=cases.set_index('case_id').loc[case]
    try: inv,issues=archive(root);notes.extend(str(i) for i in issues)
    except Exception as exc: st.warning(str(exc));return
    # run.json records the requested sounding case, not the rounded output time.
    # Match the working spectral lab; use retrieval_time only for companion selection.
    minute=pd.to_datetime(row.sounding_time,utc=True).strftime('%Y%m%d%H%M')
    jobs={}
    with st.sidebar.expander('Debug attempts / diagnostics',expanded=False):
        for model in models:
            choices=inv.loc[inv.case_minute.eq(minute)&inv.model.eq(model)].sort_values('updated_ns',ascending=False)
            if choices.empty: notes.append(model+': no debug archive for sounding '+minute+' under '+root);continue
            attempt=st.selectbox(model+' attempt',choices.attempt.tolist(),format_func=lambda p:Path(p).name,key='iter_attempt_'+model+'_'+str(case))
            try:
                file,record=debug.companion_in_attempt(attempt,row.retrieval_time,tolerance)
                if not Path(file).name.startswith('tropoeOutput_'+model+'.'): raise ValueError('Archived output band mismatch')
                meta=companion(debug.signature(file),record)
                job=load_history(str(Path(attempt)/'work'),meta)
                if not job['history']: raise ValueError('No readable Xn iterations')
                jobs[model]=job;notes.extend(model+': '+n for n in job['issues'])
                if '09ab443' not in meta['version']:notes.append(model+': verify Akern transpose convention for '+meta['version'])
            except Exception as exc:notes.append(model+': '+str(exc))
        for note in notes:st.caption(note)
    if not jobs:
        st.warning('No readable iteration histories for this case. Archive lookup uses the sounding time; details below explain what failed.')
        for note in notes: st.write(note)
        st.caption('Check the debug archive path and selected case. Generate output with GROUP_TROPoe.py --debug only if the archive is actually missing.')
        return
    sounding=None
    if sonde:
        try:
            path=data.sounding_path(row.sounding_file,Path(source['master']).parent,source.get('sonde_root',''))
            sounding=data.load_sounding(data.signature(path))
        except Exception as exc:
            with st.sidebar:st.warning('Radiosonde unavailable: '+str(exc))
    steps=sorted(set().union(*(job['history'] for job in jobs.values())))
    profiles=[profile_figure(jobs,models,i,mode,prior,sonde,sounding,top) for i in steps]
    limits=fixed_limits([f for f,_ in profiles],mode!='Profiles')
    frames=[];bound=0.
    for step,(fig,missing) in zip(steps,profiles):
        fig.update_xaxes(range=limits[0],row=1,col=1);fig.update_xaxes(range=limits[1],row=1,col=2)
        status=['Missing state/reference: '+', '.join(missing)] if missing else []
        status+=['Final match: '+', '.join(m for m,j in jobs.items() if step in j['final'])]
        try:
            if band not in jobs:raise ValueError(band+': no history')
            view=matrix_view(jobs[band],matrix,step,block)
            if diff:
                if other not in jobs:raise ValueError(str(other)+': no history')
                view=difference_view(view,matrix_view(jobs[other],matrix,step,block))
            title=matrix+' · '+band+(' − '+other+' (shared coordinates)' if diff else '')+f' · iteration {step}'
            mf,description=matrix_figure(view,matrix,title,max_points);status.append(description)
            if matrix in debug.CONSTANTS:status.append('Constant matrix: iter_0 fallback when not saved at current iteration')
            finite=view[0][np.isfinite(view[0])]
            if len(finite):bound=max(bound,float(np.max(abs(finite))))
        except (ValueError,OSError) as exc:
            mf=go.Figure();mf.add_annotation(text='Matrix unavailable: '+str(exc),showarrow=False,x=.5,y=.5,xref='paper',yref='paper')
            mf.update_layout(xaxis=dict(visible=False),yaxis=dict(visible=False),margin=dict(l=10,r=10,t=10,b=10))
            status.append(str(exc))
        frames.append(dict(step=step,profiles=fig.to_plotly_json(),matrix=mf.to_plotly_json(),status=' · '.join(status)))
    color_limit = (bound or 1.) * color_scale
    for frame in frames:
        for trace in frame['matrix']['data']:
            trace.update(zmin=-color_limit, zmax=color_limit)
        if frame['matrix']['data']:
            frame['status'] += f' · Color limits: ±{color_limit:.5g} (×{color_scale:g})'
    st.caption('Iteration explorer · '+data.case_label(row.sounding_time)+' · '+mode+' · solid = Xn in selected view; dashed = prior; matrix colors fixed across iterations')
    components.html(workspace_html(frames,'iterations:'+str(case)+':'+mode),height=620,scrolling=False)
