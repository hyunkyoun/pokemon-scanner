"""Find and crop card-shaped rectangles in a photo (OpenCV, fully local).

Used by /api/scan_batch to split a photo of several laid-out cards into one
perspective-corrected crop per card. Detection is classical CV — cards are
high-contrast rounded rectangles with a known aspect ratio — so it costs
nothing and needs no API. When nothing card-like is found the whole image
is returned as the single "crop", which keeps the single-card scan path
working on full-frame photos.
"""

import cv2
import numpy as np

# Standard card is 63mm x 88mm.
CARD_ASPECT = 63 / 88
ASPECT_TOL = 0.22  # generous: perspective skew distorts the ratio
MIN_AREA_FRAC = 0.01  # ignore quads smaller than 1% of the photo
MIN_RECT_FILL = 0.85  # non-quad contour must fill its minAreaRect this much
# Crops are warped to this size — enough for OCR of the collector number
# while keeping vision-API payloads small.
CROP_W, CROP_H = 640, 894

JPEG_QUALITY = 90


def _order_corners(quad: np.ndarray) -> np.ndarray:
    """Order 4 points as top-left, top-right, bottom-right, bottom-left."""
    pts = quad.reshape(4, 2).astype(np.float32)
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).ravel()
    return np.array(
        [pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]],
        dtype=np.float32,
    )


def _quad_aspect(corners: np.ndarray) -> float:
    """width/height of the ordered quad, using average edge lengths."""
    tl, tr, br, bl = corners
    w = (np.linalg.norm(tr - tl) + np.linalg.norm(br - bl)) / 2
    h = (np.linalg.norm(bl - tl) + np.linalg.norm(br - tr)) / 2
    if h == 0:
        return 0.0
    return w / h


def _binary_masks(gray: np.ndarray) -> list[np.ndarray]:
    """Several binarizations — no single one segments every card border.
    Adaptive threshold handles yellow-on-wood; Otsu handles strong global
    contrast; dilated Canny recovers mid-tone (silver/gray) borders that
    thresholding merges into the background."""
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    kernel = np.ones((5, 5), np.uint8)
    adaptive = cv2.adaptiveThreshold(
        blurred, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 31, 5
    )
    _, otsu = cv2.threshold(blurred, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    edges = cv2.dilate(cv2.Canny(blurred, 30, 120), kernel)
    return [
        cv2.morphologyEx(adaptive, cv2.MORPH_CLOSE, kernel),
        cv2.morphologyEx(otsu, cv2.MORPH_CLOSE, kernel),
        cv2.morphologyEx(edges, cv2.MORPH_CLOSE, kernel),
    ]


def _find_card_quads(img: np.ndarray) -> list[np.ndarray]:
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    min_area = img.shape[0] * img.shape[1] * MIN_AREA_FRAC
    quads = []
    for mask in _binary_masks(gray):
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for c in contours:
            area = cv2.contourArea(c)
            if area < min_area:
                continue
            peri = cv2.arcLength(c, True)
            approx = cv2.approxPolyDP(c, 0.02 * peri, True)
            if len(approx) == 4 and cv2.isContourConvex(approx):
                corners = _order_corners(approx)
            else:
                # Rounded corners/shadows often break the strict quad test.
                # A real card still fills its rotated bounding box almost
                # entirely; arbitrary blobs don't.
                rect = cv2.minAreaRect(c)
                rect_area = rect[1][0] * rect[1][1]
                if rect_area == 0 or area / rect_area < MIN_RECT_FILL:
                    continue
                corners = _order_corners(cv2.boxPoints(rect))
            aspect = _quad_aspect(corners)
            # Accept portrait cards and their rotated (landscape) counterparts.
            portrait = abs(aspect - CARD_ASPECT) <= ASPECT_TOL
            landscape = abs((1 / aspect if aspect else 0) - CARD_ASPECT) <= ASPECT_TOL
            if portrait or landscape:
                quads.append(corners)
    return quads


def _dedupe_nested(quads: list[np.ndarray]) -> list[np.ndarray]:
    """Drop quads whose center lies inside a larger accepted quad (a card's
    inner art box detected alongside its outer border)."""
    quads = sorted(quads, key=lambda q: cv2.contourArea(q.astype(np.int32)), reverse=True)
    kept: list[np.ndarray] = []
    for q in quads:
        center = tuple(q.mean(axis=0))
        inside = any(
            cv2.pointPolygonTest(k.astype(np.int32), center, False) >= 0 for k in kept
        )
        if not inside:
            kept.append(q)
    return kept


def _warp(img: np.ndarray, corners: np.ndarray) -> np.ndarray:
    if _quad_aspect(corners) > 1:  # landscape: rotate target so cards come out upright
        dst_w, dst_h = CROP_H, CROP_W
    else:
        dst_w, dst_h = CROP_W, CROP_H
    dst = np.array(
        [[0, 0], [dst_w - 1, 0], [dst_w - 1, dst_h - 1], [0, dst_h - 1]], dtype=np.float32
    )
    m = cv2.getPerspectiveTransform(corners, dst)
    out = cv2.warpPerspective(img, m, (dst_w, dst_h))
    if dst_w > dst_h:
        out = cv2.rotate(out, cv2.ROTATE_90_CLOCKWISE)
    return out


def find_cards(image_bytes: bytes) -> list[bytes]:
    """Return one JPEG per detected card (perspective-corrected, portrait).
    Falls back to [image_bytes] when no card-shaped contour is found, so a
    tight single-card photo still scans."""
    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        return [image_bytes]

    quads = _dedupe_nested(_find_card_quads(img))
    if not quads:
        return [image_bytes]

    # Reading order: left-to-right within rows, top to bottom.
    row_height = np.median([cv2.boundingRect(q.astype(np.int32))[3] for q in quads])
    quads.sort(key=lambda q: (int(q.mean(axis=0)[1] // max(row_height, 1)), q.mean(axis=0)[0]))

    crops = []
    for q in quads:
        warped = _warp(img, q)
        ok, buf = cv2.imencode(".jpg", warped, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
        if ok:
            crops.append(buf.tobytes())
    return crops or [image_bytes]
