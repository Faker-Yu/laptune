"""10x10 cm 标志码虚拟观测与轨迹提取链。"""

from .pipeline import (
    DEFAULT_MARKER_ID,
    MarkerGroundTruth,
    ObservationConfig,
    build_metrics_input,
    detect_marker_corners,
    generate_marker_ground_truth,
    observe_marker,
    process_marker_observations,
    segment_trajectory,
    write_ground_truth_scores,
)

__all__ = [
    "MarkerGroundTruth",
    "DEFAULT_MARKER_ID",
    "ObservationConfig",
    "build_metrics_input",
    "detect_marker_corners",
    "generate_marker_ground_truth",
    "observe_marker",
    "process_marker_observations",
    "segment_trajectory",
    "write_ground_truth_scores",
]
