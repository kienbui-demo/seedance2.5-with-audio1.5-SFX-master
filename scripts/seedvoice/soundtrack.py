"""Native mix splicing with complementary fades and explicit background coverage."""
from pathlib import Path

from . import media
from .config import UserError


def replacement_tracks(native, backgrounds, intervals, vocal_spans, fade_seconds=.08, guard_seconds=.04):
    """Keep native audio elsewhere; transition only within non-word handles.

    vocal_spans must cover ALL native words being removed, not the replacement
    voice's duration. Their accuracy remains the caller's responsibility.
    Correlated backgrounds require complementary linear gains, not equal-power
    fades (which would amplify a shared bed). No background ducking is applied.
    """
    if not backgrounds:
        raise UserError('Native voice replacement needs a background stem; refusing to mute music/SFX.')
    if fade_seconds < 0 or guard_seconds < 0:
        raise UserError('Splice fade and guard must be nonnegative.')
    merged = []
    for a, b in sorted(intervals):
        if a < 0 or b <= a:
            raise UserError('Invalid native removal interval.')
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(b, merged[-1][1])
        else:
            merged.append([a, b])
    envelope = [(0.0, 1.0)]
    transitions = []
    for a, b in merged:
        words = [(x, y) for x, y in vocal_spans if x < b and y > a]
        if not words or min(x for x, _ in words) < a or max(y for _, y in words) > b:
            raise UserError('Removal window must contain the complete native words and verified handles.')
        first, last = min(x for x, _ in words), max(y for _, y in words)
        left = max(0, min(fade_seconds, first - guard_seconds - a))
        right = max(0, min(fade_seconds, b - last - guard_seconds))
        # Never manufacture a handle by fading through an original phoneme.
        if not left or not right:
            raise UserError('No safe non-word splice handles; inspect or extend removal bounds before mixing.')
        points = [(a, 1.0), (a + left, 0.0), (b - right, 0.0), (b, 1.0)]
        for t, g in points:
            if envelope[-1][0] == t:
                envelope[-1] = (t, g)
            else:
                envelope.append((t, g))
        transitions.append({'removal_window': [a, b], 'native_word_span': [first, last],
                            'fade_out': [a, a + left], 'fade_in': [b - right, b],
                            'word_guard_seconds': guard_seconds})
    inverse = [[t, 1 - g] for t, g in envelope]
    tracks = [{'path': str(native), 'gain_envelope': [list(p) for p in envelope]},
              *[{'path': str(p), 'gain_envelope': inverse} for p in backgrounds]]
    return tracks, transitions


def validate_coverage(tracks, intentional_silence=False):
    """Reject muted native regions without actual timed background assets.

    This inexpensive geometry check does not certify stem content/cleanliness.
    Inspect audio when a separator loses an instrument, event or protected voice.
    """
    if intentional_silence:
        return
    lengths = [media.probe(Path(t['path']))['duration'] for t in tracks]
    breaks = {0.0}
    muted = []
    for i, t in enumerate(tracks):
        offset = t.get('start', 0)
        breaks.update((offset, offset + lengths[i]))
        for field in ('mute_intervals', 'active_intervals'):
            for a, b in t.get(field, []):
                breaks.update((offset + a, offset + b))
        points = t.get('gain_envelope', [])
        breaks.update(offset + p[0] for p in points)
        spans = list(t.get('mute_intervals', []))
        spans += [(a, b) for (a, x), (b, y) in zip(points, points[1:]) if x == y == 0]
        muted += [(i, offset + a, min(offset + b, offset + lengths[i])) for a, b in spans]

    def active(t, length, when):
        p = when - t.get('start', 0)
        if not 0 <= p < length:
            return False
        if any(a <= p < b for a, b in t.get('mute_intervals', [])):
            return False
        if t.get('active_intervals') and not any(a <= p < b for a, b in t['active_intervals']):
            return False
        return media.envelope_gain(t.get('gain_envelope', []), p) > 0

    for index, a, b in muted:
        edges = sorted({a, b, *[v for v in breaks if a < v < b]})
        for left, right in zip(edges, edges[1:]):
            if right <= left:
                continue
            mid = (left + right) / 2
            if not any(active(t, lengths[i], mid) for i, t in enumerate(tracks) if i != index):
                raise UserError('Muted soundtrack region has no background coverage; supply aligned music/SFX before synthesis.')
