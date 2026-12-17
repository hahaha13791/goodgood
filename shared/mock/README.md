# 목업 키트 (`shared/mock/`)

상대 파트가 아직 없어도 각자 개발할 수 있게 해 주는 **가짜 데이터**입니다. 형식은 `shared/schemas/`와 똑같고, `pytest tests/shared`가 매번 확인합니다.

> 기사와 URL, 매체명은 모두 지어낸 값입니다. 사진은 도형으로 그린 가짜 사진이라, C는 실제 기사 사진(라이선스 확인한 것)으로 바꿔 가며 시험하면 됩니다.

> 목업 데이터는 공통 스키마(파트 간 호출 규칙)에 맞춰 다시 만들 예정입니다. B 내부 DB 형식(`Article`)과 `articles.json`은 공통에서 뺐습니다.

## 파일 설명

| 파일 | 누가 쓰나 | 무엇 | 형식 |
| --- | --- | --- | --- |
| `pipeline_inputs.json` | C (입력), B (`generate()` 호출 시험) | C 입력 11건 | `PipelineInput` (`shared/schemas/article.py`) |
| `photos/` | C | `pipeline_inputs.json`의 `image_url`이 가리키는 샘플 사진 8개 | jpg (각 1MB 미만) |
| `frames/{id}/` | A (재생), B (API 시험) | C가 만들 결과의 예시 11세트: `frame_00.png`~`frame_05.png` + `meta.json` | `FrameMeta` (`shared/schemas/frames.py`) |
| `next_items.json` | A | 서버 `GET /next`가 돌려줄 항목 11건 | `NextItem` (`shared/schemas/feed.py`) |
| `events.json` | A (보내기), B (기록 시험) | `POST /events` 본문 예시: 보여줌(`shown`), 열어봄(`opened`) | `EventIn` (`shared/schemas/feed.py`) |
| `health.json` | A | `GET /health` 응답 예시. `scheduler_running`은 수집 스케줄러가 도는지 | `Health` (`shared/schemas/feed.py`) |
| `mock_server.py` | A | 위 파일로 응답하는 가짜 서버 | `python -m shared.mock.mock_server` |

## 파트 사이에 오가는 것 요약

| 방향 | 무엇이 | 어떻게 | 목업 |
| --- | --- | --- | --- |
| B → C | 공통 뼈대 `NewsBase`(`id`, `category`, `object_en`, `object_type`, `object_candidates`) + `image_url` | B가 `image_pipeline.generate(PipelineInput)` 호출 | `pipeline_inputs.json` |
| C → B | 결과 `FrameMeta` (`id`, `category`, `frame_dir`). 장수·속도·크기는 고정 상수 | `generate()` 반환값 | `frames/{id}/meta.json` (반환값 예시) |
| C → A | 256×256 투명 PNG `frame_00.png`~`frame_05.png` (6장) | 서버가 `GET /frames/{폴더}/{파일}`로 내보냄. 폴더는 `frame_dir`을 따름(재사용 시 다른 폴더) | `frames/{id}/` |
| B → A | 보여줄 기사 하나 (없으면 204) | `GET /next` | `next_items.json`, `/next?empty=1` |
| A → B | 보여줌·열어봄 보고 (반복 방지용, 열어본 기사는 다시 안 나옴) | `POST /events` | `events.json` |
| A → B | 연결 상태 확인 | `GET /health` | `health.json` |

### `object_candidates` (대표 사물 후보)

`object_en` 다음 후보 사물을 영어 소문자(두 단어까지)로 최대 3개 넣습니다. `object_en`이나 서로 겹치면 스키마 오류입니다. 후보가 없으면 빈 목록 `[]`입니다.

```json
"object_en": "soccer ball",
"object_type": "thing",
"object_candidates": ["trophy", "stadium"]
```


## 기사 12건이 시험하는 경우

| id | 키워드 | 대표 사물 종류 | 상태 | C 안에서 쓴 입력 / `error` (참고) | 시험하는 것 |
| --- | --- | --- | --- | --- | --- |
| `06a87cd6e52b2d42` | 첫눈 | thing | analyzed | photo | 정상 흐름 |
| `26ceebc646eede96` | 국회 본회의 | **person** | analyzed | photo | 인물 → 실루엣 |
| `40830e50133f6705` | 남산타워 조명 | **place** | analyzed | photo | 장소 |
| `0a735f62c66dbc2f` | 월드컵 예선 | thing | analyzed | **ai** / `cutout_too_small` | 두 단어 `object_en`, 사진 배경 제거 실패 → AI 생성 그림으로 대체 |
| `a5c7781906de3c6d` | 새 스마트폰 | thing | analyzed | photo | 정상 흐름. `/next`에서는 출처·시각을 비워 둠 (A 카드 빈칸 처리) |
| `8d7d21242dfc8a99` | 코스피 | thing | analyzed | default / `low_quality` | 그래프 사진 → 품질 미달 |
| `9ccf09229f5bec78` | 지진 | thing | analyzed | default / `no_image` | 사진 주소 없음 (`null`) |
| `c2e7288eb84489ea` | 콘서트 티켓 | thing | analyzed | default / `bad_image` | 깨진 사진 파일 (`broken.jpg`) |
| `b2c14c5632d14279` | 정상회담 | thing | analyzed | default / `bad_image` | 너무 작은 사진 (120×90) |
| `d26c62d2f0b18474` | 지하철 파업 | thing | analyzed | default / `no_image` | 없는 주소, 다운로드 실패 |
| `33631965bd02aeec` | 할인 행사 | thing | **hidden** | 없음 | 중요도 2 → C에 안 감, 앱에 안 나감 |
| `185ce0df99fd6472` | 분석 실패 예시 | thing | analyzed | photo | B 분석 실패 기본값(`etc`, 사물 빈칸)이어도 사진으로 시도 |

`frames/` 안의 그림은 실제 파이프라인 결과가 아니라 **흔들리는 동그라미 캐릭터**입니다. 카테고리마다 색만 다릅니다. A가 플립북 재생을 먼저 만들 수 있게 한 임시 그림이고, C의 파이프라인이 PNG를 만들 수 있게 되면 진짜 결과로 바꿉니다.

## 사진 주소 규칙 (목업에서만)

`image_url`이 `http`로 시작하지 않으면 **저장소 루트 기준 파일 경로**입니다 (예: `shared/mock/photos/snowman.jpg`). C의 `processors/fetch.py`는 두 경우를 모두 받습니다. 그래서 인터넷 없이도 파이프라인을 끝까지 돌릴 수 있습니다.

## 사용법

```powershell
# A: 가짜 서버 켜기 → 앱을 http://127.0.0.1:8001 에 붙이기
python -m shared.mock.mock_server
#    빈 응답(204) 시험: http://127.0.0.1:8001/next?empty=1

# C: 목업 기사 전체를 파이프라인에 넣기
python -m image_pipeline.generator --input shared/mock/pipeline_inputs.json
#    (C 입력 칸만 있는 shared/mock/pipeline_inputs.json 도 같은 형식으로 받음)

# 셋: 목업이 형식에 맞는지 확인
pytest tests/shared
```

## 고칠 때 규칙

- 목업은 `shared/schemas/`가 바뀔 때만 고칩니다. 고치면 같은 커밋에서 테스트가 통과하는지 확인하고 팀원 둘에게 알립니다.
- 새 사진·프레임 파일은 한 개 1MB 미만 (pre-commit이 막습니다).
- 커밋 예시: `chore: 목업 기사에 인물 사례 추가 #서브이슈번호`

## 오류·엣지케이스 목업

일부러 틀린 값과 경계값, 목업 서버 오류 시나리오는 [`edge/README.md`](edge/README.md)에 있습니다. 위의 기본 목업은 바꾸지 않았습니다.
