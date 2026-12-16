# 오류·엣지케이스 목업 (`shared/mock/edge/`)

기존 공통 목업(`shared/mock/`의 기사 11건, 프레임, 사진)은 **그대로** 두고, 그 위에 일부러 틀린 값과 경계값을 모았습니다.
모든 값은 기존 목업의 첫눈 기사(`06a87cd6e52b2d42`)를 바탕으로 한 칸씩만 바꿨고, 분류가 공식 `shared/schemas`와 맞는지 `pytest tests/shared`가 확인합니다.

| 파일 | 몇 건 | 뜻 |
| --- | --- | --- |
| `invalid_cases.json` | 45 | 공식 스키마가 **거절**하는 값. 받는 쪽은 검증 오류를 잡아 앱·서버가 죽지 않게 |
| `schema_gap_cases.json` | 28 | 확정 규칙 위반인데 공식 스키마는 **아직 통과**시키는 값. 받는 쪽이 직접 막거나, 팀이 스키마를 보강할 거리 |
| `valid_edge_cases.json` | 19 | 이상해 보여도 **정상**인 경계값. 거절하면 안 됨 |
| `integration_cases.json` | 6 | 하나씩은 정상인데 **이어 붙이면 틀리는** 경우 (B↔C, B↔A) |

각 항목은 `case`(이름), `model`(스키마), `who`(막아야 할 파트), `why`(이유), `payload`(값)로 되어 있습니다.

## 쓰는 법

```python
import json
from pathlib import Path
from shared.schemas import PipelineInput

for row in json.loads(Path("shared/mock/edge/invalid_cases.json").read_text(encoding="utf-8")):
    if row["model"] == "PipelineInput":
        ...  # C: generate()가 이 입력에서 죽지 않는지, B: 보내기 전에 걸러지는지
```

### 목업 서버 오류 시나리오 (A)

```powershell
python -m shared.mock.mock_server
# 한 번만:   http://127.0.0.1:8001/next?case=bad_json
# 계속:      $env:MOCK_SCENARIO = "missing_frame"; python -m shared.mock.mock_server
# 되돌리기:  Remove-Item Env:MOCK_SCENARIO
# 목록:      http://127.0.0.1:8001/scenarios
```

| 시나리오 | 결과 |
| --- | --- |
| `empty` | /next 204 |
| `server_error` | /next·/health 503 |
| `not_found` | /next 404 |
| `slow` | 15초 뒤 응답 (앱 타임아웃 시험) |
| `bad_json` | 200 + 깨진 JSON |
| `html_body` | 200 + HTML 오류 페이지 |
| `empty_body_200` | 200 + 빈 본문 |
| `json_list` / `json_null` | 200 + 목록 / null |
| `missing_frame` · `corrupt_frame` · `wrong_size_frame` · `no_alpha_frame` · `empty_frame` | frame_03.png만 404 / PNG 아님 / 128px / 투명 없음 / 0바이트 |
| `all_frames_missing` | 프레임 6장 모두 404 |
| `health_degraded` / `health_uncollected` | ok=false / 시각 null |
| `health_scheduler_stopped` | ok=true, scheduler_running=false (서버는 켜졌지만 수집이 멈춤) |
| `events_error` | POST /events 500 |
| invalid·schema_gap의 NextItem·Health 이름 (예: `next_title_missing`, `time_utc`, `url_javascript`, `health_ok_yes`) | 그 값을 그대로 응답 |

화면에서 어떻게 처리할지(건너뛰기, 대체 그림, 재시도 간격)는 각 파트가 정합니다.

## invalid_cases.json (스키마가 거절)

| case | 형식 | 무엇이 잘못됐나 | 막을 파트 |
| --- | --- | --- | --- |
| `object_three_words` | PipelineInput | object_en 세 단어 | B·C |
| `object_uppercase` | PipelineInput | object_en 대문자 | B·C |
| `object_korean` | PipelineInput | object_en 한국어 | B·C |
| `object_hyphen` | PipelineInput | object_en 하이픈 | B·C |
| `object_digit` | PipelineInput | object_en 숫자 | B·C |
| `object_double_space` | PipelineInput | object_en 띄어쓰기 두 번 | B·C |
| `object_trailing_space` | PipelineInput | object_en 끝 공백 | B·C |
| `object_null` | PipelineInput | object_en null (없으면 빈 문자열) | B·C |
| `candidate_same_as_object` | PipelineInput | 후보에 object_en과 같은 값 | B·C |
| `candidate_duplicate` | PipelineInput | 후보끼리 중복 | B·C |
| `candidate_too_many` | PipelineInput | 후보 4개 (최대 3개) | B·C |
| `candidate_three_words` | PipelineInput | 후보 세 단어 | B·C |
| `candidate_not_list` | PipelineInput | 후보가 목록이 아님 | B·C |
| `category_unknown` | PipelineInput | 10개에 없는 카테고리 | B·C |
| `category_korean` | PipelineInput | 카테고리 한국어 | B·C |
| `category_uppercase` | PipelineInput | 카테고리 대문자 | B·C |
| `object_type_unknown` | PipelineInput | thing/person/place 밖 | B·C |
| `id_short` | PipelineInput | id 16자 아님 | B·C |
| `id_uppercase` | PipelineInput | id 대문자 16진수 | B·C |
| `id_17_chars` | PipelineInput | id 17자 | B·C |
| `id_missing` | PipelineInput | id 없음 | B·C |
| `category_missing` | PipelineInput | category 없음 | B·C |
| `image_url_number` | PipelineInput | image_url이 숫자 | B·C |
| `frame_dir_absolute` | FrameMeta | 절대 경로 | C·B |
| `frame_dir_root_slash` | FrameMeta | 맨 앞 / (저장소 기준 아님) | C·B |
| `frame_dir_traversal` | FrameMeta | ../ 로 밖으로 나감 | C·B |
| `frame_dir_outside` | FrameMeta | generated/frames/ 밖 | C·B |
| `frame_dir_mock_path` | FrameMeta | 목업 폴더 경로를 그대로 씀 | C·B |
| `frame_dir_missing` | FrameMeta | frame_dir 없음 | C·B |
| `frame_category_unknown` | FrameMeta | 카테고리 10개 밖 | C·B |
| `frame_id_bad` | FrameMeta | id 형식 아님 | C·B |
| `next_title_missing` | NextItem | title 없음 | A |
| `next_title_null` | NextItem | title null | A |
| `next_url_missing` | NextItem | url 없음 | A |
| `next_frames_url_missing` | NextItem | frames_url 없음 | A |
| `next_summary_null` | NextItem | summary null (없으면 빈 문자열) | A |
| `next_category_unknown` | NextItem | 카테고리 10개 밖 | A |
| `next_id_bad` | NextItem | id 8자 | A |
| `event_unknown` | EventIn | shown/opened 밖 | A·B |
| `event_uppercase` | EventIn | 대문자 | A·B |
| `event_missing` | EventIn | event 없음 | A·B |
| `event_id_bad` | EventIn | id 형식 아님 | A·B |
| `health_ok_missing` | Health | ok 없음 | A |
| `health_ok_null` | Health | ok null | A |
| `health_ok_word` | Health | ok가 bool로 못 바꾸는 문자열 | A |

## schema_gap_cases.json (스키마는 통과, 규칙 위반)

| case | 형식 | 무엇이 잘못됐나 | 막을 파트 |
| --- | --- | --- | --- |
| `time_not_iso` | NextItem | published_at이 ISO 8601 아님 | A |
| `time_utc` | NextItem | +09:00 아님 (UTC) | A |
| `time_z` | NextItem | +09:00 아님 (Z) | A |
| `time_no_offset` | NextItem | 시간대 없음 | A |
| `time_date_only` | NextItem | 날짜만 | A |
| `time_rfc822` | NextItem | 네이버 API 원본 형식 그대로 (pubDate) | B·A |
| `frames_url_no_slash` | NextItem | 맨 앞 / 없음 | A |
| `frames_url_no_trailing` | NextItem | 끝 / 없음 → 파일 이름이 붙어 버림 | A |
| `frames_url_traversal` | NextItem | ../ 포함 | A |
| `frames_url_absolute` | NextItem | 다른 서버 주소 | A |
| `frames_url_id_not_dir` | NextItem | frame_dir을 접두어째 붙임 | B |
| `url_javascript` | NextItem | 브라우저로 열면 위험한 주소 | A |
| `url_file` | NextItem | 로컬 파일 주소 | A |
| `url_empty` | NextItem | 빈 주소 | A |
| `title_empty` | NextItem | 빈 제목 | A |
| `title_whitespace` | NextItem | 공백만 있는 제목 | A |
| `title_html` | NextItem | 네이버 API의 HTML 태그·엔티티가 남음 | B·A |
| `summary_html` | NextItem | 요약에 HTML 남음 | B·A |
| `id_not_url_hash` | NextItem | 형식은 맞지만 url의 SHA-1과 다름 | B |
| `health_ok_yes` | Health | "yes"가 True로 바뀌어 통과 | A |
| `health_ok_int` | Health | 1이 True로 바뀌어 통과 | A |
| `health_time_utc` | Health | +09:00 아님 | A |
| `image_url_traversal` | PipelineInput | 저장소 밖 로컬 경로 | C |
| `image_url_absolute` | PipelineInput | 절대 경로 | C |
| `image_url_file_scheme` | PipelineInput | file:// 주소 | C |
| `image_url_ftp` | PipelineInput | http(s) 아닌 주소 | C |
| `image_url_empty` | PipelineInput | 빈 문자열 (없으면 null) | C |
| `event_id_unknown_format_ok` | EventIn | 형식은 맞는 모르는 id: 서버는 204로 무시 | B |

## valid_edge_cases.json (정상 경계값)

| case | 형식 | 무엇이 잘못됐나 | 막을 파트 |
| --- | --- | --- | --- |
| `pipeline_minimal` | PipelineInput | 선택 칸 생략 → 기본값(빈 사물, thing, 후보 [], 사진 null) | B·C |
| `pipeline_three_candidates` | PipelineInput | 후보 최대 3개 | B·C |
| `pipeline_empty_object_with_candidates` | PipelineInput | 대표 사물 없이 후보만 | C |
| `pipeline_https_image` | PipelineInput | https 사진 | C |
| `pipeline_extra_field` | PipelineInput | 모르는 칸은 무시됨 | B·C |
| `frame_dir_shared_folder` | FrameMeta | 재사용 공용 폴더 (하위 폴더) | C·B |
| `frame_dir_windows_slash` | FrameMeta | 역슬래시·끝 슬래시 → 스키마가 정리 | C·B |
| `frame_dir_regenerated` | FrameMeta | 같은 id 재생성 → 새 폴더 | C·B |
| `next_all_optional_empty` | NextItem | 매체·시각·요약 모두 비어 있음 | A |
| `next_long_title` | NextItem | 제목 280자 넘음 (말줄임 처리) | A |
| `next_emoji_title` | NextItem | 이모지·따옴표·꺾쇠 | A |
| `next_multiline_summary` | NextItem | 요약에 줄바꿈 | A |
| `next_url_query` | NextItem | 쿼리·해시가 붙은 원문 주소 | A |
| `next_extra_field` | NextItem | 옛 칸이 남아 있어도 무시 | A |
| `next_frames_url_shared` | NextItem | 재사용 공용 폴더 주소 | A |
| `event_shown_twice` | EventIn | 같은 이벤트 중복 → 204 무시 | B |
| `event_unknown_id` | EventIn | 모르는 id → 204 무시 | B |
| `health_uncollected` | Health | 수집 전 | A |
| `health_degraded` | Health | 서버 문제 | A |

## integration_cases.json (이어 붙이면 틀림)

| case | 무엇이 잘못됐나 | 막을 파트 |
| --- | --- | --- |
| `category_changed_by_c` | C가 category를 바꿔 돌려줌 (받은 값 그대로여야 함) | B |
| `id_changed_by_c` | C가 다른 기사 id를 돌려줌 | B |
| `frames_url_guessed_from_id` | 재사용인데 B가 frame_dir 대신 id로 주소를 만듦 → 없는 폴더 | B |
| `next_object_differs` | 같은 기사인데 NextItem의 대표 사물이 C에 보낸 값과 다름 | B |
| `regenerated_overwrites` | 같은 id 재생성인데 같은 폴더를 돌려줌 (새 폴더여야 함) | C |
| `frames_missing_one` | frame_dir 폴더에 frame_05.png가 없음 (6장 고정) | C·B |

## 팀에 제안

`schema_gap_cases.json`의 시각(+09:00), `frames_url` 모양, 원문 `url`의 http(s) 제한, `Health.ok` 엄격한 bool, `image_url` 경로 제한을 공식 스키마에 넣을지 정하면 좋겠습니다. 넣으면 해당 항목이 테스트에서 실패하니 `invalid_cases.json`으로 옮기면 됩니다.
