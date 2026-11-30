import * as THREE from 'three';
import type { TrackId } from './types';

export const TRACK_NAMES: Record<TrackId, string> = {
  straight: '直道',
  oval: '椭圆',
  's-bend': 'S 弯',
  hairpin: '紧弯验证',
  roundabout: '环岛（顺时针固定路线）',
  intersection: '十字（默认直行）',
};
export const ROAD_WIDTH = 0.65;

export type TrackStage = 'approach' | 'roundabout' | 'exit' | 'main-route' | 'finished';

export interface TrackMilestones {
  loopStart?: number;
  loopEnd?: number;
  exitStart?: number;
}

type PointPath = THREE.Vector3[];

function pathTangent(points: PointPath, index: number): THREE.Vector3 {
  const closed = points[0].distanceToSquared(points[points.length - 1]) < 1e-10;
  const a = points[closed && index === 0 ? points.length - 2 : Math.max(0, index - 1)];
  const b = points[closed && index === points.length - 1 ? 1 : Math.min(points.length - 1, index + 1)];
  return b.clone().sub(a).normalize();
}

function ribbonForPath(points: PointPath, inner: number, outer: number, color: number, y: number): THREE.Mesh {
  const vertices: number[] = [], indices: number[] = [];
  points.forEach((p, i) => {
    const t = pathTangent(points, i);
    const n = new THREE.Vector3(t.z, 0, -t.x);
    vertices.push(p.x + n.x * inner, y, p.z + n.z * inner, p.x + n.x * outer, y, p.z + n.z * outer);
    if (i < points.length - 1) {
      const j = 2 * i;
      indices.push(j, j + 2, j + 1, j + 1, j + 2, j + 3);
    }
  });
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.Float32BufferAttribute(vertices, 3));
  g.setIndex(indices);
  g.computeVertexNormals();
  return new THREE.Mesh(g, new THREE.MeshBasicMaterial({ color, side: THREE.DoubleSide }));
}

function linePath(from: THREE.Vector3, to: THREE.Vector3, count: number): PointPath {
  return Array.from({ length: count + 1 }, (_, i) => from.clone().lerp(to, i / count));
}

export class Track {
  points: THREE.Vector3[];
  distances: number[] = [0];
  length = 0;
  closed: boolean;
  auxiliaryPaths: PointPath[] = [];
  milestones: TrackMilestones = {};

  constructor(public id: TrackId) {
    this.closed = !['straight', 'roundabout', 'intersection'].includes(id);
    if (id === 'straight') {
      this.points = Array.from({ length: 501 }, (_, i) => new THREE.Vector3(0, 0, i * 14 / 500));
    } else if (id === 'oval') {
      this.points = Array.from({ length: 801 }, (_, i) => {
        const t = i / 800 * Math.PI * 2 - Math.PI / 2;
        return new THREE.Vector3(2.8 * Math.cos(t), 0, 4 * Math.sin(t));
      });
    } else if (id === 'roundabout') {
      // The competition-style teaching layout has a tangent approach,
      // one complete island loop, then a tangent exit. The repeated
      // physical location at loop start/end is handled by the engine's
      // route-local nearest-point hint.
      const radius = 3.2;
      const entry = linePath(new THREE.Vector3(radius, 0, -6), new THREE.Vector3(radius, 0, 0), 160);
      const loopStart = entry.length - 1;
      const loop = Array.from({ length: 241 }, (_, i) => {
        const angle = i / 240 * Math.PI * 2;
        return new THREE.Vector3(radius * Math.cos(angle), 0, radius * Math.sin(angle));
      });
      const exit = linePath(new THREE.Vector3(radius, 0, 0), new THREE.Vector3(radius, 0, 6), 160);
      this.points = [...entry, ...loop.slice(1), ...exit.slice(1)];
      this.milestones.loopStart = loopStart;
      this.milestones.loopEnd = loopStart + loop.length - 1;
      this.milestones.exitStart = this.milestones.loopEnd;
    } else if (id === 'intersection') {
      this.points = linePath(new THREE.Vector3(0, 0, -7), new THREE.Vector3(0, 0, 7), 560);
      this.auxiliaryPaths = [
        linePath(new THREE.Vector3(-4.8, 0, 0), new THREE.Vector3(4.8, 0, 0), 384),
      ];
    } else {
      const controls = id === 's-bend'
        ? [[-3, -3], [-1.2, -3.8], [1.7, -2.6], [3.4, -3.2], [4.3, -1.8], [4, 1.8], [2.7, 3.3], [0.4, 2.5], [-2, 3.5], [-4.3, 2.2], [-4.5, -1]]
        : [[-2.3, -3.5], [1.4, -3.5], [2.6, -2.8], [2.6, -1.4], [1.7, -0.7], [0, -0.7], [-0.9, 0.2], [-0.9, 1.5], [0.2, 2.4], [2, 2.4], [2.6, 3.4], [1.6, 4.3], [-2, 4.3], [-3.5, 2.7], [-3.5, -1.8]];
      const curve = new THREE.CatmullRomCurve3(controls.map(([x, z]) => new THREE.Vector3(x, 0, z)), true, 'centripetal');
      this.points = curve.getSpacedPoints(1200);
    }
    for (let i = 1; i < this.points.length; i++) {
      this.length += this.points[i].distanceTo(this.points[i - 1]);
      this.distances.push(this.length);
    }
  }
  tangent(index: number): THREE.Vector3 {
    return pathTangent(this.points, index);
  }
  nearest(position: THREE.Vector3, hintIndex?: number): { lateral: number; distance: number; progress: number; index: number } {
    let best = Infinity, index = 0, amount = 0, closest = this.points[0];
    const localRoute = hintIndex !== undefined && !this.closed;
    let start = 0, end = this.points.length - 2;
    if (localRoute) {
      // Bound the search by route distance, not sample count: the same physical
      // entry/exit must not let a car skip an entire island lap.
      const hint = Math.min(this.points.length - 2, Math.max(0, hintIndex));
      start = hint; end = hint;
      while (start > 0 && this.distances[hint] - this.distances[start] < 0.35) start--;
      while (end < this.points.length - 2 && this.distances[end] - this.distances[hint] < 0.55) end++;
    }
    for (let i = start; i <= end; i++) {
      const a = this.points[i], b = this.points[i + 1];
      const dx = b.x - a.x, dz = b.z - a.z;
      const t = Math.max(0, Math.min(1, ((position.x - a.x) * dx + (position.z - a.z) * dz) / (dx * dx + dz * dz)));
      const x = a.x + dx * t, z = a.z + dz * t;
      const d = (position.x - x) ** 2 + (position.z - z) ** 2;
      if (d < best) { best = d; index = i; amount = t; closest = new THREE.Vector3(x, 0, z); }
    }
    const tangent = this.tangent(index);
    const right = new THREE.Vector3(tangent.z, 0, -tangent.x);
    return {
      lateral: position.clone().sub(closest).dot(right), distance: Math.sqrt(best),
      progress: this.distances[index] + amount * (this.distances[index + 1] - this.distances[index]), index,
    };
  }
  ribbon(inner: number, outer: number, color: number, y: number): THREE.Mesh {
    return ribbonForPath(this.points, inner, outer, color, y);
  }
  stageAt(progress: number): TrackStage {
    if (this.id === 'roundabout') {
      if (this.milestones.loopStart !== undefined && progress < this.distances[this.milestones.loopStart]) return 'approach';
      if (this.milestones.loopEnd !== undefined && progress <= this.distances[this.milestones.loopEnd]) return 'roundabout';
      return progress >= this.length - 0.12 ? 'finished' : 'exit';
    }
    return progress >= this.length - 0.12 ? 'finished' : 'main-route';
  }
  build(): { group: THREE.Group; borders: THREE.Mesh[] } {
    const group = new THREE.Group();
    const borders: THREE.Mesh[] = [];
    const addBorders = (path: PointPath, y = 0.002): void => {
      if (path.length < 2) return;
      const left = ribbonForPath(path, -ROAD_WIDTH / 2, -ROAD_WIDTH / 2 + 0.025, 0x090d10, y);
      const right = ribbonForPath(path, ROAD_WIDTH / 2 - 0.025, ROAD_WIDTH / 2, 0x090d10, y);
      group.add(left, right);
      borders.push(left, right);
    };

    if (this.id === 'intersection') {
      // The crossing is a union of two white road surfaces. Boundary paint
      // stops at the junction instead of drawing a black line through it.
      group.add(this.ribbon(-ROAD_WIDTH / 2, ROAD_WIDTH / 2, 0xf5f5f5, 0.001));
      const branch = this.auxiliaryPaths[0];
      group.add(ribbonForPath(branch, -ROAD_WIDTH / 2, ROAD_WIDTH / 2, 0xf5f5f5, 0.0015));
      const half = ROAD_WIDTH / 2;
      addBorders(this.points.filter(p => p.z <= -half));
      addBorders(this.points.filter(p => p.z >= half));
      addBorders(branch.filter(p => p.x <= -half));
      addBorders(branch.filter(p => p.x >= half));
    } else if (this.id === 'roundabout') {
      const radius = 3.2, half = ROAD_WIDTH / 2;
      const circle = Array.from({ length: 361 }, (_, i) => {
        const a = i / 360 * Math.PI * 2;
        return new THREE.Vector3(radius * Math.cos(a), 0, radius * Math.sin(a));
      });
      const main = linePath(new THREE.Vector3(radius, 0, -8), new THREE.Vector3(radius, 0, 8), 480);
      group.add(ribbonForPath(circle, -half, half, 0xf5f5f5, 0.001));
      group.add(ribbonForPath(main, -half, half, 0xf5f5f5, 0.001));
      const inner = ribbonForPath(circle, -half, -half + 0.025, 0x090d10, 0.002);
      group.add(inner); borders.push(inner);
      // Paint only the boundary of the road union, not a black ring/straight
      // crossing inside the drivable junction.
      const openingAngle = Math.acos((radius - half) / (radius + half));
      const outerArc = Array.from({ length: 321 }, (_, i) => {
        const a = openingAngle + i / 320 * (Math.PI * 2 - 2 * openingAngle);
        return new THREE.Vector3(radius * Math.cos(a), 0, radius * Math.sin(a));
      });
      const outer = ribbonForPath(outerArc, half - 0.025, half, 0x090d10, 0.002);
      group.add(outer); borders.push(outer);
      const openingZ = Math.sqrt((radius + half) ** 2 - (radius - half) ** 2);
      for (const [from, to] of [[-8, -openingZ], [openingZ, 8]]) {
        const path = linePath(new THREE.Vector3(radius, 0, from), new THREE.Vector3(radius, 0, to), 80);
        const edge = ribbonForPath(path, -half, -half + 0.025, 0x090d10, 0.002);
        group.add(edge); borders.push(edge);
      }
      const outside = ribbonForPath(main, half - 0.025, half, 0x090d10, 0.002);
      group.add(outside); borders.push(outside);
    } else {
      group.add(this.ribbon(-ROAD_WIDTH / 2, ROAD_WIDTH / 2, 0xf5f5f5, 0.001));
      addBorders(this.points);
      for (const path of this.auxiliaryPaths) {
        group.add(ribbonForPath(path, -ROAD_WIDTH / 2, ROAD_WIDTH / 2, 0xf5f5f5, 0.0015));
        addBorders(path, 0.0025);
      }
    }
    if (this.id === 'roundabout') {
      // The island is part of the physical scene and must be visible to the
      // sensor camera. The controller sees only its rendered boundary; it
      // never receives the route geometry or the scoring centerline.
      const island = new THREE.Mesh(
        new THREE.CylinderGeometry(3.2 - ROAD_WIDTH / 2 - 0.03, 3.2 - ROAD_WIDTH / 2 - 0.03, 0.012, 96),
        new THREE.MeshBasicMaterial({ color: 0x30383b }),
      );
      island.position.y = 0.004;
      group.add(island);
    }
    if (!this.closed) {
      // Camera lookahead needs visible paint beyond the scored finish.
      if (this.id !== 'roundabout') for (const end of [false, true]) {
        const i = end ? this.points.length - 1 : 0;
        const p = this.points[i], t = this.tangent(i);
        const extension = end
          ? linePath(p, p.clone().addScaledVector(t, 2), 40)
          : linePath(p.clone().addScaledVector(t, -2), p, 40);
        group.add(ribbonForPath(extension, -ROAD_WIDTH / 2, ROAD_WIDTH / 2, 0xf5f5f5, 0.001));
        addBorders(extension);
      }
    }
    // Start markers belong only to the observer view, never the sensor image.
    const p = this.points[0], t = this.tangent(0);
    for (let i = 0; i < 12; i++) {
      const m = new THREE.Mesh(new THREE.PlaneGeometry(ROAD_WIDTH / 12, 0.04), new THREE.MeshBasicMaterial({ color: i % 2 ? 0x090d10 : 0xffffff }));
      m.rotation.x = -Math.PI / 2;
      m.rotation.z = Math.atan2(t.x, t.z);
      const n = new THREE.Vector3(t.z, 0, -t.x);
      m.position.set(p.x + n.x * ((i + 0.5) / 12 - 0.5) * ROAD_WIDTH, 0.003, p.z + n.z * ((i + 0.5) / 12 - 0.5) * ROAD_WIDTH);
      m.layers.set(1);
      group.add(m);
    }
    return { group, borders };
  }
}
