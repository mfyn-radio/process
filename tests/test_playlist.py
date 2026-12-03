import pathlib
import datetime
import json
import types

from intake import catalog, config, episode, playlist, reaper
from test_catalog import MemoryTable
from test_reels import flac

RPP = '''<REAPER_PROJECT 0.1 "7.0"
  <TRACK {A}
    NAME voice
    MUTESOLO 0 0 0
    <ITEM
      POSITION 105.9
      NAME 01-voice.wav
      <SOURCE WAVE
        FILE "Media\\01-voice.wav"
      >
    >
  >
  <TRACK {B}
    NAME "skimp - hey alright - 05 Birdwatching"
    MUTESOLO 0 0 0
    <ITEM
      POSITION 358
      MUTE 0 0
      NAME "skimp - hey alright - 01 Hey Alright.flac"
      <SOURCE FLAC
        FILE "H:\\My Drive\\MFYN_Show_Archive\\5_11_2026- Old Name\\Tracks\\skimp - hey alright - 01 Hey Alright.flac"
      >
    >
    <ITEM
      POSITION 110
      MUTE 0 0
      NAME "skimp - hey alright - 05 Birdwatching.mp3"
      <SOURCE MP3
        FILE "H:\\My Drive\\MFYN_Show_Archive\\5_11_2026- Old Name\\Tracks\\skimp - hey alright - 05 Birdwatchi.mp3" 1
      >
    >
    <ITEM
      POSITION 500
      MUTE 1 0
      NAME "skimp - hey alright - 09 Cut.flac"
      <SOURCE FLAC
        FILE "x.flac"
      >
    >
  >
  <TRACK {C}
    NAME "Julia Set - volume one - 01 one"
    <ITEM
      POSITION 2283
      NAME "Julia Set - volume one - 01 one.flac"
      <SOURCE FLAC
        FILE "H:\\My Drive\\MFYN_Library\\Julia Set - volume one\\Julia Set - volume one - 01 one.flac"
      >
    >
    <ITEM
      POSITION 2286
      NAME "Julia Set - volume one - 01 one.flac"
      <SOURCE FLAC
        FILE "H:\\My Drive\\MFYN_Library\\Julia Set - volume one\\Julia Set - volume one - 01 one.flac"
      >
    >
  >
  <TRACK {D}
    NAME "ALIEN DINER"
    <ITEM
      POSITION 0
      NAME "ALIEN DINER - SONIC SODA - 01 snake obamna.flac"
      <SOURCE FLAC
        FILE "H:\\My Drive\\MFYN_Library\\Gone\\ALIEN DINER - SONIC SODA - 01 snake obamna.flac"
      >
    >
  >
>
'''


def make_episode(tmp_path, monkeypatch):
    monkeypatch.setattr(playlist.time, "sleep", lambda s: None)
    archive, lib = tmp_path / "archive", tmp_path / "library"
    folder = archive / "5_11_2026-Normal Show-Skramish"
    (folder / "Tracks").mkdir(parents=True)
    flac(folder / "Tracks" / "skimp - hey alright - 01 Hey Alright.flac", "skimp", "Hey Alright", "hey alright")
    flac(folder / "Tracks" / "skimp - hey alright - 05 Birdwatching.flac", "skimp", "Birdwatching", "hey alright")
    (lib / "Julia Set - volume one").mkdir(parents=True)
    flac(lib / "Julia Set - volume one" / "Julia Set - volume one - 01 one.flac", "Julia Set", "one", "volume one")
    (folder / "20261105_Music_For_Your_Neighbors-Skramz-ish.rpp").write_text(RPP, encoding="utf-8")
    (folder / "no.rpp").write_text("<REAPER_PROJECT\n>\n")
    monkeypatch.setattr(config, "SHOW_ARCHIVE_DIR", archive)
    monkeypatch.setattr(config, "LIBRARY_DIR", lib)
    return episode.parse(folder)


def test_running_order_from_the_reaper_project(tmp_path, monkeypatch):
    ep = make_episode(tmp_path, monkeypatch)
    assert reaper.project_for(ep).name.startswith("20261105_")
    plays = reaper.running_order(ep)
    assert [(p.artist, p.title, p.album) for p in plays] == [
        ("ALIEN DINER", "snake obamna", "SONIC SODA"),          # not on disk: from the item name
        ("skimp", "Birdwatching", "hey alright"),               # .mp3 in the project, a shorter name: found anyway
        ("skimp", "Hey Alright", "hey alright"),
        ("Julia Set", "one", "volume one"),                     # from the library, split item counted once
    ]


def test_names_and_values():
    assert reaper.value('"a b" 1') == "a b"
    assert reaper.value("`say \"hi\"`") == 'say "hi"'
    assert reaper.value("voice") == "voice"
    assert reaper.from_name("A - Album - With - Dash - 03 Song.flac") == ("A", "Album - With - Dash", "Song")
    assert playlist.video_id("https://music.youtube.com/watch?v=yJF7Tk7u3eI") == "yJF7Tk7u3eI"
    assert playlist.video_id("https://youtu.be/-H_nnPnQNhI?t=3") == "-H_nnPnQNhI"
    assert playlist.link("bkqSBJ4ISyM", "14:05") == "https://www.youtube.com/watch?v=bkqSBJ4ISyM&t=845s"


class Call:
    def __init__(self, result, log=None, entry=None):
        self.result, self.log, self.entry = result, log, entry

    def execute(self):
        if self.log is not None:
            self.log.append(self.entry)
        return self.result() if callable(self.result) else self.result


class FakeYouTube:
    def __init__(self, library):
        self.library, self.searches, self.calls, self.items = library, [], [], []
        self.fail_after = None
        self.positions = {}

    def search(self):
        def list_(part, q, type, maxResults):
            self.searches.append(q)
            hits = [v for v, info in self.library.items() if info["artist"].casefold() in q.casefold()]
            return Call({"items": [{"id": {"videoId": v}} for v in hits]})
        return types.SimpleNamespace(list=list_)

    def videos(self):
        def list_(part, id):
            return Call({"items": [{"id": v, "snippet": {"title": self.library[v]["title"],
                                                        "channelTitle": self.library[v]["channel"],
                                                        "description": "", "publishedAt": "2025-01-01T00:00:00Z"},
                                    "contentDetails": {"duration": "PT3M"}} for v in id.split(",")]})
        return types.SimpleNamespace(list=list_)

    def playlists(self):
        return types.SimpleNamespace(
            insert=lambda part, body: Call({"id": "PL123"}, self.calls, ("playlist", body)),
            list=lambda part, id: Call({"items": [{"id": id, "snippet": {"title": "MFYN - Renamed"}}]}),
            update=lambda part, body: Call({}, self.calls, ("update", body)))

    def playlistItems(self):
        def insert(part, body):
            vid = body["snippet"]["resourceId"]["videoId"]
            if self.fail_after is not None and len(self.items) >= self.fail_after:
                def boom():
                    raise RuntimeError("quotaExceeded")
                return Call(boom)
            position = body["snippet"].get("position")
            if position is not None:
                self.positions[vid] = position
            put = (lambda: self.items.append(vid)) if position is None else (lambda: self.items.insert(position, vid))
            return Call(lambda: put() or {}, self.calls, ("item", vid))

        def list_(part, playlistId, maxResults, pageToken=None):
            return Call({"items": [{"snippet": {"resourceId": {"videoId": v}}} for v in self.items]})
        return types.SimpleNamespace(insert=insert, list=list_)

    def playlistImages(self):
        return types.SimpleNamespace(insert=lambda part, body, media_body: Call({}, self.calls, ("image", body)))


LIBRARY = {
    "liveskimp01": {"artist": "skimp", "title": "skimp - Birdwatching live at Cool Beans", "channel": "chris sloan"},
    "topicskimp1": {"artist": "skimp", "title": "Birdwatching", "channel": "skimp - Topic"},
    "topicjulia1": {"artist": "Julia Set", "title": "one", "channel": "Julia Set - Topic"},
    "fullsetsk01": {"artist": "skimp", "title": "skimp full set", "channel": "skimp"},
    "mvjulia0001": {"artist": "Julia Set", "title": "Julia Set - one (official video)", "channel": "Some Label"},
}


def fake_judge(artist, plays, found, info):
    picks = {
        "skimp": [
            # Birdwatching: official listed first by Claude, but band's own and other live go first.
            {"number": 2, "options": [
                {"tier": 4, "video_id": "topicskimp1", "start": None, "note": ""},
                {"tier": 2, "video_id": "liveskimp01", "start": None, "note": "Cool Beans 2022"},
                {"tier": 1, "video_id": "fullsetsk01", "start": None, "note": "full set"},
                {"tier": 2, "video_id": "invented123", "start": None, "note": "made up"}]},
            {"number": 3, "options": [{"tier": 1, "video_id": "fullsetsk01", "start": "4:10", "note": "full set"}]},
        ],
        # The label's music video goes before the Topic track.
        "Julia Set": [{"number": 4, "options": [
            {"tier": 4, "video_id": "topicjulia1", "start": None, "note": ""},
            {"tier": 3, "video_id": "mvjulia0001", "start": None, "note": "official video, label"}]}],
    }
    return picks.get(artist, [])


class Catalog:
    def __init__(self):
        self.artists = MemoryTable(catalog.ARTISTS, "Artist", ("Tags",),
                                   [{"Artist": "skimp", "Bandcamp page": "https://skimp.bandcamp.com"},
                                    {"Artist": "ALIEN DINER", "Bandcamp page": "https://aliendiner.bandcamp.com"}])
        self.releases = MemoryTable(catalog.RELEASES, ("Album", "Artist"), ("Tags",),
                                    [{"Album": "volume one", "Artist": "Julia Set",
                                      "Album link": "https://juliaset.bandcamp.com/album/volume-one"}])


def run_for(ep, cat, yt):
    return playlist.for_episode(ep, ask=lambda q: "", say=lambda *a: None, cat=cat, youtube=yt, judge=fake_judge)


def test_one_run_makes_the_playlist_with_every_option(tmp_path, monkeypatch):
    ep = make_episode(tmp_path, monkeypatch)
    (ep.folder / "MFYN_tracklist_03.png").write_bytes(b"png")
    cat, yt = Catalog(), FakeYouTube(LIBRARY)

    ok, summary = run_for(ep, cat, yt)
    assert ok, summary
    assert len(yt.searches) == 7          # one live search per artist (3), one per track (4)
    # Running order, best tier first within a track, a full set once, the made-up id left out.
    assert yt.items == ["fullsetsk01", "liveskimp01", "topicskimp1", "mvjulia0001", "topicjulia1"]
    kind, body = yt.calls[0]
    assert kind == "playlist"
    assert body["snippet"]["title"] == "MFYN - November 2026 (draft)"
    assert body["snippet"]["description"] == (
        "Music for Your Neighbors track list aired 5 November 2026, broadcasted from the independent Radio Worm "
        "in Rotterdam, NL.\n\n808 - VIDEO NOT FOUND\nALIEN DINER - snake obamna: https://aliendiner.bandcamp.com")
    assert body["status"]["privacyStatus"] == "private"
    assert ("image", {"snippet": {"playlistId": "PL123", "type": "hero"}}) in yt.calls
    assert "5 video(s) for 3 of 4 track(s)" in summary

    state = json.loads((ep.folder / "MFYN_playlist_03.json").read_text())
    assert state["playlist"] == "https://www.youtube.com/playlist?list=PL123"
    assert state["tracks"][0]["options"] == []                       # ALIEN DINER: nothing found
    assert [o["kind"] for o in state["tracks"][1]["options"]] == ["band's own live", "someone else's live",
                                                                   "official track"]
    assert state["tracks"][2]["options"][0]["link"].endswith("&t=250s")

    # A second run leaves the finished playlist alone: no searches, nothing re-added.
    calls = len(yt.calls)
    ok, summary = run_for(ep, cat, yt)
    assert ok and summary.startswith("already made") and len(yt.calls) == calls and len(yt.searches) == 7


def test_a_stopped_run_is_topped_up_later(tmp_path, monkeypatch):
    ep = make_episode(tmp_path, monkeypatch)
    cat, yt = Catalog(), FakeYouTube(LIBRARY)
    yt.fail_after = 1
    ok, summary = run_for(ep, cat, yt)
    assert not ok and "0 video(s) added, then stopped" not in summary and "then stopped" in summary
    yt.fail_after = None
    ok, summary = run_for(ep, cat, yt)
    assert ok and yt.items == ["fullsetsk01", "liveskimp01", "topicskimp1", "mvjulia0001", "topicjulia1"]
    assert len([c for c in yt.calls if c[0] == "playlist"]) == 1
    assert len(yt.searches) == 7          # not searched again


def test_works_without_the_catalog(tmp_path, monkeypatch):
    ep = make_episode(tmp_path, monkeypatch)
    yt = FakeYouTube(LIBRARY)
    ok, _ = run_for(ep, None, yt)
    assert ok and yt.calls[0][1]["snippet"]["description"].endswith("808 - VIDEO NOT FOUND\nALIEN DINER - snake obamna")


def test_no_reaper_project(tmp_path, monkeypatch):
    ep = make_episode(tmp_path, monkeypatch)
    for p in ep.folder.glob("*.rpp"):
        p.unlink()
    ok, summary = playlist.for_episode(ep, cat=Catalog(), youtube=FakeYouTube({}), say=lambda *a: None)
    assert not ok and "Reaper project not found" in summary


def test_nothing_found_makes_no_playlist(tmp_path, monkeypatch):
    ep = make_episode(tmp_path, monkeypatch)
    yt = FakeYouTube({})
    ok, summary = playlist.for_episode(ep, cat=Catalog(), youtube=yt, say=lambda *a: None, judge=fake_judge)
    assert not ok and summary == "no videos found" and not yt.calls
    assert not (ep.folder / "MFYN_playlist_03.json").exists()


def test_claude_reply_is_read(tmp_path):
    reply = {"is_error": False, "structured_output": {"tracks": [{"number": 6, "options": []}]}}
    seen = {}

    def fake_run(cmd, input, **kw):
        seen["cmd"], seen["input"] = cmd, input
        return types.SimpleNamespace(returncode=0, stdout=json.dumps(reply), stderr="")
    play = reaper.Play(0, "Squee", "wasted", "squee")
    picks = playlist.ask_claude("Squee", [(6, play)], {"x": {"id": "x"}}, "Bandcamp page: q", run=fake_run,
                                claude="claude")
    assert picks == [{"number": 6, "options": []}]
    assert "6. wasted (from squee)" in seen["input"] and "--json-schema" in seen["cmd"]


def test_description_has_no_angle_brackets(tmp_path):
    ep = episode.Episode(tmp_path, datetime.date(2026, 11, 5), "x")
    state = {"tracks": [{"artist": "<A>", "title": "t", "bandcamp": "", "options": []}]}
    assert "<" not in playlist.description(ep, state)


def test_youtube_has_its_own_sign_in(tmp_path, monkeypatch):
    import pytest
    from intake import google_auth
    # Google refuses youtube together with drive.file, so the main sign-in never asks for it.
    assert google_auth.YOUTUBE not in google_auth.SCOPES
    monkeypatch.setattr(config, "YOUTUBE_TOKEN_FILE", tmp_path / "youtube_token.json")
    with pytest.raises(SystemExit, match="python -m intake.playlist --setup"):
        google_auth.youtube_credentials()


def test_build_shows_project_name_is_found(tmp_path, monkeypatch):
    ep = make_episode(tmp_path, monkeypatch)
    (ep.folder / "20261105_Music_For_Your_Neighbors-Skramz-ish.rpp").rename(ep.folder / "2026_November.rpp")
    (ep.folder / "other.rpp").write_text("<REAPER_PROJECT\n>\n")
    assert reaper.project_for(ep).name == "2026_November.rpp"


class HttpErr(Exception):
    def __init__(self, status, reason=""):
        super().__init__(f"HttpError {status} {reason}")
        self.resp = types.SimpleNamespace(status=status)
        self.error_details = [{"reason": reason}]


def test_passing_errors_are_retried_and_gone_videos_left_out(tmp_path, monkeypatch):
    ep = make_episode(tmp_path, monkeypatch)
    yt = FakeYouTube(LIBRARY)
    real = yt.playlistItems
    hiccups = {"fullsetsk01": 2}          # the first video is aborted twice (409), then goes in

    def items():
        ns = real()

        def insert(part, body):
            vid = body["snippet"]["resourceId"]["videoId"]
            if hiccups.get(vid):
                hiccups[vid] -= 1
                def boom():
                    raise HttpErr(409, "SERVICE_UNAVAILABLE")
                return Call(boom)
            if vid == "topicskimp1":            # made private since the search
                def gone():
                    raise HttpErr(404, "videoNotFound")
                return Call(gone)
            return ns.insert(part, body)
        return types.SimpleNamespace(insert=insert)
    yt.playlistItems = items
    ok, summary = run_for(ep, Catalog(), yt)
    assert ok, summary
    assert yt.items == ["fullsetsk01", "liveskimp01", "mvjulia0001", "topicjulia1"]
    assert "4 video(s)" in summary and "1 left out" in summary
    state = json.loads((ep.folder / "MFYN_playlist_03.json").read_text())
    assert state["skipped"] == ["topicskimp1"]
    ok, summary = run_for(ep, Catalog(), yt)
    assert summary.startswith("already made")


def test_quota_stops_the_run(tmp_path, monkeypatch):
    ep = make_episode(tmp_path, monkeypatch)
    yt = FakeYouTube(LIBRARY)

    def items():
        def insert(part, body):
            def boom():
                raise HttpErr(403, "quotaExceeded")
            return Call(boom)
        return types.SimpleNamespace(insert=insert)
    yt.playlistItems = items
    ok, summary = run_for(ep, Catalog(), yt)
    assert not ok and "then stopped" in summary


def test_cover_is_set_on_a_later_run_if_the_first_stopped_early(tmp_path, monkeypatch):
    ep = make_episode(tmp_path, monkeypatch)
    (ep.folder / "MFYN_tracklist_03.png").write_bytes(b"png")
    yt = FakeYouTube(LIBRARY)
    yt.fail_after = 0
    ok, _ = run_for(ep, Catalog(), yt)
    assert not ok and not any(c[0] == "image" for c in yt.calls)
    yt.fail_after = None
    ok, _ = run_for(ep, Catalog(), yt)
    assert ok and any(c[0] == "image" for c in yt.calls)


def test_a_big_cover_is_sent_as_a_smaller_jpeg(tmp_path, monkeypatch):
    big = tmp_path / "MFYN_tracklist_04.png"
    big.write_bytes(b"x" * (playlist.COVER_LIMIT + 1))
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/ffmpeg")

    def fake_ffmpeg(cmd, **kw):
        quality = int(cmd[cmd.index("-q:v") + 1])
        # quality 3 is still too big, 6 fits
        (pathlib.Path(cmd[-1])).write_bytes(b"j" * (playlist.COVER_LIMIT + 10 if quality == 3 else 1000))
        return types.SimpleNamespace(returncode=0)
    out = playlist.small_cover(big, tmp_path, run=fake_ffmpeg)
    assert out.suffix == ".jpg" and out.stat().st_size == 1000
    assert big.stat().st_size == playlist.COVER_LIMIT + 1     # the original isn't touched


def test_search_again_fills_tracks_with_no_video_in_place(tmp_path, monkeypatch):
    ep = make_episode(tmp_path, monkeypatch)
    cat, yt = Catalog(), FakeYouTube(LIBRARY)
    ok, _ = run_for(ep, cat, yt)
    assert ok
    # You removed the band's own full set on YouTube; it must not come back.
    yt.items.remove("fullsetsk01")
    # A video of ALIEN DINER (track 1) turns up now.
    yt.library["alienmv0001"] = {"artist": "ALIEN DINER", "title": "snake obamna (video)", "channel": "ALIEN DINER"}

    def judge(artist, plays, found, info):
        if artist == "ALIEN DINER":
            return [{"number": 1, "options": [{"tier": 3, "video_id": "alienmv0001", "start": None, "note": "video"}]}]
        return fake_judge(artist, plays, found, info)

    searches = len(yt.searches)
    ok, summary = playlist.for_episode(ep, ask=lambda q: "", say=lambda *a: None, cat=cat, youtube=yt,
                                       judge=judge, again=True)
    assert ok, summary
    assert "1 new video(s) for 1 of 1 track(s)" in summary
    assert len(yt.searches) == searches + 2        # only ALIEN DINER: live search + its one track
    assert yt.positions["alienmv0001"] == 0        # first in the running order
    assert yt.items == ["alienmv0001", "liveskimp01", "topicskimp1", "mvjulia0001", "topicjulia1"]
    state = json.loads((ep.folder / "MFYN_playlist_03.json").read_text())
    assert state["tracks"][0]["options"][0]["video"] == "alienmv0001"
    assert "alienmv0001" in state["added"]
    kind, body = [c for c in yt.calls if c[0] == "update"][-1]
    assert body["snippet"]["title"] == "MFYN - Renamed"                    # your title is kept
    assert body["snippet"]["description"].endswith("808 - VIDEO NOT FOUND")   # nothing missing now

    # Again: every track has a video now, nothing is searched.
    ok, summary = playlist.for_episode(ep, ask=lambda q: "", say=lambda *a: None, cat=cat, youtube=yt,
                                       judge=judge, again=True)
    assert ok and summary.startswith("every track already has a video")
    assert len(yt.searches) == searches + 2


def test_place_for_keeps_running_order():
    first = {"a": 1, "b": 2, "c": 4}
    assert playlist.place_for(["a", "b", "c"], 3, first) == 2
    assert playlist.place_for(["a", "mine", "c"], 3, first) == 2     # a hand-added video stays with "a"
    assert playlist.place_for(["c"], 1, first) == 0
