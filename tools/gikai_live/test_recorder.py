"""tools/gikai_live/recorder.py の試験。頁と HLS の読み方、区切りの取り方（抜け・重なり・続き）、まとめ方。"""

from __future__ import annotations

import base64
import json
import shutil
import subprocess
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import recorder as r  # noqa: E402

BASE = "https://kawasaki-city.stream.jfit.co.jp/"


def bm_page(data: dict, playtext: str = "") -> str:
    encoded = base64.b64encode(json.dumps(data).encode()).decode()
    text = f'<div class="playtext">{playtext}</div>' if playtext else ""
    return f'<div id="bm_data" class="var-hidden" hidden>{encoded}</div>\n{text}'


def test_parse_live_rooms() -> None:
    # 2025-03-13 の川崎市（常任委員会 5 つ）と、2023 年の形（画像のボタン）。
    page = """
        <p class="stream__item"><a href="/?tpl=play_live&amp;room_id=3" class="btn btn--live">総務委員会</a></p>
        <p class="stream__item"><a href="/?tpl=play_live&amp;room_id=4" class="btn btn--live">文教委員会</a></p>
        <a href="/?tpl=play_live&amp;room_id=1"><img src="/image/top_button_live_over_off.png" alt="生中継を見る" /></a>
        <a href="/?tpl=kaigi_list" class="btn btn--vod">会議名から選ぶ</a>
        <a href="/?tpl=play_live&amp;room_id=3">重ね</a>
    """
    assert r.parse_live_rooms(page) == [(1, "生中継を見る"), (3, "総務委員会"), (4, "文教委員会")]
    assert r.parse_live_rooms('<span class="btn btn--no-live">生中継を見る</span>') == []


def test_parse_live_page_bitmovin() -> None:
    data = {"isLive": True, "title": "aichi-pref_live_20261204090259028",
            "playerSetting": {"source": "//aichi-pref.stream.jfit.co.jp/?tpl=contentsource&title=x&islive=true"}}
    page = r.parse_live_page(bm_page(data, "令和８年１２月定例議会<br>\n１２月４日（金）　一般質問"), BASE)
    assert page.is_live and page.stream_title == data["title"]
    assert page.sources == ["https://aichi-pref.stream.jfit.co.jp/?tpl=contentsource&title=x&islive=true"]
    assert page.playtext == "令和８年１２月定例議会\n１２月４日（金） 一般質問"
    assert page.title == "令和８年１２月定例議会"
    # 録画（isLive が偽）と、中継の無い頁。
    assert not r.parse_live_page(bm_page({**data, "isLive": False}), BASE).is_live
    assert not r.parse_live_page('<p class="content__mes--no-live">現在、生中継は行っておりません。</p>', BASE).is_live


def test_parse_live_page_shaka() -> None:
    page = """<video data-islive="true"><source src="https://castliveejedge.stream.jfit.co.jp/a/index.qfm/manifest(format=m3u8-cmaf)" type='application/x-mpegURL'>
        <source src="https://castlivewjedge.stream.jfit.co.jp/b/index.qfm/manifest(format=m3u8-cmaf)" type='application/x-mpegURL'></video>
        <div class="playtext">令和7年3月委員会　3月13日（木）　午前10時<br />総務委員会</div>"""
    live = r.parse_live_page(page, BASE)
    assert live.is_live and len(live.sources) == 2 and live.title == "令和7年3月委員会 3月13日（木） 午前10時"


def test_hls_urls_from_contentsource() -> None:
    live = ('[{"StreamingProtocol":"Hls","Source":"https:\\/\\/castliveejedge.stream.jfit.co.jp\\/a\\/index.qfm\\/manifest(format=m3u8-cmaf)"},'
            '{"StreamingProtocol":"Dash","Source":"https:\\/\\/castliveejedge.stream.jfit.co.jp\\/a\\/index.qfm\\/manifest(format=mpd-time-cmaf)"},'
            '{"StreamingProtocol":"Hls","Source":"https:\\/\\/castlivewjedge.stream.jfit.co.jp\\/b\\/index.qfm\\/manifest(format=m3u8-cmaf)"}]')
    assert r.hls_urls_from_contentsource(live, BASE) == [
        "https://castliveejedge.stream.jfit.co.jp/a/index.qfm/manifest(format=m3u8-cmaf)",
        "https://castlivewjedge.stream.jfit.co.jp/b/index.qfm/manifest(format=m3u8-cmaf)",
    ]
    vod = '[{"StreamingProtocol":"Hls","Source":"\\/\\/s3.gikai11.hotstreaming.info\\/kawasaki-city\\/x\\/x.m3u8"}]'
    assert r.hls_urls_from_contentsource(vod, BASE) == ["https://s3.gikai11.hotstreaming.info/kawasaki-city/x/x.m3u8"]


def test_choose_media_playlist() -> None:
    master_url = "https://castliveejedge.stream.jfit.co.jp/a/index.qfm/manifest(format=m3u8-cmaf)"
    master = """#EXTM3U
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="mp4a.40.2-96000-48000-1",NAME="QAA",DEFAULT=YES,AUTOSELECT=YES,LANGUAGE="qaa",CHANNELS="1",URI="aichi-pref_live_r00_AAC.m3u8"
#EXT-X-STREAM-INF:BANDWIDTH=532078,RESOLUTION=640x360,CODECS="avc1.4dc016,mp4a.40.2",AUDIO="mp4a.40.2-96000-48000-1"
aichi-pref_live_r00_H264.m3u8
"""
    assert r.choose_media_playlist(master, master_url) == (
        "https://castliveejedge.stream.jfit.co.jp/a/index.qfm/aichi-pref_live_r00_AAC.m3u8", True)
    variants = """#EXTM3U
#EXT-X-STREAM-INF:BANDWIDTH=1500000,CODECS="avc1.4d401f,mp4a.40.2"
high/index.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=400000,CODECS="avc1.4d401f,mp4a.40.2"
low/index.m3u8
"""
    assert r.choose_media_playlist(variants, "https://example.jp/live/playlist.m3u8") == ("https://example.jp/live/low/index.m3u8", False)
    media = "#EXTM3U\n#EXT-X-TARGETDURATION:11\n#EXTINF:10.0,\na-000.ts\n"
    assert r.choose_media_playlist(media, "https://example.jp/a.m3u8") == ("https://example.jp/a.m3u8", False)
    with pytest.raises(ValueError):
        r.choose_media_playlist("#EXTM3U\n", "https://example.jp/a.m3u8")


def test_parse_media_playlist() -> None:
    text = """#EXTM3U
#EXT-X-TARGETDURATION:3
#EXT-X-MEDIA-SEQUENCE:3018
#EXT-X-MAP:URI="init-a.m4s"
#EXT-X-PROGRAM-DATE-TIME:2026-12-04T01:43:44.563Z
#EXTINF:2.000000,
audio-t_1.m4s
#EXTINF:2.000000,
audio-t_2.m4s
#EXT-X-DISCONTINUITY
#EXT-X-MAP:URI="init-b.m4s"
#EXTINF:1.5,
audio-t_3.m4s
#EXT-X-ENDLIST
"""
    playlist = r.parse_media_playlist(text, "https://example.jp/x/audio.m3u8")
    assert playlist.target == 3 and playlist.ended
    assert [segment.seq for segment in playlist.segments] == [3018, 3019, 3020]
    first, second, third = playlist.segments
    assert first.url == "https://example.jp/x/audio-t_1.m4s" and first.init == "https://example.jp/x/init-a.m4s"
    assert first.pdt == datetime.fromisoformat("2026-12-04T10:43:44.563+09:00")
    assert second.pdt == first.pdt + timedelta(seconds=2) and not second.discontinuity
    assert third.discontinuity and third.init == "https://example.jp/x/init-b.m4s" and third.duration == 1.5
    with pytest.raises(ValueError):
        r.parse_media_playlist('#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="k"\n#EXTINF:2,\na.ts\n', "https://example.jp/a.m3u8")


class FakeServer:
    """生中継の窓（番号の続く区切り）を作って、recorder.fetch の代わりに答える。"""

    def __init__(self, base: str = "https://edge.example.jp/a/") -> None:
        self.base = base
        self.start = datetime.fromisoformat("2026-12-10T10:00:00+09:00")
        self.fetched: list[str] = []
        self.missing: set[int] = set()

    def playlist(self, first: int, last: int, *, ended: bool = False) -> r.MediaPlaylist:
        lines = ["#EXTM3U", "#EXT-X-TARGETDURATION:2", f"#EXT-X-MEDIA-SEQUENCE:{first}", '#EXT-X-MAP:URI="init.m4s"',
                 f"#EXT-X-PROGRAM-DATE-TIME:{(self.start + timedelta(seconds=2 * first)).isoformat()}"]
        for seq in range(first, last + 1):
            lines += ["#EXTINF:2.0,", f"seg-{seq}.m4s"]
        if ended:
            lines.append("#EXT-X-ENDLIST")
        return r.parse_media_playlist("\n".join(lines), self.base + "audio.m3u8")

    def fetch(self, url: str, **_: object) -> bytes:
        self.fetched.append(url)
        name = url.rsplit("/", 1)[1]
        if name == "init.m4s":
            return b"INIT"
        seq = int(name[4:-4])
        if seq in self.missing:
            raise r.HttpError(url, 404)
        return f"[{seq}]".encode()


def new_recorder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, server: FakeServer) -> r.RoomRecorder:
    monkeypatch.setattr(r, "fetch", server.fetch)
    source = {"id": "14130", "name": "川崎市議会", "base": BASE}
    page = r.LivePage(True, "kawasaki-city_live", ["https://example.jp/cs"], "令和8年12月委員会\n総務委員会")
    recorder = r.RoomRecorder(tmp_path, source, 3, "総務委員会", page, threading.Event())
    recorder.open_session()
    return recorder


def test_take_follows_window_and_records_gaps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    server = FakeServer()
    recorder = new_recorder(tmp_path, monkeypatch, server)
    media = server.base + "audio.m3u8"
    assert recorder.take(server.playlist(100, 104), media, True) == 5     # 窓の頭から取る
    assert recorder.take(server.playlist(102, 106), media, True) == 2     # 重ねない
    server.missing = {108}
    assert recorder.take(server.playlist(110, 112), media, True) == 3     # 107〜109 が窓から落ちた
    assert recorder.take(server.playlist(111, 114), media, True) == 2
    assert recorder.directory is not None
    part = (recorder.directory / "part-001.mp4").read_bytes()
    assert part == b"INIT" + b"".join(f"[{seq}]".encode() for seq in [100, 101, 102, 103, 104, 105, 106, 110, 111, 112, 113, 114])
    assert [gap["seconds"] for gap in recorder.meta["gaps"]] == [6.0]
    assert recorder.meta["segments"] == 12 and recorder.meta["duration"] == 24.0
    lines = [json.loads(line) for line in (recorder.directory / "segments.jsonl").read_text(encoding="utf-8").splitlines()]
    assert lines[0] == {"part": "part-001.mp4", "offset": 4, "bytes": 5, "seq": 100, "duration": 2.0,
                        "pdt": "2026-12-10T10:03:20.000+09:00"}
    # 区切りが 404 なら飛ばして抜けに数える。
    server.missing = {116}
    assert recorder.take(server.playlist(115, 117), media, True) == 2
    assert [gap["reason"] for gap in recorder.meta["gaps"]] == ["窓から落ちた", "区切りが取れない"]


def test_switching_source_uses_program_date_time(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    server = FakeServer()
    recorder = new_recorder(tmp_path, monkeypatch, server)
    recorder.take(server.playlist(100, 104), server.base + "audio.m3u8", True)
    west = FakeServer("https://west.example.jp/b/")
    west.start -= timedelta(seconds=100)  # 西は同じ時刻を 50 大きい番号で出す（西の 151 = 東の 101）
    monkeypatch.setattr(r, "fetch", west.fetch)
    # 番号ではなく配信の時刻で比べ、東で取った 100〜104 と重なる西の 151〜154 は取らない。
    assert recorder.take(west.playlist(151, 158), west.base + "audio.m3u8", True) == 4
    assert west.fetched == [west.base + name for name in ("seg-155.m4s", "init.m4s", "seg-156.m4s", "seg-157.m4s", "seg-158.m4s")]
    assert [part["name"] for part in recorder.meta["parts"]] == ["part-001.mp4", "part-002.mp4"]
    assert recorder.meta["gaps"] == []


def test_resume_after_restart_continues_without_overlap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    server = FakeServer()
    monkeypatch.setattr(r, "now_jst", lambda: datetime.fromisoformat("2026-12-10T10:00:30+09:00"))
    first = new_recorder(tmp_path, monkeypatch, server)
    media = server.base + "audio.m3u8"
    first.take(server.playlist(100, 104), media, True)
    monkeypatch.setattr(r, "finalize_audio", lambda directory, meta: 10.0)
    first.close()
    assert first.meta["status"] == "done"
    monkeypatch.setattr(r, "now_jst", lambda: datetime.fromisoformat("2026-12-10T10:05:00+09:00"))
    second = new_recorder(tmp_path, monkeypatch, server)
    assert second.directory == first.directory and second.meta["resumed"] == 1
    assert second.take(server.playlist(103, 108), media, True) == 4  # 105〜108 だけ
    assert [part["name"] for part in second.meta["parts"]] == ["part-001.mp4", "part-002.mp4"]
    assert second.meta["segments"] == 9 and second.meta["gaps"] == []
    events = [json.loads(line)["type"] for line in (second.directory / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    assert events == ["playtext", "end", "resume", "playtext"]


def test_find_resumable_rules(tmp_path: Path) -> None:
    now = datetime.fromisoformat("2026-12-10T13:00:00+09:00")
    directory = tmp_path / "14130" / "2026-12-10" / "room03-100000"
    directory.mkdir(parents=True)
    meta = {"status": "done", "ended_at": "2026-12-10T12:01:00+09:00", "title": "総務委員会"}
    r.write_json(directory / "meta.json", meta)
    assert r.find_resumable(tmp_path, "14130", 3, "総務委員会", now) == directory
    assert r.find_resumable(tmp_path, "14130", 3, "環境委員会", now) is None           # 会議が違う
    assert r.find_resumable(tmp_path, "14130", 4, "総務委員会", now) is None           # 部屋が違う
    assert r.find_resumable(tmp_path, "14130", 3, "総務委員会", now + timedelta(hours=2)) is None  # 間が空きすぎ
    r.write_json(directory / "meta.json", {**meta, "status": "failed"})
    assert r.find_resumable(tmp_path, "14130", 3, "総務委員会", now) is None


def test_load_sources_and_skip_rooms(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sources = r.load_sources(r.SOURCES_PATH)
    kawasaki = next(source for source in sources if source["id"] == "14130")
    assert kawasaki["base"] == BASE and 2 in kawasaki["skip_rooms"]
    pages = {
        BASE: '<a href="/?tpl=play_live&amp;room_id=1"><img alt="生中継を見る"></a>'
              '<a href="/?tpl=play_live&amp;room_id=2" class="btn btn--live">本会議（字幕付き）</a>'
              '<a href="/?tpl=play_live&amp;room_id=3" class="btn btn--live">総務委員会</a>'
              '<a href="/?tpl=play_live&amp;room_id=4" class="btn btn--live">文教委員会</a>',
        BASE + "?tpl=play_live&room_id=1": bm_page({"isLive": True, "playerSetting": {"source": "//x/?tpl=contentsource"}}),
        BASE + "?tpl=play_live&room_id=4": "現在、生中継は行っておりません。",
    }
    opened: list[str] = []

    def fake_fetch_text(url: str, **_: object) -> str:
        opened.append(url)
        return pages[url]

    monkeypatch.setattr(r, "fetch_text", fake_fetch_text)
    found = r.discover(kawasaki, {3})
    assert [(room, label) for room, label, _, _ in found] == [(1, "本会議")]
    assert opened == [BASE, BASE + "?tpl=play_live&room_id=1", BASE + "?tpl=play_live&room_id=4"]  # 2 は外し、3 は録っている
    bad = tmp_path / "sources.json"
    bad.write_text('[{"id": "../x", "base": "https://example.jp/"}]', encoding="utf-8")
    with pytest.raises(ValueError):
        r.load_sources(bad)


def test_settle_failed_single_part_skips_input_probe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    directory = tmp_path / "14130" / "2026-12-09" / "room01-100000"
    directory.mkdir(parents=True)
    part = directory / "part-001.mp4"
    part.write_bytes(b"recorded audio")
    ended_at = "2026-12-09T16:00:00+09:00"
    r.write_json(directory / "meta.json", {
        "status": "failed", "error": "まとめられない: ffprobe timed out",
        "ended_at": ended_at, "parts": [{"name": part.name}],
    })
    commands: list[list[str]] = []

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        commands.append(command)
        assert kwargs["timeout"] == 900
        if command[0] == "ffmpeg":
            assert command[command.index("-c:a") + 1] == "copy"
            Path(command[-1]).write_bytes(b"finalized audio")
            return subprocess.CompletedProcess(command, 0)
        # 完成した m4a の長さだけを調べる。part の形を調べたら失敗する。
        assert command[0] == "ffprobe"
        assert command[command.index("-show_entries") + 1] == "format=duration"
        assert command[-1] == str(directory / "audio.m4a")
        return subprocess.CompletedProcess(command, 0, stdout="21600.0\n")

    monkeypatch.setattr(r.subprocess, "run", fake_run)
    r.settle_unfinished(tmp_path)
    meta = r.read_json(directory / "meta.json")
    assert meta["status"] == "done" and meta["error"] is None
    assert meta["audio_duration"] == 21600.0 and meta["ended_at"] == ended_at
    assert (directory / "audio.m4a").read_bytes() == b"finalized audio"
    assert part.read_bytes() == b"recorded audio"
    event = json.loads((directory / "events.jsonl").read_text(encoding="utf-8"))
    assert event["type"] == "refinalize" and event["status"] == "done"
    r.settle_unfinished(tmp_path)
    assert [command[0] for command in commands] == ["ffmpeg", "ffprobe"]


@pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="ffmpeg が無い")
def test_finalize_audio_joins_parts(tmp_path: Path) -> None:
    def tone(name: str, seconds: int, rate: int, container: list[str]) -> None:
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate={rate}:duration={seconds}",
                        "-c:a", "aac", *container, str(tmp_path / name)], check=True)

    fmp4 = ["-movflags", "+frag_keyframe+empty_moov+default_base_moof", "-f", "mp4"]
    tone("part-001.mp4", 3, 48000, fmp4)
    tone("part-002.mp4", 2, 48000, fmp4)
    meta = {"parts": [{"name": "part-001.mp4"}, {"name": "part-002.mp4"}, {"name": "part-003.mp4"}]}
    assert r.finalize_audio(tmp_path, meta) == pytest.approx(5.0, abs=0.1)
    # 形が違う（標本化と入れ物）ときは作り直してつなぐ。
    tone("part-003.ts", 2, 44100, ["-f", "mpegts"])
    meta["parts"][2] = {"name": "part-003.ts"}
    assert r.finalize_audio(tmp_path, meta) == pytest.approx(7.0, abs=0.15)
    assert r.finalize_audio(tmp_path, {"parts": []}) is None
