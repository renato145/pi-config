#!/usr/bin/env python3
"""Fetch YouTube transcripts as markdown notes, for single videos, playlists or channels.

Each note holds the video title, description and the cleaned transcript. Thin,
rate-limit-aware wrapper around `yt-dlp --write-subs/--write-auto-subs`.
"""

import argparse
import glob
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time

DEFAULT_LANGS = ["en", "es"]
REGION_VARIANTS = {"en": ["en-US", "en-GB"], "es": ["es-419", "es-ES", "es-MX"]}
SUBTITLE_EXTS = ("json3", "vtt", "srt")
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
CHANNEL_HINTS = ("/@", "/channel/", "/c/", "/user/")
PARAGRAPH_CHARS = 800
PARAGRAPH_HARD_LIMIT = 1600

NO_SUBS_HINTS = ("there are no subtitles", "no subtitles for the requested languages")
RETRY_HINTS = ("http error", "429", "too many requests", "timed out", "connection reset", "unable to download")
FATAL_HINTS = (
    "video unavailable",
    "this video is unavailable",
    "private video",
    "members-only",
    "sign in to confirm",
    "account has been terminated",
)


class FetchError(Exception):
    pass


def ytdlp_path():
    path = shutil.which("yt-dlp")
    if not path:
        sys.exit("error: yt-dlp not found in PATH")
    return path


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def normalize_target(target):
    if target.startswith(("http://", "https://")):
        return target
    if target.startswith("@"):
        return f"https://www.youtube.com/{target}"
    if VIDEO_ID_RE.match(target):
        return f"https://www.youtube.com/watch?v={target}"
    if target.startswith(("ytsearch", "ytuser", "ytchannel")):
        return target
    return f"ytsearch10:{target}"


def is_collection(url):
    if "playlist" in url or any(hint in url for hint in CHANNEL_HINTS):
        return True
    return url.startswith(("ytsearch", "ytuser", "ytchannel"))


def video_url(target, known_id=None):
    if known_id:
        return f"https://www.youtube.com/watch?v={known_id}"
    if VIDEO_ID_RE.match(target):
        return f"https://www.youtube.com/watch?v={target}"
    return target


def enumerate_entries(target, limit, cookies):
    cmd = [ytdlp_path(), "-J", "--flat-playlist", "--no-warnings"]
    if limit:
        cmd += ["--playlist-end", str(limit)]
    if cookies:
        cmd += ["--cookies", cookies]
    cmd.append(target)
    proc = run(cmd)
    if proc.returncode != 0:
        message = (proc.stderr or proc.stdout).strip().splitlines()
        raise FetchError(message[-1] if message else f"yt-dlp exited {proc.returncode}")
    data = json.loads(proc.stdout)
    if data.get("_type") == "playlist":
        entries = data.get("entries") or []
    else:
        entries = [data]
    return [
        {
            "id": entry.get("id"),
            "title": " ".join(str(entry.get("title") or "").split()),
            "duration": entry.get("duration"),
        }
        for entry in entries
        if entry and entry.get("id")
    ]


def requested_codes(langs):
    codes = []
    for lang in langs:
        for code in [lang, f"{lang}-orig", *REGION_VARIANTS.get(lang, [])]:
            if code not in codes:
                codes.append(code)
    return codes


def dedupe(pieces):
    """Collapse the rolling-window repetition of YouTube auto captions."""
    out, previous = [], ""
    for timestamp, raw in pieces:
        text = raw.replace("\r", " ")
        if not text.strip():
            continue
        if text.startswith(previous):
            fresh = text[len(previous) :]
        else:
            common = 0
            for left, right in zip(text, previous):
                if left != right:
                    break
                common += 1
            fresh = text[common:]
        previous = text
        if fresh.strip():
            out.append((timestamp, fresh))
    return out


def json3_pieces(raw):
    data = json.loads(raw)
    pieces = []
    for event in data.get("events", []):
        segments = event.get("segs")
        if not segments or event.get("aAppend"):
            continue
        text = "".join(segment.get("utf8", "") for segment in segments)
        pieces.append((event.get("tStartMs", 0), text))
    return pieces


def cue_pieces(raw):
    """Parse vtt/srt cues into (milliseconds, text) pairs.

    Auto captions repeat the previous line above the growing current line, so only the
    part of the cue that extends what was already emitted is kept.
    """
    cues, timestamp, lines = [], 0, []
    in_cue = False

    def flush():
        if lines:
            cues.append((timestamp, list(lines)))

    for line in raw.splitlines():
        stripped = line.strip()
        if "-->" in stripped:
            flush()
            lines = []
            in_cue = True
            match = re.match(r"(?:(\d+):)?(\d+):(\d+)[.,](\d+)", stripped)
            if match:
                hours, minutes, seconds, millis = match.groups()
                timestamp = (
                    int(hours or 0) * 3600000
                    + int(minutes) * 60000
                    + int(seconds) * 1000
                    + int(millis)
                )
            continue
        if not stripped:
            in_cue = False
            continue
        if stripped.upper().startswith(("WEBVTT", "NOTE", "KIND:", "LANGUAGE:")):
            continue
        if stripped.isdigit() and not in_cue:
            continue
        lines.append(re.sub(r"<[^>]+>", "", stripped))
    flush()

    pieces, previous = [], ""
    for start, cue_lines in cues:
        joined = "\n".join(cue_lines)
        fresh = joined[len(previous) :].lstrip("\n") if previous and joined.startswith(previous) else joined
        non_empty = [line for line in cue_lines if line.strip()]
        if non_empty:
            previous = non_empty[-1]
        fresh = " ".join(fresh.split())
        if fresh:
            pieces.append((start, fresh))
    return pieces


def read_pieces(path):
    with open(path, encoding="utf-8", errors="replace") as handle:
        raw = handle.read()
    if path.endswith(".json3"):
        return dedupe(json3_pieces(raw))
    return cue_pieces(raw)


def paragraphs(pieces):
    """Group caption fragments into readable paragraphs with their start time."""
    blocks, buffer, start, size = [], [], None, 0
    for timestamp, text in pieces:
        if start is None:
            start = timestamp
        buffer.append(text)
        size += len(text) + 1
        joined = " ".join(" ".join(buffer).split())
        if size >= PARAGRAPH_CHARS and re.search(r"[.!?…][\"')\]]?$", joined):
            blocks.append((start, joined))
            buffer, start, size = [], None, 0
        elif size >= PARAGRAPH_HARD_LIMIT:
            blocks.append((start, joined))
            buffer, start, size = [], None, 0
    if buffer:
        blocks.append((start or 0, " ".join(" ".join(buffer).split())))
    return blocks


def render(pieces, timestamps):
    text = []
    for start, block in paragraphs(pieces):
        if not block:
            continue
        prefix = f"[{start // 3600000:02d}:{(start // 60000) % 60:02d}:{(start // 1000) % 60:02d}] " if timestamps else ""
        text.append(prefix + block)
    return "\n\n".join(text) + "\n"


def render_note(title, description, body):
    title = " ".join((title or "").split()) or "Untitled"
    description = (description or "").replace("\r\n", "\n")
    description = "\n".join(line.rstrip() for line in description.splitlines()).strip()
    description = re.sub(r"\n{3,}", "\n\n", description)
    lines = [
        f"# {title}",
        "",
        "## Description",
        "",
        description or "_No description._",
        "",
        "## Transcription",
        "",
        body.strip(),
    ]
    return "\n".join(lines) + "\n"


def pick_file(out_dir, video_id, langs, video_lang):
    candidates = []
    for suffix in SUBTITLE_EXTS:
        candidates.extend(glob.glob(os.path.join(out_dir, f"{video_id}.*.{suffix}")))
    if not candidates:
        return None, None

    order = []
    if video_lang and video_lang in langs:
        order.append(video_lang)
    order.extend(lang for lang in langs if lang not in order)

    def rank(path):
        code = os.path.basename(path)[len(video_id) + 1 :].rsplit(".", 1)[0]
        base = code[: -len("-orig")] if code.endswith("-orig") else code
        base = base.split("-")[0]
        try:
            position = order.index(base)
        except ValueError:
            position = len(order)
        return (position, 0 if code.endswith("-orig") else 1, code)

    best = sorted(candidates, key=rank)[0]
    code = os.path.basename(best)[len(video_id) + 1 :].rsplit(".", 1)[0]
    return best, code


def fetch_transcript(url, out_dir, langs, cookies, retries, retry_delay, keep, force, timestamps, title_hint=""):
    codes = ",".join(requested_codes(langs))
    last_error = ""
    for attempt in range(retries + 1):
        cmd = [
            ytdlp_path(),
            "--no-progress",
            "--no-warnings",
            "--ignore-errors",
            "--no-simulate",
            "--skip-download",
            "--write-subs",
            "--write-auto-subs",
            "--sub-langs",
            codes,
            "--sub-format",
            "json3",
            "--print",
            "id:%(id)s",
            "--print",
            "language:%(language)j",
            "--print",
            "title:%(title)j",
            "--print",
            "description:%(description)j",
            "-o",
            os.path.join(out_dir, "%(id)s.%(ext)s"),
            url,
        ]
        if cookies:
            cmd += ["--cookies", cookies]
        proc = run(cmd)
        stderr = proc.stderr or ""
        if stderr.strip():
            print(stderr.strip(), file=sys.stderr)

        meta = {}
        for line in proc.stdout.splitlines():
            key, _, raw = line.partition(":")
            if key not in ("id", "language", "title", "description") or not raw:
                continue
            try:
                meta[key] = json.loads(raw)
            except json.JSONDecodeError:
                meta[key] = None if raw.strip() in ("NA", "None") else raw.strip()

        video_id, video_lang = meta.get("id"), meta.get("language")

        if not video_id:
            last_error = "could not resolve video id"
        else:
            path, code = pick_file(out_dir, video_id, langs, video_lang)
            if path:
                pieces = read_pieces(path)
                body = render(pieces, timestamps)
                if len(body.strip()) < 20:
                    last_error = "empty transcript"
                else:
                    note = render_note(meta.get("title") or title_hint or video_id, meta.get("description"), body)
                    target = os.path.join(out_dir, f"{video_id}.md")
                    if force or not os.path.exists(target):
                        with open(target, "w", encoding="utf-8") as handle:
                            handle.write(note)
                    if not keep:
                        for leftover in glob.glob(os.path.join(out_dir, f"{video_id}.*")):
                            if leftover.endswith(SUBTITLE_EXTS):
                                os.unlink(leftover)
                    return {"status": "ok", "id": video_id, "lang": code, "chars": len(body.strip())}
            else:
                lowered = stderr.lower()
                if any(hint in lowered for hint in NO_SUBS_HINTS):
                    return {"status": "missing", "id": video_id, "lang": None, "chars": 0}
                if any(hint in lowered for hint in RETRY_HINTS):
                    last_error = "subtitle download failed"
                else:
                    # no error and no file: the requested languages do not exist for this video
                    return {"status": "missing", "id": video_id, "lang": None, "chars": 0}

        lowered = stderr.lower()
        if any(hint in lowered for hint in FATAL_HINTS):
            return {"status": "failed", "id": video_id or url, "error": last_error}

        if attempt < retries:
            pause = min(90, retry_delay * (2**attempt)) * (0.75 + random.random() / 2)
            print(
                f"retry\t{video_id or url}\t{last_error}\twaiting {pause:.0f}s",
                file=sys.stderr,
            )
            time.sleep(pause)

    return {"status": "failed", "id": url, "error": last_error}


def parse_stdin():
    entries = []
    for line in sys.stdin:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        video_id, _, title = line.partition("\t")
        entries.append({"id": video_id.strip(), "title": title.strip(), "duration": None})
    return entries


def main():
    parser = argparse.ArgumentParser(
        description="Fetch YouTube transcripts as markdown notes, for videos, playlists or channels.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="targets: video/playlist/channel URL, video id, ytsearchN:query, or '-' for stdin\n"
        "(one id or id<TAB>title per line).",
    )
    parser.add_argument("targets", nargs="+")
    parser.add_argument("--lang", default="", help="subtitle languages in preference order, e.g. en,es")
    parser.add_argument("--out", default="transcripts", help="output directory (default: transcripts)")
    parser.add_argument("--list", action="store_true", help="only list id/title/duration and exit")
    parser.add_argument("--limit", type=int, help="max videos per collection target")
    parser.add_argument("--delay", type=float, default=2.0, help="seconds between videos (default: 2)")
    parser.add_argument("--retries", type=int, default=4, help="extra attempts per video (default: 4)")
    parser.add_argument("--retry-delay", type=float, default=5.0, help="backoff base in seconds (default: 5)")
    parser.add_argument(
        "--timestamps",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="prefix transcription paragraphs with [HH:MM:SS]; disable with --no-timestamps",
    )
    parser.add_argument("--cookies", help="cookies.txt for age-restricted or members-only videos")
    parser.add_argument("--keep-json3", action="store_true", help="keep raw subtitle files")
    parser.add_argument("--force", action="store_true", help="re-fetch transcripts that already exist")
    args = parser.parse_args()

    langs = [lang.strip() for lang in args.lang.split(",") if lang.strip()] or DEFAULT_LANGS
    os.makedirs(args.out, exist_ok=True)

    jobs = []
    for target in args.targets:
        if target == "-":
            jobs.extend(parse_stdin())
            continue
        url = normalize_target(target)
        if args.list or is_collection(url):
            try:
                jobs.extend(enumerate_entries(url, args.limit, args.cookies))
            except (FetchError, json.JSONDecodeError) as error:
                print(f"error: {target}: {error}", file=sys.stderr)
        else:
            known_id = target if VIDEO_ID_RE.match(target) else None
            jobs.append({"id": known_id, "title": "", "duration": None, "url": video_url(target, known_id)})

    for job in jobs:
        job.setdefault("url", video_url(job["id"]) if job.get("id") else None)

    if args.list:
        for job in jobs:
            duration = "" if job.get("duration") is None else int(job["duration"])
            print(f"{job['id']}\t{job['title']}\t{duration}")
        return

    counts = {"ok": 0, "missing": 0, "failed": 0, "skipped": 0}
    fetched_any = False
    for job in jobs:
        video_id, url = job.get("id"), job["url"]
        if not url:
            continue
        existing = video_id and os.path.join(args.out, f"{video_id}.md")
        if existing and os.path.exists(existing) and not args.force:
            counts["skipped"] += 1
            print(f"skip\t{video_id}\t{job['title']}")
            continue
        if fetched_any:
            time.sleep(args.delay * (0.8 + random.random() * 0.4))
        fetched_any = True

        result = fetch_transcript(
            url,
            args.out,
            langs,
            args.cookies,
            args.retries,
            args.retry_delay,
            args.keep_json3,
            args.force,
            args.timestamps,
            job.get("title", ""),
        )
        counts[result["status"]] += 1
        if result["status"] == "ok":
            print(f"ok\t{result['id']}\t{result['lang']}\t{result['chars']}\t{job['title']}")
        elif result["status"] == "missing":
            print(f"missing\t{result['id']}\t{job['title']}")
        else:
            print(f"failed\t{result.get('id', video_id)}\t{result.get('error', 'unknown')}\t{job['title']}")

    print(
        f"summary\tok={counts['ok']}\tmissing={counts['missing']}\t"
        f"failed={counts['failed']}\tskipped={counts['skipped']}\tout={os.path.abspath(args.out)}",
        file=sys.stderr,
    )
    if counts["failed"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
