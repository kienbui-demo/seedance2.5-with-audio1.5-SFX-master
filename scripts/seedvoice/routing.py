"""Constraint-based soundtrack routing and minimal, content-based speech edits.

No case IDs, genre rules, paid scoring, or RMS-as-fidelity acceptance.
"""
import re
import math
from array import array
import subprocess
import sys
from pathlib import Path

from . import media,quality
from .config import UserError


def phrases(text):
    result=[];cursor=0
    for part in re.split(r'[,;:.!?\n]+',text):
        words=quality.tokens(part)
        if words:
            result.append({'text':' '.join(words),'token_start':cursor,'token_end':cursor+len(words)})
            cursor+=len(words)
    return result


def checked_words(recognition,path):
    if recognition.get('audio_sha256')!=media.file_hash(path):
        raise UserError('Routing ASR is bound to different audio bytes.')
    if not recognition.get('alignment_usable'):
        raise UserError('Routing needs usable word timestamps; no guessed edit bounds.')
    words=recognition.get('words',[])
    if any(len(quality.tokens(w.get('text','')))!=1 for w in words):
        raise UserError('Routing requires single-token word entries.')
    duration=media.probe(path)['duration'];previous=-1
    for w in words:
        if any(type(w.get(k)) not in (int,float) or not math.isfinite(w[k]) for k in ('start','end')) or not 0<=w['start']<w['end']<=duration+.05 or w['start']<previous:
            raise UserError('Routing word bounds are invalid or outside their actual audio.')
        previous=w['start']
    return words


def quiet_join(path,left,right):
    """Corroborate the ASR pause with a small nonverbal acoustic join."""
    midpoint=(left+right)/2
    response=subprocess.run(['ffmpeg','-v','error','-ss',str(max(0,midpoint-.01)),
        '-i',str(path),'-t','0.02','-map','0:a:0','-ar','48000','-f','f32le','-'],
        capture_output=True,check=True)
    samples=array('f',response.stdout)
    if sys.byteorder!='little':samples.byteswap()
    rms=math.sqrt(sum(x*x for x in samples)/max(1,len(samples)))
    peak=max((abs(x) for x in samples),default=0)
    return {'midpoint':midpoint,'rms_dbfs':20*math.log10(max(rms,1e-9)),
            'peak_dbfs':20*math.log10(max(peak,1e-9)),
            'quiet':bool(samples) and rms<=10**(-42/20) and peak<=10**(-28/20)}


def minimal_plan(s,native_asr,donor_asr,*,preview=False):
    """Preserve verified native phrases; cut donors only in inter-phrase gaps.

    Exact ASR equality proposes retention, but does not certify pronunciation.
    Production retention requires a source-bound native_keep_review.
    """
    native_path=Path(s['native_audio']['path']);donor_path=Path(s['prepared_voice']['path'])
    nw=checked_words(native_asr,native_path)
    nw=[w for w in nw if w['start']>=s['start']-.001 and w['end']<=s['end']+.05]
    dw=checked_words(donor_asr,donor_path);expected=quality.tokens(s['text'])
    if [quality.tokens(w['text'])[0] for w in dw]!=expected:
        raise UserError('Prepared voice transcript differs from authoritative script.')
    # Insertions/deletions need an independently resolved correspondence. Do not
    # let SequenceMatcher's arbitrary repeat matching decide protected cuts.
    if len(nw)!=len(expected):
        return {'status':'needs_scope_review','reason':'Native word count differs; resolve alignment or replace the utterance.',
                'parts':[],'retained_native':[]}
    heard=[quality.tokens(w['text'])[0] for w in nw]
    units=phrases(s['text']);review=s.get('native_keep_review',{})
    reviewed=review.get('source_sha256')==media.file_hash(native_path) and bool(review.get('reviewer'))
    accepted={(p['text'],p['token_start'],p['token_end']) for p in review.get('phrases',[]) if isinstance(p,dict)} if reviewed else set()
    retained=[];changes=[];unknown=[]
    for p in units:
        a,b=p['token_start'],p['token_end']
        match=heard[a:b]==expected[a:b]
        keep=match and ((p['text'],a,b) in accepted or preview)
        (retained if keep else changes).append(p)
        if match and not keep:unknown.append(p['text'])
    if not retained:
        return {'status':'utterance','reason':'No native phrase has adequate retention evidence.',
                'parts':[],'retained_native':[],'unreviewed_native_matches':unknown}
    # Merge neighboring repairs to avoid splicing connected words unnecessarily.
    groups=[]
    for p in changes:
        if groups and groups[-1]['token_end']==p['token_start']:
            groups[-1].update(token_end=p['token_end'],text=groups[-1]['text']+' '+p['text'])
        else:groups.append(dict(p))
    duration=media.probe(donor_path)['duration'];parts=[]
    for p in groups:
        a,b=p['token_start'],p['token_end']
        if a and (nw[a]['start']-nw[a-1]['end']<.06 or dw[a]['start']-dw[a-1]['end']<.06):
            return {'status':'needs_scope_review','reason':'No safe corresponding pause before repair phrase.',
                    'parts':[],'retained_native':retained}
        if b<len(expected) and (nw[b]['start']-nw[b-1]['end']<.06 or dw[b]['start']-dw[b-1]['end']<.06):
            return {'status':'needs_scope_review','reason':'No safe corresponding pause after repair phrase.',
                    'parts':[],'retained_native':retained}
        acoustic=[]
        for boundary in ([a] if a else [])+([b] if b<len(expected) else []):
            acoustic.extend([quiet_join(native_path,nw[boundary-1]['end'],nw[boundary]['start']),
                             quiet_join(donor_path,dw[boundary-1]['end'],dw[boundary]['start'])])
        if any(not q['quiet'] for q in acoustic):
            return {'status':'needs_scope_review','reason':'ASR pause contains acoustic activity; no unverified phoneme cut.',
                    'parts':[],'retained_native':retained,'join_evidence':acoustic}
        ca=0 if a==0 else (dw[a-1]['end']+dw[a]['start'])/2
        cb=duration if b==len(expected) else (dw[b-1]['end']+dw[b]['start'])/2
        # Align content onset, preserving the donor's natural phrase tempo.
        placement=nw[a]['start']-(dw[a]['start']-ca)
        ma=s['start'] if a==0 else (nw[a-1]['end']+nw[a]['start'])/2
        mb=s['end'] if b==len(expected) else (nw[b-1]['end']+nw[b]['start'])/2
        # Keep start of donor padding/removal together, outside native words.
        ma=min(ma,placement)
        donor_end=placement+cb-ca
        if placement<0 or (b<len(expected) and donor_end>nw[b]['start']-.02):
            return {'status':'needs_scope_review','reason':'Donor phrase overlaps the following retained native words.',
                    'parts':[],'retained_native':retained}
        if donor_end>mb+.08:
            return {'status':'needs_scope_review','reason':'Unstretched donor exceeds the native repair window.',
                    'parts':[],'retained_native':retained}
        parts.append({**p,'donor_start':ca,'donor_end':cb,'placement':placement,
                      'remove_start':ma,'remove_end':mb,
                      'native_word_start':nw[a]['start'],'native_word_end':nw[b-1]['end'],
                      'tempo_factor':1.0,'speaker_id':s['speaker_id'],'join_evidence':acoustic})
    return {'status':'minimal','parts':parts,'retained_native':retained,
            'retention_evidence':'ASR proposal; requires listening review' if preview else 'Source-bound native_keep_review',
            'phonetic_quality_certified':False,'unreviewed_native_matches':unknown}


def choose(job,edits):
    """Select a branch using scope, fidelity and permission to change sound design."""
    spec=job.get('audio_routing',{})
    fidelity=spec.get('background_fidelity','unknown')
    policy=spec.get('policy','preserve')
    if len(edits)!=len(job.get('speech',[])):raise UserError('Routing requires a decision for every target utterance.')
    if not job.get('speech'):
        return {'route':'native','reason':'No target speech needs replacement.'}
    if job.get('soundtrack',{}).get('source_has_target_speech') is False:
        return {'route':'add_voice','reason':'Source has no target voice to remove.'}
    if spec.get('strategy')=='source_video_fullmix':
        if policy!='rebuild_allowed' or spec.get('allow_voice_reperformance') is not True:
            return {'route':'needs_scope_review','reason':'Source-video fullmix requires permission to reperform voice and rebuild sound design.'}
        if spec.get('protected_intervals') or spec.get('protected_speech'):
            return {'route':'needs_assets','reason':'Source-video fullmix cannot guarantee preservation of protected source audio.'}
        return {'route':'full_soundtrack','reference':'source_video',
                'reason':'Reperform the authoritative script and full soundscape from the source video without default voice references.'}
    if any(e['status']=='needs_scope_review' for e in edits):
        if fidelity=='failed' and policy=='rebuild_allowed' and spec.get('allow_voice_reperformance') is True and not spec.get('protected_intervals'):
            return {'route':'full_soundtrack','reason':'Extraction and safe minimal cuts are unavailable; complete regeneration is explicitly permitted.'}
        return {'route':'needs_scope_review','reason':'Minimal cuts require resolved correspondence and safe pauses.'}
    changed=[(p['remove_start'],p['remove_end']) for e in edits for p in e.get('parts',[])]
    for s,e in zip(job['speech'],edits):
        if e['status']=='utterance':changed.append((s['start'],s['end']))
    changed.extend(spec.get('remove_extra_intervals',[]))
    if not changed:
        return {'route':'native','reason':'All targeted phrases are retained under recorded native quality evidence.'}
    collisions=[c for c in spec.get('protected_intervals',[]) if
                any(a<c['end'] and b>c['start'] for a,b in changed)]
    if fidelity=='failed' and (collisions or all(e['status']=='utterance' for e in edits)):
        if policy=='rebuild_allowed' and spec.get('allow_voice_reperformance') is True and not spec.get('protected_intervals'):
            return {'route':'full_soundtrack','reason':'Extraction failed; complete sound-design/voice regeneration is explicitly allowed.'}
        return {'route':'needs_assets','reason':'Failed background intersects required preservation; clean stems/event assets are needed.',
                'protected_collisions':collisions}
    if collisions:
        return {'route':'needs_assets','reason':'Replacement intersects native sounds explicitly protected from changes.',
                'protected_collisions':collisions}
    if any(e['status']=='minimal' for e in edits):
        return {'route':'minimal','reason':'Retain suitable native phrases and replace only content-matched repair phrases.',
                'background_fidelity_still_requires_review':fidelity!='verified'}
    return {'route':'layered','reason':'Use independent background and prepared speech on the source timeline.',
            'background_fidelity_still_requires_review':fidelity!='verified'}


def validate(spec):
    if not isinstance(spec,dict):raise UserError('audio_routing must be an object.')
    if spec.get('strategy','standard') not in ('standard','source_video_fullmix'):
        raise UserError('audio_routing.strategy must be standard or source_video_fullmix.')
    if spec.get('policy','preserve') not in ('preserve','rebuild_allowed'):
        raise UserError('audio_routing.policy must be preserve or rebuild_allowed.')
    if spec.get('scope','utterance') not in ('minimal','utterance'):
        raise UserError('audio_routing.scope must be minimal or utterance.')
    if spec.get('background_fidelity','unknown') not in ('unknown','verified','failed'):
        raise UserError('Invalid background fidelity evidence.')
    if spec.get('background_fidelity')=='verified':
        evidence=spec.get('fidelity_review',{})
        if not isinstance(evidence,dict) or not evidence.get('reviewer') or not re.fullmatch(r'[0-9a-f]{64}',str(evidence.get('source_sha256',''))) or not isinstance(evidence.get('background_sha256s'),list) or not evidence['background_sha256s']:
            raise UserError('Verified background needs source-bound listening evidence and exact background hashes.')
        if any(not re.fullmatch(r'[0-9a-f]{64}',str(x)) for x in evidence['background_sha256s']):
            raise UserError('Invalid background fidelity hash.')
    for name in ('preview_native_matches','allow_voice_reperformance'):
        if name in spec and type(spec[name]) is not bool:raise UserError(name+' must be boolean.')
    intervals=spec.get('protected_intervals',[])
    if not isinstance(intervals,list):raise UserError('protected_intervals must be an array.')
    for p in intervals:
        if not isinstance(p,dict) or any(type(p.get(k)) not in (int,float) or not math.isfinite(p[k]) for k in ('start','end')) or not 0<=p['start']<p['end']:
            raise UserError('Protected sound intervals need finite start/end bounds.')
    extra=spec.get('remove_extra_intervals',[])
    if not isinstance(extra,list):raise UserError('remove_extra_intervals must be an array.')
    for pair in extra:
        if not isinstance(pair,(list,tuple)) or len(pair)!=2 or any(type(x) not in (int,float) or not math.isfinite(x) for x in pair) or not 0<=pair[0]<pair[1]:
            raise UserError('Invalid extra-voice removal interval.')
