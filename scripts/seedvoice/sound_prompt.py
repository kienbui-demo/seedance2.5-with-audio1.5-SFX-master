"""Compose a compact, event-aware soundtrack prompt from a verified job.

The agent supplies actual scene observations in scene_brief and acting. This
compiler preserves those observations and the authoritative dialogue; it does
not infer unseen effects, rewrite lines, or use ASR text as the script.
"""

import json
import hashlib
import re

from . import acting
from .config import UserError


OPTIMIZER_SKILL = 'seedaudio-prompt-optimizer'
OPTIMIZER_VERSION = '1.3.0'


def _sentence(value):
    value = str(value).strip()
    return value if not value or value[-1] in '.!?' else value + '.'


def _scene_text(brief):
    if isinstance(brief, str):
        return brief.strip()
    if isinstance(brief, dict):
        parts = []
        for key, value in brief.items():
            label = str(key).replace('_', ' ').strip().capitalize()
            body = value.strip() if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
            if body:
                parts.append(f'{label}: {_sentence(body)}')
        return ' '.join(parts)
    return json.dumps(brief, ensure_ascii=False)


def source_video_fullmix(duration, speech, scene_brief, correction=None):
    """Build one soundtrack request while keeping supplied text/times intact."""
    head = (
        f'Total duration: {duration:.2f} seconds. Create one continuous soundtrack for the reference video. '
        'Follow visible actions and each original speaker’s voice character, timing and natural acting. '
        'The quoted lines control every spoken word and lexical tone, even where the source mispronounces them. '
        'Do not add extra intelligible words or read labels and timecodes.'
    )
    scene = _scene_text(scene_brief)
    sound = (
        f'Soundscape: {_sentence(scene)} ' if scene else 'Soundscape: Follow audible and visible scene sources. '
    ) + (
        'Keep requested continuous layers present for their specified spans, including under dialogue and across '
        'cuts. Time requested event sounds to visible actions and let them decay naturally.'
    )
    lines = []
    for item in speech:
        plan = item.get('acting', {})
        acting.validate(plan, item['text'])
        language = item.get('language', 'vi')
        name = item.get('language_name', 'Vietnamese' if language == 'vi' else language)
        role = f'{item["speaker_id"]} ({name}, {language}; {item.get("kind", "dialogue")})'
        direction = ' '.join(_sentence(plan[k]) for k in
                             ('context', 'intent', 'relationship', 'style', 'dialect') if plan.get(k))
        if item.get('delivery'):
            direction += (' ' if direction else '') + _sentence(item['delivery'])
        if plan.get('beats'):
            beats = []
            for number, beat in enumerate(plan['beats'], 1):
                part = f'part {number}: {_sentence(beat["delivery"])}'
                if beat.get('pause_after_seconds') is not None:
                    part += f' Pause about {beat["pause_after_seconds"]:g} seconds afterward.'
                beats.append(part)
            direction += (' ' if direction else '') + 'Performance progression within this one line: ' + ' '.join(beats)
        description = (direction + ' ') if direction else ''
        lines.append(f'[{item["start"]:.2f}s:{item["end"]:.2f}s] {role}. '
                     f'{description}Say exactly once: “{item["text"]}”')
    prompt = '\n'.join([head, sound, *lines])
    if correction:
        prompt += '\nCorrection for this retry: ' + str(correction).strip()
    return prompt


def optimization_draft(duration, speech, scene_brief, correction=None):
    """Return the exact input to the bundled agent optimizer, with a freshness hash."""
    source = source_video_fullmix(duration, speech, scene_brief, correction)
    return {'optimizer_skill': OPTIMIZER_SKILL, 'optimizer_version': OPTIMIZER_VERSION,
            'source_sha256': hashlib.sha256(source.encode('utf-8')).hexdigest(),
            'source_prompt': source}


def generic_draft(source):
    """Handoff for other Audio 1.5 operations whose prompt is built at runtime."""
    return {'optimizer_skill': OPTIMIZER_SKILL, 'optimizer_version': OPTIMIZER_VERSION,
            'source_sha256': hashlib.sha256(source.encode('utf-8')).hexdigest(),
            'source_prompt': source}


def _handoff_text(artifact, draft):
    if not isinstance(artifact, dict) or artifact.get('optimizer_skill') != OPTIMIZER_SKILL or artifact.get('optimizer_version') != OPTIMIZER_VERSION:
        raise UserError('Audio prompt must pass through the bundled SeedAudio prompt optimizer 1.3.0.')
    if artifact.get('source_sha256') != draft['source_sha256']:
        raise UserError('Optimized audio prompt is stale for the current source prompt or retry correction.')
    prompt = artifact.get('optimized_prompt')
    if not isinstance(prompt, str) or not prompt.strip() or '```' in prompt:
        raise UserError('Optimizer handoff needs one plain-text optimized_prompt, with no code fence.')
    return prompt.strip()


def _quoted_count(prompt, line):
    return sum(prompt.count(opening + line + closing) for opening, closing in
               [('“', '”'), ('"', '"'), ('‘', '’'), ('«', '»')])


def validate_generic_optimization(artifact, draft, operation, speech):
    prompt = _handoff_text(artifact, draft)
    if operation.startswith('speech:'):
        target = next((s for s in speech if s.get('id') == operation.split(':', 1)[1]), None)
        if target is None or _quoted_count(prompt, target['text']) != 1:
            raise UserError('Optimized speech prompt must quote its authoritative line exactly once.')
    elif operation == 'full-soundtrack':
        counts = {s['text']: sum(item['text'] == s['text'] for item in speech) for s in speech}
        if any(_quoted_count(prompt, line) != count for line, count in counts.items()):
            raise UserError('Optimized full-soundtrack prompt changed or duplicated an authoritative spoken line.')
    elif operation == 'separation':
        if any(term not in prompt.lower() for term in ('speaker', 'sfx', 'bgm')):
            raise UserError('Optimized separation prompt must retain speaker, sfx and bgm output types.')
    return prompt


def validate_optimization(artifact, draft, speech):
    """Reject a missing/stale optimizer handoff before any Audio 1.5 POST."""
    prompt = _handoff_text(artifact, draft)
    # The optimizer may rewrite sound directions, but not the exact speech or
    # measured turn anchors.  This check catches the costly common regressions.
    tags = [f'[{line["start"]:.2f}s:{line["end"]:.2f}s]' for line in speech]
    matches = [m for m in re.finditer(r'\[\d+(?:\.\d+)?s:\d+(?:\.\d+)?s\]', prompt)
               if m.group() in tags]
    if [m.group() for m in matches] != tags:
        raise UserError('Optimized prompt changed, duplicated or reordered measured speech windows.')
    for index, line in enumerate(speech):
        section = prompt[matches[index].end():matches[index + 1].start() if index + 1 < len(matches) else len(prompt)]
        if line['speaker_id'] not in section or _quoted_count(section, line['text']) != 1:
            raise UserError('Optimized prompt lost the exact quoted line or its speaker binding.')
        if line.get('language','vi') != 'vi' and line.get('language_name','') not in section:
            raise UserError('Optimized prompt lost the spoken language for a non-Vietnamese line.')
    return prompt.strip()
