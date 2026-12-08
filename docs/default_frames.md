# 기본 그림과 프레임 재사용

> 2026-12-07 · 이미지 자동화(C) · 이슈 #47 (P11 기본 그림과 프레임 재사용)
> 코드는 `image_pipeline/make_defaults.py`와 `image_pipeline/generator.py`, 사진 출처는 `image_pipeline/assets/SOURCES.md`.

## 기본 그림

기사 사진과 Claude 그림이 모두 안 되면 카테고리마다 미리 만들어 둔 그림이 나온다. 동그라미였던 임시 그림을 CC0 사진 10장으로 만든 그림으로 바꿨다.

![카테고리 기본 그림 10개](images/default_frames.png)

위는 사진, 아래는 프레임 첫 장이다. 기사 사진과 똑같이 `generate()`로 만들어서 선, 색, 흰 테두리, 살랑임이 기사 그림과 같다. 그 카테고리의 어떤 기사에 붙어도 어색하지 않은 물건을 골랐다. 예를 들어 사회에 수갑을 쓰면 학교 기사에도 수갑이 나온다.

### 다시 만들기

```
python -m image_pipeline.make_defaults
```

`image_pipeline/assets/default_photos/{category}.jpg`로 `image_pipeline/assets/defaults/{category}/`의 6장을 다시 만든다. 사진, `style.json`, `pipeline.json`의 그리기 값을 바꿨을 때 돌린다. 배경 제거 모델이 필요하다(`python -m image_pipeline.download_models`).

사진으로 그리지 못한 카테고리는 있던 그림을 그대로 두고 이유를 보여 준 뒤 종료 코드 1로 끝난다. 색을 바꾸고 다시 만들지 않으면 `test_repo_defaults_use_current_style`이 알려 준다.

기본 그림 파일이 없거나 깨졌을 때만 예전의 동그라미(`processors/placeholder.py`)가 나온다.

## 프레임 재사용

| 그림 | 프레임 폴더 (`generated/frames/` 아래) | 같이 쓰는 기사 |
|---|---|---|
| 기사 사진 | `{id}` | 없음. 사물이 같아도 기사마다 사진이 다르다 |
| Claude가 그린 그림 | `library/{사물}_{category}`, 예: `library/soccer_ball_sports` | 사물과 카테고리가 같은 기사 |
| 기본 그림 | `library/default_{category}` | 카테고리가 같은 기사 |

- **한 번 만든 폴더는 고치지 않는다.** 이미 다른 기사가 가리키고 있고, 앱도 받은 그림을 폴더 이름으로 저장해 두어서 이름이 같으면 예전 그림이 계속 나온다.
- **그림이 바뀌면 다음 번호에 새로 만든다.** 저장된 6장과 픽셀까지 같을 때만 그 폴더를 다시 쓰고, 다르거나 빠진 장이 있으면 `library/default_life_2`처럼 새 폴더를 만든다. 그래서 동그라미가 이미 저장된 PC에서도 폴더를 지울 필요 없이 새 기본 그림이 나온다.
- Claude 그림이 마음에 들지 않아 `generated/ai_drawings/`의 파일을 지우고 다시 그려도 새 폴더가 생긴다.

중간 결과와 기록은 기사마다 `generated/debug/{id}/`에 남는다(같은 기사를 다시 돌리면 `{id}_2`). 프레임 폴더 이름과 다를 수 있어서 `result.json`의 `frame_dir`에 실제로 돌려준 폴더를 적는다.

## 한계

- 이미 만든 기사는 그대로다. 새 그림은 새로 만드는 기사부터 나온다.
- `generated/frames/library/`를 지우면 번호가 처음부터 다시 시작한다. 그사이 그림이 바뀌었다면 앱이 같은 이름으로 저장해 둔 예전 그림을 보여 줄 수 있으므로 지우지 않는다.
- 같은 카테고리의 기사가 이어서 기본 그림이 되면 같은 그림이 연달아 보인다.
