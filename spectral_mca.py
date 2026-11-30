"""Paired spectrum/profile MCA with training-only preprocessing and day holdout.

No retrieval execution and no modification of source data. All rows must refer
to the same cases in Y, retrieved departures, and sonde departures.
"""
import numpy as np


def _corr(a, b):
    return float(np.corrcoef(a, b)[0, 1]) if np.std(a) > 1e-12 and np.std(b) > 1e-12 else np.nan


def fit_mca(y, retrieved, sonde, days, *, holdout=.25, seed=42,
            scaling='none', uncertainty=None, nuisance=None):
    """Return arrays for shared-mode diagnostics; fit sonde and retrieval MCAs.

    Inputs are cases x spectral elements or uniform-height-bin centers. Both
    profiles use physical units and the exact same per-case prior. nuisance is
    an optional design matrix (without intercept), e.g. seasonal harmonics.
    """
    y, r, s = [np.asarray(a, float) for a in (y, retrieved, sonde)]
    days = np.asarray(days).astype(str)
    if any(a.ndim != 2 for a in (y,r,s)) or r.shape != s.shape or len(y) != len(s) or len(days) != len(y):
        raise ValueError('Expected aligned case x feature arrays and one UTC day per case')
    if not all(np.isfinite(a).all() for a in (y,r,s)):
        raise ValueError('MCA requires finite paired input; inspect excluded cases/channels')
    unique = np.unique(days)
    if len(unique) < 8 or not .1 <= holdout <= .5:
        raise ValueError('Use at least eight distinct UTC days and 10–50% holdout')
    rng = np.random.default_rng(seed)
    testdays = rng.permutation(unique)[:max(3, int(np.ceil(len(unique)*holdout)))]
    test = np.isin(days, testdays); train = ~test
    if train.sum() < 5 or test.sum() < 3:
        raise ValueError('Need at least five training and three held-out cases')
    design = np.ones((len(y),1))
    if nuisance is not None:
        nuisance = np.asarray(nuisance,float)
        if nuisance.ndim != 2 or len(nuisance) != len(y) or not np.isfinite(nuisance).all():
            raise ValueError('Invalid nuisance design')
        design = np.column_stack([design,nuisance])
    if np.linalg.matrix_rank(design[train]) != design.shape[1] or train.sum() <= design.shape[1]+2:
        raise ValueError('Too few independent training cases for nuisance adjustment')
    # Each field's seasonal/intercept regression is learned on training cases.
    def residual(a):
        coef = np.linalg.lstsq(design[train],a[train],rcond=None)[0]
        return a-design@coef, coef
    yy, yc = residual(y); rr, rc = residual(r); ss, sc = residual(s)
    if scaling == 'none':
        scale = np.ones(y.shape[1])
    elif scaling == 'standard deviation':
        scale = yy[train].std(axis=0,ddof=1)
    elif scaling == 'retrieval uncertainty':
        u = np.asarray(uncertainty,float)
        if u.shape != y.shape or not np.isfinite(u).all() or np.any(u <= 0):
            raise ValueError('Need positive observation uncertainties for every included sample')
        scale = np.sqrt(np.mean(u[train]**2,axis=0))
    else:
        raise ValueError('Unknown spectral scaling')
    keep = (yy[train].std(axis=0) > 1e-12) & np.isfinite(scale) & (scale > 1e-12)
    if keep.sum() < 2 or not np.any(ss[train].std(axis=0) > 1e-12):
        raise ValueError('Insufficient varying spectra or sonde departures')
    yy = yy[:,keep]/scale[keep]
    denominator = train.sum()-1
    cs = yy[train].T@ss[train]/denominator
    cr = yy[train].T@rr[train]/denominator
    u, singular, vt = np.linalg.svd(cs, full_matrices=False)
    ur, sr, vr = np.linalg.svd(cr, full_matrices=False)
    rank = int(np.sum(singular > max(singular[0],1e-30)*1e-10))
    if not rank:
        raise ValueError('No nonzero sonde cross-covariance modes')
    u, singular, vt = u[:,:rank], singular[:rank], vt[:rank]
    # Stable display sign only; mode sign has no scientific meaning.
    for k in range(rank):
        if vt[k,np.argmax(abs(vt[k]))] < 0:
            u[:,k] *= -1; vt[k] *= -1
    score = yy@u
    score_sd = score[train].std(axis=0,ddof=1)
    score /= score_sd
    result = dict(train=train,test=test,days=days,keep=keep,scale=scale[keep],
        y=yy,retrieved=rr,sonde=ss,spectral_modes=u,profile_modes=vt.T,
        singular=singular,retrieval_singular=sr,retrieval_spectral_modes=ur,
        retrieval_profile_modes=vr.T,scores=score,score_sd=score_sd,
        covariance_sonde=cs,covariance_retrieval=cr,covariance_error=cr-cs,
        spectral_center_model=yc,retrieval_center_model=rc,sonde_center_model=sc,
        design=design,seed=seed,scaling=scaling)
    return result


def mode_diagnostics(result, mode, bootstrap=200):
    """Common-score slopes in physical units per TRAINING score SD.

    Held-out slopes are descriptive validation estimates, not fitted predictions.
    Predictions of held-out sonde scores use only the training relationship.
    Bootstrap intervals condition on the fitted mode; they do not measure mode
    selection uncertainty. Resampling units are whole held-out UTC days.
    """
    t=result['scores'][:,mode]; v=result['profile_modes'][:,mode]
    def slope(mask, field):
        x=t[mask]; a=result[field][mask]
        x=x-x.mean()
        return x@a/(x@x) if x@x > 1e-12 else np.full(a.shape[1],np.nan)
    out={}
    for subset in ('train','test'):
        mask=result[subset]
        for field in ('sonde','retrieved'):
            out[subset+'_'+field]=slope(mask,field)
    obs=result['sonde']@v; ret=result['retrieved']@v
    train=result['train']; test=result['test']
    beta=np.linalg.lstsq(np.column_stack([np.ones(train.sum()),t[train]]),obs[train],rcond=None)[0]
    predicted=beta[0]+beta[1]*t
    base=np.mean(obs[train]); mse=np.mean((obs[test]-predicted[test])**2)
    baseline=np.mean((obs[test]-base)**2)
    out.update(sonde_score=obs,retrieved_score=ret,predicted_sonde_score=predicted,
               heldout_correlation=_corr(t[test],obs[test]),
               heldout_skill=1-mse/baseline if baseline > 1e-20 else np.nan,
               heldout_profile_rmse=float(np.sqrt(np.mean((result['retrieved'][test]-result['sonde'][test])**2))))
    days=np.unique(result['days'][test]); rng=np.random.default_rng(result['seed']+mode)
    draws=[]
    for _ in range(bootstrap):
        ix=np.concatenate([np.flatnonzero(test & (result['days']==d)) for d in rng.choice(days,len(days),replace=True)])
        draws.append(slope(ix,'retrieved')-slope(ix,'sonde'))
    if draws:
        draws=np.asarray(draws); draws=draws[np.isfinite(draws).all(axis=1)]
        if len(draws):
            out['difference_ci']=np.percentile(draws,[2.5,97.5],axis=0)
    return out


def load_cases(cases, index, model, source, tolerance, grid, variable, qc_zero=True, progress=None):
    """Read saved radiances, exact Xa, final profiles and independent sondes.

    No final forward residual is substituted for a prior innovation. No
    interpolation of spectra, extrapolation of profiles, or imputation.
    """
    from pathlib import Path
    import pandas as pd
    import xarray as xr
    import dashboard_data as data
    from cloud_screening import dataset_times
    from datetime_compat import utc_times
    matches=data.match_cases(cases,index,[model],tolerance)
    meta=cases.set_index('case_id'); rows=[]; issues=[]; seen=set(); reference=None
    for number,row in enumerate(matches.itertuples(),1):
        if progress: progress(number,len(matches))
        try:
            if not row.file: raise ValueError('No matching completed retrieval')
            key=(str(Path(row.file).resolve()),int(row.profile_index))
            if key in seen: raise ValueError('Same retrieval record already assigned to another case')
            with xr.open_dataset(row.file) as ds:
                times=utc_times(dataset_times(ds))
                if times[row.profile_index] != pd.Timestamp(row.matched_time):
                    raise ValueError('Catalog timestamp changed; refresh catalog')
                dim=ds.time.dims[0] if 'time' in ds else ds.time_offset.dims[0]
                sample=ds.isel({dim:row.profile_index})
                if qc_zero and ('qc_flag' not in sample or float(sample.qc_flag)!=0):
                    raise ValueError('QC is missing or not zero')
                z=data.height_km(sample); n=len(z)
                if np.any(np.diff(z)<=0) or not np.isfinite(z).all(): raise ValueError('Invalid native heights')
                flags=np.asarray(sample.arb1).reshape(-1)
                if not np.array_equal(flags[:2*n],np.r_[np.ones(n),np.full(n,2)]):
                    raise ValueError('Unsupported prior state ordering')
                name='temperature' if variable=='T' else 'waterVapor'; offset=0 if variable=='T' else n
                unit=str(sample[name].attrs.get('units','')).lower().replace(' ','')
                allowed=('degc','c','celsius') if variable=='T' else ('g/kg','gkg-1')
                if unit not in allowed: raise ValueError('Prior/profile units must be °C or g/kg')
                prior=np.asarray(sample.Xa,float).reshape(-1)[offset:offset+n]
                retrieved=np.asarray(sample[name],float).reshape(-1)
                if prior.shape!=z.shape or retrieved.shape!=z.shape: raise ValueError('State shape mismatch')
                flags=np.asarray(sample.obs_flag).reshape(-1)
                wn=np.asarray(sample.obs_dimension,float).reshape(-1)
                ir=(flags==1)&np.isfinite(wn)&(wn>0); order=np.argsort(wn[ir]); wn=wn[ir][order]
                if len(wn)<2 or np.any(np.diff(wn)<=0): raise ValueError('Invalid spectral grid')
                y=np.asarray(sample.obs_vector,float).reshape(-1)[ir][order]
                noise=np.asarray(sample.obs_vector_uncertainty,float).reshape(-1)[ir][order]
                y[np.isin(y,[-777,-999,-9999])]=np.nan
                if 'forward_calc' in sample:
                    inactive=np.isin(np.asarray(sample.forward_calc).reshape(-1)[ir][order],[-777,-999,-9999])
                    y[inactive]=np.nan
            case=meta.loc[row.case_id]
            path=data.sounding_path(case.sounding_file,Path(source['master']).parent,source.get('sonde_root',''))
            sounding=data.load_sounding(data.signature(path))
            obs=data.interpolate(sounding,variable,grid)
            p=np.interp(grid,z,prior,left=np.nan,right=np.nan)
            ret=np.interp(grid,z,retrieved,left=np.nan,right=np.nan)
            if not all(np.isfinite(a).all() for a in (p,ret,obs)):
                raise ValueError('Incomplete sonde/retrieval/prior over selected layer')
            if reference is not None and (wn.shape!=reference.shape or not np.allclose(wn,reference,rtol=0,atol=1e-3)):
                raise ValueError('Spectral grid differs from the first eligible case')
            if reference is None: reference=wn
            rows.append(dict(case_id=row.case_id,time=pd.Timestamp(case.sounding_time).isoformat(),
                             retrieval_time=row.matched_time,file=row.file,profile_index=row.profile_index,
                             sounding_file=str(path),y=y,noise=noise,ret=ret-p,sonde=obs-p))
            seen.add(key)
        except Exception as exc:
            issues.append(dict(case_id=row.case_id,reason=str(exc)))
    if not rows: raise ValueError('No eligible cases: '+ '; '.join(i['reason'] for i in issues[:3]))
    y=np.stack([r['y'] for r in rows]); noise=np.stack([r['noise'] for r in rows])
    keep=np.isfinite(y).all(axis=0)&np.isfinite(noise).all(axis=0)&(noise>0).all(axis=0)
    if keep.sum()<2: raise ValueError('Fewer than two common valid spectral elements')
    return dict(y=y[:,keep],uncertainty=noise[:,keep],wavenumber=reference[keep],
                retrieved=np.stack([r['ret'] for r in rows]),sonde=np.stack([r['sonde'] for r in rows]),
                metadata=pd.DataFrame([{k:v for k,v in r.items() if k not in ('y','noise','ret','sonde')} for r in rows]),
                issues=pd.DataFrame(issues),dropped_channels=int((~keep).sum()))
