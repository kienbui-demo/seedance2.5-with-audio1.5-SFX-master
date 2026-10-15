"""Bind a conditioning clip to a speaker and immutable source provenance.

Binding checks prevent accidental routing/reuse; they do not certify a voice match.
"""
import math
from pathlib import Path

from . import media, quality
from .config import UserError


def validate_prefix(expected_prefix, observed):
    wanted, heard = quality.tokens(expected_prefix), quality.tokens(observed)
    if len(heard) < 2 or heard != wanted[:len(heard)]:
        raise UserError('Reference prefix has uncertain or mismatched words; select another identity clip.')
    return {'observed_transcript': observed, 'expected_prefix': expected_prefix,
            'model_prefix_match': True, 'pronunciation_certified': False}


def build(source, target, speaker_id, start, end, lexical_evidence):
    if not isinstance(speaker_id, str) or not speaker_id.strip():
        raise UserError('Reference requires an explicit speaker binding.')
    if any(type(x) not in (int,float) or not math.isfinite(x) for x in (start,end)):
        raise UserError('Reference bounds must be finite.')
    if not 0 <= start < end <= media.probe(source)['duration'] or end-start < .25:
        raise UserError('Identity reference clip is invalid or too short.')
    if not lexical_evidence.get('model_prefix_match'):
        raise UserError('Identity prefix needs lexical evidence before reuse.')
    media.command(['ffmpeg','-v','error','-y','-i',str(source),'-af',
                   f'atrim=start={start:.9f}:end={end:.9f},asetpts=PTS-STARTPTS,apad,atrim=duration={max(2.05,end-start):.9f}',
                   '-ar','48000','-ac','1','-c:a','pcm_s16le',str(target)])
    return {'speaker_id':speaker_id,'path':str(target.resolve()),'sha256':media.file_hash(target),
            'source_path':str(source.resolve()),'source_sha256':media.file_hash(source),
            'source_start':start,'source_end':end,'voiced_reference_window_seconds':end-start,
            'api_padding_seconds':max(0,2.05-(end-start)),'lexical_evidence':lexical_evidence,
            'voice_identity_certified':False,'reference_purpose':'Speaker identity; scene text directs acting.'}


def checked_path(anchor, speaker_id):
    if anchor.get('speaker_id') != speaker_id:
        raise UserError('Identity reference belongs to a different speaker.')
    path=Path(anchor['path']);source=Path(anchor['source_path'])
    if media.file_hash(path)!=anchor['sha256'] or media.file_hash(source)!=anchor['source_sha256']:
        raise UserError('Identity reference or source changed since selection.')
    return path
