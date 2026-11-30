"""④ 자동 임계값 엣지, ⑤ 작은 선 지우기·점 줄이기."""

import numpy as np


def detectEdges(cutImage: np.ndarray, sigma: float) -> np.ndarray:
    """사진 밝기 중앙값으로 Canny 상·하한을 정해 엣지 이미지를 돌려준다."""
    raise NotImplementedError


def simplifyContours(edgeImage: np.ndarray, minLengthPx: int) -> list[np.ndarray]:
    """짧은 선을 버리고 남은 윤곽선의 점 개수를 줄인다."""
    raise NotImplementedError
