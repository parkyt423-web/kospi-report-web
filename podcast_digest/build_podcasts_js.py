"""
digests/<show_slug>/*.json을 모두 모아 podcasts.js를 재생성한다.
kospi-report-web 저장소(별도 레포)의 루트에 이 파일을 쓰면 index.html의
"CNBC Podcast" 탭이 이걸 읽어서 쇼별로 묶어 보여준다.

사용법: python build_podcasts_js.py [출력경로]
  출력경로를 생략하면 현재 디렉터리에 podcasts.js를 만든다.
"""
import json
import sys
from pathlib import Path

DIGESTS_DIR = Path(__file__).parent / "digests"

SHOWS_META = {
    "morning_call": {"name": "Morning Call", "emoji": "☀️"},
    "squawk_pod": {"name": "Squawk Pod", "emoji": "☕"},
    "fast_money": {"name": "Fast Money", "emoji": "💰"},
}


def build_podcasts_data() -> dict:
    data = {}
    for slug, meta in SHOWS_META.items():
        show_dir = DIGESTS_DIR / slug
        episodes = []
        if show_dir.exists():
            for f in show_dir.glob("*.json"):
                try:
                    episodes.append(json.loads(f.read_text(encoding="utf-8")))
                except Exception:
                    continue
        episodes.sort(key=lambda e: e.get("published_utc", ""), reverse=True)
        data[slug] = {"name": meta["name"], "emoji": meta["emoji"], "episodes": episodes}
    return data


def render_js(data: dict) -> str:
    return "// auto-generated — do not edit\nconst PODCASTS = " + json.dumps(data, ensure_ascii=False) + ";\n"


if __name__ == "__main__":
    out_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("podcasts.js")
    out_path.write_text(render_js(build_podcasts_data()), encoding="utf-8")
    total = sum(len(v["episodes"]) for v in build_podcasts_data().values())
    print(f"podcasts.js 생성 완료 → {out_path} (총 {total}개 에피소드)")
