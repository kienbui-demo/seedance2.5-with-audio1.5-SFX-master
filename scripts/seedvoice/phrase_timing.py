"""Fit spoken phrase bodies to explicit content-matched timeline anchors.

Does not infer words from VAD, fill a containing video window, or change pitch.
Callers must match script phrases to the reference and generated audio first.
"""
from array import array
import math
from pathlib import Path
import tempfile
import wave

from . import media
from .config import UserError


def _read(path):
    with wave.open(str(path),'rb') as r:
        if (r.getnchannels(),r.getsampwidth(),r.getframerate())!=(1,2,48000):
            raise UserError('Phrase timing requires mono PCM16 at 48 kHz.')
        return r.readframes(r.getnframes())


def _write(path,raw):
    with wave.open(str(path),'wb') as w:
        w.setnchannels(1);w.setsampwidth(2);w.setframerate(48000);w.writeframes(raw)


def validate_plan(source_duration,phrases,max_ratio):
    if not phrases or not math.isfinite(max_ratio) or max_ratio<1:
        raise UserError('Invalid phrase plan or stretch bound.')
    prior_source=prior_target=0.
    for p in phrases:
        if p.get('content_matched') is not True or not isinstance(p.get('text'),str) or not p['text'].strip():
            raise UserError('Every phrase needs an explicit content match; VAD alone is insufficient.')
        a,b,c,d=[p.get(k) for k in ('source_start','source_end','target_start','target_end')]
        if any(type(x) not in (float,int) or not math.isfinite(x) for x in (a,b,c,d)):
            raise UserError('Phrase times must be finite numbers.')
        if not prior_source<=a<b<=source_duration or not prior_target<=c<d:
            raise UserError('Phrase spans must be ordered, non-overlapping and inside the input.')
        factor=(b-a)/(d-c)
        if not 1/max_ratio<=factor<=max_ratio:
            raise UserError('Phrase requires excessive stretch; request a targeted synthesis correction.')
        if round(b*48000)<=round(a*48000) or round(d*48000)<=round(c*48000):
            raise UserError('Phrase spans must contain at least one audio sample.')
        prior_source,prior_target=b,d


def align(source:Path,target:Path,phrases,max_ratio=1.15,quiet_rms_limit_db=None):
    raw=_read(source);duration=len(raw)/96000
    validate_plan(duration,phrases,max_ratio)
    # Confirm discarded pauses/edges have no substantial audible activity.
    regions=[];cursor=0
    for p in phrases:
        a,b=round(p['source_start']*48000),round(p['source_end']*48000)
        regions.append((cursor,a));cursor=b
    regions.append((cursor,len(raw)//2))
    discarded=[]
    for a,b in regions:
        samples=array('h',raw[a*2:b*2])
        peak=max((abs(x)/32768 for x in samples),default=0)
        rms=math.sqrt(sum(x*x for x in samples)/max(1,len(samples)))/32768
        quiet_noise=(quiet_rms_limit_db is not None and quiet_rms_limit_db<=-42
                     and rms<=10**(quiet_rms_limit_db/20) and peak<=10**(-28/20))
        if peak>10**(-42/20) and not quiet_noise:
            raise UserError('Discarded region contains audible sound; revise boundaries or preserve it explicitly.')
        discarded.append({'start':a/48000,'end':b/48000,'rms_db':20*math.log10(max(rms,1e-9)),
                          'peak_db':20*math.log10(max(peak,1e-9))})
    total=round(phrases[-1]['target_end']*48000)
    output=bytearray(total*2);changes=[]
    with tempfile.TemporaryDirectory(prefix='phrase-fit-',dir=target.parent) as temp:
        root=Path(temp)
        for i,p in enumerate(phrases):
            a,b=round(p['source_start']*48000),round(p['source_end']*48000)
            c,d=round(p['target_start']*48000),round(p['target_end']*48000)
            body=raw[a*2:b*2];factor=(b-a)/(d-c)
            if b-a!=d-c:
                inp,out=root/f'{i}-input.wav',root/f'{i}-output.wav';_write(inp,body)
                media.command(['ffmpeg','-v','error','-y','-i',str(inp),'-af',
                               f'rubberband=tempo={factor:.9f}:pitch=1:formant=preserved',
                               '-ar','48000','-ac','1','-c:a','pcm_s16le',str(out)])
                body=_read(out)
            desired=(d-c)*2
            if len(body)>desired:
                # Any codec/filter surplus must be quiet; never trim spoken samples.
                excess=array('h',body[desired:])
                if max((abs(x)/32768 for x in excess),default=0)>10**(-42/20):
                    raise UserError('Time-stretch surplus is voiced; no truncated candidate exported.')
                body=body[:desired]
            body=body.ljust(desired,b'\x00')
            output[c*2:d*2]=body
            changes.append({'text':p['text'],'tempo_factor':factor,'target_start':c/48000,
                            'target_end':d/48000,'pitch_factor':1})
    _write(target,bytes(output))
    return {'method':'Content-matched phrase placement; bounded Rubber Band time stretch, pitch unchanged.',
            'changes':changes,'output_duration':total/48000,'max_ratio':max_ratio,
            'complete_phoneme_or_lip_alignment_certified':False,
            'discarded_regions':discarded,'quiet_rms_limit_db':quiet_rms_limit_db,
            'silence_policy':'Only explicit inter-phrase pauses; video-window tail is not speech time.'}
