import RAPIER from '@dimforge/rapier3d-compat';
import * as THREE from 'three';
import { SceneView } from './scene';
import { Track, ROAD_WIDTH } from './tracks';
import { cloneConfig, parseConfig } from './config';
import { PID, clamp, emptyTerms, seededRandom } from './pid';
import {
  applyMotorDisturbance,
  applySteeringDisturbance,
  createPredictionDeclaration,
  quantizeEncoderMeasurement,
  isFirmwareEquivalent,
  normalizedMotorToPwm,
  pwmToNormalizedMotor,
} from './bridge';
import { extractLines, IMAGE_HEIGHT, IMAGE_WIDTH, processImage, type VisionResult } from './vision';
import type { ControlOutput, ExperimentConfig, RunResult, Sample, SensorFrame, Status } from './types';

export const PHYSICS_DT = 0.005;
let initialization: Promise<void> | null = null;
export const initializePhysics = (): Promise<void> => initialization ??= RAPIER.init();

export class Simulation {
  config: ExperimentConfig;
  track!: Track;
  world!: RAPIER.World;
  body!: RAPIER.RigidBody;
  vehicle!: RAPIER.DynamicRayCastVehicleController;
  status: Status = 'ready';
  reason = '';
  time = 0;
  ticks = 0;
  samples: Sample[] = [];
  vision: VisionResult | null = null;
  sensor!: SensorFrame;
  output!: ControlOutput;
  result: RunResult | null = null;
  get prediction() {
    return createPredictionDeclaration(this.config.bridge.mode, this.config.bridge.vehicleProfile);
  }
  private speedPID = [new PID(), new PID()];
  private outerPID = new PID();
  private innerPID = new PID();
  private positionPID = new PID();
  private motors = [0, 0];
  private steer = 0;
  private visualQueue: { time: number; value: VisionResult }[] = [];
  private imuQueue: { time: number; value: number }[] = [];
  private steerQueue: { time: number; value: number }[] = [];
  private motorQueue: { time: number; left: number; right: number }[] = [];
  private random: () => number = seededRandom(42);
  private wheelTravel = [0, 0];
  private wheelSpeeds = [0, 0];
  private encoderRemainder = [0, 0];
  private previousProgress = 0;
  private previousRouteIndex = 0;
  private travel = 0;
  private roundaboutLoopEntered = false;
  private roundaboutLoopCompleted = false;
  private lostTime = 0;
  private totalLost = 0;
  private variation = 0;
  private previousSteer = 0;
  private sumSquared = 0;
  private maxError = 0;
  private count = 0;
  private saturatedCount = 0;
  private benchPosition = 0;
  private benchSpeed = 0;
  private angleSpeed = 0;
  private disturbanceSchedule: { at: number; amplitude: number; fired: boolean }[] = [];
  private targetSpeed = 0;
  private wheelTargets = [0, 0];
  private delayedMotors = [0, 0];
  private backlashCommand = 0;
  private benchAngle = 0;

  constructor(public view: SceneView, config: ExperimentConfig) {
    this.config = cloneConfig(config);
    this.reset(config);
  }
  reset(config = this.config): void {
    const validated = parseConfig(config);
    if (this.world) this.world.free();
    this.config = validated;
    this.view.config = this.config;
    this.track = new Track(['speed-step', 'yaw-step', 'angle-step'].includes(this.config.lab) ? 'straight' : this.config.track);
    this.view.setTrack(this.track); this.view.buildCar(this.config);
    this.world = new RAPIER.World({ x: 0, y: -9.81, z: 0 });
    this.world.timestep = PHYSICS_DT;
    const ground = this.world.createRigidBody(RAPIER.RigidBodyDesc.fixed().setTranslation(0, -0.1, 0));
    this.world.createCollider(RAPIER.ColliderDesc.cuboid(100, 0.1, 100).setFriction(1), ground);
    const t = this.track.tangent(0), p = this.track.points[0];
    const q = new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(0, 1, 0), Math.atan2(t.x, t.z));
    this.body = this.world.createRigidBody(RAPIER.RigidBodyDesc.dynamic()
      .setTranslation(p.x, 0.095, p.z).setRotation(q)
      .setLinearDamping(0.6).setAngularDamping(1.2).setCanSleep(false));
    this.world.createCollider(RAPIER.ColliderDesc.cuboid(this.config.vehicle.tread * 0.38, 0.012, this.config.vehicle.wheelbase * 0.56)
      .setMass(this.config.vehicle.mass), this.body);
    this.vehicle = this.world.createVehicleController(this.body);
    this.vehicle.indexUpAxis = 1;
    this.vehicle.setIndexForwardAxis = 2;
    for (let i = 0; i < 4; i++) {
      this.vehicle.addWheel(
        { x: (i % 2 ? 1 : -1) * this.config.vehicle.tread / 2, y: 0, z: (i < 2 ? 1 : -1) * this.config.vehicle.wheelbase / 2 },
        { x: 0, y: -1, z: 0 }, { x: -1, y: 0, z: 0 }, 0.05, this.config.vehicle.wheelRadius);
      this.vehicle.setWheelSuspensionStiffness(i, 70);
      this.vehicle.setWheelSuspensionCompression(i, 4.4);
      this.vehicle.setWheelSuspensionRelaxation(i, 4.8);
      this.vehicle.setWheelMaxSuspensionForce(i, 20);
      this.vehicle.setWheelMaxSuspensionTravel(i, 0.04);
      this.vehicle.setWheelFrictionSlip(i, this.config.vehicle.grip);
      // Rapier's impulse model needs a larger side stiffness at this small
      // vehicle scale; this is a solver tuning parameter, not tire friction.
      this.vehicle.setWheelSideFrictionStiffness(i, 80);
    }
    // Settle suspension before t = 0, with no motor or controller update.
    for (let i = 0; i < 120; i++) { this.vehicle.updateVehicle(PHYSICS_DT, undefined, undefined, c => c.parent()?.handle !== this.body.handle); this.world.step(); }
    if (this.config.lab === 'motor-position') {
      const radius = this.config.vehicle.wheelRadius, mass = this.config.vehicle.mass;
      this.body.setTranslation({ x: 0, y: 0.2, z: 0 }, true);
      this.body.setRotation({ x: 0, y: 0, z: 0, w: 1 }, true);
      this.body.setLinvel({ x: 0, y: 0, z: 0 }, true); this.body.setAngvel({ x: 0, y: 0, z: 0 }, true);
      this.body.setGravityScale(0, true); this.body.setLinearDamping(0); this.body.setAngularDamping(0);
      this.body.setEnabledTranslations(false, false, false, true);
      this.body.setEnabledRotations(false, false, true, true);
      this.world.getCollider(this.body.collider(0).handle).setMassProperties(mass, { x: 0, y: 0, z: 0 },
        { x: mass * radius ** 2, y: mass * radius ** 2, z: mass * radius ** 2 }, { x: 0, y: 0, z: 0, w: 1 });
    }
    this.status = 'ready'; this.reason = ''; this.result = null;
    this.time = 0; this.ticks = 0; this.samples = [];
    this.speedPID.forEach(p => p.reset()); this.outerPID.reset(); this.innerPID.reset(); this.positionPID.reset();
    this.motors = [0, 0]; this.steer = 0; this.angleSpeed = 0; this.delayedSteer = 0;
    this.visualQueue = []; this.imuQueue = []; this.steerQueue = []; this.motorQueue = [];
    this.random = seededRandom(this.config.seed);
    this.wheelTravel = [0, 0]; this.wheelSpeeds = [0, 0]; this.encoderRemainder = [0, 0];
    this.previousProgress = 0; this.previousRouteIndex = 0; this.travel = 0;
    this.roundaboutLoopEntered = false; this.roundaboutLoopCompleted = false;
    this.lostTime = 0; this.totalLost = 0;
    this.variation = 0; this.previousSteer = 0; this.sumSquared = 0; this.maxError = 0; this.count = 0; this.saturatedCount = 0;
    this.benchPosition = 0; this.benchSpeed = 0; this.targetSpeed = 0; this.wheelTargets = [0, 0];
    this.delayedMotors = [0, 0]; this.benchAngle = 0;
    this.backlashCommand = 0;
    this.disturbanceSchedule = [];
    this.sensor = { version: 1, time: 0, speedLeft: 0, speedRight: 0, yawRate: 0, steeringAngle: 0, visualError: 0, lineValid: false, confidence: 0, threshold: 0 };
    this.output = { version: 1, time: 0, left: emptyTerms(), right: emptyTerms(), outer: emptyTerms(), inner: emptyTerms(), steering: 0, targetYawRate: 0, targetAngle: 0 };
    this.syncView();
    this.captureCamera();
    this.view.draw();
  }
  updateConfig(config: ExperimentConfig): void {
    if (this.config.formal && this.time > 0 && !this.result) return;
    const next = parseConfig(config);
    if (this.time > 0 && JSON.stringify(next.bridge) !== JSON.stringify(this.config.bridge)) {
      throw new Error('桥接配置变更需要复位，避免旧传感器和执行器队列混入新模型');
    }
    this.config = next; this.view.config = this.config;
  }
  private captureCamera(): void {
    const cameraDisturbance = this.config.bridge.disturbances.sensor.camera;
    const next = cameraDisturbance.dropoutProbability > 0 && this.random() < cameraDisturbance.dropoutProbability
      ? extractLines(new Uint8Array(IMAGE_WIDTH * IMAGE_HEIGHT), this.config.camera.row)
      : processImage(
        this.view.readCamera(),
        this.config.camera.row,
        this.config.camera.noise + cameraDisturbance.pixelNoise,
        this.random,
        this.sensor.lineValid
          ? IMAGE_WIDTH / 2 + this.sensor.visualError * IMAGE_WIDTH / 2
          : IMAGE_WIDTH / 2,
        this.sensor.lineValid && this.vision
          ? this.vision.right[this.config.camera.row] - this.vision.left[this.config.camera.row]
          : IMAGE_WIDTH * 0.45,
        this.track.id === 'roundabout' ? 'right' : 'none',
      );
    this.vision = next;
    this.visualQueue.push({ time: this.time + this.config.camera.latencyMs / 1000, value: next });
    while (this.visualQueue.length && this.visualQueue[0].time <= this.time + 1e-8) {
      const v = this.visualQueue.shift()!.value;
      this.sensor.visualError = v.error; this.sensor.lineValid = v.valid;
      this.sensor.confidence = v.confidence; this.sensor.threshold = v.threshold;
    }
  }
  private syncView(): void {
    if (this.config.lab === 'motor-position') { this.view.updateBench(this.benchPosition); return; }
    const p = this.body.translation(), q = this.body.rotation();
    this.view.updatePose(new THREE.Vector3(p.x, p.y, p.z), new THREE.Quaternion(q.x, q.y, q.z, q.w), this.steer, this.time);
    for (let i = 0; i < 4; i++) {
      this.view.wheels[i].position.y = -(this.vehicle.wheelSuspensionLength(i) ?? 0.05);
    }
  }
  scheduleDisturbances(seed: number): void {
    const rng = seededRandom(seed);
    this.disturbanceSchedule = [
      { at: 3, amplitude: (rng() - 0.5) * 0.08, fired: false },
      { at: 9, amplitude: (rng() - 0.5) * 0.08, fired: false },
    ];
  }
  disturb(amplitude = 0.08): void {
    if (this.config.lab === 'motor-position') {
      this.body.applyTorqueImpulse({ x: 0, y: 0, z: -0.2 * this.config.vehicle.mass * this.config.vehicle.wheelRadius }, true);
      return;
    }
    const q = this.body.rotation();
    const side = new THREE.Vector3(amplitude * this.config.vehicle.mass, 0, 0).applyQuaternion(new THREE.Quaternion(q.x, q.y, q.z, q.w));
    this.body.applyImpulse(side, true);
  }
  start(): void { if (this.status === 'ready' || this.status === 'paused') this.status = 'running'; }
  pause(): void { if (this.status === 'running') this.status = 'paused'; }
  step(): void {
    if (this.status === 'completed' || this.status === 'failed') return;
    this.ticks++; this.time = this.ticks * PHYSICS_DT;
    this.sensor.time = this.time; this.output.time = this.time;
    for (const d of this.disturbanceSchedule) if (!d.fired && this.time >= d.at) { this.disturb(d.amplitude); d.fired = true; }
    const cfg = this.config, dt = PHYSICS_DT;
    const maxSteer = cfg.vehicle.maxSteerDeg * Math.PI / 180;
    const bench = cfg.lab === 'motor-position';
    if (this.ticks % 4 === 0 && !bench) { this.syncView(); this.captureCamera(); }
    if (this.ticks % 2 === 0) {
      for (let i = 0; i < 2; i++) {
        const travel = (this.vehicle.wheelRotation(i + 2) ?? 0) * cfg.vehicle.wheelRadius;
        const rawSpeed = (travel - this.wheelTravel[i]) / 0.01;
        const measurement = quantizeEncoderMeasurement(
          rawSpeed,
          cfg.vehicle.wheelRadius,
          { ...cfg.bridge.firmwareMapping, controlPeriodMs: 10 },
          { ...cfg.bridge.disturbances.sensor.encoder,
            quantization: isFirmwareEquivalent(cfg) && cfg.bridge.disturbances.sensor.encoder.quantization },
          this.random,
          this.encoderRemainder[i],
        );
        if (measurement.speedMps !== null) this.wheelSpeeds[i] = measurement.speedMps;
        this.encoderRemainder[i] = measurement.remainder;
        this.wheelTravel[i] = travel;
      }
      this.sensor.speedLeft = bench ? this.benchSpeed : this.wheelSpeeds[0];
      this.sensor.speedRight = bench ? this.benchSpeed : this.wheelSpeeds[1];
      this.sensor.steeringAngle = this.steer;
      const imuDisturbance = cfg.bridge.disturbances.sensor.imu;
      if (this.random() >= imuDisturbance.dropoutProbability) {
        const yaw = this.body.angvel().y + cfg.imu.bias + imuDisturbance.bias
          + (this.random() * 2 - 1) * (cfg.imu.noise + imuDisturbance.noise);
        this.imuQueue.push({
          time: this.time + (cfg.imu.latencyMs + imuDisturbance.latencyMs) / 1000,
          value: yaw,
        });
      }
      while (this.imuQueue.length && this.imuQueue[0].time <= this.time + 1e-8) this.sensor.yawRate = this.imuQueue.shift()!.value;
      this.targetSpeed = cfg.lab === 'speed-step' ? (this.time < 2 ? 0.5 : this.time < 6 ? 1 : 0.5) : cfg.targetSpeed;
      if (bench) {
        this.output.outer = this.positionPID.update(cfg.positionTarget - this.benchPosition, 0.01, cfg.position, -cfg.targetSpeed, cfg.targetSpeed);
        this.targetSpeed = this.output.outer.output;
      }
      // Use measured steering angle to allow the inner/outer rear wheels to roll
      // at different speeds, instead of having two speed loops oppose turning.
      const differential = bench ? 0 : Math.tan(this.sensor.steeringAngle) / cfg.vehicle.wheelbase * cfg.vehicle.tread / 2;
      this.wheelTargets = [this.targetSpeed * (1 + differential), this.targetSpeed * (1 - differential)];
      this.output.left = this.speedPID[0].update(this.wheelTargets[0] - this.sensor.speedLeft, 0.01, cfg.speed, bench ? -1 : 0, 1);
      this.output.right = this.speedPID[1].update(this.wheelTargets[1] - this.sensor.speedRight, 0.01, cfg.speed, bench ? -1 : 0, 1);
      if (bench) this.output.inner = this.output.left;
      if (cfg.lab === 'yaw-step') this.output.targetYawRate = this.time >= 2 && this.time < 6 ? 0.5 : 0;
      if (cfg.controller === 'yaw-cascade' && !bench) {
        this.output.inner = this.innerPID.update(this.output.targetYawRate - this.sensor.yawRate, 0.01, cfg.inner, -maxSteer, maxSteer);
        this.output.steering = this.output.inner.output;
      }
    }
    if (this.ticks % 4 === 0 && !bench) {
      const error = this.sensor.lineValid ? this.sensor.visualError : 0;
      this.output.outer = this.outerPID.update(error, 0.02, cfg.steering,
        cfg.controller === 'yaw-cascade' ? -2.5 : -maxSteer,
        cfg.controller === 'yaw-cascade' ? 2.5 : maxSteer);
      if (cfg.lab !== 'track') this.output.outer = emptyTerms();
      if (cfg.controller === 'yaw-cascade') {
        if (cfg.lab !== 'yaw-step') this.output.targetYawRate = -this.output.outer.output;
      } else {
        this.output.targetAngle = cfg.lab === 'angle-step' ? (this.time >= 2 && this.time < 6 ? 10 * Math.PI / 180 : 0) : -this.output.outer.output;
        this.output.steering = this.output.targetAngle;
      }
      if (!this.sensor.lineValid && cfg.lab === 'track') { this.outerPID.reset(); this.output.steering = 0; this.output.targetYawRate = 0; this.output.targetAngle = 0; }
    }
    if (this.ticks % 2 === 0) {
      this.steerQueue.push({
        time: this.time
          + (cfg.vehicle.servoDelayMs + cfg.bridge.disturbances.actuator.steering.commandDelayMs) / 1000,
        value: this.output.steering,
      });
    }
    while (this.steerQueue.length && this.steerQueue[0].time <= this.time + 1e-8) this.delayedSteer = this.steerQueue.shift()!.value;
    const command = applySteeringDisturbance(
      this.delayedSteer,
      maxSteer,
      cfg.bridge.disturbances.actuator.steering,
      this.random,
      this.backlashCommand,
    );
    this.backlashCommand = command;
    if (cfg.controller === 'angle-cascade' && !bench) {
      if (this.ticks % 2 === 0) {
        this.output.inner = this.innerPID.update(command - this.sensor.steeringAngle, 0.01, cfg.inner, -4, 4);
      }
      // A velocity-driven steering actuator replaces the ordinary first-order servo.
      this.angleSpeed += dt / 0.025 * (this.output.inner.output - this.angleSpeed);
      this.steer = clamp(this.steer + this.angleSpeed * dt, -maxSteer, maxSteer);
    } else this.steer += (1 - Math.exp(-dt / cfg.vehicle.servoTau)) * (command - this.steer);
    this.steer = clamp(this.steer, -maxSteer, maxSteer);
    const motorDisturbance = cfg.bridge.disturbances.actuator.motor;
    const quantizedOutput = (value: number) => isFirmwareEquivalent(cfg)
      ? pwmToNormalizedMotor(normalizedMotorToPwm(value, cfg.bridge.firmwareMapping), cfg.bridge.firmwareMapping)
      : value;
    const leftMotor = applyMotorDisturbance(quantizedOutput(this.output.left.output), 'left', motorDisturbance, this.random);
    const rightMotor = applyMotorDisturbance(quantizedOutput(this.output.right.output), 'right', motorDisturbance, this.random);
    this.motorQueue.push({
      time: this.time + motorDisturbance.commandDelayMs / 1000,
      left: leftMotor,
      right: rightMotor,
    });
    while (this.motorQueue.length && this.motorQueue[0].time <= this.time + 1e-8) {
      const command = this.motorQueue.shift()!;
      this.delayedMotors = [command.left, command.right];
    }
    const motorTau = cfg.vehicle.motorTau * motorDisturbance.responseScale;
    for (const [i, motorCommand] of this.delayedMotors.entries()) {
      this.motors[i] += (1 - Math.exp(-dt / motorTau)) * (motorCommand - this.motors[i]);
    }
    if (bench) {
      // The motor bench uses Rapier rotational inertia with one free shaft axis.
      const load = this.time > 3 && this.time < 4 ? 0.4 : 0;
      const radius = cfg.vehicle.wheelRadius;
      const torque = (this.motors[0] * cfg.vehicle.motorForce * 2 - 0.9 * this.benchSpeed - load) * radius;
      this.body.resetTorques(true); this.body.addTorque({ x: 0, y: 0, z: torque }, true); this.world.step();
      this.benchSpeed = this.body.angvel().z * radius;
      const q = this.body.rotation();
      const angle = 2 * Math.atan2(q.z, q.w);
      let delta = angle - this.benchAngle;
      while (delta < -Math.PI) delta += Math.PI * 2;
      while (delta > Math.PI) delta -= Math.PI * 2;
      this.benchPosition += delta * radius; this.benchAngle = angle;
    } else {
      const vehicleDisturbance = cfg.bridge.disturbances.vehicle;
      const effectiveGrip = cfg.vehicle.grip * vehicleDisturbance.gripScale;
      for (let i = 0; i < 4; i++) this.vehicle.setWheelFrictionSlip(i, effectiveGrip);
      const slipAngle = vehicleDisturbance.lateralSlipDeg * Math.PI / 180;
      const effectiveSteer = this.steer + Math.sign(this.steer || 1) * slipAngle;
      const radius = Math.abs(effectiveSteer) < 1e-6 ? Infinity : cfg.vehicle.wheelbase / Math.tan(effectiveSteer);
      this.vehicle.setWheelSteering(0, Math.atan(cfg.vehicle.wheelbase / (radius + cfg.vehicle.tread / 2)));
      this.vehicle.setWheelSteering(1, Math.atan(cfg.vehicle.wheelbase / (radius - cfg.vehicle.tread / 2)));
      const slipAttenuation = 1 - vehicleDisturbance.slipRatio
        * Math.min(1, (Math.abs(this.motors[0]) + Math.abs(this.motors[1])) / 2);
      this.vehicle.setWheelEngineForce(2, this.motors[0] * cfg.vehicle.motorForce * slipAttenuation);
      this.vehicle.setWheelEngineForce(3, this.motors[1] * cfg.vehicle.motorForce * slipAttenuation);
      this.vehicle.updateVehicle(dt, undefined, undefined, c => c.parent()?.handle !== this.body.handle);
      this.world.step();
    }
    this.syncView();
    if (this.ticks % 4 === 0) this.measure();
  }
  private delayedSteer = 0;
  private measure(): void {
    const cfg = this.config;
    const p = this.body.translation();
    const trackExperiment = !['motor-position', 'yaw-step', 'angle-step'].includes(cfg.lab);
    const trackScore = trackExperiment
      ? this.track.nearest(
        new THREE.Vector3(p.x, 0, p.z),
        this.track.closed ? undefined : this.previousRouteIndex,
      )
      : null;
    const score = cfg.lab === 'motor-position'
      ? { lateral: cfg.positionTarget - this.benchPosition, distance: 0, progress: this.benchPosition / cfg.positionTarget * this.track.length }
      : cfg.lab === 'yaw-step' || cfg.lab === 'angle-step'
        ? { lateral: cfg.lab === 'yaw-step' ? this.output.targetYawRate - this.sensor.yawRate : this.output.targetAngle - this.sensor.steeringAngle, distance: 0, progress: this.time / 8 * this.track.length }
      : trackScore!;
    if (cfg.lab === 'track') {
      this.previousRouteIndex = trackScore!.index;
    }
    let delta = score.progress - this.previousProgress;
    if (this.track.closed && delta < -this.track.length / 2) delta += this.track.length;
    if (this.track.closed && delta > this.track.length / 2) delta -= this.track.length;
    // Open routes with a loop or a crossing must not jump backwards to a
    // nearby earlier branch when the vehicle is briefly off the centreline.
    if (!this.track.closed && delta < 0) delta = 0;
    this.travel += delta; this.previousProgress = score.progress;
    const trackLab = cfg.lab === 'track';
    if (trackLab && !this.sensor.lineValid) { this.lostTime += 0.02; this.totalLost += 0.02; } else this.lostTime = 0;
    this.count++; this.sumSquared += score.lateral ** 2;
    this.maxError = Math.max(this.maxError, Math.abs(score.lateral));
    this.variation += Math.abs(this.steer - this.previousSteer); this.previousSteer = this.steer;
    const saturated = this.output.left.saturated || this.output.right.saturated || this.output.outer.saturated || this.output.inner.saturated;
    if (saturated) this.saturatedCount++;
    this.samples.push({
      time: this.time, speed: (this.sensor.speedLeft + this.sensor.speedRight) / 2, targetSpeed: this.targetSpeed,
      speedLeft: this.sensor.speedLeft, speedRight: this.sensor.speedRight, targetSpeedLeft: this.wheelTargets[0], targetSpeedRight: this.wheelTargets[1],
      visualError: this.sensor.visualError, lateralError: score.lateral,
      steeringDeg: this.steer * 180 / Math.PI, targetSteeringDeg: this.output.steering * 180 / Math.PI,
      yawRate: this.sensor.yawRate, targetYawRate: this.output.targetYawRate,
      motor: (this.motors[0] + this.motors[1]) / 2,
      speedP: this.output.left.p, speedI: this.output.left.i, speedD: this.output.left.d,
      steerP: this.output.outer.p, steerI: this.output.outer.i, steerD: this.output.outer.d,
      innerP: this.output.inner.p, innerI: this.output.inner.i, innerD: this.output.inner.d,
      innerError: cfg.lab === 'motor-position' ? this.targetSpeed - this.sensor.speedLeft : cfg.controller === 'yaw-cascade' ? this.output.targetYawRate - this.sensor.yawRate : this.output.targetAngle - this.sensor.steeringAngle,
      outerError: cfg.lab === 'motor-position' ? cfg.positionTarget - this.benchPosition : this.sensor.visualError,
      position: this.benchPosition, targetPosition: cfg.positionTarget,
      lineValid: this.sensor.lineValid, saturated,
    });
    if (trackLab) {
      if (this.lostTime >= 0.2 - 1e-8) this.finish(false, '连续丢线 ≥ 200 ms');
      else if (score.distance > ROAD_WIDTH / 2 + cfg.vehicle.tread / 2) this.finish(false, '车辆完整越界');
      else if (this.body.translation().y > 0.3 || Math.abs(this.body.rotation().x) > 0.6 || Math.abs(this.body.rotation().z) > 0.6) this.finish(false, '车身倾覆');
      else {
        if (this.track.id === 'roundabout') {
          const loopStart = this.track.milestones.loopStart;
          const loopEnd = this.track.milestones.loopEnd;
          if (loopStart !== undefined && score.progress >= this.track.distances[loopStart] - 0.08) this.roundaboutLoopEntered = true;
          if (this.roundaboutLoopEntered && loopEnd !== undefined && score.progress >= this.track.distances[loopEnd] - 0.08) {
            this.roundaboutLoopCompleted = true;
          }
        }
        const routeComplete = this.track.id !== 'roundabout' || this.roundaboutLoopCompleted;
        if (this.travel >= this.track.length - 0.12 && this.time > 2 && routeComplete) this.finish(true, '完成赛道');
        else if (this.time >= Math.max(45, this.track.length / cfg.targetSpeed * 2)) {
          this.finish(false, this.track.id === 'roundabout' && !this.roundaboutLoopCompleted
            ? '环岛未按固定路线完成一整圈'
            : this.track.id === 'intersection' ? '十字主路线未完成直行'
              : '运行超时');
        }
      }
    } else if (['speed-step', 'yaw-step', 'angle-step'].includes(cfg.lab) && this.time >= 8) this.finish(true, '阶跃实验结束');
    else if (cfg.lab === 'motor-position' && this.time >= 10) this.finish(true, '位置实验结束');
    if (!Number.isFinite(this.samples[this.samples.length - 1].speed)) this.finish(false, '数值异常');
  }
  finish(success: boolean, reason: string, cancelled = false): RunResult {
    this.status = success ? 'completed' : 'failed'; this.reason = reason;
    const plateau = this.samples.filter(s => s.time >= 2 && s.time < 6);
    const steady = this.samples.filter(s => s.time >= 5 && s.time < 6);
    const speedTarget = this.config.lab === 'speed-step' ? 1 : this.config.targetSpeed;
    const peak = Math.max(speedTarget, ...plateau.map(s => s.speed));
    let settling: number | null = null;
    for (let i = 0; i < plateau.length; i++) {
      if (plateau[i].time < 2.02) continue;
      if (plateau.slice(i).every(s => Math.abs(s.speed - 1) <= 0.05)) { settling = plateau[i].time - 2; break; }
    }
    const innerTarget = this.config.lab === 'yaw-step' ? 0.5 : 10;
    const innerValue = (s: Sample) => this.config.lab === 'yaw-step' ? s.yawRate : s.steeringDeg;
    let innerSettling: number | null = null;
    if (this.config.lab === 'yaw-step' || this.config.lab === 'angle-step') {
      for (let i = 1; i < plateau.length; i++) {
        if (plateau.slice(i).every(s => Math.abs(innerValue(s) - innerTarget) <= innerTarget * 0.05)) { innerSettling = plateau[i].time - 2; break; }
      }
    }
    const result: RunResult = {
      version: 1, id: crypto.randomUUID(), createdAt: new Date().toISOString(),
      config: cloneConfig(this.config), prediction: this.prediction,
      status: cancelled ? 'cancelled' : success ? 'completed' : 'failed', reason,
      metrics: {
        elapsed: this.time, completion: success && this.config.lab === 'track' ? 1 : clamp(this.travel / this.track.length, 0, 1),
        rmsError: this.count ? Math.sqrt(this.sumSquared / this.count) : 0, maxError: this.maxError,
        lostSeconds: this.totalLost, steerVariation: this.variation,
        saturationPercent: this.count ? this.saturatedCount / this.count * 100 : 0,
        overshootPercent: (peak / speedTarget - 1) * 100,
        steadyErrorPercent: steady.length ? Math.abs(steady.reduce((a, s) => a + s.speed, 0) / steady.length / speedTarget - 1) * 100 : 100,
        settlingTime: settling,
        positionError: this.config.lab === 'motor-position' ? Math.abs(this.config.positionTarget - this.benchPosition) : null,
        positionOvershootPercent: this.config.lab === 'motor-position' ? Math.max(0, ...this.samples.map(s => s.position / this.config.positionTarget - 1)) * 100 : null,
        innerOvershootPercent: this.config.lab === 'yaw-step' || this.config.lab === 'angle-step' ? (Math.max(innerTarget, ...plateau.map(innerValue)) / innerTarget - 1) * 100 : null,
        innerSettlingTime: innerSettling,
      },
      samples: this.samples.slice(),
    };
    this.result = result; return result;
  }
  get completion(): number { return this.status === 'completed' && this.config.lab === 'track' ? 1 : clamp(this.travel / this.track.length, 0, 1); }
  get rmsError(): number { return this.count ? Math.sqrt(this.sumSquared / this.count) : 0; }
  dispose(): void { this.world.free(); this.view.dispose(); }
}
