"""Experimental reference transforms, not a phoneme aligner or voice editor.

Masking changes only a conditioning reference. A smoothed harmonic carrier
removes speech formants/words; it does not certify pitch or lexical-tone repair.
Neither operation modifies the delivered voice automatically.
"""
from array import array
import math
from pathlib import Path
import statistics
import subprocess
import sys
import unicodedata
import wave

from . import media
from .config import UserError


TONES = {'\u0301': 'sắc', '\u0300': 'huyền', '\u0309': 'hỏi', '\u0303': 'ngã', '\u0323': 'nặng'}


def spelling_note(word):
    nfd = unicodedata.normalize('NFD', word)
    marks = [TONES[c] for c in nfd if c in TONES]
    letters = unicodedata.normalize('NFC', ''.join(c for c in nfd if c not in TONES))
    return {'target': word, 'letters_without_tone_mark': letters, 'tone': marks[0] if marks else 'ngang'}


def mask_reference(source: Path, target: Path, intervals):
    with wave.open(str(source), 'rb') as r:
        params = r.getparams(); raw = r.readframes(r.getnframes())
    if params.sampwidth != 2 or params.nchannels != 1:
        raise UserError('Mask reference requires mono PCM16 WAV.')
    data = array('h', raw)
    if sys.byteorder != 'little': data.byteswap()
    original = data[:]
    edits = []
    for start, end in intervals:
        a, b = round(start * params.framerate), round(end * params.framerate)
        if not 0 <= a < b <= len(data): raise UserError('Reference mask outside audio.')
        # 8ms ramps are contained inside the proposed span. Outside is exact.
        ramp = min(round(.008 * params.framerate), (b - a) // 2)
        for i in range(a, b):
            if ramp and i < a + ramp: gain = 1 - (i - a + 1) / ramp
            elif ramp and i >= b - ramp: gain = (i - (b - ramp)) / ramp
            else: gain = 0
            data[i] = round(data[i] * gain)
        edits.append({'start': a / params.framerate, 'end': b / params.framerate})
    if sys.byteorder != 'little': data.byteswap()
    with wave.open(str(target), 'wb') as w:
        w.setparams(params); w.writeframes(data.tobytes())
    return {'method': 'Reference-only attenuation; supplied word times are model estimates.',
            'intervals': edits, 'duration_unchanged': True, 'delivered_voice_edited': False,
            'word_boundaries_certified': False}


def harmonic_carrier(source: Path, target: Path):
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(source), '-ac', '1', '-ar', '8000',
                          '-af', 'highpass=f=65,lowpass=f=1500', '-f', 's16le', '-'],
                         check=True, capture_output=True).stdout
    values = array('h', raw)
    if sys.byteorder != 'little': values.byteswap()
    hop, window = 160, 320
    frames = []; pitches = []
    for pos in range(0, len(values), hop):
        frame = [float(x) for x in values[pos:pos + window]]
        if len(frame) < 160: frame += [0.] * (160 - len(frame))
        mean = sum(frame) / len(frame)
        frame = [x - mean for x in frame]
        rms = math.sqrt(sum(x * x for x in frame) / len(frame)) / 32768
        frames.append(rms)
        if rms < 10 ** (-48 / 20): pitches.append(None); continue
        scores = []
        for lag in range(19, min(107, len(frame) // 2)):
            left, right = frame[:-lag], frame[lag:]
            energy = math.sqrt(sum(x*x for x in left) * sum(x*x for x in right))
            score = sum(x*y for x,y in zip(left,right)) / max(energy, 1e-9)
            scores.append((lag, score))
        peaks = [(lag, score) for i, (lag, score) in enumerate(scores)
                 if 0 < i < len(scores)-1 and score >= scores[i-1][1] and score >= scores[i+1][1]]
        best = max((s for _,s in peaks), default=0)
        eligible = [(lag,s) for lag,s in peaks if s >= max(.5, best * .9)]
        pitches.append(8000 / eligible[0][0] if eligible else None)
    smoothed = []
    for i, pitch in enumerate(pitches):
        near = [math.log(x) for x in pitches[max(0,i-7):i+8] if x is not None]
        smoothed.append(math.exp(statistics.median(near)) if pitch is not None and near else None)
    peak_rms = max(frames, default=0)
    samples = array('h'); phase = 0.; rate = 48000
    for i, freq in enumerate(smoothed):
        next_freq = smoothed[min(i+1, len(smoothed)-1)]
        for n in range(960):
            progress = n / 960
            amp = frames[i] / max(peak_rms, 1e-9) * .32
            if freq is None: samples.append(0); continue
            if i == 0 or smoothed[i-1] is None: amp *= min(1, n / 240)
            if next_freq is None: amp *= min(1, (960-n) / 240)
            hz = freq + ((next_freq or freq)-freq) * progress
            phase = (phase + 2 * math.pi * hz / rate) % (2 * math.pi)
            harmonic = .65*math.sin(phase) + .22*math.sin(2*phase) + .1*math.sin(3*phase) + .03*math.sin(4*phase)
            samples.append(round(32767 * amp * harmonic))
    samples = samples[:round(len(values)/8000*rate)]
    if sys.byteorder != 'little': samples.byteswap()
    with wave.open(str(target), 'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(samples.tobytes())
    return {'method': 'Autocorrelation pitch estimate, 300ms median contour, four-harmonic nonverbal carrier.',
            'voiced_frames': sum(x is not None for x in pitches), 'total_frames': len(pitches),
            'pitch_estimate_certified': False, 'preserves_exact_lexical_tones': False,
            'note': 'Experimental conditioning asset. Not speech, not a corrected voice, not a documented provider control.'}
