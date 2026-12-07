# 카테고리 기본 그림

> 2026-12-07 · 이미지 자동화(C) · 이슈 #47 (P11 기본 그림과 프레임 재사용)
> 코드는 `image_pipeline/make_defaults.py`, 사진 출처는 `image_pipeline/assets/SOURCES.md`.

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
