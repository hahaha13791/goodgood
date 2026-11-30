"""rembg 모델 미리 받기 (첫 실행·데모 PC). pipeline.json의 rembg_model, 약 170MB.

사용자 폴더의 .rembg/models/{모델 이름}/ 에 저장된다 (rembg 2.0.88부터. 예전 버전은 .u2net).
파이프라인은 모델 파일이 없으면 내려받지 않고 기본 그림으로 넘어가므로, 데모 PC에서는 먼저 돌려 둔다.

실행: python -m image_pipeline.download_models
"""

from rembg import new_session

from image_pipeline.config import loadPipelineConfig


def main() -> None:
    """pipeline.json에 적힌 rembg 모델을 내려받는다."""
    modelName = loadPipelineConfig()["rembg_model"]
    new_session(modelName)
    print(f"받음: {modelName}")


if __name__ == "__main__":
    main()
