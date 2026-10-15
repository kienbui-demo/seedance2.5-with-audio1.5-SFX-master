"""BytePlus Seed ASR Standard HTTP: submit once, query the same client UUID."""
import json
import math
import re
import socket
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from .api import APIError, NoRedirect, public_url
from .quality import tokens

SUBMIT='/api/v3/auc/bigmodel/submit'
QUERY='/api/v3/auc/bigmodel/query'
READY='20000000'
PENDING={'20000001','20000002'}


def request(config,path,task_id,payload):
    public_url(config.asr_base)
    req=Request(config.asr_base+path,data=json.dumps(payload,ensure_ascii=False).encode(),method='POST',
                headers={'Content-Type':'application/json','X-Api-Key':config.asr_key,
                         'X-Api-Resource-Id':config.asr_resource,'X-Api-Request-Id':task_id,'X-Api-Sequence':'-1'})
    submission=path==SUBMIT
    def clean(value):
        value=str(value).replace(config.asr_key,'[redacted]') if config.asr_key else str(value)
        return re.sub(r'https?://\S+','[URL]',value)[:2000]
    try:
        with build_opener(NoRedirect()).open(req,timeout=config.asr_http_timeout) as response:
            raw=response.read(4*1024*1024+1)
            headers={k:clean(response.headers.get(k,'')) for k in ('X-Api-Status-Code','X-Api-Message','X-Tt-Logid')}
            status=headers['X-Api-Status-Code']
            if len(raw)>4*1024*1024:raise APIError('Seed ASR response exceeds local size limit.',submission,headers)
            body=json.loads(raw) if raw.strip() else {}
            if not isinstance(body,dict):raise APIError('Seed ASR returned a non-object response.',submission,headers)
            if not status:raise APIError('Seed ASR response lacks status headers.',submission,headers)
            if status not in {READY,*PENDING}:
                raise APIError('Seed ASR rejected the task; inspect the saved status/log ID.',False,headers)
            if submission and status!=READY:
                raise APIError('Seed ASR submit acceptance is unclear; query the stored request ID.',True,headers)
            return {'headers':headers,'body':body,'status_code':status}
    except HTTPError as exc:
        details={'http_status':exc.code}
        for field in ('X-Api-Status-Code','X-Api-Message','X-Tt-Logid'):
            details[field]=clean(exc.headers.get(field,''))
        exc.close()
        raise APIError(f'Seed ASR HTTP {exc.code}; inspect saved status/log ID.',submission and (exc.code>=500 or 300<=exc.code<400),details) from None
    except (URLError,TimeoutError,socket.timeout,OSError):
        raise APIError('Seed ASR connection failed; resume querying the same request ID.',submission) from None
    except (ValueError,UnicodeError):
        raise APIError('Seed ASR returned invalid JSON.',submission) from None


def payload(url,language='vi-VN',rate=16000,channels=1,format='wav'):
    return {'user':{'uid':'seedvoice'},
            'audio':{'url':public_url(url),'format':format,'language':language,'rate':rate,'bits':16,'channel':channels},
            'request':{'model_name':'bigmodel','enable_itn':False,'enable_ddc':False,'enable_punc':False,
                       'enable_speaker_info':False,'enable_channel_split':False,'show_utterances':True}}


def normalize(response,duration):
    result=response['body'].get('result')
    if isinstance(result,list) and len(result)==1:result=result[0]
    if not isinstance(result,dict) or not isinstance(result.get('text'),str):
        raise APIError('Completed Seed ASR task lacks a transcript; keep its response for inspection.')
    utterances=result.get('utterances',[])
    if not isinstance(utterances,list):raise APIError('Seed ASR utterances are malformed.')
    words=[];issues=[];sentences=[];previous=0.
    def span(item,label):
        a,b=item.get('start_time'),item.get('end_time')
        if any(type(x) not in (int,float) or not math.isfinite(x) for x in (a,b)):
            issues.append(label+': missing/nonfinite timestamp');return None
        a,b=a/1000,b/1000
        if not 0<=a<b<=duration+.05:
            issues.append(label+': timestamp outside actual audio or empty');return None
        return a,b
    for i,u in enumerate(utterances):
        if not isinstance(u,dict):issues.append('Malformed utterance');continue
        utterance_bounds=span(u,f'utterance {i}')
        if utterance_bounds:sentences.append({'text':u.get('text',''),'start':utterance_bounds[0],'end':utterance_bounds[1]})
        raw_words=u.get('words',[])
        if not isinstance(raw_words,list):issues.append('Malformed words array');continue
        for j,w in enumerate(raw_words):
            if not isinstance(w,dict) or not isinstance(w.get('text'),str):issues.append('Malformed word');continue
            # Provider examples include spaces with -1 timestamps, which are not words.
            if not w['text'].strip() or not re.search(r'\w',w['text']):continue
            bounds=span(w,f'word {i}:{j}')
            if not bounds:continue
            a,b=bounds
            if a<previous-.005:issues.append(f'word {i}:{j}: overlapping/nonmonotonic timing')
            if utterance_bounds and (a<utterance_bounds[0]-.05 or b>utterance_bounds[1]+.05):
                issues.append(f'word {i}:{j}: outside utterance bounds')
            previous=b
            words.append({'text':w['text'],'start':a,'end':b,'confidence':w.get('confidence'),
                          'confidence_is_calibrated':False})
    if not words:issues.append('No usable word timestamps returned.')
    if words and ''.join(tokens(' '.join(w['text'] for w in words)))!=''.join(tokens(result['text'])):
        issues.append('Word timeline does not cover the full returned transcript.')
    return {'provider':'byteplus-seed-asr','resource_id':'volc.seedasr.auc','transcript':result['text'],
            'utterances':sentences,'words':words,'alignment_usable':bool(words) and not issues,
            'alignment_issues':issues,'duration_seconds':duration,'pronunciation_certified':False,
            'phoneme_boundaries_certified':False}
