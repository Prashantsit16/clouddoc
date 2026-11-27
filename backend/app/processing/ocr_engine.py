"""PaddleOCR 3.x adapter for CloudDoc.

Fail visibly when OCR cannot be initialized or executed: a fallback to embedded
PDF text would invalidate a real OCR latency benchmark.
"""
import numpy as np
import cv2


class OCRProcessor:
    def __init__(self, lang: str = "en", use_angle_cls: bool = False):
        self.lang = lang
        self.use_angle_cls = use_angle_cls
        from paddleocr import PaddleOCR
        self.paddle_ocr = PaddleOCR(
            lang=lang,
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=use_angle_cls,
            enable_mkldnn=False,
        )
        self.engine_type = "paddleocr"

    def extract_text(self, image: np.ndarray, page_obj=None, ocr_max_side: int | None = None) -> tuple[str, list[dict]]:
        if image is None or image.size == 0:
            raise ValueError("Empty OCR input image")
        # CloudDoc provides BGR arrays; PaddleOCR accepts RGB numpy arrays.
        orig_h, orig_w = image.shape[:2]
        coord_scale_x = 1.0
        coord_scale_y = 1.0

        if ocr_max_side is not None and max(orig_h, orig_w) > ocr_max_side:
            scale = ocr_max_side / float(max(orig_h, orig_w))
            new_w = max(1, int(round(orig_w * scale)))
            new_h = max(1, int(round(orig_h * scale)))
            ocr_image = cv2.resize(image, (new_w, new_h), interpolation=cv2.INTER_AREA)
            coord_scale_x = orig_w / float(new_w)
            coord_scale_y = orig_h / float(new_h)
        else:
            ocr_image = image

        rgb = cv2.cvtColor(ocr_image, cv2.COLOR_BGR2RGB)
        results = self.paddle_ocr.predict(rgb)
        lines = []
        for result in results:
            texts = result["rec_texts"]
            scores = result["rec_scores"]
            boxes = result["rec_boxes"]
            for i, text in enumerate(texts):
                box = boxes[i].tolist() if i < len(boxes) and hasattr(boxes[i], "tolist") else (list(boxes[i]) if i < len(boxes) else None)
                if box and (coord_scale_x != 1.0 or coord_scale_y != 1.0):
                    scaled_box = []
                    for pt in box:
                        if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                            scaled_box.append([round(pt[0] * coord_scale_x, 2), round(pt[1] * coord_scale_y, 2)])
                        else:
                            scaled_box.append(pt)
                    box = scaled_box
                lines.append({
                    "text": str(text),
                    "confidence": float(scores[i]) if i < len(scores) else None,
                    "bbox": box,
                })
        return "\n".join(line["text"] for line in lines), lines
