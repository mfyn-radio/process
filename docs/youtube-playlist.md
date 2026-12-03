# YouTube playlist

Each episode as a playlist on MFYN's YouTube channel, made of the bands' own
videos where they exist. It's the **Listen** slide of the episode's Instagram
Highlight; the Bandcamp playlist is the **Support** slide. People who won't
stream on Bandcamp can listen here, and the description links to Bandcamp
for the tracks that aren't on YouTube. (Re-uploading the whole episode was ruled out: Content ID
would claim parts of it, and the bands' own uploads pay the bands.)

A sub-script of [Make Episode Content](02a-make-episode-content.md), which asks
`Do you want a YouTube playlist?`. Issue
[#41](https://github.com/mfyn-radio/process/issues/41).

| | |
|---|---|
| **When** | After the show has aired, when the Reaper project has the final running order. Make Episode Content runs then too |
| **Input** | The episode's Reaper project in `MFYN_Show_Archive` (`20261105_….rpp`), the MFYN Catalog (for Bandcamp links), and `MFYN_tracklist_NN.png` for the image |
| **Output** | A private playlist on MFYN's YouTube channel, `MFYN - November 2026 (draft)`, with every option per track for you to prune; and `MFYN_playlist_NN.json` in the episode folder |
| **Runs on** | The MFYN PC (Claude Code judges the search results) |
| **Code** | [`intake/playlist.py`](../intake/playlist.py), with [`intake/reaper.py`](../intake/reaper.py) for the running order |
| **Log** | `%APPDATA%\mfyn-intake\playlist.log` on its own, `content.log` from Make Episode Content |

## How it works

One run makes the playlist straight away, private, with every good option
for each track. You prune it on YouTube.

1. **Running order.** It reads the Reaper project named after the month
   (Build Show's `2026_December.rpp`) or starting with the air date
   (`20261105_…`), so a stray `no.rpp` is ignored. Build Show's `Voice over` and
   `Music bed` tracks are skipped too. Every item goes in
   order of its position; the `voice` track and muted items are left out, and a
   track split into several items counts once. The project is used, not the
   `Tracks` folder, because tracks played straight from `MFYN_Library` aren't in
   `Tracks`, and not the show notes, which are written before the show.

   The paths saved in the project often no longer work (the folder was
   renamed, an `.mp3` became a `.flac`), so each file is found again by name in
   `Tracks` or its album folder in `MFYN_Library`, and its tags are read.
   Otherwise the artist and title come from the file name.
2. **Search.** For each artist, one YouTube search for their live videos, and
   one per track for the track itself. That's about 30 searches for a 20-track
   episode. YouTube's free allowance is 10,000 units a day and a search costs
   100, so about one episode a day fits easily.
3. **Pick.** Claude Code on the PC (`claude -p`, on the Claude subscription)
   looks at the results for each artist, with what the MFYN Catalog knows
   about them (Bandcamp, website, Instagram), and lists for each track every
   video that is this song by this band (up to 4), best first:
   1. a live video on the **band's own channel**;
   2. a live video by **someone else** (a fan, a venue);
   3. a **studio video by the band or their label** (a music video, official
      audio, a lyric video);
   4. the **official track** on YouTube Music (the `Artist - Topic` upload).

   A full-set video counts for every song in it, and goes in the playlist once,
   at the first track it covers. Claude only picks from the search results, and
   leaves out videos of other bands with the same name.
4. **The playlist.** It's made on MFYN's channel:
   - **Private**, so only you see it while you prune it.
   - **Title:** `MFYN - November 2026 (draft)`, the month and year the
     episode aired.
   - **Videos:** every option, in running order: for each track its band's
     own live video, then other live videos, then the band or label upload, then the official track.
   - **Description:** "Music for Your Neighbors track list aired 3 December
     2026, broadcasted from the independent Radio Worm in Rotterdam, NL.",
     then `808 - VIDEO NOT FOUND` with each track no video was found for and
     its Bandcamp link (from the MFYN Catalog).
   - **Image:** `MFYN_tracklist_NN.png` from the episode folder. If YouTube
     doesn't accept it, the run says so: add it by hand in YouTube Studio.

   The run's window and log list what went in per track, and which tracks
   had nothing.

### Your part

On YouTube, open the playlist, remove the videos you don't want, and add any
you found yourself. In the description, delete the `808 - VIDEO NOT FOUND`
lines for the tracks you found a video for. When it's ready, rename it if you like and set it to
**Public**: its link is the one for the Instagram Story's link sticker.

**Re-running is safe.** `MFYN_playlist_NN.json` in the episode folder keeps
the playlist's link and what was added. A finished playlist is left alone, so
the videos you removed stay removed. If a run stopped partway (YouTube's daily
quota, say), the next run adds the rest to the same playlist, without
searching again. To start over, delete the playlist on YouTube and the
`.json` file.

**Searching again for tracks with no video.** `--search-again` searches only
for the tracks that got no video, and adds what it finds at that track's
place in the running order. A video that was in the playlist before is never
added again, so what you removed stays removed. If it finds something, it
writes the description again with the shorter not-found list (keeping your
playlist title), so run it before you edit the description. Each searched track costs
about 200 of the 10,000 daily quota units.

## Running it

Usually from **MFYN – Make Episode Content**. On its own, from Command Prompt
in the repo folder:

```
python -m intake.playlist                  # the newest episode
python -m intake.playlist --episode NAME   # the episode whose folder name contains NAME
python -m intake.playlist --episode NAME --search-again   # tracks that got no video
```

## Setting it up

One time, before the first run:

1. In the [Google Cloud console](https://console.cloud.google.com/apis/library/youtube.googleapis.com?project=mfyn-library-agent),
   turn on **YouTube Data API v3** for `mfyn-library-agent`.
2. mfyn@ needs a YouTube channel, and YouTube must be turned on for
   nothingflatdigital.com in the Google Admin console (**Apps → Additional
   Google services → YouTube**).
3. Sign in to YouTube on the PC. In Command Prompt:
   ```
   cd C:\Users\admin\mfyn-process
   python -m intake.playlist --setup
   ```
   Choose mfyn@ in the browser. If mfyn@ has more than one channel, Google
   asks which one: choose MFYN's. The run prints the channel's name.

   This is a sign-in of its own (`youtube_token.json`), apart from the main one
   (`token.json`), because Google won't give the YouTube permission in the same
   sign-in as the Drive one ("scopes that cannot be requested together"). The
   main sign-in doesn't change.

Until then the run stops with `not signed in to YouTube`, and the rest of Make
Episode Content carries on.

## Troubleshooting

| Message | What to do |
|---|---|
| `not signed in to YouTube` | Do [Setting it up](#setting-it-up), step 3 (and steps 1 and 2 if not done) |
| `No Reaper project … found` | The episode folder needs its `.rpp`, named like Build Show's `2026_December.rpp` or starting with the air date like `20261105_…` (or be the only `.rpp` there) |
| `YouTube search for … failed` | Usually the daily quota (it resets at 09:00 Amsterdam time). Delete the playlist and the episode's `MFYN_playlist_NN.json`, and run again tomorrow |
| `Couldn't pick videos for …` | Claude Code failed for that artist, so their tracks have no videos. Add them by hand on YouTube |
| `Couldn't add … to the playlist` | Run again later; it adds the rest to the same playlist |
| `YouTube didn't take … as the playlist image` | Add `MFYN_tracklist_NN.png` by hand in YouTube Studio |

Still to check (in [#41](https://github.com/mfyn-radio/process/issues/41)):
whether someone else's live videos, which aren't tagged as music, play inside
the playlist in the YouTube Music app.
