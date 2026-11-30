export const IMAGE_WIDTH = 188;
export const IMAGE_HEIGHT = 120;
// The teaching sensor uses linear render-target grayscale: black paint is
// below 18 while the gray floor is around 28. Road/background contrast alone
// must not substitute for an observed black boundary.
export const LINE_DARK_LIMIT = 18;
export interface VisionResult {
  gray: Uint8Array;
  binary: Uint8Array;
  left: Int16Array;
  right: Int16Array;
  mid: Float32Array;
  threshold: number;
  error: number;
  valid: boolean;
  confidence: number;
  inferred: Uint8Array;
}

export type PreferredCorridor = 'none' | 'left' | 'right';

export function otsu(gray: Uint8Array): number {
  const h = new Uint32Array(256);
  let totalSum = 0;
  for (const x of gray) { h[x]++; totalSum += x; }
  let count = 0, sum = 0, best = -1, threshold = 0;
  for (let i = 0; i < 255; i++) {
    count += h[i]; sum += h[i] * i;
    if (!count || count === gray.length) continue;
    const diff = sum / count - (totalSum - sum) / (gray.length - count);
    const score = count * (gray.length - count) * diff * diff;
    if (score > best) { best = score; threshold = i; }
  }
  return threshold;
}

export function processImage(
  rgba: Uint8Array,
  row: number,
  noise: number,
  random: () => number,
  previousMid = IMAGE_WIDTH / 2,
  previousWidth = IMAGE_WIDTH * 0.45,
  preferredCorridor: PreferredCorridor = 'none',
): VisionResult {
  const gray = new Uint8Array(IMAGE_WIDTH * IMAGE_HEIGHT);
  // WebGL readback is bottom-up; all public image coordinates are top-down.
  for (let y = 0; y < IMAGE_HEIGHT; y++) for (let x = 0; x < IMAGE_WIDTH; x++) {
    const k = ((IMAGE_HEIGHT - 1 - y) * IMAGE_WIDTH + x) * 4;
    gray[y * IMAGE_WIDTH + x] = Math.max(0, Math.min(255,
      Math.round(0.299 * rgba[k] + 0.587 * rgba[k + 1] + 0.114 * rgba[k + 2] + (noise > 0 ? noise * (random() * 2 - 1) : 0))));
  }
  return extractLines(gray, row, previousMid, previousWidth, preferredCorridor);
}

interface DarkRun {
  start: number;
  end: number;
}

function darkRuns(gray: Uint8Array, binary: Uint8Array, y: number): DarkRun[] {
  const runs: DarkRun[] = [];
  let start = -1;
  for (let x = 0; x <= IMAGE_WIDTH; x++) {
    const dark = x < IMAGE_WIDTH
      && binary[y * IMAGE_WIDTH + x] === 0
      && gray[y * IMAGE_WIDTH + x] <= LINE_DARK_LIMIT;
    if (dark && start < 0) start = x;
    if (!dark && start >= 0) {
      if (x - start >= 2) runs.push({ start, end: x - 1 });
      start = -1;
    }
  }
  return runs;
}

function choosePair(runs: DarkRun[], anchor: number, expectedWidth: number): { left: number; right: number } | null {
  const leftRuns = runs.filter(run => run.end < anchor - 1);
  const rightRuns = runs.filter(run => run.start > anchor + 1);
  let selected: { left: number; right: number; score: number } | null = null;
  for (const leftRun of leftRuns) for (const rightRun of rightRuns) {
    const left = leftRun.end;
    const right = rightRun.start;
    const width = right - left;
    if (width < 10 || width >= IMAGE_WIDTH - 3) continue;
    const mid = (left + right) / 2;
    // Continuity favours the road corridor that was already being followed.
    // Width is a soft term because perspective changes it over the image.
    const score = Math.abs(mid - anchor) * 2 + Math.abs(width - expectedWidth) * 0.12;
    if (!selected || score < selected.score) selected = { left, right, score };
  }
  return selected ? { left: selected.left, right: selected.right } : null;
}

function bridgeCrossing(
  gray: Uint8Array,
  threshold: number,
  left: Int16Array,
  right: Int16Array,
  mid: Float32Array,
  inferred: Uint8Array,
  row: number,
): void {
  if (left[row] >= 0) return;
  // Straight edges on a flat road project to lines. Use a contiguous, directly
  // observed pair above a junction, never a cached pose or the scored route.
  let end = row - 1;
  while (end >= 12 && (left[end] <= 0 || right[end] >= IMAGE_WIDTH - 1)) end--;
  if (end < 20 || row - end > 58) return;
  let start = end;
  while (start > 12 && end - start < 18
      && left[start - 1] > 0 && right[start - 1] < IMAGE_WIDTH - 1 && !inferred[start - 1]) start--;
  const n = end - start + 1;
  if (n < 8) return;
  const fit = (values: Int16Array) => {
    // A junction can clip the last visible line sample. Fit, trim one or two
    // outliers, then fit again so a single clipped pixel cannot invalidate an
    // otherwise continuous corridor.
    let rows = Array.from({ length: n }, (_, i) => start + i);
    let mean = 0, slope = 0;
    for (let pass = 0; pass < 3; pass++) {
      const meanY = rows.reduce((sum, y) => sum + y, 0) / rows.length;
      mean = rows.reduce((sum, y) => sum + values[y], 0) / rows.length;
      let numerator = 0, denominator = 0;
      for (const y of rows) {
        numerator += (y - meanY) * (values[y] - mean);
        denominator += (y - meanY) ** 2;
      }
      if (denominator <= 0) break;
      slope = numerator / denominator;
      if (rows.length < 10) break;
      const residuals = rows.map(y => Math.abs(mean + slope * (y - meanY) - values[y])).sort((a, b) => a - b);
      const median = residuals[Math.floor(residuals.length / 2)] ?? 0;
      const limit = Math.max(1.5, median * 3);
      const trimmed = rows.filter(y => Math.abs(mean + slope * (y - meanY) - values[y]) <= limit);
      if (trimmed.length < 8 || trimmed.length === rows.length) break;
      rows = trimmed;
    }
    const meanY = rows.reduce((sum, y) => sum + y, 0) / rows.length;
    mean = rows.reduce((sum, y) => sum + values[y], 0) / rows.length;
    let numerator = 0, denominator = 0;
    for (const y of rows) {
      numerator += (y - meanY) * (values[y] - mean);
      denominator += (y - meanY) ** 2;
    }
    slope = denominator > 0 ? numerator / denominator : 0;
    const at = (y: number) => mean + slope * (y - meanY);
    const residual = Math.max(...rows.map(y => Math.abs(at(y) - values[y])));
    return { slope, at, residual, rows: rows.length };
  };
  const l = fit(left), r = fit(right);
  if (l.rows < 8 || r.rows < 8 || l.residual > 2 || r.residual > 2 || r.slope - l.slope < 0.25
      || r.slope - l.slope > 3 || Math.abs(l.slope + r.slope) > 0.6) return;
  for (let y = end + 1; y <= Math.min(IMAGE_HEIGHT - 1, end + 58); y++) {
    if (left[y] >= 0) continue;
    const a = Math.round(l.at(y)), b = Math.round(r.at(y));
    if (a < 1 || b >= IMAGE_WIDTH - 1 || b - a < 12) continue;
    let white = 0;
    for (let x = a + 2; x <= b - 2; x++) if (gray[y * IMAGE_WIDTH + x] > threshold) white++;
    // The whole corridor may be white while the black edge paint is absent
    // inside a crossing. That is still valid image evidence; a dark or empty
    // corridor must remain invalid.
    if (white / (b - a - 3) < 0.92) continue;
    left[y] = a; right[y] = b; mid[y] = (a + b) / 2; inferred[y] = 1;
  }
}

export function extractLines(
  gray: Uint8Array,
  row: number,
  previousMid = IMAGE_WIDTH / 2,
  previousWidth = IMAGE_WIDTH * 0.45,
  preferredCorridor: PreferredCorridor = 'none',
): VisionResult {
  const threshold = otsu(gray);
  const binary = Uint8Array.from(gray, v => v > threshold ? 255 : 0);
  const left = new Int16Array(IMAGE_HEIGHT).fill(-1);
  const right = new Int16Array(IMAGE_HEIGHT).fill(-1);
  const mid = new Float32Array(IMAGE_HEIGHT).fill(IMAGE_WIDTH / 2);
  const inferred = new Uint8Array(IMAGE_HEIGHT);
  let center = Math.max(1, Math.min(IMAGE_WIDTH - 2, previousMid));
  let expectedWidth = Math.max(20, Math.min(IMAGE_WIDTH - 6, previousWidth));
  const dark = (index: number) => binary[index] === 0 && gray[index] <= LINE_DARK_LIMIT;
  // Track bottom-up. At crossings, choose the pair that stays closest to the
  // previous corridor and its width instead of taking an arbitrary branch.
  // One missing edge still uses that side's image border.
  // Both missing edges remain invalid instead of inventing a centered road.
  for (let y = IMAGE_HEIGHT - 1; y >= 12; y--) {
    const start = Math.round(center);
    const runs = darkRuns(gray, binary, y);
    let pair = choosePair(runs, center, expectedWidth);
    if (preferredCorridor !== 'none' && runs.length >= 2) {
      // At a ring entry the island can appear as a gray/black interruption
      // between two observed paint runs. Treat the side selected by the
      // fixed teaching route as the visible boundary and use the image edge
      // on the other side, exactly like the normal one-sided fallback.
      for (let i = 0; i + 1 < runs.length; i++) {
        const a = runs[i], b = runs[i + 1];
        if (b.start - a.end < 3 || b.start - a.end > 42) continue;
        let nonRoad = 0;
        for (let x = a.end + 1; x < b.start; x++) {
          if (gray[y * IMAGE_WIDTH + x] <= threshold + 40) nonRoad++;
        }
        if (nonRoad / Math.max(1, b.start - a.end - 1) < 0.55
            || a.end > center + 5 || b.start < center - 5) continue;
        pair = preferredCorridor === 'right'
          ? { left: b.start, right: IMAGE_WIDTH - 1 }
          : { left: 0, right: a.end };
        break;
      }
    }
    let l = pair?.left ?? -1, r = pair?.right ?? -1;
    for (let x = start; x >= 2; x--) {
      if (l < 0 && dark(y * IMAGE_WIDTH + x) && dark(y * IMAGE_WIDTH + x - 1)) { l = x; break; }
    }
    for (let x = start; x < IMAGE_WIDTH - 2; x++) {
      if (r < 0 && dark(y * IMAGE_WIDTH + x) && dark(y * IMAGE_WIDTH + x + 1)) { r = x; break; }
    }
    const hasLeft = l >= 0, hasRight = r >= 0;
    const effectiveLeft = hasLeft ? l : 0;
    const effectiveRight = hasRight ? r : IMAGE_WIDTH - 1;
    const width = effectiveRight - effectiveLeft;
    const selectedCenter = (effectiveLeft + effectiveRight) / 2;
    if ((hasLeft || hasRight) && width >= 10
        && (!(hasLeft && hasRight) || width < IMAGE_WIDTH - 3)
        && binary[y * IMAGE_WIDTH + Math.round(selectedCenter)] > 0) {
      left[y] = effectiveLeft; right[y] = effectiveRight;
      center = selectedCenter; expectedWidth = hasLeft && hasRight ? width : expectedWidth;
      mid[y] = center;
    }
  }
  // A crossing can interrupt both edges at one row while their continuations
  // remain visible above and below. Interpolate only a bracketed image gap;
  // a blank/occluded image or missing paint cannot create a valid corridor.
  for (let upper = 12; upper < IMAGE_HEIGHT - 1; upper++) {
    if (left[upper] <= 0 || right[upper] >= IMAGE_WIDTH - 1 || left[upper + 1] >= 0) continue;
    let lower = upper + 1;
    while (lower < IMAGE_HEIGHT && left[lower] < 0) lower++;
    if (lower >= IMAGE_HEIGHT || lower - upper > 70
        || left[lower] <= 0 || right[lower] >= IMAGE_WIDTH - 1
        || Math.abs(mid[lower] - mid[upper]) > 24
        || right[lower] - left[lower] < right[upper] - left[upper]) continue;
    for (let y = upper + 1; y < lower; y++) {
      const t = (y - upper) / (lower - upper);
      left[y] = Math.round(left[upper] * (1 - t) + left[lower] * t);
      right[y] = Math.round(right[upper] * (1 - t) + right[lower] * t);
      mid[y] = (left[y] + right[y]) / 2;
      inferred[y] = 1;
    }
    upper = lower - 1;
  }
  const y = Math.max(12, Math.min(IMAGE_HEIGHT - 1, Math.round(row)));
  bridgeCrossing(gray, threshold, left, right, mid, inferred, y);
  // At a tight bend the selected row can temporarily see only white road
  // because both painted edges leave that scanline. Use the nearest row in
  // the same image that still contains an observed corridor. This is an
  // image-only degradation of the school example, not a route lookup.
  let effectiveRow = y;
  if (left[effectiveRow] < 0 || right[effectiveRow] < 0) {
    for (let distance = 1; distance <= 30; distance++) {
      const candidates = [y - distance, y + distance]
        .filter(candidate => candidate >= 12 && candidate < IMAGE_HEIGHT)
        .filter(candidate => left[candidate] >= 0 && right[candidate] >= 0);
      if (candidates.length) { effectiveRow = candidates[0]; break; }
    }
  }
  let validRows = 0;
  for (let i = Math.max(12, y - 5); i <= Math.min(IMAGE_HEIGHT - 1, y + 5); i++) {
    if (left[i] >= 0) validRows += inferred[i] ? 0.5 : 1;
  }
  let min = 255, max = 0;
  for (const v of gray) { if (v < min) min = v; if (v > max) max = v; }
  const valid = left[effectiveRow] >= 0 && right[effectiveRow] >= 0 && max - min > 25;
  // Positive error means the detected road is to the vehicle's right.
  const error = valid ? (mid[effectiveRow] - IMAGE_WIDTH / 2) / (IMAGE_WIDTH / 2) : 0;
  return { gray, binary, left, right, mid, inferred, threshold, error, valid, confidence: valid ? validRows / 11 : 0 };
}
