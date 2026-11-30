import type { ExperimentConfig, PIDConfig } from '../sim/types';
import { RotateCcw } from 'lucide-react';
import { applyPreset } from '../sim/config';

export function Numeric({ label, value, min, max, step, unit, onChange, disabled = false }: {
  label: string; value: number; min: number; max: number; step: number; unit?: string;
  onChange: (v: number) => void; disabled?: boolean;
}) {
  return <label className="numeric">
    <span>{label}{unit && <small>{unit}</small>}</span>
    <div><input type="range" aria-label={label} min={min} max={max} step={step} value={value} disabled={disabled} onChange={e => onChange(Number(e.target.value))} />
      <input className="number" type="number" aria-label={`${label}数值`} min={min} max={max} step={step} value={Number(value.toFixed(4))} disabled={disabled}
        onChange={e => { if (e.target.value !== '') onChange(Math.max(min, Math.min(max, Number(e.target.value)))); }} />
    </div>
  </label>;
}

export function Toggle({ label, checked, onChange, disabled }: { label: string; checked: boolean; onChange: (v: boolean) => void; disabled?: boolean }) {
  return <label className="toggle"><span>{label}</span><input type="checkbox" checked={checked} disabled={disabled} onChange={e => onChange(e.target.checked)} /><i /></label>;
}

export function PIDControls({ value, onChange, disabled, maxP = 4 }: { value: PIDConfig; onChange: (c: PIDConfig) => void; disabled: boolean; maxP?: number }) {
  const update = (key: keyof PIDConfig, v: number | boolean) => onChange({ ...value, [key]: v });
  return <div className="pid-controls">
    <Numeric label="Kp" value={value.kp} min={0} max={maxP} step={0.01} disabled={disabled} onChange={v => update('kp', v)} />
    <Numeric label="Ki" value={value.ki} min={0} max={12} step={0.05} disabled={disabled} onChange={v => update('ki', v)} />
    <Numeric label="Kd" value={value.kd} min={0} max={0.5} step={0.005} disabled={disabled} onChange={v => update('kd', v)} />
    <details className="advanced"><summary>滤波与积分</summary>
      <Numeric label="微分滤波" unit="s" value={value.derivativeTau} min={0} max={0.3} step={0.005} disabled={disabled} onChange={v => update('derivativeTau', v)} />
      <Numeric label="积分限幅" value={value.integralLimit} min={0} max={5} step={0.05} disabled={disabled} onChange={v => update('integralLimit', v)} />
      <Toggle label="抗积分饱和" checked={value.antiWindup} disabled={disabled} onChange={v => update('antiWindup', v)} />
    </details>
  </div>;
}

export function ParameterPanel({ config: c, update, locked, resetGains, stage2, started }: {
  config: ExperimentConfig; update: (c: ExperimentConfig) => void; locked: boolean; resetGains: () => void; stage2: boolean; started: boolean;
}) {
  const change = (section: 'camera' | 'vehicle' | 'imu', key: string, v: number | boolean) => update({ ...c, [section]: { ...c[section], [key]: v } });
  return <>
    <section className="control-section">
      <div className="section-title"><h3>行驶设定</h3><span className="unit-badge">SI 单位</span></div>
      <Numeric label="目标速度" unit="m/s" value={c.targetSpeed} min={0.1} max={3} step={0.05} onChange={v => update({ ...c, targetSpeed: v })} disabled={locked} />
      <Toggle label="正式对照试验" checked={c.formal} disabled={locked || started} onChange={v => update({ ...c, formal: v })} />
      <label className="select-field seed-field"><span>随机种子</span><input type="number" aria-label="随机种子" min={1} max={999999} step={1} value={c.seed} disabled={locked} onChange={e => { if (e.target.value !== '') update({ ...c, seed: Math.max(1, Math.min(999999, Math.round(Number(e.target.value)))) }); }} /></label>
      {stage2 && c.lab === 'track' && <label className="select-field"><span>转向结构</span><select value={c.controller} disabled={locked} onChange={e => {
        const mode = e.target.value as ExperimentConfig['controller'];
        const preset = applyPreset(mode === 'direct' ? 'baseline' : mode === 'yaw-cascade' ? 'yaw' : 'angle');
        update({ ...c, controller: mode, steering: preset.steering, inner: preset.inner });
      }}>
        <option value="direct">独立转向 PID</option><option value="yaw-cascade">视觉 → 角速度</option><option value="angle-cascade">视觉 → 舵角</option>
      </select></label>}
    </section>
    <section className="control-section">
      <div className="section-title"><h3>速度 PID</h3><button className="icon-button tiny" title="恢复默认增益" aria-label="恢复默认增益" disabled={locked} onClick={resetGains}><RotateCcw size={14} /></button></div>
      <PIDControls value={c.speed} onChange={speed => update({ ...c, speed })} disabled={locked} />
    </section>
    {(c.lab === 'track' || c.lab === 'motor-position') && <section className="control-section">
      <div className="section-title"><h3>{c.lab === 'motor-position' ? '位置外环' : c.controller === 'direct' ? '转向 PID' : '视觉外环'}</h3><span className="unit-badge">{c.lab === 'motor-position' ? '10' : '20'} ms</span></div>
      <PIDControls value={c.lab === 'motor-position' ? c.position : c.steering} onChange={value => update(c.lab === 'motor-position' ? { ...c, position: value } : { ...c, steering: value })} disabled={locked} />
    </section>}
    {c.controller !== 'direct' && c.lab !== 'motor-position' && <section className="control-section">
      <div className="section-title"><h3>{c.controller === 'yaw-cascade' ? '角速度内环' : '舵角内环'}</h3><span className="unit-badge">10 ms</span></div>
      <PIDControls value={c.inner} maxP={20} onChange={inner => update({ ...c, inner })} disabled={locked} />
    </section>}
    {c.lab === 'motor-position' && <section className="control-section"><Numeric label="目标位置" value={c.positionTarget} unit="m" min={0.1} max={5} step={0.1} disabled={locked} onChange={v => update({ ...c, positionTarget: v })} /></section>}
    {c.lab === 'track' && <details className="control-section" open><summary className="section-summary">摄像头与前瞻</summary>
      <Numeric label="观察行" unit="px" value={c.camera.row} min={15} max={110} step={1} onChange={v => change('camera', 'row', v)} disabled={locked} />
      <Numeric label="安装高度" unit="m" value={c.camera.height} min={0.08} max={0.5} step={0.01} onChange={v => change('camera', 'height', v)} disabled={locked} />
      <Numeric label="俯角" unit="°" value={c.camera.pitchDeg} min={10} max={65} step={1} onChange={v => change('camera', 'pitchDeg', v)} disabled={locked} />
      <Numeric label="水平视场" unit="°" value={c.camera.fovDeg} min={35} max={100} step={1} onChange={v => change('camera', 'fovDeg', v)} disabled={locked} />
    </details>}
    <details className="control-section"><summary className="section-summary">延迟、噪声与抓地力</summary>
      <Numeric label="图像延迟" unit="ms" value={c.camera.latencyMs} min={0} max={200} step={10} onChange={v => change('camera', 'latencyMs', v)} disabled={locked} />
      <Numeric label="灰度噪声" value={c.camera.noise} min={0} max={40} step={1} onChange={v => change('camera', 'noise', v)} disabled={locked} />
      <Numeric label="舵机时间常数" unit="s" value={c.vehicle.servoTau} min={0.01} max={0.4} step={0.01} onChange={v => change('vehicle', 'servoTau', v)} disabled={locked} />
      <Numeric label="舵机延迟" unit="ms" value={c.vehicle.servoDelayMs} min={0} max={200} step={10} onChange={v => change('vehicle', 'servoDelayMs', v)} disabled={locked} />
      <Numeric label="电机时间常数" unit="s" value={c.vehicle.motorTau} min={0.01} max={0.5} step={0.01} onChange={v => change('vehicle', 'motorTau', v)} disabled={locked} />
      <Numeric label="轮胎抓地参数" value={c.vehicle.grip} min={0.1} max={5} step={0.1} onChange={v => change('vehicle', 'grip', v)} disabled={locked} />
      <Numeric label="最大舵角" unit="°" value={c.vehicle.maxSteerDeg} min={5} max={40} step={1} onChange={v => change('vehicle', 'maxSteerDeg', v)} disabled={locked} />
      {c.controller === 'yaw-cascade' && <>
        <Numeric label="IMU 噪声" unit="rad/s" value={c.imu.noise} min={0} max={0.5} step={0.01} onChange={v => change('imu', 'noise', v)} disabled={locked} />
        <Numeric label="IMU 偏置" unit="rad/s" value={c.imu.bias} min={-0.3} max={0.3} step={0.01} onChange={v => change('imu', 'bias', v)} disabled={locked} />
        <Numeric label="IMU 延迟" unit="ms" value={c.imu.latencyMs} min={0} max={200} step={10} onChange={v => change('imu', 'latencyMs', v)} disabled={locked} />
      </>}
    </details>
    <details className="control-section"><summary className="section-summary">车体与驱动</summary>
      <Numeric label="质量" unit="kg" value={c.vehicle.mass} min={0.3} max={5} step={0.1} disabled={locked} onChange={v => change('vehicle', 'mass', v)} />
      <Numeric label="轴距" unit="m" value={c.vehicle.wheelbase} min={0.1} max={0.6} step={0.01} disabled={locked} onChange={v => change('vehicle', 'wheelbase', v)} />
      <Numeric label="轮距" unit="m" value={c.vehicle.tread} min={0.08} max={0.4} step={0.01} disabled={locked} onChange={v => change('vehicle', 'tread', v)} />
      <Numeric label="轮半径" unit="m" value={c.vehicle.wheelRadius} min={0.015} max={0.1} step={0.001} disabled={locked} onChange={v => change('vehicle', 'wheelRadius', v)} />
      <Numeric label="每轮驱动力上限" unit="N" value={c.vehicle.motorForce} min={0.1} max={10} step={0.1} disabled={locked} onChange={v => change('vehicle', 'motorForce', v)} />
    </details>
    {c.lab === 'track' && <section className="control-section">
      <div className="section-title"><h3>闭环诊断</h3></div>
      <Toggle label="摄像头输入" checked={c.camera.enabled} onChange={v => change('camera', 'enabled', v)} disabled={locked} />
      <Toggle label="遮挡镜头" checked={c.camera.occluded} onChange={v => change('camera', 'occluded', v)} disabled={locked} />
      <Toggle label="显示赛道边线" checked={c.camera.showBorders} onChange={v => change('camera', 'showBorders', v)} disabled={locked} />
    </section>}
  </>;
}
