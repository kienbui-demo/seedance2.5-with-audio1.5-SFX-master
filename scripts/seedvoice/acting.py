"""Compile a script-authoritative acting brief for any spoken-video scene."""
import json
import math

from .config import UserError
from .quality import tokens


def validate(plan, script):
    if not isinstance(plan,dict):
        raise UserError("acting must be an object describing the scene and performance.")
    for key in ("context","intent","relationship","style","dialect"):
        if key in plan and (not isinstance(plan[key],str) or not plan[key].strip()):
            raise UserError(f"acting.{key} must be a nonempty string.")
    beats=plan.get("beats",[])
    if not isinstance(beats,list):
        raise UserError("acting.beats must be an ordered list.")
    for beat in beats:
        if not isinstance(beat,dict) or any(not isinstance(beat.get(k),str) or not beat[k].strip() for k in ("text","delivery")):
            raise UserError("Each acting beat needs text and delivery.")
        pause=beat.get("pause_after_seconds")
        if pause is not None and (isinstance(pause,bool) or not isinstance(pause,(float,int)) or not math.isfinite(pause) or not 0<=pause<=10):
            raise UserError("Acting beat pause_after_seconds must be a finite 0–10s guide.")
    if beats and tokens(" ".join(b["text"] for b in beats))!=tokens(script):
        raise UserError("Acting beats must cover the exact script once, in order, preserving Vietnamese accents.")


def prompt(segment):
    plan=segment.get("acting",{})
    validate(plan,segment["text"])
    directions=[]
    for key in ("context","intent","relationship","style","dialect"):
        if plan.get(key):directions.append(key+": "+plan[key])
    if segment.get("delivery"):directions.append("Additional direction: "+segment["delivery"])
    if plan.get("beats"):
        directions.append("Performance progression (these are parts of ONE continuous line, not separate readings): "+
                          json.dumps(plan["beats"],ensure_ascii=False))
    return (
        "Perform ONE continuous spoken Vietnamese line as the character in this scene. Speak directly to the listener "
        "with the described intent, rather than reading written prose. The exact script and its diacritics determine "
        "all words, vowels, consonants and Vietnamese lexical tones. Reference audio supplies speaker identity and "
        "vocal colour; do not transcribe it, copy pronunciation errors or automatically copy its pause lengths. "
        "Reference images supply scene/character context, not guaranteed speech timestamps. "
        "Use connected phrasing, natural breaths, changing emphasis and expressive sentence intonation that serve "
        "the intent. Let pitch, vocal intensity and vocal texture evolve smoothly with the scene's emotional arc, "
        "visible expressions, physical effort and relationship between speakers. Use only as much variation as the "
        "scene calls for; do not impose a repeated up/down contour or exaggerated emotion on every phrase. "
        "Link words fluidly, place emphasis on meaningful ideas, and keep transitions between beats and breaths natural. "
        "Preserve correct lexical tones while shaping sentence intonation. Keep the same character "
        "through every beat, without restarting the voice or flattening delivery to meet a stopwatch. "
        + " ".join(directions) + " "
        "Return only this clean isolated voice, no music, SFX, explanation or extra words. Exact script: "+
        json.dumps(segment["text"],ensure_ascii=False))


def review_criteria(video_context=True):
    """Perceptual checks, never inferred from transcription or acoustic proxies."""
    criteria={"speech_naturalness":
        "Words flow smoothly; breaths, emphasis, pitch and vocal texture are natural for the requested style. "
        "No mechanical reading, abrupt beat restarts, strained tempo or processing artifacts.",
        "speaker_voice_continuity":
        "The voice portrays the intended character or approved speaker reference and remains consistent across turns. "
        "Check actual vocal colour and texture; a speaker label or requested gender alone is insufficient."}
    if video_context:
        criteria["scene_emotion_match"]=(
            "The actual voice performance fits the video's expressions, actions, physical effort, relationship and "
            "emotional progression. Intensity and pitch variation are appropriate, including restraint in quiet scenes.")
    else:
        criteria["performance_intent_match"]=(
            "The voice fits the intended context, listener, emotional arc and requested narration/dialogue style. "
            "Matching the actual video must be assessed later, after video generation.")
    return criteria
