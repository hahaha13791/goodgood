# 사진을 못 쓸 때 Claude가 그린 그림

> 2026-12-07 · 이미지 자동화(C) · 이슈 #44 (P9 사진이 없으면 AI 이미지로 대체)
> 기준값은 `image_pipeline/pipeline.json`, 코드는 `image_pipeline/processors/ai_image.py`.

## 하는 일

기사 사진이 없거나 어느 단계에서든 실패하면, 대표 사물(`object_en`, 비었으면 첫 후보)을 Claude에게 그리게 해서 프레임 6장을 만든다. 이것도 안 되면 카테고리 기본 그림이 나온다.

1. **Claude 부르기.** 사물을 색칠한 도형(SVG 경로와 색) 목록으로 받는다. Claude는 사진을 만들지 못하고 글만 쓰기 때문이다([공식 문서](https://platform.claude.com/docs/en/build-with-claude/vision)). 받은 그림을 쓸 수 없으면 남은 시간 안에서 한 번만 더 그리게 한다.
2. **같은 단계로 그리기.** 도형을 투명 배경에 그린 뒤 선 찾기 → 카테고리 색 → 살랑임은 기사 사진과 똑같이 한다.

기사 사진과 다른 점은 세 가지다.

- **배경 제거를 하지 않는다.** 처음부터 배경이 투명하다.
- **떨어진 조각도 남긴다.** 사진에서는 잡티를 버리려고 가장 큰 덩어리만 남기는데, 그러면 목이 조금만 떨어져 있어도 사람 머리가 사라진다.
- **품질 점수를 매기지 않는다.** 넓은 장면과 군중을 거르는 기준([품질 검사](quality_check.md))이라 기차처럼 옆으로 긴 물건까지 떨어뜨린다. `result.json`의 `quality`는 기사 사진의 점수다.

부르지 않거나 실패하면 `result.json`의 `ai_error`에 이유가 남는다.

| 경우 | `ai_error` |
|---|---|
| `object_en`과 후보가 모두 빔(부르지 않음) | `no_image` |
| 키가 없거나 틀림, 충전한 돈을 다 씀, 연결 실패, Claude가 거절 | `no_image` |
| 시간 안에 못 받음 | `timeout` |
| 받은 모양이 약속과 다르거나 그릴 수 없음 | `bad_image` |
| 아무것도 안 그려졌거나 너무 작음 | `cutout_too_small` |
| 배경까지 칠함 | `low_quality` |
| 키는 있는데 `anthropic`을 설치하지 않음, 그 밖의 예상 못 한 오류 | `internal` |

`bad_image`, `cutout_too_small`, `low_quality`는 두 번 그려도 안 됐을 때다.

## 쓰는 방법

1. [Claude Console](https://platform.claude.com/settings/keys)에서 API 키를 만들고 `.env`의 `ANTHROPIC_API_KEY`에 넣는다. 키가 없으면 지금처럼 기본 그림이 나온다.
2. `pip install -r requirements.txt` (`anthropic`이 새로 들어감)

## 기준값

| 키 | 값 | 뜻 | 근거 |
|---|---|---|---|
| `ai_model` | `claude-opus-5-5` | 그리는 모델 | 아래 비교. 여기 적은 모델만 부른다 |
| `ai_effort` | `low` | 그리기 전에 생각하는 정도 | 가장 낮은 값. 실제 API에서 한 장에 4~9초이고 그림도 알아볼 만함 |
| `ai_max_tokens` | 8000 | 한 번에 받는 글의 상한 | 한 번 부를 때 드는 돈의 상한. 이 모델이면 최대 약 $0.16. 실제로는 327~772토큰을 썼음 |
| `ai_timeout_sec` | 45 | Claude를 기다리는 시간 | 사진·AI에 주는 55초 중 사진 단계와 선 그리기 몫을 뺀 값. 남은 시간이 더 짧으면 그만큼만 |

## 무엇을 쓸지 비교

| | 한 장 가격 | 배경 제거 | 메모 |
|---|---|---|---|
| **Claude Opus 5.5 (고름)** | 약 $0.013 (실제로 잰 평균) | 필요 없음 | 도형으로 그려서 선이 깨끗하고 화풍이 고름 |
| OpenAI gpt-image-2.5-flare (low, 1024px) | 약 $0.006 | 필요 | 11/24 회의에 적은 후보. 사진을 만들어 줌 |
| Recraft V4.1 Flash | $0.007 | 필요 | 11/24 회의에 적은 대안. 무료분 없음 |
| Google Nano Banana 2.1 | 약 $0.034 | 필요 | 무료 사용량에 이미지가 들어 있지 않음 |

- Claude와 Recraft 가격은 공식 문서([Claude](https://platform.claude.com/docs/en/about-claude/pricing), [Recraft](https://www.recraft.ai/docs/api-reference/models/recraft-v4-1))에서, OpenAI 한 장 가격은 [공식 계산기를 옮긴 글](https://apidog.com/blog/gpt-image-2-5-flare-vs-sunburst-vs-gpt-image-2/)에서, Google 가격은 공식 문서를 요약한 값으로 확인했다(2026-12-07).
- OpenAI와 Recraft가 한 장에 더 싸지만 Claude도 사물 100가지에 약 $1.3이다.
- Claude API는 무료분이 없고 $5부터 충전한다.

### Claude 모델 비교

같은 지시문으로 사물 8가지를 그리게 하고 실제 단계로 선 그림을 만들었다. 모델마다 윗줄이 Claude가 그린 것, 아랫줄이 앱에 나올 그림이다.

![Haiku, Sonnet, Opus가 그린 사물 8가지](images/ai_drawing_models.png)

| 모델 | 100만 토큰 가격(입력 / 출력) | 결과 |
|---|---|---|
| Haiku 5.5 | $0.10 / $0.50 | 경찰차가 두 동강 나고 악수를 알아보기 어려움 |
| Sonnet 5.5 | $2 / $10 | 대체로 알아볼 수 있음. 지진계가 무엇인지 알기 어려움 |
| **Opus 5.5** | $4 / $20 | 8가지 모두 바로 알아볼 수 있음 |

위 그림은 API가 아니라 Claude Code에서 같은 모델에 그리게 한 것이다. 그 뒤 지시문을 조금 고쳤다(도형을 겹치게, 사람은 무표정으로).

### 실제 API 결과

고른 모델로 2026-12-07에 10번 불렀다(위의 8가지를 한 번씩, 지진계와 의사는 한 번 더).

| | 평균 | 범위 |
|---|---|---|
| Claude를 기다린 시간 | 6.7초 | 4.2~9.1초 |
| 한 장 가격 | $0.013 | $0.009~0.018 |

![실제 API로 그린 사물 8가지](images/ai_drawing_api.png)

왼쪽부터 지진계, 마이크, 악수, 지하철, 법원, 컴퓨터 칩, 경찰차, 의사. 9번은 프레임까지 나왔고, 의사 1번은 받은 그림의 한 곳이 약속한 모양과 달라 `bad_image`가 됐다. 이때 값을 기록하지 않아 정확한 원인은 모른다. 그래서 쓸 수 없는 그림이 오면 다른 곳과 값을 로그에 남기고 한 번 더 그리게 했다. 이 재시도는 가짜 응답으로만 확인했다.

## 한계

- **비슷한 밝기끼리 붙으면 구분이 사라진다.** 밝기가 갈리는 곳만 선이 되므로, 위 의사처럼 팔과 가운이 모두 흰색이면 망토처럼 보인다.
- 서버를 켠 뒤 처음 부를 때는 `anthropic` 라이브러리를 불러오느라 몇 초 더 걸린다(개발 PC에서 4~9초). 이 시간도 `ai_timeout_sec`에 들어간다.
- 시간 안에 못 받은 그림도 요금은 나올 수 있다.
- 인터넷 주소 찾기(DNS)가 멈추면 `ai_timeout_sec`를 넘겨 기다릴 수 있다. 그래도 `generate()`는 60초 안에 기본 그림으로 끝난다.
