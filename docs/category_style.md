# 카테고리 스타일 (색·흰 테두리)

> 2026-12-05 · 이미지 자동화(C) · 이슈 #42 (P7 카테고리 스타일 입히기), 서브 이슈 #183~#185
> 값은 모두 `image_pipeline/styles/style.json`에 있다.

## 모양

사진에서 만든 선 그림에 스타일을 입혀 흰 테두리 스티커처럼 만든다(`styles/apply_style.py`). 어떤 사진에서 나온 그림이든 모양새는 같고, 면 색만 카테고리마다 다르다.

- **면**: 바깥 윤곽 안을 카테고리 색으로 칠한다. 인물도 사물처럼 안쪽 선까지 그린다. `pipeline.json`의 `person_silhouette`을 `true`로 하면 인물은 실루엣이라 면 색과 바깥 선만 보인다.
- **선**: `line_color`. 바깥 선은 `line_width_px`, 안쪽 선은 그 절반.
- **흰 테두리**: 바깥 선 밖으로 `border_width_px`만큼 흰 띠를 두른다. 어두운 바탕화면에서도 그림이 묻히지 않는다.
- 사진과 AI 그림이 모두 실패했을 때 쓰는 [기본 그림](default_frames.md)도 같은 방법으로 만들어 색과 흰 테두리가 같다.

중간 결과는 `generated/debug/{폴더}/`에 `*_line.svg`(스타일 전) → `*_style.svg`(스타일 후) → `*_frame.png` 순서로 남는다.

![카테고리 10색 시안](images/category-style-samples.png)

위 네 줄은 밝은 바탕, 아래 네 줄은 어두운 바탕이다. 목업 사진 snowman, soccer_ball, bar_chart(사물)와 person_speech(인물)의 선 그림에 10색을 입혔다. 한 칸은 실제 프레임(256px)의 절반 크기라 안쪽 선이 실제보다 가늘게 보인다.

## 카테고리 10색 (P7 PR 리뷰에서 팀이 확정)

| 카테고리 | 뜻 | 색 | 선(`#222222`)과 명암비 |
|---|---|---|---|
| `politics` | 정치 | `#4a6fd9` | 3.5 |
| `economy` | 경제 | `#2e9e6b` | 4.7 |
| `society` | 사회 | `#d9874a` | 5.7 |
| `world` | 세계 | `#3fa7c4` | 5.7 |
| `tech` | 기술 | `#9c81ee` | 5.1 |
| `entertainment` | 연예 | `#d94a8c` | 4.0 |
| `sports` | 스포츠 | `#3cb043` | 5.7 |
| `life` | 생활 | `#e0b030` | 7.9 |
| `disaster` | 재난 | `#d94a4a` | 3.8 |
| `etc` | 기타 | `#8a8f98` | 4.9 |

- 명암비는 WCAG 계산식으로 쟀다. 10색 모두 그림 요소 기준(3 이상)을 넘어서 면 위의 선이 또렷이 보인다. 가장 낮은 것은 `politics`(3.46)다.
- 색 차이는 사람 눈에 가깝게 맞춘 CIEDE2000(ΔE2000)으로 쟀다. 0이면 같은 색이고, 1~2 아래면 나란히 놓아도 거의 구분하기 어렵다. 가장 비슷한 쌍은 `economy`·`sports`(초록 두 가지, 11.4), `politics`·`tech`(파랑·보라, 15.4), `tech`·`etc`(17.6), `entertainment`·`disaster`(분홍·빨강, 18.4)다. 나란히 놓으면 구분되지만 한 장만 보면 헷갈릴 수 있다.
- 적록색각이상(빨강·초록을 잘 구분하지 못하는 색각, 적색맹·녹색맹)을 흉내 내 보면(Machado 2009) 가장 가까운 쌍은 녹색맹에서 `society`·`sports`(4.0), 적색맹에서 `sports`·`life`(6.1)다. 10색을 모두 또렷이 구분되게 하기는 어렵다.
- 처음 시안의 `tech`(`#7b5cd6`)는 녹색맹에서 `politics`와 거의 같은 색(ΔE2000 0.5)이 됐다. 데스크톱 기사 카드에는 카테고리 이름이 없어 색으로 구분해야 해서, P7 PR 리뷰에서 같은 보라를 밝게 바꿨다(`#9c81ee`). 이제 `politics`와의 색 차이는 녹색맹 12.8, 적색맹 8.5, 정상 15.4다.
- 색을 바꿀 때는 `style.json`의 `category_colors`와 `image_pipeline/config.py`의 `DEFAULT_STYLE`을 같이 고친다. 한쪽만 고치면 테스트(`test_default_style_matches_repo_file`)가 알려 준다. 커밋해 둔 기본 그림(`image_pipeline/assets/defaults/`)도 이 색으로 그린 것이라 `python -m image_pipeline.make_defaults`로 다시 만든다. `DEFAULT_STYLE`은 `style.json`을 못 읽거나 값이 틀렸을 때(`#rrggbb` 모양이 아니거나 빠짐) 그 자리에 쓰는 값이다. 이때는 경고 로그를 남긴다. 고친 값은 프로그램을 다시 켜면 반영된다.

## 그 밖의 값

| 키 | 값 | 근거 |
|---|---|---|
| `line_width_px` | 6 | 프레임(256px) 기준 바깥 선 굵기. 안쪽 선은 3px. 오버레이에서 작게 보여도 선이 보인다(P5에서 정함) |
| `line_color` | `#222222` | 순검정보다 덜 딱딱하고, 10색 모두와 명암비 3 이상 |
| `border_width_px` | 8 | 선 절반(3px) + 8px + 살랑임(`sway_px` 3px) = 14px이 사진 그림의 여백(프레임에서 약 21px, `pipeline.json`의 `cutout_margin_ratio` 0.1) 안에 들어가서 잘리지 않는다. 목업 6장에서 그림 끝과 프레임 끝 사이가 6장 모두 9px 이상 남는다 |
| `border_color` | `#ffffff` | 흰 테두리 |
| `padding_px` | 24 | 기본 그림 파일이 깨졌을 때 나오는 동그라미의 여백. 사진 그림의 여백은 `cutout_margin_ratio` |
| `silhouette_color` | `#3a3f4b` | 인물 실루엣을 켰을 때(`person_silhouette`) 선 찾기 전에 칠하는 색(P4). 프레임에서는 카테고리 색 면으로 덮인다 |

- px 값은 0~32 사이의 정수만 받는다(프레임의 1/8). 범위 밖이거나 소수면 기본값을 쓴다.
- 흰 테두리의 실제 상한은 여백에 달려 있다. 선 절반(3px) + 테두리 + 가장자리가 번지는 몫(2px) + 살랑임으로 밀리는 양(`sway_px` 3px)이 여백(약 21px)보다 작아야 해서, 지금 여백에서는 13px까지다(`config.maxBorderPx`). 이보다 굵게 적으면 프레임 밖으로 잘리므로 경고 로그를 남기고 13px로 줄여 그린다. 선을 굵게 하면 상한은 그만큼 줄어든다. 더 굵게 하려면 `cutout_margin_ratio`도 같이 키운다.
