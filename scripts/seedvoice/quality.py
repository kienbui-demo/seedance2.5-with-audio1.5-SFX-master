"""Blind model transcription plus literal checks; never pronunciation certification."""
import json
import re
import unicodedata

from .config import UserError

TRANSCRIBE_PROMPT = (
    'Transcribe only the actually audible spoken words in this single audio, verbatim in their original language. '
    'Do not infer missing words, paraphrase, translate, correct diction or change Vietnamese particles/tones. '
    'Return ONLY JSON with a string field "transcript". Do not include timestamps or a quality rating.')


def tokens(text):
    # Python's \w drops combining marks, including Thai tone/vowel signs.
    # Keep them in the literal transcript comparison so a tonal spelling
    # difference cannot be reported as an exact match.
    result=[];word=[]
    for char in unicodedata.normalize("NFC", text).casefold():
        if unicodedata.category(char)[0] in ('L','M','N') or char in ('_', '\u200c', '\u200d') and word:
            word.append(char)
        elif word:
            result.append(''.join(word));word=[]
    if word:result.append(''.join(word))
    return result


def transcript(response):
    try:
        content = response["choices"][0]["message"]["content"]
        content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content.strip())
        result = json.loads(content)
        if not isinstance(result, dict) or not isinstance(result.get("transcript"), str):
            raise ValueError
        return result["transcript"]
    except (KeyError, IndexError, AttributeError, ValueError, TypeError):
        raise UserError("Transcription returned an invalid structure; keep its response for review instead of silently passing it.") from None


def compare(expected, observed, aliases=()):
    exact = tokens(expected) == tokens(observed)
    alias = not exact and any(tokens(x) == tokens(observed) for x in aliases)
    return {"expected_text": expected, "observed_transcript": observed,
            "literal_match": exact, "explicit_transcript_alias_match": alias,
            "text_gate_passed": exact or alias,
            "pronunciation_certified": False,
            "note": "Matching model transcript is supporting evidence only. Aliases do not certify phonetics."}
