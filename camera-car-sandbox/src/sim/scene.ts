import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { Track } from './tracks';
import { IMAGE_HEIGHT, IMAGE_WIDTH, type VisionResult } from './vision';
import type { ExperimentConfig } from './types';
import { buildMotorBench } from './bench-view';

export class SceneView {
  scene = new THREE.Scene();
  renderer: THREE.WebGLRenderer;
  observer = new THREE.PerspectiveCamera(45, 1, 0.01, 100);
  sensor = new THREE.PerspectiveCamera(68, IMAGE_WIDTH / IMAGE_HEIGHT, 0.01, 30);
  target = new THREE.WebGLRenderTarget(IMAGE_WIDTH, IMAGE_HEIGHT, { depthBuffer: true, samples: 0 });
  controls: OrbitControls;
  car = new THREE.Group();
  wheels: THREE.Group[] = [];
  trackGroup: THREE.Group | null = null;
  borders: THREE.Mesh[] = [];
  rgba = new Uint8Array(IMAGE_WIDTH * IMAGE_HEIGHT * 4);
  trailPoints: THREE.Vector3[] = [];
  trail: THREE.Line;
  top = false;
  follow = false;
  config: ExperimentConfig;
  private rotor: THREE.Group | null = null;
  private resizeObserver: ResizeObserver;
  constructor(public container: HTMLElement, config: ExperimentConfig) {
    this.config = config;
    this.renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
    this.renderer.setPixelRatio(Math.min(devicePixelRatio, 1.6));
    this.renderer.setClearColor(0x333d42);
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.domElement.dataset.testid = 'scene-canvas';
    container.appendChild(this.renderer.domElement);
    this.scene.background = new THREE.Color(0x333d42);
    this.observer.position.set(5, 7.3, 7.3);
    this.observer.layers.enable(1);
    this.controls = new OrbitControls(this.observer, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.12;
    this.controls.minDistance = 0.5;
    this.controls.maxDistance = 28;
    this.controls.target.set(0, 0, 0);
    const floor = new THREE.Mesh(new THREE.PlaneGeometry(100, 100), new THREE.MeshBasicMaterial({ color: 0x526065 }));
    floor.rotation.x = -Math.PI / 2; floor.position.y = -0.03;
    this.scene.add(floor);
    const grid = new THREE.GridHelper(40, 80, 0x667477, 0x5b696d);
    grid.position.y = -0.028; grid.layers.set(1);
    this.scene.add(grid);
    this.scene.add(new THREE.HemisphereLight(0xffffff, 0x64747a, 2));
    const light = new THREE.DirectionalLight(0xffffff, 2.5);
    light.position.set(4, 10, 5); this.scene.add(light);
    this.trail = new THREE.Line(new THREE.BufferGeometry(), new THREE.LineBasicMaterial({ color: 0x33d6b0, transparent: true, opacity: 0.8 }));
    this.trail.layers.set(1); this.scene.add(this.trail);
    this.scene.add(this.car);
    this.resizeObserver = new ResizeObserver(() => this.resize());
    this.resizeObserver.observe(container);
    this.resize();
    this.buildCar(config);
  }
  buildCar(c: ExperimentConfig): void {
    this.car.traverse(o => {
      if (o instanceof THREE.Mesh) { o.geometry.dispose(); (o.material as THREE.Material).dispose(); }
    });
    this.car.clear(); this.wheels = [];
    this.rotor = null;
    if (c.lab === 'motor-position') { this.rotor = buildMotorBench(this.car); return; }
    const box = (w: number, h: number, d: number, color: number, x = 0, y = 0, z = 0) => {
      const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), new THREE.MeshStandardMaterial({ color, roughness: 0.55 }));
      m.position.set(x, y, z); this.car.add(m); return m;
    };
    box(c.vehicle.tread * 0.82, 0.023, c.vehicle.wheelbase + 0.045, 0x151d24);
    box(c.vehicle.tread * 0.76, 0.02, c.vehicle.wheelbase * 0.58, 0x1ba88a, 0, 0.02, -0.015);
    box(0.075, 0.024, 0.060, 0x252d33, 0, 0.04, -0.05);
    box(0.011, c.camera.height - 0.07, 0.011, 0xcbd3d8, 0, (c.camera.height - 0.07) / 2 + 0.02, 0.10);
    box(0.045, 0.027, 0.018, 0x182127, 0, c.camera.height - 0.07, 0.10);
    const lens = new THREE.Mesh(new THREE.CylinderGeometry(0.009, 0.009, 0.009, 16), new THREE.MeshStandardMaterial({ color: 0x050b10, metalness: 0.6, roughness: 0.2 }));
    lens.rotation.x = Math.PI / 2; lens.position.set(0, c.camera.height - 0.07, 0.115); this.car.add(lens);
    for (let i = 0; i < 4; i++) {
      const wheel = new THREE.Group();
      wheel.position.set((i % 2 ? 1 : -1) * c.vehicle.tread / 2, -0.035, (i < 2 ? 1 : -1) * c.vehicle.wheelbase / 2);
      const tire = new THREE.Mesh(new THREE.CylinderGeometry(c.vehicle.wheelRadius, c.vehicle.wheelRadius, 0.022, 24), new THREE.MeshStandardMaterial({ color: 0x111820, roughness: 1 }));
      tire.rotation.z = Math.PI / 2; wheel.add(tire);
      const hub = new THREE.Mesh(new THREE.CylinderGeometry(c.vehicle.wheelRadius * 0.55, c.vehicle.wheelRadius * 0.55, 0.024, 12), new THREE.MeshStandardMaterial({ color: 0xd9e0e2, metalness: 0.6, roughness: 0.35 }));
      hub.rotation.z = Math.PI / 2; wheel.add(hub);
      this.car.add(wheel); this.wheels.push(wheel);
    }
    // Do not let the camera see its own chassis or diagnostic overlay.
    this.car.traverse(o => o.layers.set(1));
  }
  setTrack(track: Track): void {
    if (this.trackGroup) {
      this.scene.remove(this.trackGroup);
      this.trackGroup.traverse(o => {
        if (o instanceof THREE.Mesh) { o.geometry.dispose(); (o.material as THREE.Material).dispose(); }
      });
    }
    const { group, borders } = this.config.lab === 'motor-position' ? { group: new THREE.Group(), borders: [] } : track.build();
    this.trackGroup = group; this.borders = borders; this.scene.add(group);
    this.trailPoints = []; this.trail.geometry.dispose(); this.trail.geometry = new THREE.BufferGeometry();
    this.home();
  }
  home(): void {
    if (this.config.lab === 'motor-position') {
      this.controls.target.set(0, 0.1, 0);
      this.observer.position.set(this.top ? 0.01 : 0.48, this.top ? 1 : 0.48, this.top ? 0 : 0.68);
      this.controls.update(); return;
    }
    if (['roundabout', 'intersection'].includes(this.config.track) && this.config.lab === 'track' && this.trackGroup) {
      const bounds = new THREE.Box3().setFromObject(this.trackGroup);
      const center = bounds.getCenter(new THREE.Vector3());
      const size = bounds.getSize(new THREE.Vector3());
      const halfFov = this.observer.fov * Math.PI / 360;
      const distance = Math.max(size.z, size.x / this.observer.aspect) / (2 * Math.tan(halfFov)) * 1.12;
      this.controls.target.copy(center);
      this.observer.position.copy(center).add(this.top
        ? new THREE.Vector3(0, distance, 0.001)
        : new THREE.Vector3(distance * 0.22, distance * 0.85, distance * 0.55));
      this.controls.update(); return;
    }
    const straight = this.config.track === 'straight' || ['speed-step', 'yaw-step', 'angle-step'].includes(this.config.lab);
    this.controls.target.set(0, 0, straight ? 5 : 0);
    this.observer.position.set(this.top ? 0.01 : 5, this.top ? 12.5 : 7.3, straight ? 12 : (this.top ? 0 : 7.3));
    this.controls.update();
  }
  resize(): void {
    const { width, height } = this.container.getBoundingClientRect();
    this.renderer.setSize(Math.max(1, width), Math.max(1, height));
    this.observer.aspect = Math.max(1, width) / Math.max(1, height);
    this.observer.updateProjectionMatrix();
    if (this.top && ['roundabout', 'intersection'].includes(this.config.track)) this.home();
  }
  updatePose(position: THREE.Vector3, rotation: THREE.Quaternion, steering: number, time: number): void {
    this.car.position.copy(position); this.car.quaternion.copy(rotation);
    this.wheels[0].rotation.y = steering; this.wheels[1].rotation.y = steering;
    const offset = new THREE.Vector3(0, this.config.camera.height - position.y, this.config.vehicle.wheelbase / 2).applyQuaternion(rotation);
    this.sensor.position.copy(position).add(offset);
    const direction = new THREE.Vector3(0, -Math.sin(this.config.camera.pitchDeg * Math.PI / 180), Math.cos(this.config.camera.pitchDeg * Math.PI / 180)).applyQuaternion(rotation);
    this.sensor.up.set(0, 1, 0).applyQuaternion(rotation);
    this.sensor.lookAt(this.sensor.position.clone().add(direction));
    const horizontalFov = this.config.camera.fovDeg * Math.PI / 180;
    this.sensor.fov = 2 * Math.atan(Math.tan(horizontalFov / 2) / this.sensor.aspect) * 180 / Math.PI;
    this.sensor.updateProjectionMatrix();
    if (time > 0 && (!this.trailPoints.length || position.distanceTo(this.trailPoints[this.trailPoints.length - 1]) > 0.04)) {
      this.trailPoints.push(new THREE.Vector3(position.x, 0.006, position.z));
      if (this.trailPoints.length > 1800) this.trailPoints.shift();
      this.trail.geometry.dispose();
      this.trail.geometry = new THREE.BufferGeometry().setFromPoints(this.trailPoints);
    }
  }
  updateBench(position: number): void {
    this.car.position.set(0, 0, 0); this.car.quaternion.identity();
    if (this.rotor) this.rotor.rotation.z = position / this.config.vehicle.wheelRadius;
  }
  readCamera(): Uint8Array {
    this.borders.forEach(b => { b.visible = this.config.camera.showBorders; });
    if (!this.config.camera.enabled || this.config.camera.occluded) { this.rgba.fill(0); return this.rgba; }
    this.renderer.setRenderTarget(this.target);
    this.renderer.render(this.scene, this.sensor);
    // Synchronous readback keeps sensor latency measured in simulation time.
    this.renderer.readRenderTargetPixels(this.target, 0, 0, IMAGE_WIDTH, IMAGE_HEIGHT, this.rgba);
    this.renderer.setRenderTarget(null);
    return this.rgba;
  }
  draw(): void {
    if (this.follow) {
      const delta = this.car.position.clone().sub(this.controls.target);
      this.controls.target.copy(this.car.position); this.observer.position.add(delta);
    }
    this.controls.update(); this.renderer.setRenderTarget(null); this.renderer.render(this.scene, this.observer);
  }
  dispose(): void {
    this.resizeObserver.disconnect(); this.controls.dispose(); this.target.dispose();
    this.scene.traverse(o => {
      if (o instanceof THREE.Mesh || o instanceof THREE.Line) {
        o.geometry.dispose();
        if (Array.isArray(o.material)) o.material.forEach(m => m.dispose()); else o.material.dispose();
      }
    });
    this.renderer.dispose(); this.renderer.domElement.remove();
  }
}

export function drawSensor(canvas: HTMLCanvasElement, vision: VisionResult | null, mode: 'gray' | 'binary' | 'overlay', row: number): void {
  const ctx = canvas.getContext('2d');
  if (!ctx || !vision) return;
  const image = ctx.createImageData(IMAGE_WIDTH, IMAGE_HEIGHT);
  const pixels = mode === 'binary' ? vision.binary : vision.gray;
  pixels.forEach((v, i) => { image.data[i * 4] = v; image.data[i * 4 + 1] = v; image.data[i * 4 + 2] = v; image.data[i * 4 + 3] = 255; });
  ctx.putImageData(image, 0, 0);
  if (mode !== 'overlay') return;
  const line = (values: Int16Array | Float32Array, color: string) => {
    ctx.strokeStyle = color; ctx.lineWidth = 1.5; ctx.beginPath();
    let started = false;
    for (let y = 119; y >= 12; y--) {
      if (vision.left[y] < 0 || vision.right[y] < 0) { started = false; continue; }
      if (!started) ctx.moveTo(values[y], y); else ctx.lineTo(values[y], y);
      started = true;
    }
    ctx.stroke();
  };
  line(vision.left, '#ffb561'); line(vision.right, '#ffb561'); line(vision.mid, '#32ecbf');
  ctx.setLineDash([4, 3]); ctx.strokeStyle = '#ff6b7a';
  ctx.beginPath(); ctx.moveTo(0, row); ctx.lineTo(188, row); ctx.stroke(); ctx.setLineDash([]);
}
