"""Execute independent speech/soundscape plans using the existing job ledger."""
import json
from pathlib import Path
import shutil

from . import api,media,quality,routing,acting
from .config import UserError
from .pipeline import write_json,fingerprint
from .soundtrack import replacement_tracks,validate_coverage


def local(p,value):
    path=Path(value).expanduser()
    return path if path.is_absolute() else p.job_dir/path


def bound(p,ref):
    path=local(p,ref['path'])
    if not path.is_file() or media.file_hash(path)!=ref['sha256']:
        raise UserError('Routed audio asset differs from its recorded hash.')
    recognition=json.loads(local(p,ref['asr']).read_text())
    routing.checked_words(recognition,path)
    return path,recognition


def finish(p,source,candidate,decision,details):
    soundtrack_check='soundtrack_requirements' if decision['route']=='full_soundtrack' else 'soundtrack_preserved'
    checks=['creative_requirements',soundtrack_check,'event_sfx_timing','background_continuity','no_unwanted_speech']
    if p.job.get('speech'):
        pronunciation='vietnamese_pronunciation' if all(s.get('language','vi')=='vi' for s in p.job['speech']) else 'target_language_pronunciation'
        checks+=['exact_spoken_text',pronunciation,'speaker_mapping','speech_timing','speech_naturalness','scene_emotion_match']
    digest=media.file_hash(candidate);status='needs_review'
    prior=p.root/'review.json'
    if prior.exists():
        review=json.loads(prior.read_text())
        if review.get('candidate_sha256')==digest:
            status='accepted' if all(review.get('checks',{}).get(c) is True for c in checks) else 'needs_revision'
    report={'status':status,'candidate':str(candidate),'candidate_sha256':digest,
            'routing':decision,'video_packets_unchanged':media.video_hash(source)==media.video_hash(candidate),
            'required_checks':checks,'paid_calls':p.call_counts(),'order_budget':p.budget.summary() if p.budget else None,
            'source_sha256':media.file_hash(source),**details}
    write_json(p.root/'report.json',report)
    write_json(p.root/'review.template.json',{'candidate_sha256':digest,'reviewer':'','checks':{c:None for c in checks},'notes':''})
    return report


def pending(p,decision,**details):
    report={'status':decision['route'],'routing':decision,'paid_calls':p.call_counts(),
            'candidate':None,**details}
    write_json(p.root/'report.json',report)
    return report


def source_video_fullmix(p,source,source_url,info,decision):
    """Reperform script and soundscape from the original audible video."""
    spec=p.job['audio_routing']
    if p.job.get('check_spoken_text'):
        if any(s.get('language','vi')!='vi' for s in p.job['speech']) and p.config.asr_provider!='byteplus':
            raise UserError('Non-Vietnamese fullmix text checks require Seed ASR 2.0 with an explicit matching locale.')
        p.config.require('asr')
    if spec.get('policy')!='rebuild_allowed' or spec.get('allow_voice_reperformance') is not True or spec.get('protected_intervals') or spec.get('protected_speech'):
        raise UserError('Source-video fullmix would violate speech or soundtrack preservation constraints.')
    if not media.reference_compatible(info,source):
        return pending(p,{'route':'needs_reference','reason':'Source video does not meet Audio 1.5 reference-video limits.'})
    if not any(stream.get('codec_type')=='audio' for stream in info['streams']):
        return pending(p,{'route':'needs_reference','reason':'Source-video fullmix needs the original audible video.'})
    lines=[]
    for s in p.job['speech']:
        plan=s.get('acting',{})
        acting.validate(plan,s['text'])
        direction=[plan[k] for k in ('intent','style') if plan.get(k)]
        if s.get('delivery'):direction.append(s['delivery'])
        if plan.get('beats'):direction.append('beats: '+json.dumps(plan['beats'],ensure_ascii=False))
        delivery='; '.join(direction)
        language=s.get('language','vi')
        language_name=s.get('language_name','Vietnamese' if language=='vi' else language)
        lines.append(f'[{s["start"]:.2f}s:{s["end"]:.2f}s] {s["speaker_id"]} ({language_name}, {language}; {s.get("kind","dialogue")}; {delivery}): “{s["text"]}”')
    brief=spec.get('scene_brief',{})
    brief=brief if isinstance(brief,str) else json.dumps(brief,ensure_ascii=False)
    prompt=(f'[General] Recreate one continuous {info["duration"]:.2f}s soundtrack matched to the original video. '
            'The original video supplies the actors’ voices, timing and acting. Preserve each speaker’s original '
            'resonance, rhythm and natural delivery while following the visible actions. '
            'Speak each quoted line in its specified language, exactly once. Do not translate or add words. '
            'The quoted words override any mispronunciation in the source video. '
            'Do not read labels or timecodes.\n'
            f'[Timeline] [0s:{info["duration"]:.2f}s] {brief} Keep ambience, music and event sounds '
            'continuous under the voices and across cuts.\n'+'\n'.join(lines))
    correction=p.state.get('corrections',{}).get('source-video-fullmix')
    if correction:prompt+='\n[Correction] '+correction
    content=[{'type':'text','text':prompt},
             {'type':'video_url','video_url':{'url':source_url or p.upload(source)},'role':p.config.audio_video_role or 'reference_video'}]
    payload={'model':p.config.audio_model,'content':content,
             'output_format':'wav','audio_config':{'sample_rate':48000}}
    response=p.call('source-video-fullmix','audio',payload)
    items=api.audio_items(response)
    if len(items)!=1:raise UserError('Source-video fullmix requires one combined audio output.')
    attempt=p.state['operations']['source-video-fullmix']['attempts']
    raw=p.root/f'source-video-fullmix-{attempt}.wav'
    if not raw.exists():api.download(items[0]['url'],raw)
    duration=media.probe(raw)['duration']
    if abs(duration-info['duration'])>.15:
        return pending(p,{'route':'needs_timing_review','reason':'Generated soundtrack duration differs from the video; never stretch music/SFX.'},
                       generated_duration=duration,source_duration=info['duration'],retained_audio=str(raw))
    recognition=None;text_check={}
    if p.job.get('check_spoken_text'):
        verified=p.root/('asr-hosted-'+fingerprint(items[0]['url'])[:16]+'.wav')
        if not verified.exists():shutil.copyfile(raw,verified)
        recognition=p.recognize_audio(raw,f'source-video-fullmix-asr:{attempt}',audio_url=items[0]['url'],
                                      language=p.job.get('asr_language'))
        text_check=quality.compare(' '.join(s['text'] for s in p.job['speech']),recognition['transcript'])
        if not text_check['text_gate_passed']:
            return pending(p,{'route':'needs_text_review','reason':'Reperformed soundtrack differs from the authoritative script.'},
                           speech_text_checks=text_check,retained_audio=str(raw))
    candidate=p.root/'candidate.mp4'
    media.mux(source,raw,candidate)
    return finish(p,source,candidate,decision,{'soundtrack_design_regenerated':True,
        'source_video_with_audio_referenced':True,'additional_voice_references':0,
        'approved_voice_waveform_retained':False,'speech_text_checks':text_check,
        'full_soundtrack_asr':recognition,'global_time_stretch_applied':False})


def full_soundtrack(p,source,info,prepared,decision):
    spec=p.job['audio_routing']
    if spec.get('policy')!='rebuild_allowed' or spec.get('allow_voice_reperformance') is not True or spec.get('protected_intervals'):
        raise UserError('Full-scene regeneration would violate soundtrack or protected-asset requirements.')
    if not media.reference_compatible(info,source):
        return pending(p,{'route':'needs_reference','reason':'Prepare a compatible scene reference; do not shorten delivered video.'})
    if len(prepared)>6:raise UserError('Full scene has more than six voice references; split into supported scenes.')
    if any(media.probe(path)['duration']>30 for _,path,_ in prepared):
        raise UserError('Prepare <=30s same-speaker identity references for this scene.')
    silent=p.root/'scene-reference-silent.mp4'
    if not silent.exists():
        media.command(['ffmpeg','-v','error','-y','-i',str(source),'-map','0:v','-c:v','copy','-an',str(silent)])
    timeline=[{k:s[k] for k in ('speaker_id','text','language','start','end','kind') if k in s} for s in p.job['speech']]
    performance=[]
    for s in p.job['speech']:
        plan=s.get('acting',{})
        acting.validate(plan,s['text'])
        performance.append({'speaker_id':s['speaker_id'],'text':s['text'],
                            'acting':plan,'delivery':s.get('delivery','')})
    prompt=('Create ONE complete continuous soundtrack for the entire silent reference video. '
            'Return speech, instrumental music, ambience and event sound effects together, aligned to the actual picture. '
            'Keep music/room tone continuous through speech and intra-sentence pauses; do not erase footsteps/object sounds beneath syllables. '
            'The COMPLETE spoken script and native timing windows are authoritative: '+json.dumps(timeline,ensure_ascii=False)+'. '
            'Speak every Vietnamese word exactly as written, with correct lexical tones. No extra speech, humming or singing. '
            'The written script supplies words and lexical tones; never transcribe references to replace the script. '
            'Audio references supply speaker identity and vocal colour. Reference intonation is a guide only when it matches the scene performance plan. '
            'Follow the per-utterance acting, delivery and ordered beats below for the emotional progression, including through sentence endings. '
            'If a reference sounds restrained but the scene requires excitement, perform that excitement in the same character voice. '
            'Keep correct Vietnamese lexical tones distinct from sentence intonation; do not impose a universal rising contour or lower the register at every clause boundary. '
            'Preserve connected expression, breaths and spontaneous emphasis without restarting between beats. '
            'Authoritative scene performance plan (non-spoken direction): '+json.dumps(performance,ensure_ascii=False)+'. '
            'Each audio reference corresponds, in order, to these characters: '+json.dumps([s['speaker_id'] for s in p.job['speech']],ensure_ascii=False)+'. '
            f'Output duration {info["duration"]:.6f} seconds; timeline zero is video zero. '
            'Infer acoustic space and event onsets from visible actions. Match the soundscape brief, without shifting motion cues: '
            +json.dumps(spec.get('scene_brief',{}),ensure_ascii=False))
    correction=p.state.get('corrections',{}).get('full-soundtrack')
    if correction:prompt+=' Correct the specifically observed issue in the prior take: '+correction
    content=[{'type':'text','text':prompt},{'type':'video_url','video_url':{'url':p.upload(silent)},'role':p.config.audio_video_role or 'reference_video'}]
    for i,(s,path,recognition) in enumerate(prepared):
        duration=media.probe(path)['duration']
        if duration>30:raise UserError('Prepare a <=30s same-speaker identity reference for this scene.')
        ref=path
        if duration<2:
            ref=p.root/f'identity-{i}.wav'
            media.command(['ffmpeg','-v','error','-y','-i',str(path),'-af','apad,atrim=duration=2.01','-c:a','pcm_s16le',str(ref)])
        content.append({'type':'audio_url','audio_url':{'url':p.audio_input(ref)},'role':'reference_audio'})
    payload={'model':p.config.audio_model,'content':content,'output_format':'wav','audio_config':{'sample_rate':48000}}
    response=p.call('full-soundtrack','audio',payload);items=api.audio_items(response)
    if len(items)!=1:raise UserError('Full soundtrack requires one combined track; inspect saved response.')
    attempt=p.state['operations']['full-soundtrack']['attempts'];audio=p.root/f'full-soundtrack-{attempt}.wav'
    if not audio.exists():api.download(items[0]['url'],audio)
    duration=media.probe(audio)['duration']
    if abs(duration-info['duration'])>.15:
        return pending(p,{'route':'needs_timing_review','reason':'Full soundtrack duration changed; never time-stretch music/SFX to fit.'},
                       generated_duration=duration,source_duration=info['duration'],retained_audio=str(audio))
    text_check={};recognition=None
    if p.job.get('check_spoken_text'):
        recognition=p.recognize_audio(audio,f'full-soundtrack-asr:{attempt}')
        text_check=quality.compare(' '.join(s['text'] for s in p.job['speech']),recognition['transcript'])
        if not text_check['text_gate_passed']:
            return pending(p,{'route':'needs_text_review','reason':'Regenerated full soundtrack differs from the script; retain this take.'},
                           speech_text_checks=text_check,retained_audio=str(audio))
    mixed=p.root/'soundtrack.wav';media.render_audio(info['duration'],[{'path':audio}],[],mixed)
    candidate=p.root/'candidate.mp4';media.mux(source,mixed,candidate)
    return finish(p,source,candidate,decision,{'soundtrack_design_regenerated':True,
                  'approved_voice_waveform_retained':False,'speech_text_checks':text_check,
                  'full_soundtrack_asr':recognition,'global_time_stretch_applied':False})


def run(p,stop_after_video=False):
    media.check_tools();p.save();source,source_url=p.source();info=media.probe(source)
    spec=p.job['audio_routing'];speech=p.job.get('speech',[])
    if stop_after_video or (speech and p.job.get('timing_verified') is not True):
        return pending(p,{'route':'needs_timing' if speech else 'source_ready','reason':'Source timeline must be inspected before audio edits.'})
    if any(s['end']>info['duration']+.001 for s in speech):raise UserError('Routed speech exceeds the source video.')
    if any(c['end']>info['duration']+.001 for c in spec.get('protected_intervals',[])):
        raise UserError('Protected sound interval exceeds the actual video.')
    if spec.get('background_fidelity')=='verified':
        evidence=spec['fidelity_review']
        if evidence['source_sha256']!=media.file_hash(source):raise UserError('Background review belongs to a different source video.')
        hashes=[media.file_hash(local(p,t['path'])) for t in p.job.get('soundtrack',{}).get('tracks',[]) if t.get('type') in ('background','bgm','sfx')]
        if sorted(hashes)!=sorted(evidence['background_sha256s']):raise UserError('Background assets changed since fidelity review.')
    if spec.get('preview_native_matches') and not p.development:
        return pending(p,{'route':'needs_scope_review','reason':'ASR-only native retention is a development preview; supply source-bound listening evidence.'})
    if spec.get('strategy')=='source_video_fullmix' and speech:
        decision=routing.choose(p.job,[{'status':'utterance'} for _ in speech])
        write_json(p.root/'routing-plan.json',{'routing':decision,'source_sha256':media.file_hash(source),
                   'native_quality_certified_by_asr':False})
        if decision['route'].startswith('needs_'):return pending(p,decision)
        if decision['route']=='full_soundtrack':return source_video_fullmix(p,source,source_url,info,decision)
    if spec.get('scope','utterance')=='utterance':
        early=routing.choose(p.job,[{'status':'utterance'} for _ in speech])
        if early['route'].startswith('needs_'):
            write_json(p.root/'routing-plan.json',{'routing':early,'soundscape_plan':spec,'source_sha256':media.file_hash(source)})
            return pending(p,early)
    prepared=[];edits=[];native=[]
    for s in speech:
        if not s.get('prepared_voice'):
            return pending(p,{'route':'needs_voice_preparation','reason':'Prepare/check the natural voice once before applying soundtrack routing.'})
        donor,da=bound(p,s['prepared_voice'])
        if quality.tokens(da['transcript'])!=quality.tokens(s['text']):raise UserError('Prepared voice does not match script.')
        if s['start']+media.probe(donor)['duration']>info['duration']+.05:
            return pending(p,{'route':'needs_timing_review','reason':'Prepared speech would extend beyond the video; never truncate spoken content.'})
        prepared.append((s,donor,da))
        if spec.get('scope')=='minimal':
            if not s.get('native_audio'):raise UserError('Minimal routing needs source-speaker audio and bound ASR.')
            np,na=bound(p,s['native_audio']);native.extend(na['words'])
            if s['native_audio'].get('source_video_sha256') and s['native_audio']['source_video_sha256']!=media.file_hash(source):
                raise UserError('Native speaker audio belongs to a different source video.')
            scoped={**s,'native_audio':{**s['native_audio'],'path':str(np)},'prepared_voice':{**s['prepared_voice'],'path':str(donor)}}
            edit=routing.minimal_plan(scoped,na,da,preview=spec.get('preview_native_matches') is True)
            edits.append(edit)
        else:edits.append({'status':'utterance','parts':[],'retained_native':[]})
    # Retained native mix must not reintroduce another simultaneously replaced voice.
    if any(a['start']<b['end'] and b['start']<a['end'] for i,a in enumerate(speech) for b in speech[i+1:]) and any(e['retained_native'] for e in edits):
        return pending(p,{'route':'needs_assets','reason':'Native retention across overlapping targets needs verified per-speaker stems.'})
    decision=routing.choose(p.job,edits)
    write_json(p.root/'routing-plan.json',{'routing':decision,'speech_plan':edits,'soundscape_plan':spec,
               'source_sha256':media.file_hash(source),'native_quality_certified_by_asr':False})
    if decision['route'].startswith('needs_'):return pending(p,decision,speech_plan=edits)
    if decision['route']=='native':
        candidate=p.root/('candidate'+source.suffix);shutil.copyfile(source,candidate)
        return finish(p,source,candidate,decision,{'native_file_byte_identical':True,'speech_plan':edits})
    if decision['route']=='full_soundtrack':return full_soundtrack(p,source,info,prepared,decision)
    fitted=[];intervals=[];retained=[]
    for (s,donor,da),edit in zip(prepared,edits):
        if edit['status']=='utterance':
            fitted.append({'path':donor,'start':s['start'],'gain_db':s.get('gain_db',0)})
            intervals.append([s['start'],s['end']]);continue
        retained.extend({'utterance_id':s['id'],**a} for a in edit['retained_native'])
        for i,part in enumerate(edit['parts']):
            clip=p.root/f'repair-{s["id"]}-{i}.wav'
            media.command(['ffmpeg','-v','error','-y','-i',str(donor),'-af',
                f'atrim=start={part["donor_start"]:.9f}:end={part["donor_end"]:.9f},asetpts=PTS-STARTPTS',
                '-ar','48000','-c:a','pcm_s16le',str(clip)])
            fitted.append({'path':clip,'start':part['placement'],'gain_db':s.get('gain_db',0)})
            intervals.append([part['remove_start'],part['remove_end']])
    soundtrack=p.job.get('soundtrack',{})
    if decision['route']=='add_voice':tracks=[{'path':source}]
    elif decision['route']=='minimal':
        base=p.root/'source-audio.wav'
        if not base.exists():media.extract_audio(source,base)
        supplied=[]
        # Prepared source-mix gates are replaced by the narrower speech plan;
        # background assets remain on their unwarped absolute source timeline.
        for i,t in enumerate(soundtrack.get('tracks',[])):
            if t.get('type') not in ('bgm','sfx','background'):continue
            path=p.asset(t['path'],p.root/f'background-{i}.audio');supplied.append(path)
        if not supplied:return pending(p,{'route':'needs_assets','reason':'Minimal replacement still needs a non-vocal background for repaired phrases.'})
        extra=spec.get('remove_extra_intervals',[]);intervals.extend(extra)
        # Vowels with weak onset remain bounded by source ASR; listening review
        # is required. No original-word fades or whole-bed leveling are added.
        spans=[[w['start'],w['end']] for w in native]
        tracks,transitions=replacement_tracks(base,supplied,intervals,spans,fade_seconds=.02,guard_seconds=.01)
        write_json(p.root/'mix-plan.json',{'tracks':tracks,'transitions':transitions,
                   'speech':[{'path':str(t['path']),'start':t['start']} for t in fitted]})
        validate_coverage(tracks)
    else:tracks=p.background(source,info,speech)
    mixed=p.root/'soundtrack.wav';media.render_audio(info['duration'],tracks,fitted,mixed)
    text_check={};recognition=None
    if p.job.get('check_spoken_text'):
        recognition=p.recognize_audio(mixed,'routed-mix-asr')
        protected=spec.get('protected_speech',[])
        timeline=sorted([{'start':s['start'],'text':s['text']} for s in speech]+protected,key=lambda x:x['start'])
        text_check=quality.compare(' '.join(s['text'] for s in timeline),recognition['transcript'])
        if not text_check['text_gate_passed']:
            return pending(p,{'route':'needs_text_review','reason':'Routed mixed transcript differs; no silent acceptance of retained native speech.'},
                           speech_text_checks=text_check,retained_audio=str(mixed))
    candidate=p.root/('candidate'+source.suffix);media.mux(source,mixed,candidate)
    return finish(p,source,candidate,decision,{'speech_plan':edits,'retained_native_phrases':retained,
                 'approved_donor_bytes_retained':True,'donor_phrase_tempo_changed':False,
                 'background_gain_compensation_applied':False,'speech_text_checks':text_check,'mixed_asr':recognition,
                 'retention_is_development_proposal':spec.get('preview_native_matches',False)})
