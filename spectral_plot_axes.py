"""Display-only compression of unused numeric wavenumber intervals."""
import re
import numpy as np


def merged_intervals(intervals):
    merged=[]
    for low,high in sorted((float(a),float(b)) for a,b in intervals if np.isfinite([a,b]).all() and b>a):
        if merged and low<=merged[-1][1]+1e-8:merged[-1][1]=max(high,merged[-1][1])
        else:merged.append([low,high])
    return merged


def compact_spectrum(fig, intervals, axes=('x',), wavelength_axis=None):
    """Keep physical widths within intervals, remove gaps, retain original hover values.

    Interval support must come from included observations/definitions, never from
    whether a diagnostic happens to be finite (undefined correlations stay blank).
    """
    spans=merged_intervals(intervals)
    if not spans:return fig
    offsets=np.r_[0.,np.cumsum([b-a for a,b in spans])]
    total=offsets[-1]
    def position(value):
        if value is None:return None,None
        for k,(a,b) in enumerate(spans):
            if a-1e-8<=value<=b+1e-8:return offsets[k]+value-a,k
        return None,None
    for trace in fig.data:
        axis=trace.xaxis or 'x'
        if axis not in axes and axis!=wavelength_axis:continue
        if trace.x is None:continue
        original=list(trace.x)
        if trace.type=='heatmap':
            keep=[i for i,x in enumerate(original) if position(x)[0] is not None]
            trace.x=[position(original[i])[0] for i in keep]
            trace.z=np.asarray(trace.z)[:,keep]
            if trace.customdata is not None:trace.customdata=np.asarray(trace.customdata)[:,keep]
            trace.text=np.tile([f'{original[i]:g}' for i in keep],(len(trace.z),1))
        else:
            xx=[];yy=[];tt=[];last=None
            for x,y in zip(original,trace.y):
                value,part=position(x)
                if value is None:continue
                if last is not None and part!=last:
                    xx.append(None);yy.append(None);tt.append('')
                xx.append(value);yy.append(y);tt.append(f'{x:g}');last=part
            trace.x=xx;trace.y=yy
            # Coverage polygons already have interval-specific hover text.
            if trace.hoverinfo!='text':trace.text=tt
        if trace.hovertemplate:
            trace.hovertemplate=re.sub(r'%\{x(?::[^}]*)?\}', '%{text}', trace.hovertemplate)
    ticks=[];labels=[];waves=[]
    step=max(1.,float(10**np.floor(np.log10(max(total/8.,1.)))))
    for k,(a,b) in enumerate(spans):
        physical=np.arange(np.ceil(a/step)*step,b+1e-8,step)
        if not len(physical):physical=np.array([(a+b)/2])
        stride=max(1,int(np.ceil(len(physical)/max(2,12*(b-a)/total))))
        for x in physical[::stride]:
            ticks.append(offsets[k]+x-a);labels.append(f'{x:g}');waves.append(f'{10000/x:.2f}')
    for axis in axes:
        name='xaxis'+axis[1:]
        fig.update_layout(**{name:dict(range=[0,total],tickmode='array',tickvals=ticks,ticktext=labels,
            title='Wavenumber (cm⁻¹; unused intervals omitted)')})
        yref='y'+axis[1:]+' domain'
        for boundary in offsets[1:-1]:
            fig.add_shape(type='line',x0=boundary,x1=boundary,y0=0,y1=1,xref=axis,yref=yref,
                          line=dict(color='#444',width=1,dash='dot'))
    if wavelength_axis:
        fig.update_layout(**{'xaxis'+wavelength_axis[1:]:dict(range=[0,total],tickvals=ticks,ticktext=waves)})
    fig.update_layout(uirevision=str(fig.layout.uirevision)+'compact'+str(spans))
    return fig
