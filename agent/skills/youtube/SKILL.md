---
name: youtube
description: "Work with YouTube using yt-dlp: search for videos, download video or audio files, and pull transcripts from single videos, playlists or whole channels. Use when asked to find YouTube videos, save or convert YouTube media, get or summarize a video transcript, or extract transcripts in bulk and filter them by topic."
allowed-tools: Bash(yt-dlp:*) Bash(python3:*)
---

# YouTube with yt-dlp

Installed: `yt-dlp` 2026.10.26 (uv tool, `/home/renato/.local/bin/yt-dlp`, upgrade with `uv tool upgrade yt-dlp`), `ffmpeg`, `jq`, `python3`.

Bundled scripts — call them with this skill's absolute path from the user's working directory. `scripts/...` below stands for that path, and every `--out` is relative to the working directory, never to this skill:

| Script | Purpose |
|---|---|
| `scripts/list_videos.py` | Enumerate a channel/playlist/search as TSV: `id`, `title`, `duration`, `url` |
| `scripts/transcripts.py` | Fetch markdown notes (title, description, transcript) for a video, playlist, channel or stdin id list |

Two environment quirks that shape every command below:

- `deno` is missing, so yt-dlp warns about "No supported JavaScript runtime". Do **not** "fix" it with `--js-runtimes node` — the n-challenge solver crashes on node here (`addOnDisposeCallback is not a function`). Leave the default and pass `--no-warnings` in scripts.
- `--print` implies `--simulate`. Any `--print` combined with a real download or `--write-subs` needs `--no-simulate`.

## Quick reference

```bash
# search
yt-dlp --flat-playlist -I 1:10 --print "%(id)s" "ytsearch10:query"

# video (best mp4)
yt-dlp -S "res:1080" -f "bv*+ba/b" --merge-output-format mp4 "URL"

# audio only
yt-dlp -x --audio-format mp3 --audio-quality 0 --embed-metadata "URL"

# transcript of one video, as a markdown note
python3 scripts/transcripts.py --out transcripts VIDEO_URL

# transcript of every video in a playlist or channel
python3 scripts/transcripts.py --out transcripts --limit 200 "PLAYLIST_OR_CHANNEL_URL"
```

## Search

`ytsearch` is a pseudo-URL: `ytsearch:q` returns 1 result, `ytsearchN:q` returns N, `ytsearchall:q` returns everything.

```bash
# titles + durations for the first 5 hits
yt-dlp --flat-playlist --print "%(id)s %(title)s %(duration)s" "ytsearch5:rust async"

# make a bare argument a search
yt-dlp --default-search "ytsearch5" "rust async"
```

`ytsearch` has no date/view-count variant. Sort by passing a results URL with `sp` instead (both verified):

```bash
# newest first, videos only
yt-dlp --flat-playlist --print "%(id)s %(title)s" \
  "https://www.youtube.com/results?search_query=rust+async&sp=CAISBAgCEAE"
# most viewed first
yt-dlp --flat-playlist --print "%(id)s %(title)s" \
  "https://www.youtube.com/results?search_query=rust+async&sp=CAM%3D"
```

## Download video

```bash
yt-dlp "URL"                                             # best video+audio, merged with ffmpeg
yt-dlp -S "res:1080" --merge-output-format mp4 "URL"     # cap resolution, force mp4 container
yt-dlp --sleep-interval 2 --max-sleep-interval 5 "PLAYLIST_URL"   # polite playlist download
yt-dlp --download-archive done.txt "PLAYLIST_URL"        # skip already-downloaded ids
```

Output naming: `-o "%(uploader)s/%(upload_date)s - %(title)s [%(id)s].%(ext)s"`. Add `--restrict-filenames` for ASCII-only names, `--no-overwrites` (default) to keep existing files.

To download only a few items, use `-I` (`--playlist-items`): `-I 1:5`, `-I 3,7`.

## Extract audio

```bash
yt-dlp -x --audio-format mp3 --audio-quality 0 --embed-metadata --embed-thumbnail "URL"
yt-dlp -x --audio-format opus "URL"        # smaller, no quality loss from re-encode
yt-dlp -f "ba[ext=m4a]" "URL"              # keep the original AAC stream, no re-encode
```

`-x` requires ffmpeg (present).

## Transcripts

`scripts/transcripts.py` wraps the subtitle plumbing: it accepts a video URL/id, playlist, channel, `ytsearchN:q`, or `-` for stdin (`id`, or `id<TAB>title`), writes one markdown note per video and prints a TSV status line per video plus a summary.

Each note is `transcripts/{video_id}.md`, with the title and description harvested during the same extraction:

```markdown
# Async Rust explained in 20 minutes

## Description

👉Join the Rust Live Accelerator waitlist: https://…

Chapters:
0:00 Intro
0:47 Tasks vs. Futures

## Transcription

[00:00:00] Async Rust will break your brain. In other languages like Go, JavaScript, or C#, …

[00:01:04] When you call an async function in Rust, you get back a future. …
```

```bash
# one video
python3 scripts/transcripts.py --out transcripts "https://www.youtube.com/watch?v=ID"

# a channel (default tab of the URL) with a cap and default languages en,es
python3 scripts/transcripts.py --out transcripts --limit 100 "https://www.youtube.com/@handle/videos"

# a filtered candidate list coming from a classifier (id<TAB>title lines)
python3 scripts/transcripts.py --out transcripts --delay 3 - < shortlist.tsv

# only enumerate, don't fetch
python3 scripts/transcripts.py --list --limit 50 "https://www.youtube.com/@handle/videos"

# usable flags
#   --lang es,en        preference order (default en,es); each also tries <code>-orig
#   --no-timestamps     drop the [HH:MM:SS] prefixes (timestamps are on by default)
#   --out DIR           default ./transcripts
#   --delay SECONDS     pause between videos (default 2)
#   --retries N         extra attempts per video with exponential backoff (default 4)
#   --keep-json3        keep the raw subtitle files
#   --cookies FILE      cookies.txt for age-restricted/members-only videos
#   --force             re-fetch existing {id}.md
```

Behaviour worth knowing:

- Output is `transcripts/{video_id}.md`: title, description, then the transcript as prose split into ~800 character paragraphs, sentence-aligned and timestamped by default. Auto-caption rolling-window duplicates are collapsed, so the text reads as normal speech.
- The description comes from the same extraction (`--print "%(description)j"`), so it costs no extra request. It often carries chapters, links, and names of dishes/guests that the spoken audio never states — read it before summarizing.
- Language choice: the video's declared language first, then `--lang` order; within a language `<code>-orig` (the original-language track) beats `<code>`, then regional variants. Both English and Spanish are requested by default, so Spanish videos get `es` and English ones get `en`.
- Manual subtitles and auto-generated captions are both requested. The original-language track wins, and for most videos that is the auto-generated ASR track; a human track is used when it is the only one available.
- Sequential by design. Do not run several copies in parallel to "go faster" — that is what triggers 429s.
- Resume: existing `{id}.md` files are skipped, so a re-run continues where it stopped.
- Statuses on stdout: `ok`, `skip`, `missing` (no captions in the requested languages), `failed` (network/extraction errors after retries). Exit code is 1 only when something failed.

### Raw yt-dlp equivalent

```bash
yt-dlp --no-progress --no-warnings --no-simulate --skip-download \
  --write-subs --write-auto-subs \
  --sub-langs "en,en-orig,es,es-orig" \
  --sub-format json3 \
  -o "%(id)s.%(ext)s" "URL"
```

- `json3` gives `{"events":[{"tStartMs","segs":[{"utf8"}]}]}` — easiest to turn into text; `vtt`/`srv3`/`ttml` also exist.
- Title, description and language come from the same run: `--print "title:%(title)j" --print "description:%(description)j" --print "language:%(language)j"`. The `j` conversion JSON-encodes the value, so multi-line descriptions stay on one parseable line.
- `--sub-langs "en.*"` matches every *translated* track (`en-ar`, `en-bn`, … ~33 files) and reliably triggers `429 Too Many Requests`. Always list explicit codes.
- "No subtitles" is not an error: yt-dlp exits 0 and writes nothing. Detect it by the missing file, not the exit code.
- Auto-caption `vtt`/`srt` cues repeat the previous line above the growing current line, and `json3` repeats whole windows. Both need cleanup; `scripts/transcripts.py` does it, so reuse that converter instead of writing a new parser.

## Enumerate channels and playlists

```bash
# one request per channel page: id, title, duration
yt-dlp -J --flat-playlist "https://www.youtube.com/@handle/videos" \
  | jq -r '.entries[] | [.id, .title, .duration] | @tsv'

# or the bundled wrapper (adds duration filters, tab expansion, JSON output)
python3 scripts/list_videos.py --limit 200 --min-duration 180 --tabs videos,shorts \
  "https://www.youtube.com/@handle"
```

Channel tabs are separate listings — `/videos`, `/shorts`, `/streams`, `/playlists`. A bare channel URL only returns the default tab, so pass `--tabs` (or the explicit tab URL) when you need Shorts or live streams. `--flat-playlist` skips per-video extraction: fast, but `description`, `view_count` and `upload_date` are mostly unavailable (titles, ids and durations are reliable). Use `--playlist-end` / `--limit` to avoid dumping thousands of entries.

## Recipe: transcripts for channel videos matching a topic

Example request: *"Extract the transcript of all videos in CHANNEL that are food recipes"*. Do not fetch first and classify later — narrow the candidate set cheaply, then fetch.

1. **Enumerate** (one request, no transcripts yet). Filter obvious noise by duration:

   ```bash
   python3 scripts/list_videos.py --limit 500 --min-duration 120 \
     --tabs videos "https://www.youtube.com/@handle" > videos.tsv
   ```

   `list_videos.py` filters on duration, the field flat listings expose reliably. Upload dates are `null` in flat entries, so `--dateafter` does nothing there; channel `/videos` is newest-first, which makes `--limit` the cheap way to stay recent. Use the raw `-J` command for `view_count`.

2. **Shortlist with a decision model on titles** (codemode). Keep the threshold loose (0.5–0.6); step 4 tightens it.

   ```js
   const rows = (await tools.read({ path: "videos.tsv" })).trim().split("\n").map((line) => {
     const [id, title, duration] = line.split("\t");
     return { id, title, minutes: Math.round(Number(duration) / 60) };
   });
   const available = await models.getAvailableOfType("classifier");
   const model = available.find((m) => /jev/.test(m.id)) ?? available[0];

   const results = await Promise.all(rows.map((row) => models.classify(model, {
     state: { title: row.title, minutes: row.minutes },
     questions: {
       recipe: {
         type: "bool",
         instructions: "Is this video mainly a cooking recipe for a dish?",
         criteria: {
           true: "Shows or explains ingredients and steps to prepare a dish",
           false: "Restaurant visits, food reviews, eating challenges, gear, vlogs, unrelated topics",
         },
       },
     },
   })));

   const kept = rows.filter((row, i) =>
     results[i].stopReason === "stop" && results[i].answers.recipe.probability >= 0.55);

   await tools.write({ path: "shortlist.tsv",
     content: kept.map((row) => `${row.id}\t${row.title}`).join("\n") + "\n" });
   return `${kept.length} of ${rows.length} kept`;
   ```

3. **Fetch transcripts sequentially** with the script. Feed the TSV on stdin so the ids and titles are reused:

   ```bash
   python3 scripts/transcripts.py --out transcripts --delay 3 - < shortlist.tsv
   ```

   Check the summary line: `missing` is normal (no captions), `failed` means retry those ids later — re-running the same command skips completed files.

4. **Verify against the note head** (description plus the first lines of transcription), for titles that are ambiguous (recipe vs. review is a classic false positive):

   ```js
   const rows = (await tools.read({ path: "shortlist.tsv" })).trim().split("\n")
     .map((line) => line.split("\t"));
   const available = await models.getAvailableOfType("classifier");
   const model = available.find((m) => /jev/.test(m.id)) ?? available[0];

   const checks = await Promise.all(rows.map(async ([id, title]) => {
     const head = await tools.bash({
       command: `head -c 4000 transcripts/${id}.md`, timeout: 10,
     }).catch(() => null);
     if (!head || !head.output.trim()) return { id, title, keep: false, reason: "no transcript" };
     const result = await models.classify(model, {
       state: { title, excerpt: head.output },
       questions: {
         recipe: {
           type: "bool",
           instructions: "Does this excerpt come from a video that walks through preparing a dish?",
           criteria: {
             true: "Ingredients and preparation steps for a dish",
             false: "Talk about food in general, reviews, restaurants, unrelated content",
           },
         },
       },
     });
     return { id, title, keep: result.answers.recipe?.probability >= 0.6 };
   }));

   return checks.filter((c) => !c.keep).map((c) => `${c.id}\t${c.title}`);
   ```

5. **Summarize** only the kept transcripts, with the main model:

   ```bash
   # cheap orientation first: sizes and titles
   wc -c transcripts/*.md | tail -1
   ```

   Read a 20-minute transcript (~20 KB) with `read`; for long ones read in chunks or `grep -n` for the section of interest. Never load a whole folder of transcripts into one prompt — summarize per video, then combine summaries.

## Rate limits and reliability

- Default to sequential fetches with `--delay 2`–`5`. Parallelism is the main cause of 429s.
- `429 Too Many Requests` on the subtitle endpoint is transient: back off (the script does 5/10/20/40 s) and retry. If it persists, wait a minute and raise `--delay`.
- `--sleep-subtitles 1` (raw yt-dlp) spaces subtitle requests inside one video.
- `--retries`, `--extractor-retries`, `--file-access-retries` handle transient HTTP/file errors. Do not set `--ignore-errors` for single-video work: you lose the exit code that signals failure.
- Age-restricted, members-only, or bot-checked videos need cookies: `--cookies cookies.txt` or `--cookies-from-browser firefox`. Not all browsers are usable on every platform; verify the browser name.
- When a whole batch fails with "Sign in to confirm you're not a bot", stop and ask for cookies rather than hammering the endpoint.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `429 Too Many Requests` on subtitles | Too many parallel fetches or broad `--sub-langs`; back off, use explicit language codes |
| `There are no subtitles for the requested languages` (exit 0) | Video has no captions in those languages; treat as `missing`, do not retry |
| `No supported JavaScript runtime could be found` | No deno installed; harmless for subs, silence with `--no-warnings`; do not use `--js-runtimes node` here |
| `WARNING: ... impersonation ... no impersonate target` | `curl_cffi` not installed; ignore unless downloads fail |
| `Sign in to confirm you're not a bot` | Needs `--cookies`/`--cookies-from-browser` |
| Download produces video without sound | Format picked separate streams but ffmpeg merge failed; check ffmpeg, or force `-f "bv*+ba/b"` |
| `--print` prints but nothing downloads | `--print` implies `--simulate`; add `--no-simulate` |
| Channel listing is short or empty | Wrong tab (`/videos`, `/shorts`, `/streams`); bare channel URLs only return the default tab |
| Extractor breaks after a YouTube change | Upgrade: `uv tool upgrade yt-dlp` |
