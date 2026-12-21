"""
Pre-downloads and bundles all OCR models (TrOCR + PaddleOCR) inside backend/models/
so the application runs 100% offline with zero runtime internet requests.
"""
import os
import shutil
from pathlib import Path

os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
os.environ.setdefault("FLAGS_use_mkldnn", "0")

BACKEND_DIR = Path(__file__).resolve().parent
MODELS_DIR = BACKEND_DIR / "models"
TROCR_DIR = MODELS_DIR / "trocr-base-handwritten"
PADDLE_DIR = MODELS_DIR / "paddle"
RAPID_DIR = MODELS_DIR / "rapidocr"


def bundle_rapidocr() -> None:
    det_dst = RAPID_DIR / "PP-OCRv6_det_small.onnx"
    rec_dst = RAPID_DIR / "PP-OCRv6_rec_small.onnx"
    if det_dst.exists() and rec_dst.exists():
        print(f"[OK] RapidOCR ONNX models already bundled at {RAPID_DIR}")
        return

    import rapidocr
    from rapidocr import RapidOCR, OCRVersion, ModelType

    print("[SETUP] Downloading RapidOCR PP-OCRv6 small ONNX models...")
    RapidOCR(params={
        "Global.use_cls": False,
        "Det.ocr_version": OCRVersion.PPOCRV6,
        "Det.model_type": ModelType.SMALL,
        "Rec.ocr_version": OCRVersion.PPOCRV6,
        "Rec.model_type": ModelType.SMALL,
    })

    pkg_models = Path(rapidocr.__file__).resolve().parent / "models"
    RAPID_DIR.mkdir(parents=True, exist_ok=True)
    for fname in ("PP-OCRv6_det_small.onnx", "PP-OCRv6_rec_small.onnx"):
        src = pkg_models / fname
        dst = RAPID_DIR / fname
        if src.exists() and not dst.exists():
            shutil.copy2(src, dst)
    print(f"[OK] RapidOCR ONNX models saved locally to {RAPID_DIR}")


def bundle_trocr() -> None:
    if (TROCR_DIR / "config.json").exists():
        print(f"[OK] TrOCR already bundled at {TROCR_DIR}")
        return

    from transformers import TrOCRProcessor, VisionEncoderDecoderModel

    model_name = os.environ.get("TROCR_MODEL", "microsoft/trocr-base-handwritten")
    print(f"[SETUP] Saving TrOCR ({model_name}) to {TROCR_DIR} ...")
    TROCR_DIR.mkdir(parents=True, exist_ok=True)
    processor = TrOCRProcessor.from_pretrained(model_name)
    model = VisionEncoderDecoderModel.from_pretrained(model_name)
    processor.save_pretrained(str(TROCR_DIR))
    model.save_pretrained(str(TROCR_DIR))
    print(f"[OK] TrOCR saved locally to {TROCR_DIR}")


def bundle_paddle() -> None:
    det_dst = PADDLE_DIR / "PP-OCRv6_medium_det"
    rec_dst = PADDLE_DIR / "PP-OCRv6_medium_rec"
    if det_dst.exists() and rec_dst.exists():
        print(f"[OK] PaddleOCR models already bundled at {PADDLE_DIR}")
        return

    paddlex_cache = Path.home() / ".paddlex" / "official_models"
    det_src = paddlex_cache / "PP-OCRv6_medium_det"
    rec_src = paddlex_cache / "PP-OCRv6_medium_rec"

    if not (det_src.exists() and rec_src.exists()):
        print("[SETUP] Downloading PaddleOCR models...")
        from paddleocr import PaddleOCR

        PaddleOCR(
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
            enable_mkldnn=False,
            lang="en",
        )

    PADDLE_DIR.mkdir(parents=True, exist_ok=True)
    if det_src.exists() and not det_dst.exists():
        shutil.copytree(det_src, det_dst)
    if rec_src.exists() and not rec_dst.exists():
        shutil.copytree(rec_src, rec_dst)
    print(f"[OK] PaddleOCR models saved locally to {PADDLE_DIR}")


if __name__ == "__main__":
    bundle_rapidocr()
    bundle_trocr()
    bundle_paddle()
    print("[DONE] All OCR models are bundled locally for offline use.")
