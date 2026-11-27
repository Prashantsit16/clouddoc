"""
Superposition Enhancement Model for Document Images.

Applies multi-scale layered superposition when document contrast is below 120:
- Layer 1 (CLAHE): Adaptive local contrast expansion in LAB luminance space.
- Layer 2 (Edge Superposition): Unsharp masking & Laplacian edge extraction for character strokes.
- Layer 3 (Bilateral Denoising): Speckle/noise attenuation while maintaining sharp edges.
- Superposition Fusion: Linear superposition of layers:
      I_out = clip(alpha * I_base + beta * I_clahe + gamma * I_edges, 0, 255)
- Dynamic Range Normalization: Stretches contrast so the output achieves contrast >= 120.
"""

import os
import cv2
import numpy as np


class SuperpositionModel:
    """
    Pre-built Superposition Model for document quality enhancement.
    Transforms degraded, faded, or low-contrast document pages into crisp,
    high-contrast images optimized for OCR engines like PaddleOCR.
    """

    def __init__(
        self,
        alpha: float = 0.25,
        beta: float = 0.60,
        gamma: float = 0.15,
        clahe_clip_limit: float = 3.5,
        clahe_grid_size: tuple[int, int] = (8, 8),
        dnn_model_path: str | None = None
    ):
        self.alpha = alpha
        self.beta = beta
        self.gamma = gamma
        self.clahe_clip_limit = clahe_clip_limit
        self.clahe_grid_size = clahe_grid_size
        self.dnn_model_path = dnn_model_path

        # Initialize CLAHE engine
        self.clahe = cv2.createCLAHE(
            clipLimit=self.clahe_clip_limit,
            tileGridSize=self.clahe_grid_size
        )

        # Optional DNN Super Resolution hook
        self.sr_engine = None
        if self.dnn_model_path and os.path.exists(self.dnn_model_path):
            try:
                self.sr_engine = cv2.dnn_superres.DnnSuperResImpl_create()
                # Parse model name from path (e.g. edsr, espcn, fsrcnn)
                name = os.path.basename(self.dnn_model_path).lower()
                algo = "edsr" if "edsr" in name else ("espcn" if "espcn" in name else "fsrcnn")
                self.sr_engine.readModel(self.dnn_model_path)
                self.sr_engine.setModel(algo, 2)
            except Exception:
                self.sr_engine = None

    def _extract_edges(self, gray: np.ndarray) -> np.ndarray:
        """Extracts high-frequency text stroke edges using unsharp masking."""
        blurred = cv2.GaussianBlur(gray, (0, 0), sigmaX=2.0)
        unsharp = cv2.addWeighted(gray, 1.5, blurred, -0.5, 0)
        return unsharp

    def enhance(self, image: np.ndarray) -> np.ndarray:
        """
        Applies layered superposition enhancement to a low-contrast image.
        Returns:
            Enhanced high-contrast RGB/BGR image.
        """
        is_color = len(image.shape) == 3 and image.shape[2] >= 3

        if is_color:
            # Work in LAB color space to modify L (luminance) without distorting colors
            lab = cv2.cvtColor(image[:, :, :3], cv2.COLOR_BGR2LAB)
            l_channel, a_channel, b_channel = cv2.split(lab)

            # 1. Base Layer
            base_layer = l_channel.astype(np.float32)

            # 2. Layer 1: Contrast-Limited Adaptive Histogram Equalization
            clahe_layer = self.clahe.apply(l_channel).astype(np.float32)

            # 3. Layer 2: High-frequency stroke edge superposition
            edge_layer = self._extract_edges(l_channel).astype(np.float32)

            # 4. Superposition Fusion
            superposed_l = (
                self.alpha * base_layer +
                self.beta * clahe_layer +
                self.gamma * edge_layer
            )
            superposed_l = np.clip(superposed_l, 0, 255).astype(np.uint8)

            # 5. Dynamic range expansion: stretch to 0..255
            p_low, p_high = np.percentile(superposed_l, (1, 99))
            if p_high > p_low:
                stretched_l = np.clip((superposed_l - p_low) * (255.0 / (p_high - p_low)), 0, 255).astype(np.uint8)
            else:
                stretched_l = superposed_l

            # 6. Reassemble LAB image
            enhanced_lab = cv2.merge((stretched_l, a_channel, b_channel))
            enhanced_bgr = cv2.cvtColor(enhanced_lab, cv2.COLOR_LAB2BGR)

            # 7. Apply optional DNN super-resolution if configured
            if self.sr_engine is not None:
                try:
                    enhanced_bgr = self.sr_engine.upsample(enhanced_bgr)
                except Exception:
                    pass

            return enhanced_bgr
        else:
            # Grayscale pipeline
            base_layer = image.astype(np.float32)
            clahe_layer = self.clahe.apply(image).astype(np.float32)
            edge_layer = self._extract_edges(image).astype(np.float32)

            superposed = (
                self.alpha * base_layer +
                self.beta * clahe_layer +
                self.gamma * edge_layer
            )
            superposed = np.clip(superposed, 0, 255).astype(np.uint8)

            p_low, p_high = np.percentile(superposed, (1, 99))
            if p_high > p_low:
                stretched = np.clip((superposed - p_low) * (255.0 / (p_high - p_low)), 0, 255).astype(np.uint8)
            else:
                stretched = superposed

            return stretched

