"""Opt-in short-dip repair for a declared continuous non-vocal bed.

This adjusts existing samples, not missing instrumental content. It must not be
used to flatten intentional music rests, cuts or event-SFX dynamics. NumPy is an
optional local-audio dependency; no production routing enables this by default.
"""
import math

from .config import UserError


def repair(samples, rate, intervals, *, max_gain_db=6, max_dip_seconds=.45):
    import numpy as np
    if not 0 < max_gain_db <= 8 or not 0 < max_dip_seconds <= .6:
        raise UserError('Background dip repair must stay within bounded gain/duration.')
    x=np.asarray(samples,dtype=np.float64)
    if x.ndim==1:x=x[:,None]
    if not np.isfinite(x).all():raise UserError('Background contains nonfinite samples.')
    hop=max(1,round(rate*.02));n=math.ceil(len(x)/hop)
    levels=np.array([20*np.log10(max(1e-9,np.sqrt(np.mean(x[i*hop:min(len(x),(i+1)*hop)]**2)))) for i in range(n)])
    times=(np.arange(n)+.5)*hop/rate
    allowed=np.array([any(a<=t<b for a,b in intervals) for t in times])
    reference=np.zeros(n)
    for i in range(n):
        neighbors=np.concatenate((levels[max(0,i-20):max(0,i-6)],levels[min(n,i+6):min(n,i+21)]))
        reference[i]=np.percentile(neighbors,70) if len(neighbors) else levels[i]
    flagged=allowed & (levels>-65) & (reference-levels>=4)
    gain=np.zeros(n);events=[];i=0
    while i<n:
        if not flagged[i]:i+=1;continue
        start=i
        while i<n and flagged[i]:i+=1
        end=i
        # Require support on both sides, at comparable bed level. Long pauses
        # and near-silent samples are deliberately left unchanged.
        if start<6 or end+6>n or (end-start)*hop/rate>max_dip_seconds:continue
        left=float(np.median(levels[start-6:start]));right=float(np.median(levels[end:end+6]))
        if abs(left-right)>4 or min(left,right)<-60:continue
        baseline=np.linspace(left,right,end-start)
        local=np.clip(baseline-levels[start:end],0,max_gain_db)
        gain[start:end]=local
        events.append({'start':start*hop/rate,'end':end*hop/rate,'max_gain_db':float(local.max()),
                       'left_shoulder_dbfs':left,'right_shoulder_dbfs':right})
    smooth=np.convolve(gain,np.array([1,2,3,2,1])/9,mode='same')[:n]
    # Do not boost a loud transient using a neighboring dip's compensation.
    smooth=np.minimum(smooth,np.clip(reference-levels,0,max_gain_db))
    smooth[~allowed]=0
    sample_gain=np.interp(np.arange(len(x))/rate,times,smooth,left=0,right=0)
    # No samples outside the declared correction regions are changed.
    selected=np.zeros(len(x),dtype=bool)
    for a,b in intervals:selected[max(0,round(a*rate)):min(len(x),round(b*rate))]=True
    sample_gain[~selected]=0
    y=x*10**(sample_gain[:,None]/20)
    if np.max(np.abs(y),initial=0)>=1:raise UserError('Background restoration would clip; no result exported.')
    return y,{'method':'Bounded short-dip gain repair on an explicitly continuous bed.',
              'max_gain_db':max_gain_db,'max_dip_seconds':max_dip_seconds,'events':events,
              'actual_max_gain_db':float(sample_gain.max(initial=0)),
              'samples_shifted':0,'outside_regions_unchanged':bool(np.array_equal(x[~selected],y[~selected])),
              'content_reconstruction':False,'listening_review_required':True}
