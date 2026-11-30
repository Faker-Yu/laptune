from __future__ import annotations

from typing import Iterable


def fit_affine(pairs: Iterable[tuple[float, float]]) -> dict[str, float | int]:
    """Fit target_time ~= scale * source_time + offset by least squares."""
    values = list(pairs)
    if len(values) < 2:
        raise ValueError("至少需要两个时间对应点")
    xs = [float(x) for x, _ in values]
    ys = [float(y) for _, y in values]
    x_mean = sum(xs) / len(xs)
    y_mean = sum(ys) / len(ys)
    denominator = sum((x - x_mean) ** 2 for x in xs)
    if denominator == 0:
        raise ValueError("时间对应点的 source 时间不能全部相同")
    scale = sum((x - x_mean) * (y - y_mean) for x, y in values) / denominator
    offset = y_mean - scale * x_mean
    residuals = [y - (scale * x + offset) for x, y in values]
    return {
        "scale": scale,
        "offset": offset,
        "max_abs_residual": max(abs(item) for item in residuals),
        "pair_count": len(values),
    }


def align_time(source_time: float, fit: dict[str, float]) -> float:
    return fit["scale"] * float(source_time) + fit["offset"]
