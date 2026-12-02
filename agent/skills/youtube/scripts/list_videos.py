#!/usr/bin/env python3
"""List YouTube videos as TSV from channels, playlists, searches or single videos.

Uses yt-dlp flat extraction, so one request covers up to a few hundred entries.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys

CHANNEL_HINTS = ("/@", "/channel/", "/c/", "/user/")
CHANNEL_TABS = ("videos", "shorts", "streams")
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def ytdlp_path():
    path = shutil.which("yt-dlp")
    if not path:
        sys.exit("error: yt-dlp not found in PATH")
    return path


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


def is_channel_url(url):
    return any(hint in url for hint in CHANNEL_HINTS) and not re.search(
        r"/(videos|shorts|streams|playlists)(/|$|\?)", url
    )


def expand_tabs(url, tabs):
    if not tabs or not is_channel_url(url):
        return [url]
    base = url.split("?")[0].rstrip("/")
    return [f"{base}/{tab}" for tab in tabs]


def fetch(url, limit, cookies):
    cmd = [ytdlp_path(), "-J", "--flat-playlist", "--no-warnings"]
    if limit:
        cmd += ["--playlist-end", str(limit)]
    if cookies:
        cmd += ["--cookies", cookies]
    cmd.append(url)
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        message = (proc.stderr or proc.stdout).strip().splitlines()
        raise RuntimeError(message[-1] if message else f"yt-dlp exited {proc.returncode}")
    return json.loads(proc.stdout)


def entries_of(data):
    if not data:
        return []
    if data.get("_type") == "playlist":
        return [entry for entry in (data.get("entries") or []) if entry]
    return [data]


def rows_from(data):
    rows = []
    for entry in entries_of(data):
        video_id = entry.get("id")
        if not video_id:
            continue
        title = entry.get("title") or entry.get("fulltitle") or ""
        rows.append(
            {
                "id": video_id,
                "title": " ".join(str(title).split()),
                "duration": entry.get("duration"),
                "url": f"https://www.youtube.com/watch?v={video_id}",
            }
        )
    return rows


def main():
    parser = argparse.ArgumentParser(
        description="List videos from a YouTube channel, playlist, search or video as TSV."
    )
    parser.add_argument(
        "targets",
        nargs="+",
        help="channel/playlist/video URL, @handle, video id, or search query",
    )
    parser.add_argument("--limit", type=int, help="max entries per target")
    parser.add_argument(
        "--tabs",
        default="",
        help=f"comma list of channel tabs to scan ({', '.join(CHANNEL_TABS)}); "
        "default: use the URL as given",
    )
    parser.add_argument("--min-duration", type=int, help="skip videos shorter than N seconds")
    parser.add_argument("--max-duration", type=int, help="skip videos longer than N seconds")
    parser.add_argument("--json", action="store_true", help="emit a JSON array instead of TSV")
    parser.add_argument("--cookies", help="cookies.txt for age-restricted or members-only videos")
    args = parser.parse_args()

    tabs = [tab.strip() for tab in args.tabs.split(",") if tab.strip()]
    targets = []
    for target in args.targets:
        targets.extend(expand_tabs(normalize_target(target), tabs))

    rows, failures = [], 0
    for url in targets:
        try:
            rows.extend(rows_from(fetch(url, args.limit, args.cookies)))
        except Exception as error:  # keep going so one bad target does not hide the rest
            failures += 1
            print(f"error: {url}: {error}", file=sys.stderr)

    if args.min_duration is not None:
        rows = [r for r in rows if r["duration"] is None or r["duration"] >= args.min_duration]
    if args.max_duration is not None:
        rows = [r for r in rows if r["duration"] is None or r["duration"] <= args.max_duration]

    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        for row in rows:
            duration = "" if row["duration"] is None else int(row["duration"])
            print(f"{row['id']}\t{row['title']}\t{duration}\t{row['url']}")

    if failures and not rows:
        sys.exit(1)


if __name__ == "__main__":
    main()
