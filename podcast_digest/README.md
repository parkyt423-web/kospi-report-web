# CNBC Podcast Digest

CNBC 팟캐스트 3개(**Morning Call / Squawk Pod / Fast Money**)의 새 에피소드가
올라오면, 오디오 전체를 텍스트로 변환(전사)한 뒤 한국어로 구조화된 요약을 만들어
**이 사이트(kospi-report-web)의 "CNBC Podcast" 탭에 채널별로 자동으로 올려주는** 자동화 도구입니다.
(텔레그램 전송은 쓰지 않습니다 — 웹 게시만 합니다.)

쇼노트(에피소드 설명)는 100단어 남짓으로 요약 재료로 부족하기 때문에,
오디오를 Groq Whisper Large v3 API로 전사한 **전체 대본**을 기반으로 요약합니다.

이 사이트 저장소 안의 GitHub Actions(`.github/workflows/podcast-digest.yml`)가 예약 실행하므로
별도 서버가 필요 없습니다. 같은 저장소 안에서 돌기 때문에 다른 저장소에 대한 접근 권한(PAT)도
따로 필요 없습니다.

## 1. Secrets 등록

이 저장소(kospi-report-web)의 **Settings → Secrets and variables → Actions**에서 아래 2개를 등록합니다.

| 이름 | 값 |
|---|---|
| `GROQ_API_KEY` | Groq API 키 (Whisper Large v3 전사용, [console.groq.com](https://console.groq.com/keys)에서 발급) |
| `ANTHROPIC_API_KEY` | Anthropic API 키 (Claude 요약용) |

`processed.json`, `digests/`는 올리지 않아도 됩니다 — 첫 실행 때 자동으로 생성됩니다.

## 2. 첫 실행

저장소의 **Actions** 탭 → `CNBC Podcast Digest` 워크플로 선택 → **Run workflow** 버튼으로 수동 실행합니다.

- 쇼마다 **첫 실행에서는 과거 에피소드를 한꺼번에 처리하지 않고, 가장 최신 1편만** 처리합니다.
  나머지 과거 에피소드는 "처리 완료"로만 표시되어 건너뜁니다.
- 이후에는 예약 실행(매일 KST 08:00 / 13:00 / 16:00 — content_summary "콘텐츠 요약" 탭과 동일 주기)이
  새 에피소드를 자동으로 감지합니다. 새 에피소드가 없는 쇼는 그냥 건너뜁니다.
- `podcast_digest/processed.json`, `podcast_digest/digests/`, 루트의 `podcasts.js`는 실행이
  끝날 때마다 이 저장소에 자동으로 커밋됩니다. `processed.json`이 있어야 같은 에피소드를 두 번
  올리지 않습니다. **삭제하지 마세요.**

## 로컬에서 테스트하기

실제로 웹에 올리지 않고 화면에만 출력해보고 싶다면:

```bash
cd podcast_digest
pip install -r requirements.txt
export GROQ_API_KEY=...
export ANTHROPIC_API_KEY=...
export DRY_RUN=1
python squawk_digest.py
```

`DRY_RUN=1`이면 만들어진 메시지를 화면에 그대로 보여줍니다
(단, `digests/`에는 그대로 저장되니 테스트 후 지우고 싶으면 수동으로 삭제하세요).

## 다른 팟캐스트를 추가하고 싶다면

`squawk_digest.py` 상단의 `SHOWS` 리스트에 Apple Podcasts ID와 표시용 이름/이모지를 추가하면 됩니다.
Apple Podcasts 페이지 URL에서 `id` 뒤의 숫자가 Podcast ID입니다.
예) `https://podcasts.apple.com/us/podcast/.../id1480890290` → `1480890290`

```python
SHOWS = [
    {"id": "1543643203", "slug": "morning_call", "name": "Morning Call", "emoji": "☀️"},
    ...
    {"id": "새 쇼 ID", "slug": "새_슬러그", "name": "표시 이름", "emoji": "이모지"},
]
```

요약 프롬프트는 쇼 이름만 자동으로 바뀌어 들어가므로 따로 손댈 필요는 없습니다.
`build_podcasts_js.py`의 `SHOWS_META`에도 같은 쇼를 추가해야 웹 탭에 채널로 나타납니다.

## 참고 / 주의사항

- 요약 결과는 **개인용**입니다. CNBC 콘텐츠를 외부에 다시 배포하지 않는 것을 전제로 합니다.
- API 키는 절대 코드나 커밋에 직접 넣지 말고, 항상 GitHub Secrets로만 관리하세요.
- Groq Whisper Large v3 전사 비용은 시간당 $0.111이며, 에피소드 1편(약 30~45분)당 대략 0.05~0.08달러 수준입니다.
- 3개 쇼를 매일 처리하면 Groq+Claude 비용이 월 5~7달러 정도로 추정됩니다. GitHub Actions
  무거운 연산은 Groq/Anthropic API로 넘어가므로, Actions 러너 사용 시간 자체는 미미합니다.
