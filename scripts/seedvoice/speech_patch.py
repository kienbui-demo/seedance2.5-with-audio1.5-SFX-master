"""Replace a lexically checked word/phrase while preserving the remaining take.

Explicit word anchors and matching reference bindings are required. Neither
these metadata checks nor a crossfade certify phoneme cuts or voice continuity.
"""
from array import array
import math
from pathlib import Path
import tempfile

from . import media, quality
from .config import UserError
from .phrase_timing import _read, _write


def replace(source,donor,target,plan,max_ratio=1.2):
    if target.resolve() in (source.resolve(),donor.resolve()):
        raise UserError('Keep source and donor artifacts; write the repair to a new file.')
    if not plan.get('speaker_id') or plan.get('source_speaker_id')!=plan['speaker_id'] or plan.get('donor_speaker_id')!=plan['speaker_id']:
        raise UserError('Patch source and donor must be bound to the same speaker.')
    if not plan.get('source_anchor_sha256') or plan.get('source_anchor_sha256')!=plan.get('donor_anchor_sha256'):
        raise UserError('Patch takes must use the same identity anchor.')
    if not plan.get('target_text') or quality.tokens(plan['target_text'])!=quality.tokens(plan.get('donor_observed_text','')):
        raise UserError('Donor lexical evidence does not match the requested repair.')
    if plan.get('content_matched') is not True:
        raise UserError('Patch requires explicit content-matched word/phrase anchors.')
    src,don=_read(source),_read(donor)
    numbers=[plan.get(k) for k in ('source_start','source_end','donor_start','donor_end')]
    if any(type(x) not in (int,float) or not math.isfinite(x) for x in numbers):
        raise UserError('Patch bounds must be finite numbers.')
    a,b,c,d=[round(x*48000) for x in numbers]
    if not 0<=a<b<=len(src)//2 or not 0<=c<d<=len(don)//2 or min(b-a,d-c)<1920:
        raise UserError('Patch bounds are outside the audio or too short to support a word cut.')
    preserve=plan.get('preserve_donor_tempo') is True
    if preserve and d-c>b-a:
        raise UserError('Unstretched donor does not fit the explicit repair/pause region.')
    factor=1. if preserve else (d-c)/(b-a)
    if not math.isfinite(max_ratio) or max_ratio<1 or not 1/max_ratio<=factor<=max_ratio:
        raise UserError('Donor needs excessive stretch; choose a closer word/phrase take.')
    body=don[c*2:d*2]
    with tempfile.TemporaryDirectory(prefix='voice-patch-',dir=target.parent) as temp:
        if not preserve and d-c!=b-a:
            inp,out=Path(temp)/'input.wav',Path(temp)/'output.wav';_write(inp,body)
            media.command(['ffmpeg','-v','error','-y','-i',str(inp),'-af',
                           f'rubberband=tempo={factor:.9f}:pitch=1:formant=preserved',
                           '-ar','48000','-ac','1','-c:a','pcm_s16le',str(out)])
            body=_read(out)
    desired=(b-a)*2
    if len(body)>desired:
        excess=array('h',body[desired:])
        if max((abs(x)/32768 for x in excess),default=0)>10**(-42/20):
            raise UserError('Voiced donor surplus would be cut; no repair exported.')
        body=body[:desired]
    before=array('h',src[a*2:b*2]);replacement=array('h',body.ljust(desired,b'\0'))
    rms=lambda x:math.sqrt(sum(v*v for v in x)/max(1,len(x)))
    delta=20*math.log10(max(rms(before),1)/max(rms(replacement),1))
    gain_db=max(-3,min(3,delta));gain=10**(gain_db/20)
    ramp=min(288,len(replacement)//4) # 6ms blends entirely inside repair region.
    clipped=0
    for i in range(len(replacement)):
        weight=min(1,(i+1)/max(1,ramp),(len(replacement)-i)/max(1,ramp))
        value=round(replacement[i]*gain*weight+before[i]*(1-weight))
        if not -32768<=value<=32767:clipped+=1
        replacement[i]=max(-32768,min(32767,value))
    if clipped:raise UserError('Repair would clip; reduce gain or choose a cleaner donor.')
    repaired=src[:a*2]+replacement.tobytes()+src[b*2:]
    _write(target,repaired)
    return {'method':'Same-anchor observed-word repair, bounded pitch-preserving stretch and contained 6ms blends.',
            'plan':plan,'tempo_factor':factor,'pitch_factor':1,'local_gain_db':gain_db,
            'source_sha256':media.file_hash(source),'donor_sha256':media.file_hash(donor),
            'result_sha256':media.file_hash(target),'outside_repair_pcm_identical':True,
            'duration_unchanged':True,'phoneme_boundaries_certified':False,'voice_identity_certified':False,
            'source_frames':[a,b],'donor_frames':[c,d]}
