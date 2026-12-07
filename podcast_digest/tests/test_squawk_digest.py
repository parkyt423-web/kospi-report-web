"""
외부 API 호출 없이 돌아가는 단위 테스트.
가짜 RSS 피드로 에피소드 선별 로직을, 고정 입력으로 메시지 포맷팅을 검증한다.
"""
import json
import sys
from pathlib import Path

import feedparser
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
import squawk_digest as sd  # noqa: E402


@pytest.fixture(autouse=True)
def isolate_state_paths(tmp_path, monkeypatch):
    """테스트가 실제 프로덕션 processed.json / digests/를 건드리지 않도록 경로를 격리한다."""
    monkeypatch.setattr(sd, "PROCESSED_PATH", tmp_path / "processed.json")
    monkeypatch.setattr(sd, "DIGESTS_DIR", tmp_path / "digests")

FAKE_FEED_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">
<channel>
<item>
  <title>Newest Episode</title>
  <guid>guid-newest</guid>
  <pubDate>Sat, 06 Dec 2026 12:10:00 +0000</pubDate>
  <itunes:duration>32:15</itunes:duration>
  <description>&lt;p&gt;desc newest&lt;/p&gt;</description>
  <enclosure url="http://example.com/ep-newest.mp3" type="audio/mpeg" length="123"/>
</item>
<item>
  <title>Middle Episode</title>
  <guid>guid-middle</guid>
  <pubDate>Fri, 05 Dec 2026 12:10:00 +0000</pubDate>
  <itunes:duration>1920</itunes:duration>
  <description>desc middle</description>
  <enclosure url="http://example.com/ep-middle.mp3" type="audio/mpeg" length="123"/>
</item>
<item>
  <title>Oldest Episode</title>
  <guid>guid-oldest</guid>
  <pubDate>Thu, 04 Dec 2026 12:10:00 +0000</pubDate>
  <itunes:duration>1:05:00</itunes:duration>
  <description>desc oldest</description>
  <enclosure url="http://example.com/ep-oldest.mp3" type="audio/mpeg" length="123"/>
</item>
</channel>
</rss>
"""


def _patch_feed(monkeypatch):
    parsed = feedparser.parse(FAKE_FEED_XML)
    monkeypatch.setattr(sd.feedparser, "parse", lambda url: parsed)


def test_first_run_only_processes_latest(monkeypatch):
    _patch_feed(monkeypatch)
    processed = {"guids": [], "count": 0}
    result = sd.select_new_episodes("http://fake", processed)

    assert [e["title"] for e in result] == ["Newest Episode"]
    # 나머지 과거 에피소드는 처리한 것으로 표시됨
    assert "guid-middle" in processed["guids"]
    assert "guid-oldest" in processed["guids"]
    assert "guid-newest" not in processed["guids"]


def test_first_run_trim_keeps_most_recent_guids(monkeypatch):
    """회귀 테스트: MAX_RECENT_GUIDS를 넘는 대형 피드에서 첫 실행 후 trim이
    '가장 오래된' 쪽이 아니라 '가장 최근' 쪽을 남겨야 한다.
    (append 순서가 반대였던 버그 — 최신 에피소드가 전부 날아가 옛날 에피소드가
    "새 에피소드"로 재처리되는 사고가 있었음)"""
    n = sd.MAX_RECENT_GUIDS + 50
    fake_entries = [{"id": f"guid-{i}", "title": f"Episode {i}"} for i in range(n)]
    # entries[0]이 최신 — 번호가 클수록 최신이라고 가정, 역순으로 구성
    fake_entries = list(reversed(fake_entries))  # entries[0] = Episode n-1 (최신)

    monkeypatch.setattr(sd.feedparser, "parse", lambda url: type("F", (), {"entries": fake_entries})())

    processed = {"guids": [], "count": 0}
    result = sd.select_new_episodes("http://fake", processed)
    sd.save_all_processed({"show": processed})
    reloaded = sd.load_all_processed()["show"]

    assert [e["title"] for e in result] == [f"Episode {n - 1}"]  # 최신 1편만 처리 대상
    # 두 번째로 최신인 에피소드(바로 다음 실행에서 또 안 집혀야 할 것)는 살아있어야 한다
    assert "guid-" + str(n - 2) in reloaded["guids"]
    # 가장 오래된 에피소드는 trim으로 잘려나가는 게 정상(용량 제한)
    assert "guid-0" not in reloaded["guids"]


def test_new_episodes_returned_oldest_first(monkeypatch):
    _patch_feed(monkeypatch)
    processed = {"guids": ["guid-oldest"], "count": 1}
    result = sd.select_new_episodes("http://fake", processed)

    assert [e["title"] for e in result] == ["Middle Episode", "Newest Episode"]


def test_duplicates_excluded(monkeypatch):
    _patch_feed(monkeypatch)
    processed = {"guids": ["guid-oldest", "guid-middle", "guid-newest"], "count": 3}
    result = sd.select_new_episodes("http://fake", processed)

    assert result == []


def test_max_episodes_cap(monkeypatch):
    _patch_feed(monkeypatch)
    sd.MAX_EPISODES = 1
    try:
        processed = {"guids": ["guid-oldest"], "count": 1}
        result = sd.select_new_episodes("http://fake", processed)
        assert [e["title"] for e in result] == ["Middle Episode"]
    finally:
        sd.MAX_EPISODES = 2


def test_parse_duration_seconds_only():
    assert sd.parse_duration_to_minutes("1920") == 32


def test_parse_duration_mmss():
    assert sd.parse_duration_to_minutes("32:15") == 32


def test_parse_duration_hhmmss():
    assert sd.parse_duration_to_minutes("1:05:00") == 65


def test_build_message_format_and_escaping():
    msg = sd.build_message(
        count=1,
        show_emoji="☕",
        show_name="Squawk Pod",
        title="A & B <Test>",
        summary_text="line1 & more\n\nline2 <tag>",
        link="https://example.com/ep",
        dt_str="12/05 21:00",
        minutes=32,
    )
    lines = msg.split("\n")
    assert lines[0] == "1편"
    assert lines[1] == "☕ CNBC Squawk Pod"
    assert lines[2] == "<b>A &amp; B &lt;Test&gt;</b>"
    assert lines[3] == '<a href="https://example.com/ep">12/05 21:00 · 32분</a>'
    assert "line1 &amp; more" in msg
    assert "line2 &lt;tag&gt;" in msg


def test_build_message_without_link():
    msg = sd.build_message(
        count=2, show_emoji="💰", show_name="Fast Money", title="T",
        summary_text="s", link=None, dt_str="12/05 21:00", minutes=10,
    )
    assert "💰 CNBC Fast Money" in msg
    assert "12/05 21:00 · 10분" in msg
    assert "<a href=" not in msg


def test_per_show_processed_roundtrip():
    all_processed = {"squawk_pod": {"guids": ["a", "b"], "count": 3}}
    sd.save_all_processed(all_processed)
    loaded = sd.load_all_processed()
    assert loaded == {"squawk_pod": {"guids": ["a", "b"], "count": 3}}


def test_save_digest_json_writes_per_show_file():
    sd.save_digest_json("fast_money", {
        "guid": "ep-1", "title": "T", "link": None,
        "date_kst": "12/05 21:00", "minutes": 10, "summary": "s",
    })
    files = list((sd.DIGESTS_DIR / "fast_money").glob("*.json"))
    assert len(files) == 1
    saved = json.loads(files[0].read_text(encoding="utf-8"))
    assert saved["title"] == "T"


def test_placeholder_title_numeric_detected():
    assert sd._looks_like_placeholder_title("022222", "Morning Call") is True


def test_placeholder_title_show_name_plus_date_detected():
    assert sd._looks_like_placeholder_title("Fast Money 01/31/19", "Fast Money") is True


def test_real_title_not_flagged_as_placeholder():
    assert sd._looks_like_placeholder_title(
        "NVIDIA 10Q Delay, AI Sell-Off and Bitcoin Breakdown", "Fast Money"
    ) is False


def test_split_message_under_limit():
    assert sd.split_message("short text") == ["short text"]


def test_split_message_over_limit():
    para = "x" * 1000
    text = "\n\n".join([para] * 5)  # 5000+ chars
    chunks = sd.split_message(text, limit=3900)
    assert len(chunks) > 1
    assert all(len(c) <= 3900 for c in chunks)
    assert "".join(chunks).replace("\n\n", "") .count("x") == 5000
