"""Offline registration of two screenshots of the same north-up in-game map."""
from __future__ import annotations

from pathlib import Path


def register(source: str, target: str, point: tuple[float, float], *,
             source_crop: tuple[int, int, int, int] | None = None,
             target_crop: tuple[int, int, int, int] | None = None) -> dict:
    """Estimate an advisory position; never captures a frame or moves the pointer."""
    stats = {}

    def reject(reason):
        return {"ok": False, "reason": reason, "target_point": None, **stats}

    try:
        import cv2 as cv
        import numpy as np
    except ImportError:
        return reject("opencv_unavailable")

    def load(path, crop):
        # imdecode handles non-ASCII filenames on Windows.
        if Path(path).suffix.lower() != ".png":
            raise ValueError("expected PNG")
        with Path(path).open("rb") as f:
            if f.read(8) != b"\x89PNG\r\n\x1a\n":
                raise ValueError("expected PNG")
        image = cv.imdecode(np.fromfile(path, dtype=np.uint8), cv.IMREAD_GRAYSCALE)
        if image is None:
            raise ValueError("unreadable PNG")
        h, w = image.shape
        box = crop if crop is not None else (0, 0, w, h)
        left, top, right, bottom = box
        if not (0 <= left < right <= w and 0 <= top < bottom <= h
                and right - left >= 96 and bottom - top >= 96):
            raise ValueError("invalid crop")
        return image, box

    try:
        first, a = load(source, source_crop)
        last, b = load(target, target_crop)
    except (ValueError, OSError, cv.error):
        return reject("invalid_png_or_crop")

    def inside(p, box):
        return box[0] <= p[0] < box[2] and box[1] <= p[1] < box[3]

    if not inside(point, a):
        return reject("source_point_outside_crop")

    def mask(image, box):
        m = np.zeros(image.shape, np.uint8)
        m[box[1]:box[3], box[0]:box[2]] = 255
        return m

    try:
        sift = cv.SIFT_create(nfeatures=5500, contrastThreshold=.006)
        key_a, desc_a = sift.detectAndCompute(first, mask(first, a))
        key_b, desc_b = sift.detectAndCompute(last, mask(last, b))
    except (AttributeError, cv.error):
        return reject("sift_unavailable")
    if desc_a is None or desc_b is None or min(len(desc_a), len(desc_b)) < 24:
        return reject("insufficient_features")

    # A unique target keypoint prevents repeat textures from multiplying votes.
    matches = {}
    for pair in cv.BFMatcher(cv.NORM_L2).knnMatch(desc_a, desc_b, k=2):
        if len(pair) != 2 or pair[0].distance >= .75 * pair[1].distance:
            continue
        candidate = pair[0]
        incumbent = matches.get(candidate.trainIdx)
        if incumbent is None or candidate.distance < incumbent.distance:
            matches[candidate.trainIdx] = candidate
    ranked = sorted(matches.values(), key=lambda m: (m.distance, m.queryIdx, m.trainIdx))
    stats["matches"] = len(ranked)
    if len(ranked) < 24:
        return reject("insufficient_matches")

    src = np.float32([key_a[m.queryIdx].pt for m in ranked])
    dst = np.float32([key_b[m.trainIdx].pt for m in ranked])
    mat, inliers = cv.estimateAffinePartial2D(src, dst, method=cv.RANSAC,
                                               ransacReprojThreshold=6,
                                               maxIters=5000, confidence=.999, refineIters=15)
    if mat is None or inliers is None or not np.isfinite(mat).all():
        return reject("no_transform")
    keep = inliers.ravel().astype(bool)
    count = int(keep.sum())
    ratio = count / len(ranked)
    stats.update(inliers=count, inlier_ratio=round(ratio, 4))
    if count < 18 or ratio < .40:
        return reject("weak_inlier_support")

    x = src[keep]
    y = dst[keep]

    def spread(v, box):
        normalized = (v - v.mean(axis=0)) / [box[2] - box[0], box[3] - box[1]]
        # Normalize each axis to the visible crop. Demand independent 2D coverage.
        minor, major = np.linalg.eigvalsh(np.cov(normalized.T))
        return minor >= .0012 and minor / max(major, 1e-12) >= .09

    if not spread(x, a) or not spread(y, b):
        return reject("inliers_not_distributed")

    angle = float(np.degrees(np.arctan2(mat[1, 0], mat[0, 0])))
    scale = float(np.hypot(mat[0, 0], mat[1, 0]))
    stats.update(rotation_deg=round(angle, 4), scale=round(scale, 5))
    if abs(angle) > 1.5:
        return reject("not_north_up")
    if not .25 <= scale <= 4:
        return reject("scale_out_of_bounds")

    errors = np.linalg.norm(x @ mat[:, :2].T + mat[:, 2] - y, axis=1)
    median, p90 = np.percentile(errors, [50, 90])
    stats.update(median_error_px=round(float(median), 3), p90_error_px=round(float(p90), 3))
    if median > 2.5 or p90 > 4.5:
        return reject("excessive_reprojection_error")

    p = np.asarray(point, dtype=float)
    mapped = p @ mat[:, :2].T + mat[:, 2]
    if not inside(mapped, b):
        return reject("target_point_outside_crop")
    for coords, q, box in ((x, p, a), (y, mapped, b)):
        hull = cv.convexHull(coords)
        slack = .06 * min(box[2] - box[0], box[3] - box[1])
        if cv.pointPolygonTest(hull, tuple(map(float, q)), True) < -slack:
            return reject("point_outside_supported_area")
    return {"ok": True, "target_point": [round(float(x), 2) for x in mapped],
            "coordinate_space": "target_png_pixels", **stats}
