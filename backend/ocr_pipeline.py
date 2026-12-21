import logging
import os
import re
import warnings
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image, ImageOps

from excel_service import normalize_display_date
from models import ReceiptRecord

logger = logging.getLogger(__name__)

# Reduce noisy Paddle/HuggingFace logs and disable oneDNN PIR bug on Windows
os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
os.environ.setdefault("FLAGS_use_mkldnn", "0")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
warnings.filterwarnings("ignore", message="No ccache found.*")

SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}


class OCRToken:
    def __init__(self, box: np.ndarray, text: str, score: float):
        self.box = box.astype(np.float32)  # shape (4, 2)
        self.text = text.strip()
        self.score = float(score)
        self.x1 = float(np.min(self.box[:, 0]))
        self.y1 = float(np.min(self.box[:, 1]))
        self.x2 = float(np.max(self.box[:, 0]))
        self.y2 = float(np.max(self.box[:, 1]))
        self.cx = (self.x1 + self.x2) / 2.0
        self.cy = (self.y1 + self.y2) / 2.0
        self.w = max(1.0, self.x2 - self.x1)
        self.h = max(1.0, self.y2 - self.y1)


class ReceiptOCRPipeline:
    """
    Hybrid OCR Pipeline combining:
    - OpenCV: illumination normalization, dashed-baseline suppression, tight ink cropping,
      and self-calibrated checkbox tick detection
    - PaddleOCR: printed anchor localization & printed text recognition (Receipt NO, labels)
    - TrOCR (microsoft/trocr-base-handwritten): handwritten field recognition (Name, Amount, Date)
    """

    def __init__(self) -> None:
        self._rapid = None
        self._rapid_v3 = False
        self._paddle = None
        self._paddle_api_v3 = False
        self._trocr_processor = None
        self._trocr_model = None
        self._trocr_device = "cpu"
        self._orientation_cache: Dict[str, int] = {}

    def _ensure_ocr(self):
        """
        Prefer RapidOCR v3 (ONNX Runtime with PP-OCRv5 English mobile models)
        for 10x-20x faster CPU inference (~1.5-3s/receipt) with high handwriting accuracy.
        Falls back to rapidocr_onnxruntime or PaddleOCR if unavailable.
        """
        if self._rapid is not None:
            return ("rapid_v3" if self._rapid_v3 else "rapid", self._rapid)
        if self._paddle is not None:
            return ("paddle", self._paddle)

        try:
            from rapidocr import RapidOCR, OCRVersion, ModelType

            logger.info("Initializing RapidOCR v3 (ONNX Runtime, PP-OCRv6 small) engine...")
            local_rapid = Path(__file__).resolve().parent / "models" / "rapidocr"
            det_onnx = local_rapid / "PP-OCRv6_det_small.onnx"
            rec_onnx = local_rapid / "PP-OCRv6_rec_small.onnx"

            params: Dict[str, Any] = {
                "Global.use_cls": False,
                "Det.ocr_version": OCRVersion.PPOCRV6,
                "Det.model_type": ModelType.SMALL,
                "Rec.ocr_version": OCRVersion.PPOCRV6,
                "Rec.model_type": ModelType.SMALL,
                "Det.limit_type": "max",
                "Det.limit_side_len": 1280,
            }
            if det_onnx.exists() and rec_onnx.exists():
                params["Det.model_path"] = str(det_onnx)
                params["Rec.model_path"] = str(rec_onnx)
                logger.info("Using bundled offline RapidOCR PP-OCRv6 models from %s", local_rapid)

            self._rapid = RapidOCR(params=params)
            self._rapid_v3 = True
            logger.info("RapidOCR v3 (ONNX Runtime) initialized.")
            return ("rapid_v3", self._rapid)
        except ImportError:
            pass

        try:
            from rapidocr_onnxruntime import RapidOCR as RapidOCRLegacy

            logger.info("Initializing RapidOCR legacy (ONNX Runtime) engine...")
            self._rapid = RapidOCRLegacy(
                det_use_cuda=False,
                cls_use_cuda=False,
                rec_use_cuda=False,
            )
            self._rapid_v3 = False
            logger.info("RapidOCR legacy (ONNX Runtime) initialized.")
            return ("rapid", self._rapid)
        except ImportError:
            logger.info("RapidOCR not installed; falling back to PaddleOCR.")

        return ("paddle", self._ensure_paddle())

    def _ensure_paddle(self):
        if self._paddle is not None:
            return self._paddle

        from paddleocr import PaddleOCR

        logger.info("Initializing PaddleOCR engine...")
        local_paddle = Path(__file__).resolve().parent / "models" / "paddle"
        det_dir = local_paddle / "PP-OCRv6_medium_det"
        rec_dir = local_paddle / "PP-OCRv6_medium_rec"

        try:
            kwargs: Dict[str, Any] = {
                "use_doc_orientation_classify": False,
                "use_doc_unwarping": False,
                "use_textline_orientation": False,
                "enable_mkldnn": False,
                "text_det_limit_side_len": 960,
                "lang": "en",
            }
            if det_dir.exists() and rec_dir.exists():
                kwargs["text_detection_model_dir"] = str(det_dir)
                kwargs["text_recognition_model_dir"] = str(rec_dir)
                logger.info("Using bundled offline PaddleOCR models from %s", local_paddle)

            # PaddleOCR v3.x API (disable mkldnn to avoid Windows PIR oneDNN error)
            self._paddle = PaddleOCR(**kwargs)
            self._paddle_api_v3 = hasattr(self._paddle, "predict")
        except TypeError:
            # PaddleOCR v2.x fallback
            self._paddle = PaddleOCR(use_angle_cls=True, lang="en", show_log=False)
            self._paddle_api_v3 = False

        logger.info("PaddleOCR initialized (v3=%s)", self._paddle_api_v3)
        return self._paddle

    def _ensure_trocr(self):
        if self._trocr_model is not None and self._trocr_processor is not None:
            return self._trocr_processor, self._trocr_model

        import torch
        from transformers import TrOCRProcessor, VisionEncoderDecoderModel

        local_trocr = Path(__file__).resolve().parent / "models" / "trocr-base-handwritten"
        if (local_trocr / "config.json").exists():
            os.environ["HF_HUB_OFFLINE"] = "1"
            os.environ["TRANSFORMERS_OFFLINE"] = "1"
            model_source = str(local_trocr)
            local_only = True
            logger.info("Loading bundled offline TrOCR model from %s ...", model_source)
        else:
            model_source = os.environ.get("TROCR_MODEL", "microsoft/trocr-base-handwritten")
            local_only = False
            logger.info("Loading TrOCR model: %s ...", model_source)

        self._trocr_device = "cuda" if torch.cuda.is_available() else "cpu"
        self._trocr_processor = TrOCRProcessor.from_pretrained(
            model_source, local_files_only=local_only
        )
        self._trocr_model = VisionEncoderDecoderModel.from_pretrained(
            model_source, local_files_only=local_only
        )
        self._trocr_model.to(self._trocr_device)
        self._trocr_model.eval()
        logger.info("TrOCR loaded on device=%s (offline=%s)", self._trocr_device, local_only)
        return self._trocr_processor, self._trocr_model

    def warmup(self) -> None:
        self._ensure_ocr()

    def status(self) -> Dict[str, Any]:
        return {
            "ocr_engine": "rapidocr-onnxruntime" if self._rapid is not None else ("paddleocr" if self._paddle is not None else "unloaded"),
            "paddle_loaded": (self._rapid is not None) or (self._paddle is not None),
            "trocr_loaded": self._trocr_model is not None,
            "trocr_device": self._trocr_device,
        }

    # ------------------------------------------------------------------
    # Image Loading & OpenCV Handwriting Enhancement
    # ------------------------------------------------------------------
    @staticmethod
    def _resize_landscape(img: np.ndarray) -> np.ndarray:
        h, w = img.shape[:2]
        target_w = 1600
        if w > target_w:
            scale = target_w / float(w)
            img = cv2.resize(img, (target_w, int(h * scale)), interpolation=cv2.INTER_AREA)
        elif w < 1000:
            scale = 1200 / float(w)
            img = cv2.resize(img, (1200, int(h * scale)), interpolation=cv2.INTER_CUBIC)
        return img

    @staticmethod
    def load_image_raw(image_path: str) -> np.ndarray:
        """Load image honoring EXIF orientation without resizing."""
        try:
            with Image.open(image_path) as pil_im:
                pil_im = ImageOps.exif_transpose(pil_im).convert("RGB")
                return cv2.cvtColor(np.array(pil_im), cv2.COLOR_RGB2BGR)
        except Exception:
            data = np.fromfile(image_path, dtype=np.uint8)
            img = cv2.imdecode(data, cv2.IMREAD_COLOR)
            if img is None:
                raise ValueError(f"Could not read image file: {image_path}")
            return img

    @classmethod
    def load_image(cls, image_path: str) -> np.ndarray:
        img = cls.load_image_raw(image_path)
        return cls._resize_landscape(img)

    @staticmethod
    def _score_upright_receipt(tokens: List[OCRToken], h: int) -> int:
        top_keys = ("seva trust", "jalaram", "497a", "staines", "hounslow", "charity reg", "1011469", "no:")
        bot_keys = ("donation", "receipt of", "cash", "cheque", "taxpayer", "gift aid", "date:")
        score = 0
        for tok in tokens:
            low = tok.text.lower()
            if tok.cy < h * 0.55 and any(k in low for k in top_keys):
                score += 2
            elif tok.cy > h * 0.50 and any(k in low for k in bot_keys):
                score += 2
        return score

    def get_cached_rotation(self, image_path: str) -> Optional[int]:
        return self._orientation_cache.get(str(Path(image_path).resolve()))

    def _load_landscape_and_ocr(self, image_path: str) -> Tuple[np.ndarray, List[OCRToken]]:
        """
        Load receipt image; if portrait (h > w), auto-rotate to upright landscape
        (choosing between 90° CW and 90° CCW using receipt anchor positions) and
        return both the landscape image and its OCR tokens.
        """
        raw = self.load_image_raw(image_path)
        rh, rw = raw.shape[:2]
        resolved = str(Path(image_path).resolve())

        if rh <= rw:
            img = self._resize_landscape(raw)
            toks_0 = self._run_paddle(img)
            score_0 = self._score_upright_receipt(toks_0, img.shape[0])
            if score_0 >= 4:
                self._orientation_cache[resolved] = 0
                return img, toks_0

            logger.info(
                "Landscape receipt %s scored low (%d); checking 180° rotation...",
                Path(image_path).name,
                score_0,
            )
            cand_180 = self._resize_landscape(cv2.rotate(raw, cv2.ROTATE_180))
            toks_180 = self._run_paddle(cand_180)
            score_180 = self._score_upright_receipt(toks_180, cand_180.shape[0])
            if score_180 > score_0:
                logger.info(
                    "Upside-down landscape receipt detected for %s (score %d -> %d); using 180° rotation.",
                    Path(image_path).name,
                    score_0,
                    score_180,
                )
                self._orientation_cache[resolved] = 180
                return cand_180, toks_180

            self._orientation_cache[resolved] = 0
            return img, toks_0

        logger.info("Portrait receipt detected (%dx%d) for %s; rotating to landscape...", rw, rh, Path(image_path).name)
        cand_cw = self._resize_landscape(cv2.rotate(raw, cv2.ROTATE_90_CLOCKWISE))
        toks_cw = self._run_paddle(cand_cw)
        score_cw = self._score_upright_receipt(toks_cw, cand_cw.shape[0])

        if score_cw >= 4:
            self._orientation_cache[resolved] = 90
            return cand_cw, toks_cw

        cand_ccw = self._resize_landscape(cv2.rotate(raw, cv2.ROTATE_90_COUNTERCLOCKWISE))
        toks_ccw = self._run_paddle(cand_ccw)
        score_ccw = self._score_upright_receipt(toks_ccw, cand_ccw.shape[0])

        if score_ccw > score_cw:
            self._orientation_cache[resolved] = 270
            return cand_ccw, toks_ccw

        self._orientation_cache[resolved] = 90
        return cand_cw, toks_cw

    @staticmethod
    def _crop(img: np.ndarray, x1: float, y1: float, x2: float, y2: float) -> np.ndarray:
        h, w = img.shape[:2]
        ix1 = max(0, min(w - 1, int(round(x1))))
        iy1 = max(0, min(h - 1, int(round(y1))))
        ix2 = max(ix1 + 1, min(w, int(round(x2))))
        iy2 = max(iy1 + 1, min(h, int(round(y2))))
        return img[iy1:iy2, ix1:ix2]

    @staticmethod
    def _prepare_handwriting_for_trocr(crop_bgr: np.ndarray) -> Optional[Image.Image]:
        """
        OpenCV preprocessing for handwritten fields on yellow receipt paper:
        1. Flatten illumination so yellow paper becomes clean white.
        2. Suppress printed horizontal dashed baseline (-------) along the bottom.
        3. Tightly crop around the actual handwritten ink columns so TrOCR does not
           hallucinate over wide empty dashed lines.
        """
        if crop_bgr.size == 0 or crop_bgr.shape[0] < 10 or crop_bgr.shape[1] < 10:
            return None

        gray = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY)
        ch, cw = gray.shape[:2]

        # Flatten uneven yellow paper lighting
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (31, 31))
        bg = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, kernel)
        norm = cv2.divide(gray, np.maximum(bg, 1), scale=255)

        # Detect dark ink pixels relative to white background
        ink_mask = (norm < 215).astype(np.uint8) * 255

        # Remove thin printed horizontal dashed lines AND any solid horizontal divider bars
        num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(ink_mask, connectivity=8)
        cleaned_mask = ink_mask.copy()
        for lbl in range(1, num_labels):
            x, y, bw, bh, area = stats[lbl]
            # Solid horizontal divider bar spanning a wide portion of the crop
            if bw > cw * 0.25 and bh <= 14 and (bw / max(bh, 1)) >= 8.0:
                cleaned_mask[labels == lbl] = 0
            # Printed dashes along bottom/top edges (flat wide components)
            elif bh <= 7 and bw >= 8 and (bw / max(bh, 1)) >= 2.0 and (y > int(ch * 0.45) or y < int(ch * 0.15)):
                cleaned_mask[labels == lbl] = 0
            # Remove tiny dust specks
            elif area <= 3:
                cleaned_mask[labels == lbl] = 0

        # Check if meaningful handwriting ink remains in upper/middle band
        upper_band = cleaned_mask[int(ch * 0.05):int(ch * 0.85), :]
        if np.sum(upper_band > 0) < 30:
            return None

        # Tightly crop horizontally & vertically around the remaining ink
        col_sums = np.sum(cleaned_mask > 0, axis=0)
        row_sums = np.sum(cleaned_mask > 0, axis=1)
        xs = np.where(col_sums >= 2)[0]
        ys = np.where(row_sums >= 2)[0]
        if len(xs) < 4 or len(ys) < 4:
            return None

        pad_x = 12
        pad_y = 6
        tx1 = max(0, int(xs[0]) - pad_x)
        tx2 = min(cw, int(xs[-1]) + pad_x)
        ty1 = max(0, int(ys[0]) - pad_y)
        ty2 = min(ch, int(ys[-1]) + pad_y)

        # Erase suppressed dashes in the normalized grayscale image by setting removed pixels to white
        erased_dashes = (ink_mask > 0) & (cleaned_mask == 0)
        clean_gray = norm.copy()
        clean_gray[erased_dashes] = 255

        tight = clean_gray[ty1:ty2, tx1:tx2]
        # Contrast stretch so faint pencil strokes are dark and legible
        p2, p95 = np.percentile(tight, (2, 95))
        if p95 > p2 + 12:
            tight = np.clip((tight.astype(np.float32) - p2) * (255.0 / (p95 - p2)), 0, 255).astype(np.uint8)
        tight = np.where(tight > 220, 255, tight).astype(np.uint8)

        padded = cv2.copyMakeBorder(tight, 10, 10, 14, 14, cv2.BORDER_CONSTANT, value=255)
        rgb = cv2.cvtColor(padded, cv2.COLOR_GRAY2RGB)
        return Image.fromarray(rgb)

    # ------------------------------------------------------------------
    # OCR Detection & Recognition (RapidOCR ONNX Runtime / PaddleOCR)
    # ------------------------------------------------------------------
    def _run_paddle(self, img_bgr: np.ndarray) -> List[OCRToken]:
        kind, ocr = self._ensure_ocr()
        tokens: List[OCRToken] = []

        if kind == "rapid_v3":
            out = ocr(img_bgr, use_cls=False)
            if out is not None and out.boxes is not None and out.txts is not None:
                scores = out.scores if out.scores is not None else [1.0] * len(out.txts)
                for poly, text, score in zip(out.boxes, out.txts, scores):
                    if text and str(text).strip():
                        tokens.append(OCRToken(np.array(poly), str(text), float(score)))
            return tokens

        if kind == "rapid":
            result, _ = ocr(img_bgr, use_det=True, use_cls=False, use_rec=True)
            if result:
                for item in result:
                    poly, text, score = item[0], item[1], item[2]
                    if text and str(text).strip():
                        tokens.append(OCRToken(np.array(poly), str(text), float(score)))
            return tokens

        if self._paddle_api_v3:
            results = ocr.predict(img_bgr)
            for res in results:
                rec_texts = res.get("rec_texts", []) if isinstance(res, dict) else getattr(res, "rec_texts", [])
                rec_scores = res.get("rec_scores", []) if isinstance(res, dict) else getattr(res, "rec_scores", [])
                polys = (
                    res.get("rec_polys")
                    if isinstance(res, dict) and res.get("rec_polys") is not None
                    else res.get("dt_polys", []) if isinstance(res, dict) else getattr(res, "dt_polys", [])
                )
                for poly, text, score in zip(polys, rec_texts, rec_scores):
                    if text and str(text).strip():
                        tokens.append(OCRToken(np.array(poly), str(text), float(score)))
        else:
            results = ocr.ocr(img_bgr, cls=True)
            if results and results[0]:
                for line in results[0]:
                    poly = np.array(line[0])
                    text, score = line[1][0], float(line[1][1])
                    if text and str(text).strip():
                        tokens.append(OCRToken(poly, str(text), score))

        return tokens

    @staticmethod
    def _erase_dashed_line_bgr(crop_bgr: np.ndarray) -> np.ndarray:
        """
        Detect the dark printed horizontal dashed baseline in the lower half of a field crop
        and inpaint it cleanly with surrounding paper color so dashes are not glued to letters.
        """
        if crop_bgr.size == 0 or crop_bgr.shape[0] < 14 or crop_bgr.shape[1] < 20:
            return crop_bgr
        gray = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY)
        ch, cw = gray.shape
        dark = (gray < 80).astype(np.uint8)
        row_proj = np.sum(dark, axis=1)
        search = row_proj[int(ch * 0.45):]
        if len(search) == 0 or np.max(search) < cw * 0.14:
            return crop_bgr
        peak_y = int(ch * 0.45) + int(np.argmax(search))
        y1, y2 = max(0, peak_y - 3), min(ch, peak_y + 4)
        band = (gray[y1:y2, :] < 95).astype(np.uint8) * 255
        horiz_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (11, 1))
        dashes = cv2.morphologyEx(band, cv2.MORPH_OPEN, horiz_kernel)
        dashes = cv2.dilate(dashes, np.ones((3, 3), np.uint8), iterations=1)
        mask = np.zeros_like(gray)
        mask[y1:y2, :] = dashes
        return cv2.inpaint(crop_bgr, mask, 3, cv2.INPAINT_TELEA)

    def _run_paddle_on_crop(self, crop_bgr: np.ndarray, erase_dashes: bool = False) -> str:
        """
        Run PaddleOCR on an upscaled RGB crop (optionally inpainting the printed dashed line),
        falling back to contrast-enhanced grayscale only if empty.
        """
        if crop_bgr.size == 0 or crop_bgr.shape[0] < 10 or crop_bgr.shape[1] < 10:
            return ""
        work = self._erase_dashed_line_bgr(crop_bgr) if erase_dashes else crop_bgr
        upscaled = cv2.resize(work, None, fx=1.25, fy=1.25, interpolation=cv2.INTER_CUBIC)
        toks = self._run_paddle(upscaled)
        toks.sort(key=lambda t: t.x1)
        text = " ".join(t.text for t in toks).strip()
        if text:
            return text

        # Fallback: contrast-enhanced crop for very faint pencil strokes
        pil_img = self._prepare_handwriting_for_trocr(work)
        if pil_img is None:
            return ""
        arr = cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR)
        ch, cw = arr.shape[:2]
        if ch < 96:
            scale = 96.0 / max(ch, 1)
            arr = cv2.resize(arr, (int(cw * scale), 96), interpolation=cv2.INTER_CUBIC)
        toks = self._run_paddle(arr)
        toks.sort(key=lambda t: t.x1)
        return " ".join(t.text for t in toks).strip()

    # ------------------------------------------------------------------
    # TrOCR Handwriting Recognition (optional slow CPU fallback)
    # ------------------------------------------------------------------
    def _run_trocr(self, crop_bgr: np.ndarray) -> str:
        # TrOCR adds 7-15s per receipt on CPU; skip unless explicitly enabled via env var.
        if os.environ.get("ENABLE_TROCR_FALLBACK", "0") != "1":
            return ""
        pil_img = self._prepare_handwriting_for_trocr(crop_bgr)
        if pil_img is None:
            return ""
        import torch

        processor, model = self._ensure_trocr()
        pixel_values = processor(images=pil_img, return_tensors="pt").pixel_values.to(self._trocr_device)
        with torch.no_grad():
            generated_ids = model.generate(pixel_values, max_new_tokens=40)
        text = processor.batch_decode(generated_ids, skip_special_tokens=True)[0]
        return text.strip()

    # ------------------------------------------------------------------
    # Anchor Finding Helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _find_token(
        tokens: List[OCRToken],
        keywords: List[str],
        y_min: float = 0.0,
        y_max: float = 1e9,
        x_min: float = 0.0,
        x_max: float = 1e9,
    ) -> Optional[OCRToken]:
        best: Optional[OCRToken] = None
        best_score = -1.0
        for tok in tokens:
            if not (y_min <= tok.cy <= y_max and x_min <= tok.cx <= x_max):
                continue
            low = tok.text.lower()
            for kw in keywords:
                if kw in low:
                    match_quality = (len(kw) / max(len(low), 1)) + tok.score
                    if match_quality > best_score:
                        best_score = match_quality
                        best = tok
        return best

    @staticmethod
    def _tokens_in_rect(
        tokens: List[OCRToken], x1: float, y1: float, x2: float, y2: float
    ) -> List[OCRToken]:
        inside = [t for t in tokens if x1 <= t.cx <= x2 and y1 <= t.cy <= y2]
        inside.sort(key=lambda t: t.x1)
        return inside

    # ------------------------------------------------------------------
    # Checkbox Detection (OpenCV)
    # ------------------------------------------------------------------
    def _score_checkbox_region(
        self,
        img_bgr: np.ndarray,
        rx1: float,
        ry1: float,
        rx2: float,
        ry2: float,
        expected_size: float,
    ) -> Tuple[float, Optional[Tuple[int, int, int, int]]]:
        """
        Locate the printed square checkbox in the search region and score how strongly
        it is marked/ticked using interior ink density + top-right tick tail.
        """
        region = self._crop(img_bgr, rx1, ry1, rx2, ry2)
        if region.size == 0 or region.shape[0] < 12 or region.shape[1] < 12:
            return 0.0, None

        gray = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
        blur = cv2.GaussianBlur(gray, (3, 3), 0)
        thresh = cv2.adaptiveThreshold(
            blur, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 15, 7
        )

        contours, _ = cv2.findContours(thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        rh, rw = gray.shape[:2]
        min_side = max(10, int(expected_size * 0.45))
        max_side = min(min(rh, rw), int(expected_size * 1.9))

        best_box: Optional[Tuple[int, int, int, int]] = None
        best_geom_score = -1.0

        for cnt in contours:
            x, y, bw, bh = cv2.boundingRect(cnt)
            if bw < min_side or bh < min_side or bw > max_side or bh > max_side:
                continue
            aspect = bw / float(bh)
            if not (0.62 <= aspect <= 1.55):
                continue
            size_diff = abs((bw + bh) / 2.0 - expected_size) / max(expected_size, 1.0)
            y_center_dist = abs((y + bh / 2.0) - rh / 2.0) / max(rh, 1.0)
            geom = 2.0 - size_diff - y_center_dist
            if geom > best_geom_score:
                best_geom_score = geom
                best_box = (x, y, bw, bh)

        if best_box is None:
            side = int(np.clip(expected_size, 14, min(rh, rw) - 2))
            bx = max(0, (rw - side) // 2)
            by = max(0, (rh - side) // 2)
            best_box = (bx, by, side, side)

        bx, by, bw, bh = best_box
        paper_bg = float(np.percentile(gray, 78))

        # 1. Inner core of the checkbox (exclude outer border & drop shadow)
        pad_x = max(3, int(round(bw * 0.24)))
        pad_y = max(3, int(round(bh * 0.24)))
        ix1 = min(bx + bw - 2, bx + pad_x)
        iy1 = min(by + bh - 2, by + pad_y)
        ix2 = max(ix1 + 2, bx + bw - pad_x - 1)
        iy2 = max(iy1 + 2, by + bh - pad_y - 1)
        inner = gray[iy1:iy2, ix1:ix2]

        if inner.size == 0:
            return 0.0, best_box

        darkness = np.clip(paper_bg - inner.astype(np.float32), 0, 255)
        inner_dark_ratio = float(np.mean(darkness > 24.0))
        inner_mean_dark = float(np.mean(darkness)) / 120.0

        # 2. Check upper-right zone outside the box for diagonal tick tail
        tx1 = min(rw - 1, bx + int(bw * 0.5))
        tx2 = min(rw, bx + bw + int(bw * 1.1))
        ty1 = max(0, by - int(bh * 0.9))
        ty2 = max(ty1 + 2, by + int(bh * 0.2))
        tail_score = 0.0
        if tx2 > tx1 + 2 and ty2 > ty1 + 2:
            tail = gray[ty1:ty2, tx1:tx2]
            tail_dark = np.clip(paper_bg - tail.astype(np.float32), 0, 255)
            tail_ratio = float(np.mean(tail_dark > 24.0))
            tail_score = min(0.35, tail_ratio * 1.2)

        score = inner_dark_ratio * 0.70 + inner_mean_dark * 0.30 + tail_score * 0.40
        return round(score, 4), best_box

    def _detect_payment_and_tax_checkboxes(
        self, img_bgr: np.ndarray, tokens: List[OCRToken], don_tok: Optional[OCRToken]
    ) -> Tuple[str, str, Dict[str, float]]:
        h, w = img_bgr.shape[:2]
        scores: Dict[str, float] = {}

        y_lower = h * 0.62
        y_pay_max = h * 0.88

        cash_tok = self._find_token(tokens, ["cash"], y_min=y_lower, y_max=y_pay_max)
        cheque_tok = self._find_token(tokens, ["cheque", "check"], y_min=y_lower, y_max=y_pay_max)
        card_tok = self._find_token(tokens, ["credit card", "credit"], y_min=y_lower, y_max=y_pay_max)
        bank_tok = self._find_token(tokens, ["bank transfer", "bank"], y_min=y_lower, y_max=y_pay_max)

        found_pay = [t for t in (cash_tok, cheque_tok, card_tok, bank_tok) if t is not None]
        if found_pay:
            row_y = float(np.median([t.cy for t in found_pay]))
            text_h = float(np.median([t.h for t in found_pay]))
        else:
            row_y = h * 0.76
            text_h = h * 0.032

        expected_box = max(16.0, text_h * 0.95)

        defaults_x = {
            "Cash": w * 0.33,
            "Cheque": w * 0.46,
            "Credit Card": w * 0.585,
            "Bank Transfer": w * 0.725,
        }
        tok_map = {
            "Cash": cash_tok,
            "Cheque": cheque_tok,
            "Credit Card": card_tok,
            "Bank Transfer": bank_tok,
        }

        for label, tok in tok_map.items():
            # Handle PaddleOCR merging "Credit Card  Bank Transfer" into a single token
            if label == "Bank Transfer" and tok is not None and "credit" in tok.text.lower():
                cx = tok.x1 + tok.w * 0.47
                rx1 = cx - expected_box * 1.5
                rx2 = cx + expected_box * 1.5
                ry1 = tok.cy - text_h * 1.35
                ry2 = tok.cy + text_h * 1.15
            elif tok is not None:
                rx2 = tok.x1 - text_h * 0.25
                rx1 = tok.x1 - text_h * 3.1
                ry1 = tok.cy - text_h * 1.35
                ry2 = tok.cy + text_h * 1.15
            else:
                cx = defaults_x[label]
                rx1 = cx - expected_box * 1.6
                rx2 = cx + expected_box * 1.6
                ry1 = row_y - expected_box * 1.5
                ry2 = row_y + expected_box * 1.3

            sc, _ = self._score_checkbox_region(img_bgr, rx1, ry1, rx2, ry2, expected_box)
            scores[label] = sc

        sorted_pay = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
        best_mode, best_score = sorted_pay[0]
        unchecked_pay_scores = [sc for _, sc in sorted_pay[1:]]
        unchecked_baseline = float(np.median(unchecked_pay_scores)) if unchecked_pay_scores else 0.05

        if best_score < 0.08 and (best_score - unchecked_baseline) < 0.04:
            mode_of_payment = ""
        else:
            mode_of_payment = best_mode

        # Tax Relief checkbox: sits at x ≈ 0.54..0.60*w on the "Seva Trust temple..." line
        seva_tok = self._find_token(
            tokens,
            ["please tick this box", "seva trust temple", "reclaim tax"],
            y_min=h * 0.78,
            y_max=h * 0.96,
        )
        if seva_tok is not None:
            tax_y = seva_tok.cy
            # If token ended right at "Please tick this box" (did NOT merge "(Please see overleaf.)")
            if "overleaf" not in seva_tok.text.lower() and "please see" not in seva_tok.text.lower() and seva_tok.x2 < w * 0.62:
                tx1 = seva_tok.x2 - text_h * 0.15
                tx2 = seva_tok.x2 + text_h * 2.4
            else:
                # Fixed form column for the Tax Relief checkbox between "Please tick this box" and "(Please see overleaf.)"
                tx1 = w * 0.545
                tx2 = w * 0.595
            ty1 = tax_y - text_h * 1.3
            ty2 = tax_y + text_h * 1.15
        else:
            tax_y = (don_tok.cy + text_h * 1.65) if don_tok is not None else h * 0.895
            tx1 = w * 0.545
            tx2 = w * 0.595
            ty1 = tax_y - text_h * 1.3
            ty2 = tax_y + text_h * 1.15

        tax_score, _ = self._score_checkbox_region(img_bgr, tx1, ty1, tx2, ty2, expected_box)
        scores["Tax Relief"] = tax_score

        tax_threshold = max(0.16, unchecked_baseline + 0.11)
        tax_relief = "Y" if tax_score >= tax_threshold else "N"

        return mode_of_payment, tax_relief, scores

    # ------------------------------------------------------------------
    # Field Parsing & Post-Processing
    # ------------------------------------------------------------------
    @staticmethod
    def _parse_receipt_no(img_bgr: np.ndarray, tokens: List[OCRToken]) -> Tuple[str, float]:
        h, w = img_bgr.shape[:2]

        # Pass 1: Explicit "NO: 01256" anywhere on the receipt (handles photos with large margins)
        for tok in sorted(tokens, key=lambda t: t.cy):
            low = tok.text.lower()
            if "charity" in low or "reg" in low or "tel" in low or "1011469" in low:
                continue
            m = re.search(r"\bN[O0]\s*[:;.\-]?\s*(\d{4,6})\b", tok.text, re.IGNORECASE)
            if m:
                return m.group(1), tok.score

        # Pass 2: Separate "NO:" label token + 4-6 digit token immediately to its right
        for no_tok in sorted(tokens, key=lambda t: t.cy):
            low = no_tok.text.lower().strip()
            if "charity" in low or "reg" in low:
                continue
            if re.fullmatch(r"n[o0]\s*[:;.\-]?", low):
                candidates = [
                    t
                    for t in tokens
                    if t.x1 >= no_tok.x1 and abs(t.cy - no_tok.cy) <= no_tok.h * 1.5
                ]
                candidates.sort(key=lambda t: t.x1)
                for cand in candidates:
                    m = re.search(r"\b(\d{4,6})\b", cand.text)
                    if m and m.group(1) != "1011469":
                        return m.group(1), cand.score

        # Pass 3: Standalone 5-digit receipt number in the upper 65% of the image
        upper = [t for t in tokens if t.cy <= h * 0.65 and t.cx >= w * 0.25]
        for tok in sorted(upper, key=lambda t: t.cy):
            cleaned = tok.text.strip()
            if re.fullmatch(r"\d{5}", cleaned):
                return cleaned, tok.score

        return "", 0.0

    @staticmethod
    def _parse_amount(text: str) -> Optional[float]:
        """
        Extract GBP numeric amount from strings like:
        '£ 151=00', '12=00', '£12-00', '25.00', '£151', '25__0_'
        Strips all currency signs and returns pure float.
        """
        if not text:
            return None

        cleaned = text.strip()
        cleaned = re.sub(r"(?i)\b(gbp|rs\.?|inr|usd|eur|cash|card|cheque|bank|transfer)\b", "", cleaned)
        cleaned = re.sub(r"[£$€₹]", "", cleaned)
        cleaned = re.sub(r"^\s*[LfEtIF]\s*(?=\d)", "", cleaned)
        # Normalize handwritten decimal separators: 151=00, 12-00, 25__00 -> 151.00
        cleaned = re.sub(r"(\d)\s*[=\-:_]+\s*(\d{2})\b", r"\1.\2", cleaned)
        cleaned = re.sub(r"(\d)\s*[=\-:_]+\s*0\b", r"\1.00", cleaned)
        cleaned = cleaned.replace(",", "")
        cleaned = re.sub(r"(?<=\d)[oO](?=\d|\b)", "0", cleaned)
        cleaned = re.sub(r"(?<=\d)[lI|](?=\d|\b)", "1", cleaned)

        matches = re.findall(r"\d+(?:\.\d{1,2})?", cleaned)
        if not matches:
            return None

        for m in matches:
            try:
                val = float(m)
                if 0 < val <= 100_000:
                    return round(val, 2)
            except ValueError:
                continue
        return None

    @staticmethod
    def _parse_date(text: str) -> Optional[str]:
        """
        Parse handwritten dates like '11/12/2026', '12-12-26', '13-1226', '15/12/2026'
        and return normalized DD/MM/YYYY.
        """
        if not text:
            return None

        cleaned = text.strip()
        # Strip trailing "I am..." from "I am a UK taxpayer" if crop touched it
        cleaned = re.split(r"(?i)\b(?:i\s*am|1\s*am|lam|1al)\b", cleaned)[0]
        cleaned = cleaned.replace("O", "0").replace("o", "0")
        cleaned = re.sub(r"[LlI](?=\d)", "1", cleaned)
        cleaned = re.sub(r"(?<=\d)[LlI]", "1", cleaned)
        cleaned = re.sub(r"[\\|]", "/", cleaned)
        cleaned = re.sub(r"[_~—–]+", " ", cleaned)
        cleaned = re.sub(r"(?i)\bdate\s*:?\s*", "", cleaned)

        # Standard separated format: DD/MM/YYYY or DD-MM-YY (allow trailing '1' from "I am a UK taxpayer")
        m = re.search(r"(\d{1,2})\s*[/\-\.\s]+\s*(\d{1,2})\s*[/\-\.\s]+\s*(20\d{2}|\d{2})(?:\D|$|1\b)", cleaned)
        if not m:
            # Handle slashes misread as '1': e.g. 1511212026 or 1211212026 -> DD / MM / YYYY
            m = re.search(r"\b(\d{2})1(\d{2})1(20\d{2})\b", cleaned)
        if not m:
            # Handle merged day+month like "1212-26" or "1212/2026m" -> 12 / 12 / 2026
            m = re.search(r"(\d{2})(\d{2})\s*[/\-\.]\s*(20\d{2}|\d{2})", cleaned)
        if not m:
            # Handle merged month+year like "13-1226" -> 13 / 12 / 26
            m = re.search(r"(\d{1,2})\s*[/\-\.]\s*(\d{2})(\d{2})\b", cleaned)
        if not m:
            # Handle 6 or 8 consecutive digits like 11122026 or 121226
            m = re.search(r"\b(\d{2})(\d{2})(20\d{2}|\d{2})\b", cleaned)

        if not m:
            return None

        day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if year < 100:
            year += 2000

        if not (1 <= day <= 31 and 1 <= month <= 12 and 2000 <= year <= 2099):
            return None

        try:
            dt = datetime(year, month, day)
            return dt.strftime("%d/%m/%Y")
        except ValueError:
            return None

    @staticmethod
    def _clean_name(text: str) -> str:
        if not text:
            return ""
        # Strip label prefix if PaddleOCR merged it
        cleaned = re.sub(r"(?i)acknowledged\s+with\s+thanks\s+from\s*:?", "", text)
        cleaned = re.sub(r"(?i)charity\s+reg\s+no.*", "", cleaned)
        cleaned = re.sub(r"[_=\-]+", " ", cleaned)
        cleaned = re.sub(r"[^A-Za-z\s\.\'\-]", "", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip(" .-'")

        # Common OCR corrections for Indian / Gujarati donor names & honorifics
        # e.g. "bhui" -> "bhai" (both standalone and joined like "Shyam bhuiJani" -> "Shyam bhai Jani")
        cleaned = re.sub(r"(?i)bhui(?=[A-Z\s]|$)", "bhai", cleaned)
        cleaned = re.sub(r"(?i)(bhai)([A-Z])", r"\1 \2", cleaned)
        cleaned = re.sub(r"(?i)\bbha[il1]\b", "bhai", cleaned)
        cleaned = re.sub(r"(?i)\bbcn\b", "ben", cleaned)
        cleaned = re.sub(r"(?i)\bsh[a4]m\b", "Shah", cleaned)
        return cleaned

    # ------------------------------------------------------------------
    # Full Receipt Extraction
    # ------------------------------------------------------------------
    def process_receipt(
        self,
        image_path: str,
        fallback_date: str,
        sr_no: int = 1,
    ) -> ReceiptRecord:
        img_bgr, tokens = self._load_landscape_and_ocr(image_path)
        h, w = img_bgr.shape[:2]
        warnings: List[str] = []
        raw_summary: Dict[str, str] = {}
        confidence: Dict[str, float] = {}

        # Key vertical anchors
        charity_tok = self._find_token(
            tokens, ["charity reg", "1011469"], y_min=h * 0.25, y_max=h * 0.48
        )
        ack_tok = self._find_token(
            tokens,
            ["acknowledged with thanks", "thanks from", "acknowledged"],
            y_min=h * 0.35,
            y_max=h * 0.55,
        )
        addr_tok = self._find_token(
            tokens, ["address:", "address"], y_min=h * 0.42, y_max=h * 0.62, x_max=w * 0.25
        )
        don_tok = self._find_token(
            tokens, ["donation for", "donation"], y_min=h * 0.72, y_max=h * 0.92, x_max=w * 0.35
        )
        rec_of_tok = self._find_token(
            tokens, ["the receipt of", "receipt of"], y_min=h * 0.65, y_max=h * 0.86, x_max=w * 0.35
        )
        cash_tok = self._find_token(tokens, ["cash"], y_min=h * 0.65, y_max=h * 0.88)
        cheque_tok = self._find_token(tokens, ["cheque", "check"], y_min=h * 0.65, y_max=h * 0.88)
        date_tok = self._find_token(
            tokens, ["date:", "date"], y_min=h * 0.72, y_max=h * 0.92, x_min=w * 0.25, x_max=w * 0.60
        )
        taxpayer_tok = self._find_token(
            tokens, ["uk taxpayer", "i am a uk", "taxpayer"], y_min=h * 0.72, y_max=h * 0.92
        )

        # 1. Receipt Number (PaddleOCR)
        receipt_no, no_conf = self._parse_receipt_no(img_bgr, tokens)
        confidence["receipt_no"] = round(no_conf, 3)
        raw_summary["receipt_no"] = receipt_no
        if not receipt_no:
            warnings.append("Could not detect Receipt NO automatically.")

        # 2. Checkboxes: Mode of Payment & Tax Relief (OpenCV)
        mode_of_payment, tax_relief, cb_scores = self._detect_payment_and_tax_checkboxes(
            img_bgr, tokens, don_tok
        )
        confidence["mode_of_payment"] = cb_scores.get(mode_of_payment, 0.0) if mode_of_payment else 0.0
        confidence["tax_relief"] = cb_scores.get("Tax Relief", 0.0)
        raw_summary["checkbox_scores"] = ", ".join(f"{k}:{v:.2f}" for k, v in cb_scores.items())

        # 3. Name: "Acknowledged with thanks from:" (strictly BELOW the horizontal divider under Charity Reg No)
        divider_floor = (charity_tok.y2 + 18) if charity_tok is not None else 0.0
        if ack_tok is not None:
            merged_name = self._clean_name(ack_tok.text) if len(ack_tok.text) > 33 else ""
            nx1 = w * 0.275 if merged_name else ack_tok.x2 + 6
            nx2 = w * 0.84
            ny1 = max(divider_floor, ack_tok.y1 - 6)
            ny2 = (addr_tok.y1 - 4) if (addr_tok is not None and addr_tok.y1 > ny1 + 14) else (ack_tok.y2 + 10)
        elif addr_tok is not None:
            merged_name = ""
            nx1, nx2 = w * 0.275, w * 0.84
            ny1 = max(divider_floor, addr_tok.y1 - addr_tok.h * 1.65)
            ny2 = addr_tok.y1 - 4
        else:
            merged_name = ""
            nx1, ny1, nx2, ny2 = w * 0.275, max(divider_floor, h * 0.43), w * 0.84, h * 0.50

        name_crop = self._crop(img_bgr, nx1, ny1, nx2, ny2)
        paddle_name_toks = self._tokens_in_rect(tokens, nx1, ny1, nx2, ny2)
        full_page_name = merged_name or self._clean_name(" ".join(t.text for t in paddle_name_toks))
        # Always run zoomed PaddleOCR with dashed-line inpainting for cleaner letter recognition
        zoomed_name = self._clean_name(self._run_paddle_on_crop(name_crop, erase_dashes=True))
        paddle_name = zoomed_name if len(zoomed_name) >= 4 else full_page_name

        # Use PaddleOCR result; avoid slow TrOCR hallucinations when PaddleOCR sees no legible text
        if paddle_name and len(paddle_name) >= 3:
            name = paddle_name
            confidence["name"] = 0.85
        else:
            name = ""
            confidence["name"] = 0.0
            warnings.append("Donor name could not be confidently read; please enter manually.")

        raw_summary["name_paddle"] = paddle_name

        # 4. Amount: evaluate "Donation for:", top-center summary, and "The receipt of :"
        don_top_floor = (rec_of_tok.y2 + 6) if rec_of_tok is not None else 0.0
        if don_tok is not None:
            ax1 = don_tok.x2 + 4
            ax2 = w * 0.325
            ay1 = max(don_top_floor, don_tok.y1 - don_tok.h * 0.35)
            ay2 = don_tok.y2 + don_tok.h * 0.25
        else:
            ax1, ay1, ax2, ay2 = w * 0.11, max(don_top_floor, h * 0.80), w * 0.325, h * 0.87

        don_crop = self._crop(img_bgr, ax1, ay1, ax2, ay2)
        don_paddle = " ".join(t.text for t in self._tokens_in_rect(tokens, ax1, ay1, ax2, ay2))
        if not don_paddle:
            don_paddle = self._run_paddle_on_crop(don_crop)
        don_trocr = ""

        # If Donation for: says "Cash" / "Card" / "Cheque", do not parse hallucinated digits from it
        don_is_mode_word = bool(re.search(r"(?i)\b(cash|card|cheque|check|bank|transfer)\b", don_paddle))

        amount: Optional[float] = None
        amount_raw = ""

        if not don_is_mode_word:
            # Only accept Donation for: directly when it has a clear formatted amount (e.g. =00, -00, .00) or >= 2 digits
            don_cand = self._parse_amount(don_paddle)
            if don_cand is not None and (
                re.search(r"\d\s*[=\-\.:]\s*\d{2}", don_paddle) or don_cand >= 10
            ):
                amount = don_cand
                amount_raw = don_paddle
            else:
                don_trocr = self._run_trocr(don_crop)
                if not re.search(r"(?i)\b(cash|card|cheque|check|bank|transfer)\b", don_trocr):
                    don_trocr_cand = self._parse_amount(don_trocr)
                    if don_trocr_cand is not None and (
                        re.search(r"\d\s*[=\-\.:]\s*\d{2}", don_trocr) or don_trocr_cand >= 10
                    ):
                        amount = don_trocr_cand
                        amount_raw = don_trocr

        # Fallback 1: Top-center handwritten summary amount (clean blank yellow paper, e.g. "12=00", "25=00", "11=00")
        if amount is None:
            top_center_toks = self._tokens_in_rect(tokens, w * 0.36, h * 0.14, w * 0.62, h * 0.40)
            for tc in top_center_toks:
                if "=" in tc.text or "-" in tc.text or "." in tc.text:
                    tc_amt = self._parse_amount(tc.text)
                    if tc_amt is not None:
                        amount = tc_amt
                        amount_raw = f"top-center: {tc.text}"
                        break
            if amount is None:
                tc_crop = self._crop(img_bgr, w * 0.38, h * 0.14, w * 0.60, h * 0.38)
                tc_text = self._run_paddle_on_crop(tc_crop)
                if re.search(r"\d\s*[=\-\.]\s*\d{2}", tc_text):
                    tc_amt = self._parse_amount(tc_text)
                    if tc_amt is not None:
                        amount = tc_amt
                        amount_raw = f"top-center-crop: {tc_text}"

        # Fallback 2: "The receipt of :" line
        if amount is None:
            if rec_of_tok is not None:
                merged_rec_amt = self._parse_amount(rec_of_tok.text)
                if merged_rec_amt is not None:
                    amount = merged_rec_amt
                    amount_raw = rec_of_tok.text
                else:
                    rx1 = w * 0.125
                    rx2 = (cash_tok.x1 - rec_of_tok.h * 2.4) if (cash_tok and cash_tok.x1 > w * 0.25) else w * 0.305
                    ry1 = rec_of_tok.y1 - rec_of_tok.h * 0.6
                    ry2 = rec_of_tok.y2 + rec_of_tok.h * 0.35
                    rec_crop = self._crop(img_bgr, rx1, ry1, rx2, ry2)
                    rec_paddle = " ".join(t.text for t in self._tokens_in_rect(tokens, rx1, ry1, rx2, ry2))
                    if not rec_paddle:
                        rec_paddle = self._run_paddle_on_crop(rec_crop)
                    raw_summary["receipt_of_paddle"] = rec_paddle
                    amount = self._parse_amount(rec_paddle)
                    if amount is not None:
                        amount_raw = rec_paddle
                    else:
                        rec_trocr = self._run_trocr(rec_crop)
                        raw_summary["receipt_of_trocr"] = rec_trocr
                        amount = self._parse_amount(rec_trocr)
                        if amount is not None:
                            amount_raw = rec_trocr

        if don_trocr:
            raw_summary["donation_for_trocr"] = don_trocr
        raw_summary["donation_for_paddle"] = don_paddle
        confidence["amount"] = 0.85 if amount is not None else 0.0
        if amount is None:
            warnings.append("Amount could not be parsed; please review manually.")

        # Secondary hint for mode of payment if checkbox wasn't clear
        if not mode_of_payment:
            don_low = (don_trocr + " " + don_paddle).lower()
            if "cash" in don_low:
                mode_of_payment = "Cash"
            elif "card" in don_low:
                mode_of_payment = "Credit Card"
            elif "cheque" in don_low or "check" in don_low:
                mode_of_payment = "Cheque"
            elif "bank" in don_low or "transfer" in don_low:
                mode_of_payment = "Bank Transfer"

        # 5. Date: "Date:" field (strictly BELOW the Cash/Cheque row, wide enough for full YYYY)
        parsed_date = None
        if date_tok is not None:
            parsed_date = self._parse_date(date_tok.text)

        if not parsed_date:
            pay_row_bottom = max(
                (cash_tok.y2 + 6) if cash_tok is not None else 0.0,
                (cheque_tok.y2 + 6) if cheque_tok is not None else 0.0,
            )
            if don_tok is not None:
                dx1 = w * 0.388
                dx2 = (taxpayer_tok.x1 - 2) if (taxpayer_tok is not None and taxpayer_tok.x1 > w * 0.52) else w * 0.595
                dy1 = max(pay_row_bottom, don_tok.y1 - don_tok.h * 0.35)
                dy2 = don_tok.y2 + don_tok.h * 0.35
            else:
                dx1, dy1, dx2, dy2 = w * 0.388, max(pay_row_bottom, h * 0.79), w * 0.595, h * 0.88

            date_crop = self._crop(img_bgr, dx1, dy1, dx2, dy2)
            date_paddle = " ".join(t.text for t in self._tokens_in_rect(tokens, dx1, dy1, dx2, dy2))
            if not self._parse_date(date_paddle):
                date_paddle_crop = self._run_paddle_on_crop(date_crop, erase_dashes=True)
                if date_paddle_crop:
                    date_paddle = date_paddle_crop
            raw_summary["date_paddle"] = date_paddle
            parsed_date = self._parse_date(date_paddle)

            # Only invoke TrOCR on Date if PaddleOCR could not parse it
            if not parsed_date:
                date_trocr = self._run_trocr(date_crop)
                raw_summary["date_trocr"] = date_trocr
                parsed_date = self._parse_date(date_trocr)

        # Secondary check: handwritten date in bottom-right corner (often written next to representative initials)
        if not parsed_date:
            br_toks = self._tokens_in_rect(tokens, w * 0.75, h * 0.78, w * 0.99, h * 0.95)
            for bt in br_toks:
                parsed_date = self._parse_date(bt.text)
                if parsed_date:
                    raw_summary["date_bottom_right"] = bt.text
                    break

        if parsed_date:
            final_date = parsed_date
            date_source = "receipt"
            confidence["date"] = 0.85
        else:
            final_date = normalize_display_date(fallback_date)
            date_source = "fallback"
            confidence["date"] = 0.5
            warnings.append("Receipt date not recognized; defaulted to Donation Book Record Date.")

        return ReceiptRecord(
            sr_no=sr_no,
            filename=Path(image_path).name,
            image_path=str(Path(image_path).resolve()),
            receipt_no=receipt_no,
            name=name,
            amount=amount,
            amount_raw=amount_raw,
            mode_of_payment=mode_of_payment,
            date=final_date,
            date_source=date_source,
            tax_relief=tax_relief,
            confidence=confidence,
            warnings=warnings,
            raw_ocr_summary=raw_summary,
        )


def list_receipt_images(folder_path: str) -> List[Path]:
    folder = Path(folder_path)
    if not folder.exists() or not folder.is_dir():
        raise FileNotFoundError(f"Receipt folder not found: {folder_path}")

    images = [
        p
        for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS
    ]

    def _nat_key(p: Path):
        parts = re.split(r"(\d+)", p.name.lower())
        return [int(x) if x.isdigit() else x for x in parts]

    images.sort(key=_nat_key)
    return images
