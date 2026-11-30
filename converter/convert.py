"""Convert one book from the library queue into an audiobook."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import time

from extract import extract
from store import dump_compact
from synth import SAMPLE_RATE, VOICES, AacWriter, PcmWriter, align_words, copy_prefix, encode_pcm

PART_SIZE = 25 * 1024 * 1024  # GitHub blobs must stay under 100 MB; smaller parts upload more reliably
CONVERTER_VERSION = 2  # bump when the recording changes, so old checkpoints aren't reused
GROUP_MAX_CHARS = 420  # sentences read together in one go
GROUP_MAX_SENTENCES = 6
PROGRESS_EVERY = 30  # seconds between progress updates written to the library

# Silence between pieces of text, in seconds.
GAP_SENTENCE = 0.12
GAP_PARAGRAPH = 0.45
GAP_HEADING = 0.8
GAP_CHAPTER = 1.2

CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache")


class Cancelled(Exception):
    pass


def convert_book(store, engine, book_id: str, report, cancelled=lambda: False) -> None:
    """report(progress 0..1, message) is called often; it's shown on the PC and synced to the phone.

    Long books are recorded in a resumable way: finished audio and timings are
    checkpointed in converter/cache/, so if anything stops the conversion (an
    error, closing the window, the PC sleeping) the next attempt carries on
    from where it got to. If only the upload fails, the next attempt just
    uploads again.
    """
    meta = store.get_book(book_id)
    kind = meta.get("format", "pdf")
    last_sync = [0.0]

    def status(progress, message, force=False):
        report(progress, message)
        if force or time.time() - last_sync[0] > PROGRESS_EVERY:
            last_sync[0] = time.time()

            def change(b):
                b["status"] = "converting"
                b["progress"] = round(progress, 3)
                b["message"] = message

            try:
                store.update_book(book_id, change, f"Converting {meta.get('title', book_id)}")
            except Exception:
                pass  # progress sync is best-effort

    status(0, "Reading the book", force=True)
    source = store.read(f"books/{book_id}/source.{kind}")
    if source is None:
        raise RuntimeError("The uploaded book file is missing from the library.")

    revoice = meta.get("revoice") or None
    voice = (revoice or {}).get("voice") or meta.get("voice") or "af_heart"
    if voice not in VOICES:
        voice = "af_heart"
    key = hashlib.sha1(source + json.dumps([voice, revoice, CONVERTER_VERSION]).encode()).hexdigest()

    os.makedirs(CACHE_DIR, exist_ok=True)
    base = os.path.join(CACHE_DIR, book_id)
    cached_audio = base + ".m4a"
    result_path = base + ".result.json"

    result = _read_json_file(result_path)
    if not (result and result.get("key") == key and os.path.exists(cached_audio)):
        result = _record(store, engine, meta, book_id, kind, source, voice, revoice, key, base, status, report, cancelled)
    else:
        status(0.93, "Audio already recorded, uploading it", force=True)

    status(0.93, "Uploading audio to your library", force=True)
    with open(cached_audio, "rb") as f:
        data = f.read()
    parts = [data[i : i + PART_SIZE] for i in range(0, len(data), PART_SIZE)]
    stored = store.put_audio(book_id, parts)

    files = {f"books/{book_id}/manifest.json": dump_compact(result["manifest"])}
    if result.get("cover"):
        files[f"books/{book_id}/cover.jpg"] = base64.b64decode(result["cover"])
    store.commit(files, f"Manifest for {meta.get('title', book_id)}")

    def finish(b):
        b["status"] = "ready"
        b["progress"] = 1
        b["message"] = result.get("skipped") or ""
        b["voice"] = voice
        b.pop("revoice", None)
        if not b.get("title") and result.get("title"):
            b["title"] = result["title"]
        if not b.get("author") and result.get("author"):
            b["author"] = result["author"]
        b["pages"] = len(result["manifest"]["pages"])
        b["hasCover"] = bool(result.get("cover"))
        b["audio"] = {
            "parts": stored,
            "size": len(data),
            "duration": result["manifest"]["duration"],
            "mime": "audio/mp4",
            "version": int((b.get("audio") or {}).get("version", 0)) + 1,
        }

    store.update_book(book_id, finish, f"Finished {meta.get('title', book_id)}")
    for leftover in (result_path, base + ".pcm", base + ".ckpt.json"):
        if os.path.exists(leftover):
            os.remove(leftover)
    report(1, "Done")


def _record(store, engine, meta, book_id, kind, source, voice, revoice, key, base, status, report, cancelled):
    """Turn the book into audio (resuming a checkpoint if there is one). Returns the result record."""
    cached_audio = base + ".m4a"
    pcm_path = base + ".pcm"
    ckpt_path = base + ".ckpt.json"

    book, segs = extract(source, kind, lambda i, n: report(0.05 * i / n, f"Reading page {i} of {n}"))
    if not segs:
        raise RuntimeError("No readable text was found in this book.")
    if book.ocr_pages:
        report(0.05, f"Recognised text on {book.ocr_pages} scanned page(s)")

    ckpt = _read_json_file(ckpt_path)
    resume = bool(ckpt and ckpt.get("key") == key and os.path.exists(pcm_path)
                  and os.path.getsize(pcm_path) >= ckpt["samples"] * 2)
    if resume:
        writer = PcmWriter(pcm_path, keep_samples=ckpt["samples"])
        out_segs, next_seg = ckpt["segs"], ckpt["next"]
        status(0.06, "Carrying on from where it stopped", force=True)
    else:
        writer = PcmWriter(pcm_path)
        out_segs, next_seg = [], 0
        # Re-voicing keeps the audio before the chosen point and only redoes the rest.
        if revoice and meta.get("audio"):
            old_manifest = _load_json(store.read(f"books/{book_id}/manifest.json"))
            if old_manifest and len(old_manifest["segs"]) == len(segs):
                frm = float(revoice.get("from") or 0)
                start = max(0, next((i for i, s in enumerate(old_manifest["segs"]) if s["b"] > frm), len(segs) - 1))
                old_audio = _local_audio(store, meta, cached_audio) if start else None
                if old_audio:
                    status(0.06, "Keeping the audio before your re-voice point")
                    copy_prefix(old_audio, writer, old_manifest["segs"][start]["a"])
                    out_segs, next_seg = old_manifest["segs"][:start], start

    def checkpoint():
        writer.flush()
        _write_json_file(ckpt_path, {"key": key, "samples": writer.samples, "next": len(out_segs), "segs": out_segs})

    skipped = 0
    try:
        total_chars = sum(len(s.text) for s in segs[next_seg:]) or 1
        done_chars = 0
        started = time.time()
        last_ckpt = time.time()
        for group in _groups(segs, next_seg):
            if cancelled():
                raise Cancelled()
            first = segs[group[0]]
            if group[0] > 0:
                prev = segs[group[0] - 1]
                writer.silence(
                    GAP_CHAPTER if first.chapter
                    else GAP_HEADING if first.heading or prev.heading
                    else GAP_PARAGRAPH if first.para_start
                    else GAP_SENTENCE
                )
            recorded = _speak_group(engine, writer, segs, group, voice)
            if recorded is None:  # the voice couldn't read any of it (e.g. only symbols)
                skipped += len(group)
                start = writer.seconds
                writer.silence(0.3)
                recorded = [_seg_json(segs[k], start, writer.seconds, []) for k in group]
            out_segs.extend(recorded)

            done_chars += sum(len(segs[k].text) for k in group)
            frac = min(1.0, done_chars / total_chars)
            eta = (time.time() - started) / frac * (1 - frac) if frac > 0.02 else None
            p = segs[group[-1]].page
            msg = f"Page {book.pages[p]['label'] if p < len(book.pages) else p + 1}"
            if eta is not None:
                msg += f" · about {_fmt_eta(eta)} left"
            status(0.06 + 0.82 * frac, msg)
            if time.time() - last_ckpt > 20:
                checkpoint()
                last_ckpt = time.time()
        checkpoint()
    except BaseException:
        checkpoint()  # stopped or failed: keep everything recorded so far for next time
        raise
    finally:
        writer.close()

    status(0.89, "Making the audio file", force=True)
    tmp = cached_audio + ".part"
    encode_pcm(pcm_path, tmp)
    os.replace(tmp, cached_audio)

    result = {
        "key": key,
        "title": book.title,
        "author": book.author,
        "cover": base64.b64encode(book.cover_jpeg).decode() if book.cover_jpeg else None,
        "skipped": f"{skipped} line(s) couldn't be read aloud and were skipped." if skipped else "",
        "manifest": {
            "v": 1,
            "kind": kind,
            "duration": round(writer.samples / SAMPLE_RATE, 3),
            "pages": book.pages,
            "chapters": _chapters(book, segs),
            "segs": out_segs,
        },
    }
    _write_json_file(base + ".result.json", result)
    return result


def _groups(segs, start):
    """Consecutive sentences of one paragraph, read in a single go (much faster on
    the GPU than one sentence at a time, and the voice flows more naturally)."""
    i, n = start, len(segs)
    while i < n:
        group, length = [i], len(segs[i].text)
        if not segs[i].heading:
            j = i + 1
            while (j < n and len(group) < GROUP_MAX_SENTENCES and length + len(segs[j].text) < GROUP_MAX_CHARS
                   and not (segs[j].para_start or segs[j].heading or segs[j].chapter)):
                group.append(j)
                length += len(segs[j].text) + 1
                j += 1
        yield group
        i = group[-1] + 1


def _speak_group(engine, writer, segs, group, voice):
    """Record a group of sentences and work out where each one starts and ends.
    Falls back to one sentence at a time if the group can't be read; returns
    None if none of it can be read."""
    texts = [segs[k].text for k in group]
    joined = " ".join(texts)
    offsets, word_offs, base = [], [], 0
    for k, text in zip(group, texts):
        offsets.append(base)
        word_offs += [(cs + base, ce + base) for cs, ce in segs[k].words]
        base += len(text) + 1
    try:
        audio, tokens = engine.speak(joined, voice)
    except Exception:
        if len(group) == 1:
            return None
        out = []
        for k in group:
            one = _speak_group(engine, writer, segs, [k], voice)
            if one is None:
                start = writer.seconds
                writer.silence(0.3)
                one = [_seg_json(segs[k], start, writer.seconds, [])]
            out += one
        return out
    if not len(audio):
        return None
    start = writer.seconds
    writer.write(audio)
    end = writer.seconds
    words = align_words(joined, word_offs, tokens, start, end) if word_offs else []

    out, w = [], 0
    for idx, k in enumerate(group):
        count = len(segs[k].words)
        mine = words[w : w + count]
        w += count
        local = [[cs - offsets[idx], ce - offsets[idx], t0, t1] for cs, ce, t0, t1 in mine]
        a = start if idx == 0 else max(out[-1]["a"], (mine[0][2] if mine else out[-1]["b"]) - 0.04)
        if out:
            out[-1]["b"] = round(a, 3)  # each sentence runs until the next one starts
        out.append(_seg_json(segs[k], a, end, local))
    return out


def _seg_json(seg, start, end, words):
    out = {"a": round(start, 3), "b": round(end, 3), "p": seg.page, "x": seg.text, "w": words}
    if seg.rects:
        out["r"] = [[r[0]] + [round(v, 4) for v in r[1:]] for r in seg.rects]
    if seg.para_start:
        out["ps"] = 1
    if seg.heading:
        out["h"] = 1
    return out


def _chapters(book, segs):
    chapters = []
    if book.toc:
        for title, page in book.toc:
            idx = next((i for i, s in enumerate(segs) if s.page >= page), None)
            if idx is not None and (not chapters or chapters[-1]["seg"] != idx):
                chapters.append({"title": title, "seg": idx})
    else:
        for i, s in enumerate(segs):
            if s.chapter:
                chapters.append({"title": s.chapter, "seg": i})
    return chapters


def _local_audio(store, meta, cached_audio):
    """Path to this book's current audio, downloading it if this PC doesn't have it."""
    audio = meta.get("audio") or {}
    if os.path.exists(cached_audio) and os.path.getsize(cached_audio) == audio.get("size"):
        return cached_audio
    try:
        data = b"".join(store.read_blob(p["sha"]) for p in audio.get("parts", []))
    except Exception:
        return None
    if not data:
        return None
    with open(cached_audio, "wb") as f:
        f.write(data)
    return cached_audio


def _load_json(data):
    return json.loads(data) if data else None


def _read_json_file(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _write_json_file(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, separators=(",", ":"))
    os.replace(tmp, path)


def _fmt_eta(seconds: float) -> str:
    if seconds < 60:
        return "under a minute"
    minutes = round(seconds / 60)
    return f"{minutes} min" if minutes < 90 else f"{minutes / 60:.1f} h"


def make_voice_samples(store, engine, report=lambda p, m: None) -> None:
    """Short clips of every voice so the app can preview them instantly."""
    import tempfile

    files = {}
    for n, (voice, name) in enumerate(VOICES.items()):
        report(n / len(VOICES), f"Recording a sample of {name}")
        text = (
            f"Hi, I'm {name}. The evening was quiet, and the old house seemed to listen "
            "as the story began."
        )
        audio, _ = engine.speak(text, voice)
        fd, path = tempfile.mkstemp(suffix=".m4a")
        os.close(fd)
        w = AacWriter(path, bitrate=64000)
        w.silence(0.1)
        w.write(audio)
        w.close()
        with open(path, "rb") as f:
            files[f"voices/{voice}.m4a"] = f.read()
        os.remove(path)
    store.commit(files, "Voice samples")
    report(1, "Voice samples ready")


__all__ = ["convert_book", "make_voice_samples", "Cancelled", "SAMPLE_RATE"]
