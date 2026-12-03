"""YouTube playlist: an episode as a playlist of the bands' own videos.

A sub-script of Make Episode Content, which asks "Do you want a YouTube
playlist?". It also runs on its own:

    python -m intake.playlist                  # the newest episode in MFYN_Show_Archive
    python -m intake.playlist --episode NAME   # the episode whose folder name contains NAME
    python -m intake.playlist --setup          # one time: sign in to MFYN's YouTube channel
    python -m intake.playlist --episode NAME --search-again
                                               # search again for tracks that got no video

The running order comes from the episode's Reaper project (intake.reaper).
For every track it searches YouTube, and Claude Code on the PC (`claude -p`)
picks every video that is this song by this band, best first:
  1. a live video on the band's own channel,
  2. a live video by someone else (a fan, a venue),
  3. a studio video posted by the band or their label (a music video,
     official audio, a lyric video),
  4. the official track on YouTube Music (the "Artist - Topic" upload).
It then makes the playlist straight away, private, as "MFYN - December 2026
(draft)", with all of them in
running order, each band's Bandcamp link in the description and the
episode's MFYN_tracklist_NN.png as its image. You remove the videos you don't
want on YouTube, then rename it and make it public when it's ready.

What was planned and added is kept in MFYN_playlist_NN.json in the episode
folder. Re-running is safe: a finished playlist is left alone (so what you
removed stays removed), and one that stopped partway (YouTube's daily quota)
gets the rest. See docs/youtube-playlist.md.
"""
import argparse
import json
import logging
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import archive_cover, config, episode, flyer, google_auth, reaper, reels, runlog

log = logging.getLogger("playlist")

TIERS = {1: "band's own live", 2: "someone else's live", 3: "band or label upload", 4: "official track"}
VIDEO_ID = re.compile(r"(?:[?&]v=|youtu\.be/|/shorts/|/live/)([A-Za-z0-9_-]{11})")

PROMPT = """You're helping Music for Your Neighbors (MFYN), an independent radio show \
from Rotterdam, turn an episode into a YouTube playlist that sends listeners to \
the bands. These tracks by {artist} were played, numbered by their place in the \
episode:

{tracks}

What MFYN knows about {artist}:
{about}

Candidate YouTube videos, from searches for the artist's live videos and for \
each track (JSON):
{candidates}

For every numbered track, list every candidate video that is this song by this \
band, best first, at most {most} per track, and give each a tier:
1. A live video on the band's own YouTube channel.
2. A live video by someone else: a fan, a venue, a festival, a live session channel.
3. A studio video posted by the band or their record label: a music video, \
official audio, a visualizer or a lyric video. Not re-uploads by strangers.
4. The official recording on YouTube Music: the upload by the "{artist} - Topic" \
channel (its description says "Provided to YouTube by"). At most one of these, \
from the same album if there's a choice.

Rules:
- Only use videos from the candidates, by their id. Never make up an id.
- A full-set or multi-song live video counts for every track it contains. Match \
the song in its title, or in a setlist or timestamps in its description. Give \
the same id for each track it covers, and the start time (like 14:05) of the \
song if the description gives one.
- Live titles are messy ("Glitter // Stockholm 2025", "grindcore neck/birdwatching"). \
A live video only counts for a track if that song is in it.
- Only call a channel the band's own (tier 1) if its name, or links to the \
band's Bandcamp, website or Instagram, make it clear. Otherwise it's tier 2. A channel with a different artist's name \
is not the band's own, even if it posted their video.
- A label's channel counts for tier 3 only if the label released this album \
(check the description, the Bandcamp page or the catalog notes).
- Other artists often share the name. Use the album, the genre and the Topic \
channel to make sure it's this {artist}; leave out videos of a different band.
- A track with nothing that fits gets no options.
- Keep each note short: what the video is (event, year, who filmed it)."""

SCHEMA = {
    "type": "object",
    "properties": {"tracks": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "number": {"type": "integer", "description": "The track's number in the episode"},
            "options": {"type": "array", "items": {
                "type": "object",
                "properties": {
                    "tier": {"type": "integer", "enum": [1, 2, 3, 4]},
                    "video_id": {"type": "string"},
                    "start": {"type": ["string", "null"], "description": "Where the song starts, like 14:05"},
                    "note": {"type": "string"},
                },
                "required": ["tier", "video_id", "start", "note"],
                "additionalProperties": False,
            }},
        },
        "required": ["number", "options"],
        "additionalProperties": False,
    }}},
    "required": ["tracks"],
    "additionalProperties": False,
}


# --- YouTube ---------------------------------------------------------------

def youtube_service(creds):
    from googleapiclient.discovery import build
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def search(youtube, query):
    """Video ids for a search (100 quota units)."""
    reply = youtube.search().list(part="id", q=query, type="video",
                                  maxResults=config.PLAYLIST_SEARCH_RESULTS).execute()
    return [i["id"]["videoId"] for i in reply.get("items", []) if i.get("id", {}).get("videoId")]


def videos(youtube, ids):
    """Title, channel, description and length of videos (1 unit per 50)."""
    found = {}
    ids = list(dict.fromkeys(ids))
    for start in range(0, len(ids), 50):
        reply = youtube.videos().list(part="snippet,contentDetails", id=",".join(ids[start:start + 50])).execute()
        for v in reply.get("items", []):
            s = v.get("snippet", {})
            found[v["id"]] = {
                "id": v["id"], "title": s.get("title", ""), "channel": s.get("channelTitle", ""),
                "published": s.get("publishedAt", "")[:10], "length": v.get("contentDetails", {}).get("duration", ""),
                "description": (s.get("description") or "")[:1500],
            }
    return found


def candidates(youtube, artist, plays):
    """Every video the searches for this artist turn up: one search for their
    live videos, and one per track for the track itself."""
    ids = []
    for query in [f'"{artist}" live'] + [f"{artist} {p.title}" for p in plays]:
        try:
            ids += search(youtube, query)
        except Exception as e:
            log.warning("YouTube search for %r failed: %s", query, e)
    return videos(youtube, ids) if ids else {}


# --- Picking ---------------------------------------------------------------

def about(artist, plays, cat):
    """What the MFYN Catalog knows about the artist, to help tell their
    channel from someone else's."""
    lines = []
    if cat is not None:
        _, row = cat.artists.find({"Artist": artist})
        for field in ("Bandcamp page", "Website", "Instagram", "Other links", "Location", "Tags"):
            if row and str(row.get(field, "")).strip():
                lines.append(f"{field}: {str(row[field]).strip()}")
    albums = sorted({p.album for _, p in plays if p.album})
    if albums:
        lines.append("Albums played from: " + ", ".join(albums))
    return "\n".join(lines) or "(nothing)"


def ask_claude(artist, plays, found, info, run=subprocess.run, claude=None):
    """Claude Code's options for one artist's tracks: a list of
    {"number": n, "options": [{"tier", "video_id", "start", "note"}, ...]}."""
    claude = claude or flyer.find_claude()
    tracks = "\n".join(f"{n}. {p.title}" + (f" (from {p.album})" if p.album else "") for n, p in plays)
    text = PROMPT.format(artist=artist, tracks=tracks, about=info, most=config.PLAYLIST_OPTIONS_PER_TRACK,
                         candidates=json.dumps(list(found.values()), ensure_ascii=False, indent=1))
    cmd = [claude, "-p", "--output-format", "json", "--json-schema", json.dumps(SCHEMA),
           "--tools", "", "--no-session-persistence", "--strict-mcp-config"]
    if config.EVENTS_MODEL:
        cmd += ["--model", config.EVENTS_MODEL]
    with tempfile.TemporaryDirectory(prefix="mfyn-playlist-") as tmp:
        result = run(cmd, input=text, cwd=tmp, capture_output=True, text=True, encoding="utf-8", timeout=900)
    if result.returncode and not result.stdout:
        raise RuntimeError(f"Claude Code exited with {result.returncode}: {result.stderr[:300]}")
    try:
        reply = json.loads(result.stdout)
    except ValueError:
        raise RuntimeError(f"Claude Code didn't reply with JSON: {result.stdout[:300]!r}")
    output = reply.get("structured_output")
    if reply.get("is_error") or not isinstance(output, dict):
        raise RuntimeError(f"Claude Code failed: {reply.get('subtype')} {str(reply.get('result'))[:300]!r}")
    return output.get("tracks") or []


def link(video_id, start=None):
    url = f"https://www.youtube.com/watch?v={video_id}"
    seconds = to_seconds(start)
    return f"{url}&t={seconds}s" if seconds else url


def to_seconds(start):
    if not start or not re.fullmatch(r"\d{1,2}(:\d{2}){1,2}", start.strip()):
        return 0
    total = 0
    for part in start.strip().split(":"):
        total = total * 60 + int(part)
    return total


def video_id(url):
    match = VIDEO_ID.search(url or "")
    return match.group(1) if match else None


def options_for(numbered, picks, found):
    """{track number: [option, ...]} for one artist, best tier first, only
    videos that were in the search results, at most PLAYLIST_OPTIONS_PER_TRACK."""
    by_number = {}
    for pick in picks:
        if not isinstance(pick, dict):
            continue
        good = []
        for o in pick.get("options") or []:
            if not isinstance(o, dict) or o.get("tier") not in TIERS:
                continue
            if o.get("video_id") not in found:
                log.warning("Left out %s for track %s: it wasn't in the search results.", o.get("video_id"),
                            pick.get("number"))
                continue
            video = found[o["video_id"]]
            good.append(dict(o, title=video.get("title", ""), channel=video.get("channel", "")))
        good.sort(key=lambda o: o["tier"])          # stable: Claude's order within a tier
        by_number[pick.get("number")] = good[:config.PLAYLIST_OPTIONS_PER_TRACK]
    return {n: by_number.get(n, []) for n, _ in numbered}


def bandcamp_link(cat, artist, album):
    """The artist's Bandcamp page, or the album's page, from the MFYN Catalog."""
    if cat is None:
        return ""
    try:
        _, row = cat.artists.find({"Artist": artist})
        if row and str(row.get("Bandcamp page", "")).strip():
            return str(row["Bandcamp page"]).strip()
        _, release = cat.releases.find({"Album": album, "Artist": artist})
        return str((release or {}).get("Album link", "")).strip()
    except Exception as e:
        log.warning("Couldn't look up %s's Bandcamp link: %s", artist, e)
        return ""


def pick(numbered, youtube, cat, judge=ask_claude, say=print):
    """{track number: [option, ...]} for numbered plays [(n, play), ...]:
    one round of searches and one judgement per artist."""
    by_artist = {}
    for n, play in numbered:
        by_artist.setdefault(play.artist.casefold(), []).append((n, play))
    options = {}
    for group in by_artist.values():
        artist = group[0][1].artist
        say(f"  {artist}: searching YouTube for {len(group)} track(s)")
        found = candidates(youtube, artist, [p for _, p in group])
        picks = []
        if found:
            try:
                picks = judge(artist, group, found, about(artist, group, cat))
            except Exception as e:
                log.warning("Couldn't pick videos for %s: %s", artist, e)
        options.update(options_for(group, picks, found))
    return options


def as_options(opts):
    """Options as kept in the state file."""
    return [{"tier": o["tier"], "kind": TIERS[o["tier"]], "video": o["video_id"],
             "link": link(o["video_id"], o.get("start")), "title": o["title"],
             "channel": o["channel"], "note": o.get("note", "")} for o in opts]


def plan(ep, plays, youtube, cat, judge=ask_claude, say=print):
    """Search and pick. Returns the plan: one entry per track with its options,
    and the video ids for the playlist in running order, each once (a full-set
    video goes in at the first track it covers)."""
    numbered = list(enumerate(plays, 1))
    options = pick(numbered, youtube, cat, judge, say)
    tracks, videos_in_order = [], []
    for n, play in numbered:
        opts = options.get(n, [])
        tracks.append({"number": n, "artist": play.artist, "title": play.title, "album": play.album,
                       "bandcamp": bandcamp_link(cat, play.artist, play.album), "options": as_options(opts)})
        for o in opts:
            if o["video_id"] not in videos_in_order:
                videos_in_order.append(o["video_id"])
    return {"tracks": tracks, "planned": videos_in_order, "added": [], "playlist": ""}


def report(state):
    """What went in, per track, for the console and the log."""
    for t in state["tracks"]:
        head = f"  #{t['number']} {t['artist']} - {t['title']}:"
        if not t["options"]:
            log.info("%s nothing found", head)
            continue
        log.info("%s %s", head, "; ".join(f"{o['kind']} ({o['channel']})" for o in t["options"]))


# --- Creating --------------------------------------------------------------

def title(ep, number=None):
    """MFYN - December 2026 (draft): the month and year the episode aired."""
    return f"MFYN - {ep.air_date:%B %Y} (draft)"


COVER_LIMIT = 2_000_000      # YouTube takes playlist images up to 2 MB


def small_cover(image, out_dir, run=subprocess.run):
    """The image as a JPEG under YouTube's 2 MB, made with ffmpeg in out_dir,
    or None if ffmpeg isn't there or can't get it small enough."""
    import shutil
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    out = Path(out_dir) / (image.stem + ".jpg")
    for quality in (3, 6, 10):
        result = run([ffmpeg, "-y", "-loglevel", "error", "-i", str(image), "-q:v", str(quality), str(out)],
                     capture_output=True, text=True)
        if result.returncode == 0 and out.exists() and out.stat().st_size < COVER_LIMIT:
            return out
    return None


def set_cover(youtube, playlist_id, image):
    """The playlist's image. A PNG over 2 MB is sent as a smaller JPEG copy
    (the episode folder's file isn't touched). Returns True if YouTube took it."""
    from googleapiclient.http import MediaFileUpload
    with tempfile.TemporaryDirectory(prefix="mfyn-cover-") as tmp:
        upload, mime = image, "image/png"
        if image.stat().st_size >= COVER_LIMIT:
            upload, mime = small_cover(image, tmp), "image/jpeg"
            if upload is None:
                log.warning("%s is over 2 MB, YouTube's limit, and ffmpeg couldn't make a smaller copy. Add it "
                            "by hand: open the playlist in YouTube Studio, then Edit, then the image.", image.name)
                return False
        try:
            youtube.playlistImages().insert(
                part="snippet", body={"snippet": {"playlistId": playlist_id, "type": "hero"}},
                media_body=MediaFileUpload(str(upload), mimetype=mime)).execute()
            return True
        except Exception as e:
            log.warning("YouTube didn't take %s as the playlist image (%s). Add it by hand: open the playlist in "
                        "YouTube Studio, then Edit, then the image.", image.name, e)
            return False


def description(ep, state):
    """The playlist's description: the episode, then "808 - VIDEO NOT FOUND"
    with every track no video was found for, and its Bandcamp link. You
    delete the lines for the ones you find yourself."""
    lines = [f"Music for Your Neighbors track list aired {archive_cover.cover_date(ep.air_date)}, broadcasted "
             f"from the independent Radio Worm in Rotterdam, NL.", "", "808 - VIDEO NOT FOUND"]
    for t in state["tracks"]:
        if not t["options"]:
            name = f"{t['artist']} - {t['title']}"
            lines.append(f"{name}: {t['bandcamp']}" if t.get("bandcamp") else name)
    return "\n".join(lines).replace("<", "").replace(">", "")[:5000]


def update_description(youtube, ep, state):
    """Write the description again (after a search again), keeping the
    playlist's title as it is on YouTube now."""
    playlist_id = playlist_id_from(state["playlist"])
    found = youtube.playlists().list(part="snippet", id=playlist_id).execute().get("items", [])
    if not found:
        log.warning("Couldn't read the playlist, so its description wasn't updated.")
        return
    youtube.playlists().update(part="snippet", body={"id": playlist_id, "snippet": {
        "title": found[0]["snippet"]["title"], "description": description(ep, state)}}).execute()


def state_path(ep, number):
    return ep.folder / (f"MFYN_playlist_{number:02d}.json" if number is not None else "MFYN_playlist.json")


def save(path, state):
    path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


RETRY_STATUSES = (409, 500, 502, 503, 504)   # YouTube's "operation was aborted" and server hiccups
RETRY_WAITS = (2, 5, 10, 20, 40)             # seconds between tries


def _status(e):
    return getattr(getattr(e, "resp", None), "status", None)


def _reason(e):
    try:
        return e.error_details[0].get("reason", "") if e.error_details else ""
    except Exception:
        return ""


def insert_item(youtube, playlist_id, vid, sleep=None, position=None):
    """Add one video (at the end, or at position), retrying YouTube's passing
    errors (409 "operation was aborted", 5xx). Other errors are raised."""
    sleep = sleep or time.sleep
    snippet = {"playlistId": playlist_id, "resourceId": {"kind": "youtube#video", "videoId": vid}}
    if position is not None:
        snippet["position"] = position
    for wait in RETRY_WAITS + (None,):
        try:
            return youtube.playlistItems().insert(part="snippet", body={"snippet": snippet}).execute()
        except Exception as e:
            if wait is None or _status(e) not in RETRY_STATUSES:
                raise
            log.info("YouTube said %s for %s; trying again in %d s.", _status(e), vid, wait)
            sleep(wait)


def create(ep, state, youtube, number, path, sleep=None):
    """Make the playlist if it isn't made yet, then add every planned video
    that hasn't been added before. Returns (ok, summary)."""
    sleep = sleep or time.sleep
    if not state["playlist"]:
        made = youtube.playlists().insert(part="snippet,status", body={
            "snippet": {"title": title(ep, number), "description": description(ep, state)},
            "status": {"privacyStatus": config.PLAYLIST_PRIVACY},
        }).execute()
        state["playlist"] = f"https://www.youtube.com/playlist?list={made['id']}"
        save(path, state)        # straight away, so a later run never makes a second playlist
        log.info("Made the playlist %s", state["playlist"])
        sleep(3)                 # a brand-new playlist often refuses items for a moment
    playlist_id = playlist_id_from(state["playlist"])
    state.setdefault("skipped", [])
    added = 0
    for vid in state["planned"]:
        if vid in state["added"] or vid in state["skipped"]:
            continue
        try:
            insert_item(youtube, playlist_id, vid, sleep)
        except Exception as e:
            if _status(e) in (403, 404) and "quota" not in _reason(e).casefold() and "quota" not in str(e).casefold():
                # e.g. the video was made private or removed since the search: leave it out, carry on.
                log.warning("Left out %s: YouTube won't add it (%s).", vid, e)
                state["skipped"].append(vid)
                save(path, state)
                continue
            log.error("Couldn't add %s to the playlist: %s. Run again later (tomorrow, if it's YouTube's daily "
                      "quota) to add the rest.", vid, e)
            return False, f"{state['playlist']}: {added} video(s) added, then stopped: {e}"
        state["added"].append(vid)
        save(path, state)
        added += 1
        sleep(0.5)               # adding too fast is what YouTube aborts
    cover_note = ""
    if number is not None and not state.get("cover"):
        image = ep.folder / archive_cover.tracklist_name(number)
        if not image.exists():
            cover_note = f", no image ({image.name} isn't made yet)"
            log.warning("%s isn't in the episode folder, so the playlist has no image yet.", image.name)
        elif set_cover(youtube, playlist_id, image):
            state["cover"] = image.name
            save(path, state)
        else:
            state["cover"] = "failed"     # don't try again on every run; add it by hand
            save(path, state)
            cover_note = ", image not set: add it by hand"
    found = sum(1 for t in state["tracks"] if t["options"])
    skipped = f", {len(state['skipped'])} left out" if state["skipped"] else ""
    return True, (f"{state['playlist']}: {len(state['added'])} video(s) for {found} of "
                  f"{len(state['tracks'])} track(s){skipped}{cover_note}")


def playlist_videos(youtube, playlist_id):
    """The video ids in the playlist now, in order (1 unit per 50)."""
    ids, token = [], None
    while True:
        reply = youtube.playlistItems().list(part="snippet", playlistId=playlist_id, maxResults=50,
                                             pageToken=token).execute()
        ids += [i["snippet"]["resourceId"]["videoId"] for i in reply.get("items", [])]
        token = reply.get("nextPageToken")
        if not token:
            return ids


def first_track(state):
    """{video id: the first track it's an option for}."""
    first = {}
    for t in state["tracks"]:
        for o in t["options"]:
            first.setdefault(o["video"], t["number"])
    return first


def place_for(current, number, first):
    """Where a new video for track number goes: after the last video in the
    playlist that belongs to this track or an earlier one. A video the
    playlist doesn't know (added by hand) counts with the one before it."""
    place, track = 0, 0
    for i, vid in enumerate(current):
        track = first.get(vid, track)
        if track <= number:
            place = i + 1
    return place


def search_again(ep, state, youtube, cat, path, judge=ask_claude, say=print, sleep=None):
    """Search again for the tracks that got no video, and add what's found to
    the playlist at its place in the running order. Videos already planned
    are never added again, so what you removed stays removed. Returns
    (ok, summary)."""
    sleep = sleep or time.sleep
    empty = [t for t in state["tracks"] if not t["options"]]
    if not empty:
        return True, f"every track already has a video: {state['playlist']}"
    say(f"\nSearching again for {len(empty)} track(s) with no video.")
    numbered = [(t["number"], reaper.Play(0.0, t["artist"], t["title"], t.get("album", ""))) for t in empty]
    options = pick(numbered, youtube, cat, judge, say)
    known = set(state["planned"]) | set(state["added"]) | set(state.get("skipped", []))
    new = []
    for t in empty:
        t["options"] = as_options(options.get(t["number"], []))
        for o in t["options"]:
            if o["video"] not in known and o["video"] not in new:
                new.append(o["video"])
    save(path, state)
    report({"tracks": empty})
    found = sum(1 for t in empty if t["options"])
    if found:
        try:
            update_description(youtube, ep, state)
        except Exception as e:
            log.warning("Couldn't update the playlist's description: %s", e)
    if not new:
        return True, f"{state['playlist']}: nothing new found for {len(empty)} track(s)"
    playlist_id = playlist_id_from(state["playlist"])
    try:
        current = playlist_videos(youtube, playlist_id)
    except Exception as e:
        log.warning("Couldn't read the playlist (%s), so new videos go at the end.", e)
        current = None
    first = first_track(state)
    state.setdefault("skipped", [])
    added = 0
    for vid in new:
        state["planned"].append(vid)
        position = place_for(current, first[vid], first) if current is not None else None
        try:
            insert_item(youtube, playlist_id, vid, sleep, position)
        except Exception as e:
            if _status(e) in (403, 404) and "quota" not in _reason(e).casefold() and "quota" not in str(e).casefold():
                log.warning("Left out %s: YouTube won't add it (%s).", vid, e)
                state["skipped"].append(vid)
                save(path, state)
                continue
            save(path, state)
            log.error("Couldn't add %s to the playlist: %s. Run again later (without --search-again) to add "
                      "the rest.", vid, e)
            return False, f"{state['playlist']}: {added} new video(s) added, then stopped: {e}"
        state["added"].append(vid)
        if current is not None:
            current.insert(position, vid)
        save(path, state)
        added += 1
        sleep(0.5)
    return True, f"{state['playlist']}: {added} new video(s) for {found} of {len(empty)} track(s) that had none"


# --- The step --------------------------------------------------------------

def episode_number(ep):
    try:
        return archive_cover.number_for(ep, episode.all_in(config.SHOW_ARCHIVE_DIR))
    except Exception:
        return None


def open_services():
    youtube = youtube_service(google_auth.youtube_credentials())
    try:
        from . import catalog
        cat = catalog.Catalog()
    except Exception as e:      # only needed for Bandcamp links and artist details
        log.warning("Couldn't open the %s base (%s), so the description has no Bandcamp links.",
                    config.CATALOG, e)
        cat = None
    return cat, youtube


def for_episode(ep, ask=input, say=print, cat=None, youtube=None, judge=ask_claude, again=False):
    """Make the episode's YouTube playlist with every option per track, for
    you to prune. With again, search again for the tracks of a made playlist
    that got no video. Returns (ok, summary)."""
    if youtube is None:
        try:
            cat, youtube = open_services()
        except SystemExit as e:
            log.error("Can't reach YouTube: %s", e.code)
            return False, f"not signed in to YouTube: {e.code}"
    number = episode_number(ep)
    path = state_path(ep, number)
    state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    if again:
        if not (state and state.get("playlist")):
            log.error("There's no playlist for this episode yet. Run without --search-again first.")
            return False, "no playlist yet to search again for"
        ok, summary = search_again(ep, state, youtube, cat, path, judge, say)
        (log.info if ok else log.error)("YouTube playlist: %s", summary)
        return ok, summary
    if state and state.get("playlist") and all(v in state["added"] or v in state.get("skipped", [])
                                                for v in state["planned"]):
        log.info("The playlist is already made: %s", state["playlist"])
        return True, f"already made: {state['playlist']}"
    if state is None:
        plays = reaper.running_order(ep)
        if not plays:
            log.error("No Reaper project (.rpp named like %s_... or %s.rpp) with tracks found in %s.",
                      f"{ep.air_date:%Y%m%d}", f"{ep.air_date:%Y_%B}", ep.folder)
            return False, "no running order: Reaper project not found"
        say(f"\nRunning order from the Reaper project: {len(plays)} track(s).")
        state = plan(ep, plays, youtube, cat, judge, say)
        if not state["planned"]:
            log.error("No videos found for any track, so no playlist was made.")
            return False, "no videos found"
        save(path, state)
        report(state)
    else:
        log.info("Adding the rest to the playlist %s", state.get("playlist") or "(not made yet)")
    ok, summary = create(ep, state, youtube, number, path)
    if ok:
        log.info("YouTube playlist: %s. It's %s: remove the videos you don't want, then set it to Public "
                 "in YouTube when it's ready.", summary, config.PLAYLIST_PRIVACY)
    else:
        log.error("YouTube playlist: %s", summary)
    return ok, summary


def playlist_id_from(url):
    return url.split("list=", 1)[1].split("&")[0] if "list=" in url else ""


def main(argv=None, ask=input):
    return runlog.track("YouTube Playlist", lambda run: _main(argv, ask, run))


def _main(argv, ask, run):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--episode", help="the episode whose folder name contains this")
    parser.add_argument("--setup", nargs="?", const="", metavar="CLIENT_JSON",
                        help="sign in to MFYN's YouTube channel (one time)")
    parser.add_argument("--search-again", action="store_true",
                        help="search again for the tracks of a made playlist that got no video")
    args = parser.parse_args(argv)
    reels.setup_logging(config.PLAYLIST_LOG_FILE)
    if args.setup is not None:
        channel = google_auth.youtube_setup(args.setup or None)
        log.info("Signed in to YouTube: the channel is %s. Saved in %s.", channel, config.YOUTUBE_TOKEN_FILE)
        run.summary = f"signed in to YouTube ({channel})"
        return 0
    if not config.SHOW_ARCHIVE_DIR.is_dir():
        log.error("Show archive %s not found. Is Google Drive for desktop running?", config.SHOW_ARCHIVE_DIR)
        return 1
    ep = episode.find(config.SHOW_ARCHIVE_DIR, args.episode)
    if ep is None:
        log.error("No episode folder (named like 5_11_2026- Episode Name) found in %s", config.SHOW_ARCHIVE_DIR)
        return 1
    log.info("Episode: %s", ep.folder.name)
    ok, summary = for_episode(ep, ask=ask, again=args.search_again)
    run.summary = summary
    run.add(ep.folder.name, runlog.OK if ok else runlog.FAILED, summary)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
