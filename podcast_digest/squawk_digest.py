"""
CNBC 팟캐스트(Morning Call / Halftime Report / Squawk Pod / Fast Money)
신규 에피소드 자동 요약 → 텔레그램 전송 + 웹(kospi-report-web) 게시용 JSON 저장

흐름: RSS 확인 → 오디오 다운로드 → ffmpeg 압축/분할 → Groq Whisper 전사
     → Anthropic 요약 → 텔레그램 전송 → processed.json / digests/*.json 저장
"""
import hashlib
import html
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

import feedparser
import requests

# Windows 콘솔(cp949 등)에서 이모지 출력 시 print()가 죽는 것을 방지
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

KST = timezone(timedelta(hours=9))

SHOWS = [
    {"id": "1543643203", "slug": "morning_call", "name": "Morning Call", "emoji": "☀️"},
    {"id": "1480890290", "slug": "squawk_pod", "name": "Squawk Pod", "emoji": "☕"},
    {"id": "215529509", "slug": "fast_money", "name": "Fast Money", "emoji": "💰"},
]

MAX_EPISODES = int(os.environ.get("MAX_EPISODES", "2"))
DRY_RUN = os.environ.get("DRY_RUN") == "1"
CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-sonnet-5")

CHUNK_SECONDS = 1200  # 20분
MAX_RECENT_GUIDS = 2500  # 이 쇼들의 피드가 과거 에피소드를 수천 건까지 유지해서 여유있게 잡음
TELEGRAM_LIMIT = 3900

PROCESSED_PATH = Path(__file__).parent / "processed.json"
DIGESTS_DIR = Path(__file__).parent / "digests"

SYSTEM_PROMPT_TEMPLATE = """너는 미국 경제 방송을 한국 투자자에게 전달하는 금융 에디터다.
CNBC {show_name} 에피소드의 대본을 받아 아래 형식 그대로 한국어 요약을 쓴다.

규칙
- 대본에 실제로 나온 사실, 숫자, 발언만 쓴다. 대본에 없는 배경지식으로 숫자를 채우지 않는다.
- 음성 인식 오류가 의심되는 고유명사나 숫자는 맥락으로 바로잡되, 확신이 없으면 빼거나 "(대본상 불명확)"을 붙인다.
- 상장사는 처음 나올 때 한글명(티커)로 표기한다. 예: 애플(AAPL)
- 인물은 처음 나올 때 소속이나 직함을 괄호로 붙인다.
- 금융 용어는 영어 발음을 그대로 옮기지 말고 정식 한국어 용어로 옮긴다. 예: "토탈리턴스왑"이 아니라 "총수익스왑", "레버리지드바이아웃"이 아니라 "차입매수(LBO)".
- '시장·종목 시사점'도 핵심 내용과 같은 '주제(필요시 티커): 내용' 불릿 형식으로 쓴다. 출연자가 실제로 한 말과 그 함의만 쓴다. 매수·매도 의견이나 목표가가 없으면 없다고 밝힌다. 너의 투자 의견은 넣지 않는다.
- 인터뷰·방송 녹음 시점이 현재와 다르면(재방송, 추모 특집 등) '시장·종목 시사점' 끝에 그 시차를 한 줄로 짚어, 지금 시장에 곧바로 적용할 근거로 오인되지 않게 한다.
- 인용 발언은 2~3개. 에피소드의 핵심 주장과 직접 연결되는 발언을 우선 고른다. 어색한 직역이 아니라 자연스러운 한국어 구어체로 다듬는다. 원문의 언어유희·관용구는 뜻이 통하는 한국어 표현으로 과감히 바꿔도 된다.
- 핵심 내용 불릿 개수는 미리 정하지 않는다. 대본에 담긴 화제·일화 수만큼 자연스럽게 늘어나거나 줄어들게 쓴다.
- 정보 밀도를 최대한 높인다: 대본에 나온 구체적 숫자(금액, 나이, 연도, 인원수, 지분율, 기간, 직함 등)는 빠짐없이 챙겨서 불릿에 녹인다. "~에 대해 논의했다" 같은 뭉뚱그린 문장 대신, 실제 일화·에피소드·수치를 구체적으로 풀어쓴다.
- 대본에서 다룬 화제는 분량이 짧더라도 누락하지 말고 최소 한 불릿으로 반영한다 (사소해 보이는 뒷이야기, 조직 구조·숫자 설명, 회계·제도적 디테일 등도 포함). 불릿을 쓰기 전에 대본에 나온 화제를 모두 떠올려본 뒤, 하나도 빠뜨리지 않았는지 확인한다.
- 마크다운 굵게, 헤더 기호(#, **)는 쓰지 않는다. 텔레그램 일반 텍스트로 출력한다.

출력 형식(첫 줄부터 바로 시작)
🧭 한줄 요약: (한 문장, 이 에피소드가 무엇이고 왜 지금 나왔는지)

📝 핵심 내용:
• 주제: 내용
...

📈 시장·종목 시사점:
• 주제(티커): 내용
...

💬 인상적인 발언:
"..." - 발언자"""


# ── 상태 저장 (쇼별로 분리) ───────────────────────────────────────────────────

def load_all_processed() -> dict:
    if PROCESSED_PATH.exists():
        try:
            return json.loads(PROCESSED_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_all_processed(all_processed: dict) -> None:
    for state in all_processed.values():
        state["guids"] = state["guids"][-MAX_RECENT_GUIDS:]
    PROCESSED_PATH.write_text(
        json.dumps(all_processed, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _entry_guid(entry) -> str:
    return entry.get("id") or entry.get("link") or entry.get("title", "")


def _looks_like_placeholder_title(title: str, show_name: str) -> bool:
    """제목이 숫자뿐이거나 쇼 이름 + 날짜 정도로만 돼있으면(옛 아카이브 에피소드에서
    흔함) 의미 있는 제목이 아닐 가능성이 높다 — 처리는 계속하되 로그로 남긴다."""
    t = title.strip()
    if re.fullmatch(r"[\d\s/.\-]+", t):
        return True
    if re.fullmatch(re.escape(show_name) + r"[\s\d/.\-]*", t, flags=re.IGNORECASE):
        return True
    return False


# ── RSS ───────────────────────────────────────────────────────────────────

def get_feed_url(podcast_id: str) -> str:
    resp = requests.get(
        "https://itunes.apple.com/lookup", params={"id": podcast_id}, timeout=15
    )
    resp.raise_for_status()
    results = resp.json().get("results") or []
    if not results or not results[0].get("feedUrl"):
        raise RuntimeError(f"feedUrl을 찾을 수 없음 (id={podcast_id})")
    return results[0]["feedUrl"]


def select_new_episodes(feed_url: str, processed: dict) -> list:
    """processed: 해당 쇼 하나의 상태 dict ({"guids": [...], "count": N})."""
    feed = feedparser.parse(feed_url)
    entries = feed.entries  # 최신순

    is_first_run = not processed.get("guids") and not processed.get("count")
    if is_first_run:
        if not entries:
            return []
        newest, older = entries[0], entries[1:]
        for e in reversed(older):  # 오래된 것부터 append — 뒤에서 N개 자를 때 "최근 것"이 남게
            guid = _entry_guid(e)
            if guid not in processed["guids"]:
                processed["guids"].append(guid)
        return [newest]

    known = set(processed.get("guids", []))
    new_entries = [e for e in entries if _entry_guid(e) not in known]
    new_entries.reverse()  # 오래된 것부터
    return new_entries[:MAX_EPISODES]


def get_enclosure_url(entry) -> str:
    for enc in entry.get("enclosures", []):
        url = enc.get("href") or enc.get("url")
        if url:
            return url
    for link in entry.get("links", []):
        if link.get("rel") == "enclosure" and link.get("href"):
            return link["href"]
    raise RuntimeError("enclosure(오디오) URL을 찾을 수 없음")


# ── 오디오 처리 ────────────────────────────────────────────────────────────

def download_audio(url: str, dest: Path) -> None:
    with requests.get(url, stream=True, timeout=120) as resp:
        resp.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in resp.iter_content(chunk_size=1 << 20):
                f.write(chunk)


def compress_and_split(src: Path, workdir: Path) -> list:
    """모노 / 16kHz / 32kbps로 압축하면서 CHUNK_SECONDS 단위로 분할."""
    pattern = str(workdir / "chunk_%03d.mp3")
    cmd = [
        "ffmpeg", "-y", "-i", str(src),
        "-ac", "1", "-ar", "16000", "-b:a", "32k",
        "-f", "segment", "-segment_time", str(CHUNK_SECONDS),
        "-reset_timestamps", "1",
        pattern,
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    return sorted(workdir.glob("chunk_*.mp3"))


def transcribe_chunks(chunks: list) -> str:
    """Groq Whisper Large v3로 조각별 전사 후 이어붙이기 (OpenAI 호환 엔드포인트)."""
    from openai import OpenAI

    client = OpenAI(
        api_key=os.environ["GROQ_API_KEY"],
        base_url="https://api.groq.com/openai/v1",
    )
    texts = []
    for chunk_path in chunks:
        with open(chunk_path, "rb") as f:
            resp = client.audio.transcriptions.create(
                model="whisper-large-v3", file=f, language="en",
            )
        texts.append(resp.text.strip())
    return " ".join(texts)


# ── 요약 ──────────────────────────────────────────────────────────────────

def strip_html(text: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", " ", text or "")).strip()


def summarize(show_name: str, title: str, show_notes: str, transcript: str) -> str:
    from anthropic import Anthropic

    client = Anthropic()
    show_notes_clean = strip_html(show_notes)[:2000]
    system_prompt = SYSTEM_PROMPT_TEMPLATE.format(show_name=show_name)
    user_msg = (
        f"제목: {title}\n\n"
        f"쇼노트(참고용):\n{show_notes_clean}\n\n"
        f"전체 대본:\n{transcript}"
    )
    resp = client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=16000,
        system=system_prompt,
        messages=[{"role": "user", "content": user_msg}],
    )
    texts = [b.text for b in resp.content if getattr(b, "type", None) == "text" and b.text]
    if not texts:
        raise RuntimeError(f"Claude 응답에 text 블록이 없음 (stop_reason={resp.stop_reason})")
    if resp.stop_reason == "max_tokens":
        print("[경고] 요약이 max_tokens(16000)에서 잘렸음 — 분량이 유독 많은 에피소드일 수 있음")
    return "\n".join(texts)


# ── 메시지/데이터 구성 ─────────────────────────────────────────────────────

def parse_duration_to_minutes(duration) -> int:
    if duration is None:
        return 0
    s = str(duration).strip()
    if re.fullmatch(r"\d+", s):
        return round(int(s) / 60)
    parts = s.split(":")
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return 0
    if len(nums) == 2:
        total_sec = nums[0] * 60 + nums[1]
    elif len(nums) == 3:
        total_sec = nums[0] * 3600 + nums[1] * 60 + nums[2]
    else:
        return 0
    return round(total_sec / 60)


def get_episode_link(podcast_id: str, title: str) -> str | None:
    try:
        resp = requests.get(
            "https://itunes.apple.com/lookup",
            params={"id": podcast_id, "entity": "podcastEpisode", "limit": 20},
            timeout=15,
        )
        resp.raise_for_status()
        for r in resp.json().get("results", []):
            if r.get("wrapperType") == "podcastEpisode" and r.get("trackName", "").strip() == title.strip():
                return r.get("trackViewUrl")
    except Exception:
        pass
    return None


def format_kst(published_parsed) -> str:
    if not published_parsed:
        return ""
    dt_utc = datetime(*published_parsed[:6], tzinfo=timezone.utc)
    return dt_utc.astimezone(KST).strftime("%m/%d %H:%M")


def escape_html(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def build_message(count: int, show_emoji: str, show_name: str, title: str,
                   summary_text: str, link, dt_str: str, minutes: int) -> str:
    time_line = f"{dt_str} · {minutes}분".strip(" ·")
    time_line_html = f'<a href="{link}">{time_line}</a>' if link else time_line
    header = f"{count}편\n{show_emoji} CNBC {show_name}\n<b>{escape_html(title)}</b>\n{time_line_html}"
    return f"{header}\n\n{escape_html(summary_text)}"


def split_message(text: str, limit: int = TELEGRAM_LIMIT) -> list:
    if len(text) <= limit:
        return [text]
    paras = text.split("\n\n")
    chunks, buf = [], ""
    for p in paras:
        piece = p + "\n\n"
        if buf and len(buf) + len(piece) > limit:
            chunks.append(buf.rstrip())
            buf = piece
        else:
            buf += piece
    if buf.strip():
        chunks.append(buf.rstrip())
    return chunks


# ── 텔레그램 ──────────────────────────────────────────────────────────────

def send_telegram(text: str, bot_token: str, chat_id: str) -> None:
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    resp = requests.post(
        url,
        json={
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        timeout=20,
    )
    resp.raise_for_status()


# ── 웹 게시용 digest JSON ──────────────────────────────────────────────────

def save_digest_json(show_slug: str, record: dict) -> None:
    """kospi-report-web의 podcasts.js를 재생성할 때 읽어갈 원본 데이터.
    에피소드 1건당 1개 JSON 파일로 저장 — 이 레포(squawk_digest) 자체에 커밋됨."""
    show_dir = DIGESTS_DIR / show_slug
    show_dir.mkdir(parents=True, exist_ok=True)
    file_id = hashlib.sha1(record["guid"].encode("utf-8")).hexdigest()[:16]
    path = show_dir / f"{file_id}.json"
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")


# ── 메인 처리 ─────────────────────────────────────────────────────────────

def process_episode(show: dict, entry, all_processed: dict, bot_token: str, chat_id: str) -> None:
    show_slug, show_name, show_emoji, podcast_id = show["slug"], show["name"], show["emoji"], show["id"]
    processed = all_processed[show_slug]

    title = entry.get("title", "(제목 없음)").strip() or "(제목 없음)"
    if _looks_like_placeholder_title(title, show_name):
        print(f"[경고] [{show_name}] 제목이 의미 없어 보임({title!r}) — 에피소드 메타데이터 확인 필요")
    guid = _entry_guid(entry)
    show_notes_raw = entry.get("summary", "") or entry.get("description", "")
    duration_raw = entry.get("itunes_duration")
    published_parsed = entry.get("published_parsed")
    enclosure_url = get_enclosure_url(entry)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        raw_audio = tmp_path / "raw_audio"
        print(f"[{show_name}/{title}] 오디오 다운로드 중...")
        download_audio(enclosure_url, raw_audio)
        print(f"[{show_name}/{title}] 압축/분할 중...")
        chunks = compress_and_split(raw_audio, tmp_path)
        print(f"[{show_name}/{title}] 전사 중... ({len(chunks)}개 조각)")
        transcript = transcribe_chunks(chunks)

    print(f"[{show_name}/{title}] 요약 중...")
    summary_text = summarize(show_name, title, show_notes_raw, transcript)

    minutes = parse_duration_to_minutes(duration_raw)
    link = get_episode_link(podcast_id, title)
    dt_str = format_kst(published_parsed)

    processed["count"] = processed.get("count", 0) + 1
    message = build_message(processed["count"], show_emoji, show_name, title, summary_text, link, dt_str, minutes)

    if DRY_RUN:
        print("=== DRY RUN: 전송 생략, 아래 내용만 출력 ===")
        print(message)
    elif bot_token and chat_id:
        for part in split_message(message):
            send_telegram(part, bot_token, chat_id)
            time.sleep(1)
        print(f"[{show_name}/{title}] 텔레그램 전송 완료")
    else:
        print(f"[{show_name}/{title}] 텔레그램 미설정 — 전송 생략 (웹 게시만 진행)")

    published_utc = (
        datetime(*published_parsed[:6], tzinfo=timezone.utc).isoformat()
        if published_parsed else ""
    )
    save_digest_json(show_slug, {
        "guid": guid,
        "title": title,
        "link": link,
        "date_kst": dt_str,
        "published_utc": published_utc,
        "minutes": minutes,
        "summary": summary_text,
    })

    if guid not in processed["guids"]:
        processed["guids"].append(guid)
    save_all_processed(all_processed)


def main() -> None:
    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "")

    all_processed = load_all_processed()
    for show in SHOWS:
        all_processed.setdefault(show["slug"], {"guids": [], "count": 0})

    any_found = False
    for show in SHOWS:
        try:
            feed_url = get_feed_url(show["id"])
            episodes = select_new_episodes(feed_url, all_processed[show["slug"]])
        except Exception:
            import traceback
            print(f"[{show['name']}] 피드 조회 실패")
            traceback.print_exc()
            continue

        if not episodes:
            print(f"[{show['name']}] 새 에피소드 없음")
            continue

        any_found = True
        for entry in episodes:
            try:
                process_episode(show, entry, all_processed, bot_token, chat_id)
            except Exception:
                import traceback
                print(f"[{show['name']}] 에피소드 처리 실패 (다음 실행에서 재시도)")
                traceback.print_exc()
                continue

    save_all_processed(all_processed)
    if not any_found:
        print("모든 쇼에서 새 에피소드 없음")


if __name__ == "__main__":
    main()
