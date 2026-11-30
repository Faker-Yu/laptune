import { useCallback, useEffect, useRef, useState } from 'react';
import { Activity, ArrowDownToLine, BookOpen, Check, ChevronRight, CircleHelp, CircleStop, Crosshair, Download, Eye, FileUp, FlaskConical, Gauge, History, Maximize, Pause, Play, RotateCcw, Save, Settings2, SkipForward, SlidersHorizontal, Sparkles, Target, X, Zap } from 'lucide-react';
import { DEFAULT_CONFIG, PRESETS, applyPreset, cloneConfig, parseConfig } from './sim/config';
import { initializePhysics, Simulation } from './sim/engine';
import { SceneView, drawSensor } from './sim/scene';
import { TRACK_NAMES, ROAD_WIDTH } from './sim/tracks';
import { compareCandidates, runExperiment, searchParameters } from './sim/search';
import type { Candidate, ExperimentConfig, RunResult, Sample, SearchState } from './sim/types';
import { ParameterPanel } from './ui/Controls';
import { Chart } from './ui/Charts';
import './style.css';

const STORAGE_KEY = 'camera-car-lab:runs:v1';
const CONFIG_KEY = 'camera-car-lab:config:v1';
const STAGE_TWO_ENABLED = true;

function download(data: string, filename: string, type: string): void {
  const url = URL.createObjectURL(new Blob([data], { type }));
  const a = document.createElement('a'); a.href = url; a.download = filename; a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function exportCSV(run: RunResult | null, samples: Sample[]): void {
  if (!samples.length) return;
  const keys = Object.keys(samples[0]) as (keyof Sample)[];
  const csv = [keys.join(','), ...samples.map(s => keys.map(k => s[k]).join(','))].join('\n');
  download(csv, `telemetry-${run?.id.slice(0, 8) ?? 'live'}.csv`, 'text/csv;charset=utf-8');
}
function loadRuns(): RunResult[] {
  try {
    const data = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? '[]');
    return Array.isArray(data) ? data.filter(r => r?.version === 1 && r.metrics && r.config && Array.isArray(r.samples)).slice(0, 24) : [];
  } catch { return []; }
}
function loadConfig(): ExperimentConfig {
  try { return parseConfig(JSON.parse(localStorage.getItem(CONFIG_KEY) ?? 'null')); } catch { return cloneConfig(DEFAULT_CONFIG); }
}
function IconButton({ title, children, onClick, disabled, active }: { title: string; children: React.ReactNode; onClick: () => void; disabled?: boolean; active?: boolean }) {
  return <button title={title} aria-label={title} className={`icon-button ${active ? 'active' : ''}`} onClick={onClick} disabled={disabled}>{children}</button>;
}

export default function App() {
  const [config, setConfig] = useState<ExperimentConfig>(loadConfig);
  const configRef = useRef(config);
  const sceneRef = useRef<HTMLDivElement>(null);
  const sensorRef = useRef<HTMLCanvasElement>(null);
  const simRef = useRef<Simulation | null>(null);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState('');
  const [tab, setTab] = useState<'parameters' | 'lessons' | 'search' | 'history'>('parameters');
  const [sensorMode, setSensorMode] = useState<'gray' | 'binary' | 'overlay'>('overlay');
  const sensorModeRef = useRef(sensorMode);
  const [viewMode, setViewMode] = useState<'3d' | 'top'>('3d');
  const [follow, setFollow] = useState(false);
  const [component, setComponent] = useState<'speed' | 'steering' | 'inner'>('speed');
  const [runs, setRuns] = useState<RunResult[]>(loadRuns);
  const [search, setSearch] = useState<SearchState | null>(null);
  const searchBusy = useRef(false);
  const searchCancel = useRef(false);
  const [toast, setToast] = useState('');
  const [showModel, setShowModel] = useState(false);
  const [selectedPreset, setSelectedPreset] = useState('baseline');
  const [historySelection, setHistorySelection] = useState<RunResult | null>(null);
  const [snapshot, setSnapshot] = useState({ status: 'ready', time: 0, speed: 0, error: 0, rms: 0, steer: 0, progress: 0, lineValid: false, confidence: 0, threshold: 0, motor: 0, reason: '', samples: [] as Sample[], saturation: false, position: 0, yawRate: 0, targetYawRate: 0, innerError: 0, targetAngle: 0 });
  const savedId = useRef('');
  const importRef = useRef<HTMLInputElement>(null);
  const notify = useCallback((message: string) => { setToast(message); }, []);
  useEffect(() => { if (!toast) return; const id = setTimeout(() => setToast(''), 5000); return () => clearTimeout(id); }, [toast]);

  const saveRuns = useCallback((newRuns: RunResult[]) => {
    setRuns(current => {
      const ids = new Set(newRuns.map(r => r.id));
      const combined = [...newRuns, ...current.filter(r => !ids.has(r.id))].slice(0, 24);
      const persisted = combined.map(r => ({
        ...r, samples: r.samples.filter((_, i) => i % Math.max(1, Math.ceil(r.samples.length / 250)) === 0),
      }));
      try { localStorage.setItem(STORAGE_KEY, JSON.stringify(persisted)); }
      catch { notify('浏览器存储已满；本次记录仍可导出'); }
      return combined;
    });
  }, [notify]);

  const refresh = useCallback(() => {
    const sim = simRef.current;
    if (!sim) return;
    const s = sim.samples[sim.samples.length - 1];
    setSnapshot({
      status: sim.status, time: sim.time,
      speed: (sim.sensor.speedLeft + sim.sensor.speedRight) / 2,
      error: sim.sensor.visualError, rms: sim.rmsError,
      steer: sim.sensor.steeringAngle * 180 / Math.PI, progress: sim.completion,
      lineValid: sim.sensor.lineValid, confidence: sim.sensor.confidence, threshold: sim.sensor.threshold,
      motor: s?.motor ?? 0, saturation: s?.saturated ?? false, reason: sim.reason,
      samples: sim.samples.slice(-1000), position: s?.position ?? 0,
      yawRate: sim.sensor.yawRate, targetYawRate: sim.output.targetYawRate,
      innerError: s?.innerError ?? 0, targetAngle: sim.output.targetAngle,
    });
  }, []);

  useEffect(() => {
    let disposed = false, frame = 0;
    let last = performance.now(), accumulator = 0, lastUI = 0;
    initializePhysics().then(() => {
      if (disposed || !sceneRef.current) return;
      const view = new SceneView(sceneRef.current, configRef.current);
      const sim = new Simulation(view, configRef.current); simRef.current = sim;
      setReady(true); refresh();
      if (import.meta.env.DEV) {
        window.__sandbox = {
          sim, defaultConfig: cloneConfig(DEFAULT_CONFIG),
          run: async c => {
            searchBusy.current = true;
            try { return await runExperiment(sim, c); }
            finally { searchBusy.current = false; }
          },
          search: async (c, cancel) => {
            searchBusy.current = true;
            try { return await searchParameters(sim, c, setSearch, cancel ?? (() => false)); }
            finally { searchBusy.current = false; }
          },
        };
      }
      const animate = (now: number) => {
        if (disposed) return;
        const elapsed = Math.min((now - last) / 1000, 0.1); last = now;
        if (!searchBusy.current && sim.status === 'running') {
          accumulator += elapsed;
          const start = performance.now();
          while (accumulator >= 0.005 && sim.status === 'running' && performance.now() - start < 12) {
            sim.step(); accumulator -= 0.005;
          }
          accumulator = Math.min(accumulator, 0.1);
        } else accumulator = 0;
        view.draw();
        if (sensorRef.current) drawSensor(sensorRef.current, sim.vision, sensorModeRef.current, sim.config.camera.row);
        if (now - lastUI > 100) {
          refresh(); lastUI = now;
          if (!searchBusy.current && sim.result && savedId.current !== sim.result.id) {
            savedId.current = sim.result.id; saveRuns([sim.result]);
          }
        }
        frame = requestAnimationFrame(animate);
      };
      frame = requestAnimationFrame(animate);
    }).catch(e => setError(`初始化失败：${e instanceof Error ? e.message : String(e)}`));
    return () => { disposed = true; searchCancel.current = true; cancelAnimationFrame(frame); simRef.current?.dispose(); simRef.current = null; delete window.__sandbox; };
  }, [refresh, saveRuns]);
  useEffect(() => { sensorModeRef.current = sensorMode; }, [sensorMode]);

  const locked = !!search?.active || (config.formal && snapshot.time > 0 && snapshot.status !== 'completed' && snapshot.status !== 'failed');
  const updateConfig = (next: ExperimentConfig) => {
    if (locked) return;
    const modeChange = next.track !== config.track || next.lab !== config.lab || next.controller !== config.controller || next.seed !== config.seed
      || next.vehicle.mass !== config.vehicle.mass || next.vehicle.wheelbase !== config.vehicle.wheelbase
      || next.vehicle.tread !== config.vehicle.tread || next.vehicle.wheelRadius !== config.vehicle.wheelRadius;
    setConfig(next); configRef.current = next; setHistorySelection(null);
    const sim = simRef.current;
    if (!sim) return;
    if (modeChange) sim.reset(next); else sim.updateConfig(next);
    refresh();
  };
  const reset = (c = config) => { simRef.current?.reset(c); setHistorySelection(null); refresh(); };
  const toggleFollow = () => {
    const view = simRef.current?.view;
    if (!view) return;
    view.follow = !follow; setFollow(!follow);
    if (view.follow) {
      setViewMode('3d'); view.top = false;
      view.controls.target.copy(view.car.position);
      view.observer.position.set(view.car.position.x + 0.7, view.car.position.y + 0.65, view.car.position.z - 0.85);
    } else view.home();
  };
  const selectPreset = (id: string) => {
    if (locked) return;
    const c = applyPreset(id); setSelectedPreset(id); updateConfig(c); reset(c);
  };
  const beginSearch = async () => {
    const sim = simRef.current;
    if (!sim || searchBusy.current) return;
    const original = cloneConfig(config);
    searchBusy.current = true; searchCancel.current = false; setHistorySelection(null);
    try {
      const result = await searchParameters(sim, original, setSearch, () => searchCancel.current);
      saveRuns(result.candidates.map(c => c.result).reverse().slice(0, 24));
      notify(result.cancelled ? '搜索已取消，原参数已恢复' : '搜索与复测结束，原参数已恢复');
    } catch (e) { sim.reset(original); notify(`搜索失败：${e instanceof Error ? e.message : String(e)}`); }
    finally { searchBusy.current = false; refresh(); }
  };
  const applyCandidate = (candidate: Candidate) => {
    const c = cloneConfig(candidate.config); c.formal = config.formal; c.lab = 'track';
    c.track = config.track; updateConfig(c); reset(c); notify('候选参数已应用');
  };
  const saveConfig = () => {
    try { localStorage.setItem(CONFIG_KEY, JSON.stringify(config)); notify('当前配置已保存到此浏览器'); }
    catch { notify('保存失败，请导出 JSON'); }
  };
  const importConfig = async (file?: File) => {
    if (!file) return;
    try { const c = parseConfig(JSON.parse(await file.text())); updateConfig(c); reset(c); notify('配置已导入'); }
    catch (e) { notify(`导入失败：${e instanceof Error ? e.message : String(e)}`); }
    if (importRef.current) importRef.current.value = '';
  };
  const statusLabel = ({ ready: '待运行', running: '运行中', paused: '已暂停', completed: '已完成', failed: '已终止' } as Record<string, string>)[snapshot.status];
  const displayedSamples = historySelection?.samples ?? snapshot.samples;
  const chartConfig = historySelection?.config ?? config;
  const bench = config.lab === 'motor-position';
  const chartBench = chartConfig.lab === 'motor-position';
  const innerTest = config.lab === 'yaw-step' || config.lab === 'angle-step';
  const chartInnerTest = chartConfig.lab === 'yaw-step' || chartConfig.lab === 'angle-step';
  const labNames: Record<ExperimentConfig['lab'], string> = { track: TRACK_NAMES[config.track], 'speed-step': '速度阶跃', 'motor-position': '位置双环', 'yaw-step': '角速度阶跃', 'angle-step': '舵角阶跃' };
  const chartComponent = component === 'inner' && chartConfig.controller === 'direct' && !chartBench ? 'speed' : component;
  const candidates = search?.candidates.filter(c => c.phase === 'steering').sort(compareCandidates).slice(0, 8) ?? [];
  const availablePresets = PRESETS.filter(p => STAGE_TWO_ENABLED || !['position', 'yaw', 'angle', 'yaw-inner', 'angle-inner'].includes(p.id));
  return <div className="app">
    <header className="app-header">
      <div className="brand"><div className="brand-icon"><Crosshair size={22} /></div><div><h1>循迹实验室</h1><span>摄像头组 · 智能车仿真沙盒</span></div></div>
      <div className="header-right"><span className="engine-badge"><i />Rapier 3D<span className="divider">/</span>5 ms</span>
        <button className="plain-button model-button" onClick={() => setShowModel(true)}><CircleHelp size={16} />模型与单位</button>
        <a className="icon-button" title="实验说明" aria-label="实验说明" href={`${import.meta.env.BASE_URL}docs/实验说明.md`} target="_blank" rel="noreferrer"><BookOpen size={18} /></a>
      </div>
    </header>
    <div className="workspace-bar">
      <div className="workspace-select">
        <FlaskConical size={16} />
        <select aria-label="选择实验" disabled={locked} value={selectedPreset} onChange={e => selectPreset(e.target.value)}>
          {availablePresets.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
        </select>
        <ChevronRight size={14} className="muted" />
        <select aria-label="选择赛道" value={config.track} disabled={locked || config.lab !== 'track'} onChange={e => updateConfig({ ...config, track: e.target.value as ExperimentConfig['track'] })}>
          {Object.entries(TRACK_NAMES).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
        </select>
      </div>
      <div className="toolbar">
        <IconButton title="保存配置" onClick={saveConfig} disabled={locked}><Save size={17} /></IconButton>
        <IconButton title="导入配置" onClick={() => importRef.current?.click()} disabled={locked}><FileUp size={17} /></IconButton>
        <IconButton title="导出配置 JSON" onClick={() => download(JSON.stringify(config, null, 2), 'experiment.json', 'application/json')}><Download size={17} /></IconButton>
        <input hidden type="file" accept=".json,application/json" ref={importRef} onChange={e => void importConfig(e.target.files?.[0])} />
      </div>
    </div>
    <main className="workspace">
      <aside className="inspector">
        <nav className="inspector-tabs" aria-label="实验面板">
          {([
            ['parameters', SlidersHorizontal, '参数'],
            ['lessons', BookOpen, '实验'],
            ['search', Sparkles, '调优'],
            ['history', History, '记录'],
          ] as const).map(([id, Icon, label]) => <button key={id} className={tab === id ? 'selected' : ''} aria-selected={tab === id} onClick={() => setTab(id)}><Icon size={16} /><span>{label}</span></button>)}
        </nav>
        <div className="inspector-body">
          {tab === 'parameters' && <ParameterPanel config={config} update={updateConfig} locked={locked} stage2={STAGE_TWO_ENABLED} started={snapshot.time > 0 && !['completed', 'failed'].includes(snapshot.status)}
            resetGains={() => {
              const p = applyPreset(config.controller === 'yaw-cascade' ? 'yaw' : config.controller === 'angle-cascade' ? 'angle' : 'baseline');
              updateConfig({ ...config, speed: p.speed, steering: p.steering, inner: p.inner, position: p.position });
            }} />}
          {tab === 'lessons' && <div className="lesson-list">
            <div className="panel-intro"><span className="eyebrow">实验序列</span><h2>从速度环到视觉闭环</h2></div>
            {availablePresets.filter(p => p.id !== 'baseline').map(p => <button className={`lesson ${selectedPreset === p.id ? 'selected' : ''}`} disabled={locked} key={p.id} onClick={() => selectPreset(p.id)}>
              <span className="lesson-dot">{selectedPreset === p.id ? <Check size={14} /> : <ChevronRight size={14} />}</span><span><strong>{p.name}</strong><small>{p.caption}</small></span>
            </button>)}
            <a className="document-link" href={`${import.meta.env.BASE_URL}docs/实验说明.md`} target="_blank" rel="noreferrer"><BookOpen size={16} />中文实验说明<ArrowDownToLine size={15} /></a>
          </div>}
          {tab === 'search' && <div className="search-panel">
            <div className="panel-intro"><span className="eyebrow">自动参数搜索</span><h2>稳定完成优先</h2></div>
            <div className="search-stages"><span><b>24</b> 速度 PI</span><span><b>32</b> 转向 PD</span><span><b>45</b> 独立复测</span></div>
            <dl className="compact-dl"><dt>固定车速</dt><dd>{config.targetSpeed.toFixed(2)} m/s</dd><dt>控制结构</dt><dd>独立速度 / 转向环</dd><dt>随机种子</dt><dd>{config.seed}</dd><dt>验证赛道</dt><dd>椭圆 / S 弯 / 紧弯</dd><dt>路口赛道</dt><dd>仅验证，不参与搜索</dd></dl>
            <button className={`command-button ${search?.active ? 'secondary' : ''}`} disabled={!ready || (!search?.active && (config.controller !== 'direct' || config.lab !== 'track' || ['roundabout', 'intersection'].includes(config.track)))} onClick={() => search?.active ? searchCancel.current = true : void beginSearch()}>
              {search?.active ? <CircleStop size={16} /> : <Sparkles size={16} />}{search?.active ? '取消搜索' : '开始搜索'}
            </button>
            {search && <div className="search-progress"><div><span>{search.phase}</span><b>{search.done} / {search.total}</b></div><progress value={search.done} max={search.total} /></div>}
            <div className="candidate-heading">候选参数 <span>{candidates.length}</span></div>
            {candidates.map((c, i) => <div className="candidate" key={c.id}>
              <div className="candidate-top"><b>#{i + 1}</b><span className={c.validation?.length ? c.validation.length === 15 && c.validation.every(r => r.status === 'completed') ? 'good' : 'bad' : c.result.status === 'completed' ? 'good' : 'bad'}>{c.validation?.length ? `${c.validation.filter(r => r.status === 'completed').length}/${c.validation.length} 完成` : c.result.status === 'completed' ? '训练完成' : '训练失败'}</span>
                <button className="text-action" disabled={search?.active} onClick={() => applyCandidate(c)}>应用</button></div>
              <div className="candidate-values">P {c.config.steering.kp.toFixed(3)}<span>D {c.config.steering.kd.toFixed(3)}</span></div>
              <small>{c.validation?.length ? '复测' : '训练'} RMS {((c.validation?.length ? c.validation.reduce((sum, r) => sum + r.metrics.rmsError, 0) / c.validation.length : c.result.metrics.rmsError) * 100).toFixed(2)} cm</small>
            </div>)}
            {search && <button className="document-link" onClick={() => download(JSON.stringify(search, null, 2), 'search-results.json', 'application/json')}><Download size={16} />导出全部候选与复测</button>}
          </div>}
          {tab === 'history' && <div className="history-panel">
            <div className="panel-intro"><span className="eyebrow">实验记录</span><h2>{runs.length} 次运行</h2></div>
            {!runs.length && <div className="empty-state"><History size={30} /><span>暂无运行记录</span></div>}
            {runs.map(r => <div className={`history-item ${historySelection?.id === r.id ? 'selected' : ''}`} key={r.id}>
              <div className="history-top"><b>{r.config.lab === 'track' ? TRACK_NAMES[r.config.track] : labNames[r.config.lab]}</b><span className={r.status === 'completed' ? 'good' : 'bad'}>{r.status === 'completed' ? r.config.lab === 'track' ? '完成' : '结束' : r.status === 'cancelled' ? '取消' : '失败'}</span></div>
              <small>{new Date(r.createdAt).toLocaleTimeString('zh-CN', { timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit' })} · {r.metrics.elapsed.toFixed(1)} s · {(r.metrics.rmsError * 100).toFixed(2)} cm</small>
              <div className="result-details">{r.config.lab === 'speed-step' ? <>
                <span>超调<b>{r.metrics.overshootPercent.toFixed(1)}%</b></span><span>稳态误差<b>{r.metrics.steadyErrorPercent.toFixed(2)}%</b></span><span>调节时间<b>{r.metrics.settlingTime?.toFixed(2) ?? '—'} s</b></span>
              </> : r.config.lab === 'yaw-step' || r.config.lab === 'angle-step' ? <>
                <span>内环超调<b>{(r.metrics.innerOvershootPercent ?? 0).toFixed(1)}%</b></span><span>调节时间<b>{r.metrics.innerSettlingTime?.toFixed(2) ?? '—'} s</b></span>
              </> : r.config.lab === 'motor-position' ? <>
                <span>位置误差<b>{((r.metrics.positionError ?? 0) * 100).toFixed(2)} cm</b></span><span>位置超调<b>{(r.metrics.positionOvershootPercent ?? 0).toFixed(1)}%</b></span>
              </> : <><span>丢线<b>{r.metrics.lostSeconds.toFixed(2)} s</b></span><span>舵角变化<b>{r.metrics.steerVariation.toFixed(2)} rad</b></span></>}</div>
              <div className="history-actions"><button onClick={() => setHistorySelection(historySelection?.id === r.id ? null : r)}>曲线</button>
                <button disabled={locked} onClick={() => { updateConfig(cloneConfig(r.config)); reset(r.config); notify('已恢复该次配置'); }}>恢复配置</button>
                <button title="导出该次 CSV" onClick={() => exportCSV(r, r.samples)}><Download size={13} /></button></div>
            </div>)}
          </div>}
        </div>
        <div className="inspector-footer"><span className={locked ? 'lock-indicator' : ''}><i />{locked ? '配置已锁定' : config.formal ? '正式试验就绪' : '自由实验'}</span><span>v1.0</span></div>
      </aside>
      <div className="main-panel">
        <div className="metrics-strip">
          <Metric label={config.lab === 'motor-position' ? '编码器位置' : '实际速度'} value={config.lab === 'motor-position' ? snapshot.position.toFixed(3) : snapshot.speed.toFixed(2)} unit={config.lab === 'motor-position' ? 'm' : 'm/s'} icon={<Gauge size={16} />} />
          <Metric label={bench ? '位置 RMS' : innerTest ? '内环 RMS' : '横向 RMS'} value={(innerTest ? config.lab === 'yaw-step' ? snapshot.rms : snapshot.rms * 180 / Math.PI : snapshot.rms * 100).toFixed(innerTest ? 3 : 2)} unit={innerTest ? config.lab === 'yaw-step' ? 'rad/s' : '°' : 'cm'} icon={<Target size={16} />} />
          <Metric label={bench ? '位置偏差' : innerTest ? '内环偏差' : '图像偏差'} value={bench ? (config.positionTarget - snapshot.position).toFixed(3) : innerTest ? snapshot.innerError.toFixed(3) : snapshot.error.toFixed(3)} unit={bench ? 'm' : innerTest ? config.lab === 'yaw-step' ? 'rad/s' : 'rad' : ''} icon={<Eye size={16} />} />
          <Metric label={bench ? '实际速度' : config.lab === 'yaw-step' ? '实际角速度' : '实际舵角'} value={bench ? snapshot.speed.toFixed(2) : config.lab === 'yaw-step' ? snapshot.yawRate.toFixed(2) : snapshot.steer.toFixed(1)} unit={bench ? 'm/s' : config.lab === 'yaw-step' ? 'rad/s' : '°'} icon={<Activity size={16} />} />
          <Metric label="仿真时间" value={snapshot.time.toFixed(1)} unit="s" />
        </div>
        <div className="scene-wrapper">
          <div className="scene" ref={sceneRef} />
          {!ready && <div className="scene-loading">{error || '初始化物理引擎…'}</div>}
          <div className="scene-topbar"><span className="scene-label"><i />{labNames[config.lab]}<small>{config.lab === 'track' ? '闭环循迹' : config.lab === 'motor-position' ? '电机台架' : '内环实验'}</small></span>
            <div className="scene-view-controls"><div className="segmented"><button className={viewMode === '3d' ? 'selected' : ''} onClick={() => { setViewMode('3d'); if (simRef.current) { simRef.current.view.top = false; simRef.current.view.home(); } }}>3D</button><button className={viewMode === 'top' ? 'selected' : ''} onClick={() => { setViewMode('top'); if (simRef.current) { simRef.current.view.top = true; simRef.current.view.home(); } }}>俯视</button></div>
              <IconButton title="跟随车辆" active={follow} onClick={toggleFollow}><Crosshair size={16} /></IconButton>
              <IconButton title="重置视角" onClick={() => simRef.current?.view.home()}><Maximize size={16} /></IconButton>
            </div>
          </div>
          <div className="scene-bottom"><span>{bench ? `等效转动惯量 ${(config.vehicle.mass * config.vehicle.wheelRadius ** 2).toFixed(5)} kg·m²` : `赛道宽度 ${ROAD_WIDTH} m`}</span><span className="simulation-tag">教学模型 · 未标定实车</span></div>
          {(snapshot.status === 'failed' || snapshot.status === 'completed') && !search?.active && <div className={`run-banner ${snapshot.status}`}>
            {snapshot.status === 'completed' ? <Check size={18} /> : <CircleStop size={18} />}<strong>{snapshot.reason}</strong><span>{snapshot.time.toFixed(1)} s</span>
          </div>}
        </div>
        <div className="playback">
          <div className="playback-actions">
            <button className="play-button" aria-label={snapshot.status === 'running' ? '暂停仿真' : '运行仿真'} disabled={!ready || search?.active} onClick={() => {
              const sim = simRef.current!;
              if (sim.status === 'running') sim.pause();
              else { if (sim.result) sim.reset(config); sim.start(); }
              setHistorySelection(null); refresh();
            }}>{snapshot.status === 'running' ? <Pause size={17} /> : <Play size={17} />}<span>{snapshot.status === 'running' ? '暂停' : '运行'}</span></button>
            <IconButton title="单步 5 ms" disabled={!ready || snapshot.status === 'running' || search?.active} onClick={() => { simRef.current?.step(); refresh(); }}><SkipForward size={17} /></IconButton>
            <IconButton title="复位实验" disabled={!ready || search?.active} onClick={() => reset()}><RotateCcw size={17} /></IconButton>
            <span className="toolbar-separator" />
            <button className="disturb-button" disabled={!ready || search?.active || snapshot.status !== 'running'} onClick={() => simRef.current?.disturb()}><Zap size={15} />扰动</button>
          </div>
          <div className="playback-status"><span className={`status-dot ${snapshot.status}`} />{search?.active ? '自动搜索中' : statusLabel}<span className="completion-bar"><i style={{ width: `${snapshot.progress * 100}%` }} /></span><b>{(snapshot.progress * 100).toFixed(0)}%</b></div>
        </div>
        <div className="telemetry-header"><span><Activity size={15} />{historySelection ? '历史遥测' : '实时遥测'}{historySelection && <button title="回到实时曲线" onClick={() => setHistorySelection(null)}><X size={13} /></button>}</span>
          <div className="telemetry-tools"><select aria-label="控制分量选择" value={chartComponent} onChange={e => setComponent(e.target.value as typeof component)}><option value="speed">速度 P / I / D</option><option value="steering">{chartBench ? '位置外环' : '转向外环'} P / I / D</option>{(chartConfig.controller !== 'direct' || chartBench) && <option value="inner">内环 P / I / D</option>}</select>
            <button className="plain-button" disabled={!displayedSamples.length} onClick={() => exportCSV(historySelection ?? simRef.current?.result ?? null, historySelection?.samples ?? simRef.current?.samples ?? [])}><Download size={14} />CSV</button></div>
        </div>
        <div className="charts">
          <Chart title={chartBench ? '位置响应' : '速度响应'} unit={chartBench ? 'm' : 'm/s'} samples={displayedSamples} fields={chartBench ? [{ key: 'position', name: '实际' }, { key: 'targetPosition', name: '目标' }] : [{ key: 'speed', name: '实际' }, { key: 'targetSpeed', name: '目标' }]} />
          <Chart title={chartInnerTest ? '内环误差' : chartBench || chartConfig.controller !== 'direct' ? '内外环误差' : '图像与跑线误差'} unit={chartInnerTest ? chartConfig.controller === 'yaw-cascade' ? 'rad/s' : 'rad' : chartBench ? 'm / m/s' : chartConfig.controller === 'direct' ? '归一化 / m' : chartConfig.controller === 'yaw-cascade' ? '归一化 / rad/s' : '归一化 / rad'} samples={displayedSamples} fields={chartInnerTest ? [{ key: 'innerError', name: '误差' }] : chartBench ? [{ key: 'outerError', name: '位置 (m)' }, { key: 'innerError', name: '速度 (m/s)' }] : chartConfig.controller === 'direct' ? [{ key: 'visualError', name: '图像' }, { key: 'lateralError', name: '横向 (m)' }] : [{ key: 'outerError', name: '外环' }, { key: 'innerError', name: chartConfig.controller === 'yaw-cascade' ? '内环 (rad/s)' : '内环 (rad)' }]} />
          <Chart title="控制分量" unit={chartComponent === 'speed' || (chartBench && chartComponent === 'inner') ? '归一化输出' : chartBench ? 'm/s' : chartConfig.controller === 'yaw-cascade' && chartComponent === 'steering' ? 'rad/s' : chartConfig.controller === 'angle-cascade' && chartComponent === 'inner' ? 'rad/s' : 'rad'} samples={displayedSamples} fields={chartComponent === 'speed' ? [{ key: 'speedP', name: 'P' }, { key: 'speedI', name: 'I' }, { key: 'speedD', name: 'D' }] : chartComponent === 'inner' ? [{ key: 'innerP', name: 'P' }, { key: 'innerI', name: 'I' }, { key: 'innerD', name: 'D' }] : [{ key: 'steerP', name: 'P' }, { key: 'steerI', name: 'I' }, { key: 'steerD', name: 'D' }]} />
          <Chart title={chartBench ? '速度内环' : chartConfig.controller === 'yaw-cascade' ? '角速度响应' : '转向响应'} unit={chartBench ? 'm/s' : chartConfig.controller === 'yaw-cascade' ? 'rad/s' : '°'} samples={displayedSamples} fields={chartBench ? [{ key: 'speed', name: '实际' }, { key: 'targetSpeed', name: '目标' }] : chartConfig.controller === 'yaw-cascade' ? [{ key: 'yawRate', name: '实际' }, { key: 'targetYawRate', name: '目标' }] : [{ key: 'steeringDeg', name: '实际' }, { key: 'targetSteeringDeg', name: '目标' }]} />
        </div>
      </div>
      <aside className="sensor-panel">
        <div className="sensor-heading"><span>{bench ? <Gauge size={16} /> : <Eye size={16} />}{bench ? '电机编码器' : '车载摄像头'}</span><span className={`line-badge ${snapshot.lineValid || bench ? '' : 'invalid'}`}><i />{snapshot.lineValid || bench ? '有效' : '丢线'}</span></div>
        {bench ? <div className="bench-feedback">
          <div><span>目标等效位移</span><b>{config.positionTarget.toFixed(3)} <small>m</small></b></div>
          <div><span>编码器反馈</span><b>{snapshot.position.toFixed(3)} <small>m</small></b></div>
          <div><span>轴角速度</span><b>{(snapshot.speed / config.vehicle.wheelRadius).toFixed(2)} <small>rad/s</small></b></div>
          <div><span>附加负载</span><b>{snapshot.time > 3 && snapshot.time < 4 ? '0.4' : '0.0'} <small>N</small></b></div>
        </div> : <>
        <div className="camera-frame"><canvas width={188} height={120} ref={sensorRef} data-testid="sensor-canvas" /><span>188 × 120</span></div>
        <div className="camera-modes segmented">{(['gray', 'binary', 'overlay'] as const).map((m, i) => <button key={m} className={sensorMode === m ? 'selected' : ''} onClick={() => setSensorMode(m)}>{['灰度', '二值', '检测'][i]}</button>)}</div>
        <dl className="sensor-data"><dt>大津法阈值</dt><dd>{snapshot.threshold}</dd><dt>有效行比例</dt><dd>{(snapshot.confidence * 100).toFixed(0)}%</dd><dt>观察行</dt><dd>{config.camera.row} px</dd><dt>帧率</dt><dd>50 Hz</dd><dt>图像延迟</dt><dd>{config.camera.latencyMs} ms</dd></dl>
        </>}
        <div className="signal-diagram"><div className="section-title"><h3>闭环信号</h3><Settings2 size={14} /></div>
          <div className="signal-node"><Eye size={14} />{innerTest ? config.lab === 'yaw-step' ? '目标角速度' : '目标舵角' : bench ? '位置偏差' : '视觉偏差'}<b>{(innerTest ? config.lab === 'yaw-step' ? snapshot.targetYawRate : snapshot.targetAngle * 180 / Math.PI : bench ? config.positionTarget - snapshot.position : snapshot.error).toFixed(3)}</b></div><div className="signal-connector">↓</div>
          {!innerTest && <><div className="signal-node"><SlidersHorizontal size={14} />{bench ? '位置外环' : config.controller === 'direct' ? '转向 PID' : '视觉外环'}<b>{(bench ? config.position : config.steering).kp.toFixed(2)}</b></div><div className="signal-connector">↓</div></>}
          {bench && <><div className="signal-node"><Activity size={14} />速度内环<b>10 ms</b></div><div className="signal-connector">↓</div></>}
          {config.controller !== 'direct' && <><div className="signal-node"><Activity size={14} />{config.controller === 'yaw-cascade' ? 'IMU 内环' : '舵角内环'}<b>10 ms</b></div><div className="signal-connector">↓</div></>}
          <div className="signal-node actuator"><Gauge size={14} />{bench ? '电机驱动' : '转向执行器'}<b>{bench ? `${(snapshot.motor * 100).toFixed(0)}%` : `${snapshot.steer.toFixed(1)}°`}</b></div>
        </div>
        <div className="output-meter"><div><span>电机输出</span><b>{(snapshot.motor * 100).toFixed(0)}%</b></div><progress value={Math.max(0, snapshot.motor)} max={1} /><span className={snapshot.saturation ? 'bad' : 'muted'}>{snapshot.saturation ? '控制输出饱和' : '输出范围正常'}</span></div>
        <div className="sensor-footer"><span>速度环</span><b>100 Hz</b><span>物理步长</span><b>200 Hz</b></div>
      </aside>
    </main>
    {toast && <div className="toast" role="status"><Check size={16} />{toast}<button title="关闭提示" onClick={() => setToast('')}><X size={14} /></button></div>}
    {showModel && <div className="modal-backdrop" onClick={() => setShowModel(false)}><div className="modal" role="dialog" aria-modal="true" aria-label="模型与单位" onClick={e => e.stopPropagation()}>
      <div className="modal-header"><h2>模型与单位</h2><IconButton title="关闭" onClick={() => setShowModel(false)}><X size={18} /></IconButton></div>
      <p>教学参数，尚未使用这辆 C 车模的实测数据标定。图像中线驱动转向，真实中线仅计算横向误差与完赛指标。</p>
      <table><tbody>{[['质量', `${config.vehicle.mass} kg`], ['轴距 / 轮距', `${config.vehicle.wheelbase} / ${config.vehicle.tread} m`], ['轮半径', `${config.vehicle.wheelRadius} m`], ['赛道宽度', `${ROAD_WIDTH} m`], ['电机力上限（每轮）', `${config.vehicle.motorForce} N`], ['舵机时间常数', `${config.vehicle.servoTau * 1000} ms`], ['车速 / 舵角', 'm/s / rad（界面显示 °）'], ['PID 积分 / 微分', '误差 × 秒 / 误差 ÷ 秒'], ['编码器模型', 'Rapier 轮子滚动角，未建模空转'], ['跨浏览器重复性', '需分别验证']].map(([k, v]) => <tr key={k}><td>{k}</td><td>{v}</td></tr>)}</tbody></table>
      <a className="document-link" href={`${import.meta.env.BASE_URL}docs/模型假设.md`} target="_blank" rel="noreferrer"><BookOpen size={16} />完整模型假设与局限</a>
    </div></div>}
  </div>;
}

function Metric({ label, value, unit, icon }: { label: string; value: string; unit: string; icon?: React.ReactNode }) {
  return <div className="metric"><span>{icon}{label}</span><div><b>{value}</b><small>{unit}</small></div></div>;
}
