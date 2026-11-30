"""rembg 모델 미리 받기 (첫 실행·데모 PC). 사용자 홈의 .u2net 폴더에 저장된다.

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
