"""Associate ASR content with acoustic phrase groups; no per-case offsets."""
from difflib import SequenceMatcher
import unicodedata
import wave
import math
from pathlib import Path
import tempfile

from . import media, performance, quality
from .config import UserError


def folded(word):
    return ''.join(c for c in unicodedata.normalize('NFD', word.replace('đ', 'd'))
                   if unicodedata.category(c) != 'Mn')


def word_mapping(script, recognition, allow_source_errors=False):
    if not recognition['alignment_usable']:
        raise UserError('ASR word timing is unavailable for this audio.')
    expected = quality.tokens(script)
    words = recognition['words']
    observed = [quality.tokens(w['text']) for w in words]
    if any(len(w) != 1 for w in observed):
        raise UserError('This timing adapter requires one ASR token per word entry.')
    heard = [w[0] for w in observed]
    if not allow_source_errors and expected != heard:
        raise UserError('Generated speech differs from script; retain take for lexical review.')
    transform = folded if allow_source_errors else lambda x: x
    matcher = SequenceMatcher(a=list(map(transform, expected)), b=list(map(transform, heard)), autojunk=False)
    mapping = {}; matched = 0; inferred = []
    for kind, a, b, c, d in matcher.get_opcodes():
        if kind == 'equal':
            mapping.update(zip(range(a, b), range(c, d))); matched += b-a
        elif kind == 'replace' and b-a == d-c and allow_source_errors:
            mapping.update(zip(range(a, b), range(c, d)))
            inferred.extend(range(a, b))
    # A same-length source line can contain several Seedance substitutions while
    # still providing useful per-word timing. Keep both boundary words anchored.
    source_floor = .5 if allow_source_errors and len(expected) == len(heard) else .6
    if not expected or matched/len(expected) < source_floor or 0 not in mapping or len(expected)-1 not in mapping:
        raise UserError('Source content correspondence is insufficient; no guessed timeline.')
    return expected, words, mapping, inferred


def source_groups(path, script, recognition):
    if recognition.get('audio_sha256') != media.file_hash(path):
        raise UserError('Source ASR belongs to different audio bytes.')
    expected, words, mapping, inferred = word_mapping(script, recognition, True)
    duration = media.probe(path)['duration']
    # Native separated stems may retain quiet ambience. Measure relative to
    # this speaker's level so that ambience is not counted as spoken duration.
    threshold = -44
    groups = performance.voiced_regions(path, 0, duration, threshold=threshold, gap=.12)
    first_word = words[mapping[0]]
    if len(groups) == 1 and first_word['start']-groups[0][0] > .18:
        threshold = max(-44, min(-32, performance.speech_level(path)['active_rms_db']-10))
        groups = performance.voiced_regions(path, 0, duration, threshold=threshold, gap=.12)
    assignments = {}
    for token, index in mapping.items():
        w = words[index]; middle = (w['start']+w['end'])/2
        distances = [max(a-middle, 0, middle-b) for a, b in groups]
        if not distances or min(distances) > .2:
            raise UserError('ASR word is too far from acoustic activity.')
        group = min(range(len(groups)), key=lambda n: distances[n])
        assignments.setdefault(group, []).append(token)
    result = []; cursor = 0
    for group, indices in sorted(assignments.items()):
        start, stop = min(indices), max(indices)+1
        if start != cursor:
            raise UserError('Source phrase correspondence has missing boundary words.')
        a, b = groups[group]
        # ASR can locate a weak initial consonant before the energy detector.
        a = min(a, words[mapping[start]]['start'])
        result.append({'text': ' '.join(expected[start:stop]), 'token_start': start, 'token_end': stop,
                       'start': a, 'end': b})
        cursor = stop
    if cursor != len(expected):
        raise UserError('Source phrase timeline does not cover the intended script.')
    return {'phrases': result, 'activity_threshold_db': threshold,
            'unmatched_activity': [g for i, g in enumerate(groups) if i not in assignments],
            'source_substitution_indices': inferred, 'source_correspondence_is_estimated': True,
            'pronunciation_certified': False, 'lip_alignment_certified': False}


def fit_plan(path, script, recognition, reference, max_ratio=1.15):
    if recognition.get('audio_sha256') != media.file_hash(path):
        raise UserError('Candidate ASR belongs to different audio bytes.')
    expected, words, mapping, _ = word_mapping(script, recognition)
    # ffprobe rounds duration to microseconds; use the actual WAV frame count
    # so the final boundary never exceeds PCM by a fraction of a sample.
    with wave.open(str(path),'rb') as wav:
        duration = wav.getnframes()/wav.getframerate()
    groups = performance.voiced_regions(path, 0, duration, threshold=-44, gap=.12)
    if len(groups)==1 and len(reference['phrases'])>1:
        threshold=max(-44,min(-28,performance.speech_level(path)['active_rms_db']-10))
        groups=performance.voiced_regions(path,0,duration,threshold=threshold,gap=.12)
    if not groups:raise UserError('No usable acoustic activity in candidate.')
    def acoustic_group(word):
        midpoint=(word['start']+word['end'])/2
        distances=[max(a-midpoint,0,midpoint-b) for a,b in groups]
        if min(distances)>.2:raise UserError('Candidate word is too far from acoustic activity.')
        return min(range(len(groups)),key=lambda n:distances[n])
    targets = [dict(p) for p in reference['phrases']]
    cuts = []; previous = 0; i = 0
    while i < len(targets)-1:
        phrase = targets[i]
        boundary = phrase['token_end']
        left, right = words[mapping[boundary-1]], words[mapping[boundary]]
        left_group,right_group=acoustic_group(left),acoustic_group(right)
        gaps=[]
        if left_group<right_group:
            a=max(groups[left_group][1],left['end'])
            b=min(groups[right_group][0],right['start'])
            if previous<=a<b:gaps=[(a,b)]
        if not gaps:
            following = targets[i+1]
            if following['start']-phrase['end'] > .3:
                raise UserError('No acoustic pause at the corresponding script boundary; retain the natural take.')
            # A short native breath need not be manufactured inside connected
            # generated speech. Fit the combined phrase without cutting words.
            phrase.update(text=phrase['text']+' '+following['text'],
                          end=following['end'], token_end=following['token_end'])
            targets.pop(i+1)
            continue
        gap = gaps[0]
        cuts.append(gap); previous = gap[1]; i += 1
    spans = []
    start = groups[0][0]
    for left, right in cuts:
        spans.append((start, left)); start = right
    spans.append((start, groups[-1][1]))
    plan = []
    for (a, b), target in zip(spans, targets):
        c, d = target['start'], target['end']
        # Preserve phonetic tails and leave a small quiet margin at joins.
        a = max(0, a-.02); b = min(duration, b+.02)
        c = max(0, c-.02); d += .02
        plan.append({'text': target['text'], 'content_matched': True,
                     'source_start': a, 'source_end': b, 'target_start': c, 'target_end': d,
                     'tempo_factor': (b-a)/(d-c)})
    from .phrase_timing import validate_plan
    validate_plan(duration, plan, max_ratio)
    return plan


def align(voice, native, script, candidate_asr, source_asr, output, max_ratio=1.15):
    """Reusable explicit alignment stage; ASR is supplied and no API is called."""
    from .phrase_timing import align as fit
    if output.resolve() in (voice.resolve(), native.resolve()):
        raise UserError('Alignment output must not overwrite its voice/reference input.')
    reference = source_groups(native, script, source_asr)
    plan = fit_plan(voice, script, candidate_asr, reference, max_ratio)
    result = fit(voice, output, plan, max_ratio,quiet_rms_limit_db=-42)
    result.update(source_timing=reference, fit_plan=plan, source_sha256=media.file_hash(native),
                  input_sha256=media.file_hash(voice), output_sha256=media.file_hash(output),
                  live_api_calls=0, status='needs_review', production_accepted=False)
    return result


def align_takes(takes,native,script,source_asr,output,max_ratio=1.15):
    """Reuse suitable phrases from up to two same-anchor takes, without resynthesis."""
    if not 1<=len(takes)<=2:raise UserError('Content assembly supports one or two retained takes.')
    speakers={t.get('speaker_id') for t in takes};anchors={t.get('anchor_sha256') for t in takes}
    if len(speakers)!=1 or not next(iter(speakers)) or len(anchors)!=1 or not next(iter(anchors)):
        raise UserError('Retained takes must share the same speaker and exact identity anchor.')
    if output.resolve() in {Path(t['path']).resolve() for t in takes}|{native.resolve()}:
        raise UserError('Content assembly must retain its input takes.')
    reference=source_groups(native,script,source_asr)
    options=[]
    for t in takes:
        plan=fit_plan(Path(t['path']),script,t['recognition'],reference,4)
        options.append((t,plan))
    signatures={tuple((p['text'],p['target_start'],p['target_end']) for p in plan) for _,plan in options}
    if len(signatures)!=1:raise UserError('Retained takes have incompatible phrase partitions; review alignment.')
    chosen=[]
    for i in range(len(options[0][1])):
        eligible=[(t,plan[i]) for t,plan in options if 1/max_ratio<=plan[i]['tempo_factor']<=max_ratio]
        if not eligible:raise UserError('No retained take fits this phrase within the stretch bound.')
        chosen.append(min(eligible,key=lambda x:abs(math.log(x[1]['tempo_factor']))))
    from .phrase_timing import align as fit
    changes=[];voices=[]
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='retained-phrases-',dir=output.parent) as work:
        root=Path(work)
        for i,(take,p) in enumerate(chosen):
            clip=root/f'{i}-input.wav';render=root/f'{i}-fit.wav'
            media.command(['ffmpeg','-v','error','-y','-i',str(take['path']),'-af',
                f"atrim=start={p['source_start']:.9f}:end={p['source_end']:.9f},asetpts=PTS-STARTPTS",
                '-ar','48000','-ac','1','-c:a','pcm_s16le',str(clip)])
            with wave.open(str(clip),'rb') as w:duration=w.getnframes()/w.getframerate()
            body={'text':p['text'],'content_matched':True,'source_start':0,'source_end':duration,
                  'target_start':0,'target_end':p['target_end']-p['target_start']}
            report=fit(clip,render,[body],max_ratio)
            voices.append({'path':render,'start':p['target_start'],'gain_db':0})
            changes.append({**p,'pitch_factor':1,'take':take.get('id'),
                            'input_path':str(take['path']),'input_sha256':media.file_hash(Path(take['path']))})
        media.render_audio(chosen[-1][1]['target_end'],[],voices,output)
    return {'method':'Choose the least-warped content-matched phrase from at most two same-anchor takes.',
            'source_timing':reference,'changes':changes,'fit_plan':changes,'max_ratio':max_ratio,
            'output_sha256':media.file_hash(output),'output_duration':media.probe(output)['duration'],
            'speaker_id':next(iter(speakers)),'anchor_sha256':next(iter(anchors)),
            'complete_phoneme_or_lip_alignment_certified':False,'voice_continuity_certified':False,
            'live_api_calls':0,'status':'needs_review','production_accepted':False}
