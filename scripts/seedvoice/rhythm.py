"""Conservative, data-driven transfer of major pauses between isolated voices.

Only modifies confirmed near-silent samples. It is a timing diagnostic/repair,
not word/phoneme alignment, and returns uncertainty when semantics are unclear.
"""
from array import array
import math
import statistics
import sys
import wave

from .config import UserError
from . import media, performance


def spans(path):
    duration=media.probe(path)["duration"]
    return {level:[span for span in performance.voiced_regions(path,0,duration,threshold=level,gap=0)
                   if span[1]-span[0]>=.06]
            for level in (-38,-44,-50)}


def pcm(path):
    with wave.open(str(path),"rb") as reader:
        if reader.getsampwidth()!=2 or reader.getcomptype()!="NONE":
            raise UserError("Rhythm repair needs uncompressed PCM16 WAV.")
        return reader.getparams(),reader.readframes(reader.getnframes())


def quiet_edit(path,target,start,end,insert_seconds=0):
    """Replace one confirmed silent interval while preserving all other samples."""
    params,raw=pcm(path)
    rate=params.framerate;frame_bytes=params.nchannels*2
    left,right=round(start*rate),round(end*rate)
    if not 0<=left<right<=len(raw)//frame_bytes or insert_seconds<0 or not math.isfinite(insert_seconds):
        raise UserError("Invalid silent interval edit.")
    removed=raw[left*frame_bytes:right*frame_bytes]
    values=array("h",removed)
    if sys.byteorder!="little":values.byteswap()
    peak=max(abs(x) for x in values)/32768
    rms=math.sqrt(sum(x*x for x in values)/len(values))/32768
    if peak>10**(-45/20) or rms>10**(-55/20):
        raise UserError("Requested pause edit crosses audible samples; no rhythm repair was exported.")
    silence=b"\x00"*(round(insert_seconds*rate)*frame_bytes)
    with wave.open(str(target),"wb") as writer:
        writer.setparams(params)
        writer.writeframes(raw[:left*frame_bytes]+silence+raw[right*frame_bytes:])
    return {"removed_seconds":(right-left)/rate,"inserted_seconds":round(insert_seconds*rate)/rate,
            "edited_peak_db":20*math.log10(max(peak,1e-9)),"edited_rms_db":20*math.log10(max(rms,1e-9)),
            "voiced_samples_changed":False}


def align_pauses(generated,reference,target,clause_count):
    """Match leading inter-clause onsets using stable VAD gaps and prefix duration.

    Extra source gaps or unsupported cuts remain explicit uncertainty. Speaker
    isolation and script-to-clause mapping must be verified by the caller.
    """
    if type(clause_count) is not int or clause_count<1:
        raise UserError("clause_count must be a positive integer from the script's delivery beats.")
    src,gen=spans(reference),spans(generated)
    evidence={"reference_spans":src,"generated_spans":gen,"method":"multi-threshold pause alignment; not phoneme alignment",
              "source_sha256":media.file_hash(generated),"reference_sha256":media.file_hash(reference),"changes":[]}
    if clause_count==1:
        evidence.update(status="no_inter_clause_pause",output=None)
        return evidence
    if any(len(x)<clause_count for x in list(src.values())+list(gen.values())):
        evidence.update(status="needs_alignment_review",reason="Not enough stable audible groups for the supplied beats.",output=None)
        return evidence
    # A prefix must agree before shifting the following phrase. Otherwise VAD
    # cannot tell whether a gap represents the intended clause boundary.
    edits=[];offset=0
    for i in range(clause_count-1):
        src_duration=[v[i][1]-v[i][0] for v in src.values()]
        gen_duration=[v[i][1]-v[i][0] for v in gen.values()]
        if abs(statistics.median(src_duration)-statistics.median(gen_duration))>.12:
            evidence.update(status="needs_alignment_review",reason="Pre-pause voiced duration differs; a gap may not correspond to the same clause.",output=None)
            return evidence
        shifts=[src[level][i+1][0]-gen[level][i+1][0]-offset for level in src]
        if max(shifts)-min(shifts)>.08:
            evidence.update(status="needs_alignment_review",reason="Phrase onset is unstable across thresholds.",output=None)
            return evidence
        shift=statistics.median(shifts)
        if abs(shift)<.04:continue
        # Intersection of all detected gaps, with 30ms margins, avoids editing
        # weak onset/offset phonemes. Quiet PCM checks add an independent guard.
        left=max(v[i][1] for v in gen.values())+.03
        right=min(v[i+1][0] for v in gen.values())-.03
        if right<=left:
            evidence.update(status="needs_alignment_review",reason="No common confirmed silence interval.",output=None)
            return evidence
        if shift<0 and -shift>right-left:
            evidence.update(status="needs_alignment_review",reason="Cannot remove enough confirmed silence without cutting speech.",output=None)
            return evidence
        edits.append((left,right,shift))
        evidence["changes"].append({"beat":i+2,"onset_shift_seconds":shift,
            "before_onset":statistics.median(v[i+1][0] for v in gen.values()),
            "target_onset":statistics.median(v[i+1][0] for v in src.values())})
        offset+=shift
    if not edits:
        evidence.update(status="already_aligned",output=None)
        return evidence
    # Apply backwards so earlier edits do not invalidate later coordinates.
    current=generated
    temporaries=[]
    try:
        for n,(left,right,shift) in enumerate(reversed(edits)):
            next_path=target if n==len(edits)-1 else target.with_name(target.stem+f"-edit-{n}.wav")
            if shift<0:
                middle=(left+right)/2
                info=quiet_edit(current,next_path,middle+shift/2,middle-shift/2)
            else:
                middle=(left+right)/2
                info=quiet_edit(current,next_path,middle-.005,middle+.005,insert_seconds=.01+shift)
            evidence["changes"][len(edits)-1-n].update(info)
            if next_path!=target:temporaries.append(next_path)
            current=next_path
    except UserError as exc:
        target.unlink(missing_ok=True)
        evidence.update(status="needs_alignment_review",reason=str(exc),output=None)
        return evidence
    finally:
        for path in temporaries:path.unlink(missing_ok=True)
    evidence.update(status="pause_onsets_aligned",output=str(target),output_sha256=media.file_hash(target),
        extra_source_groups=max(len(v) for v in src.values())-clause_count,
        complete_lip_alignment_certified=False)
    return evidence
