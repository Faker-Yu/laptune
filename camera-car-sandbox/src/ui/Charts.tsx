import { useEffect, useRef } from 'react';
import type { Sample } from '../sim/types';

const colors = ['#119778', '#e58c38', '#547cac', '#b85268'];
export function Chart({ samples, fields, title, unit }: {
  samples: Sample[];
  fields: { key: keyof Sample; name: string }[];
  title: string; unit: string;
}) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d')!;
    const rect = canvas.getBoundingClientRect(), dpr = Math.min(devicePixelRatio, 2);
    canvas.width = Math.max(1, rect.width * dpr); canvas.height = Math.max(1, rect.height * dpr);
    ctx.scale(dpr, dpr);
    const w = rect.width, h = rect.height, l = 36, r = 8, top = 8, b = 20;
    const data = samples.slice(-1000);
    const values = data.flatMap(s => fields.map(f => Number(s[f.key]))).filter(Number.isFinite);
    let min = Math.min(0, ...values), max = Math.max(0.1, ...values);
    const pad = (max - min) * 0.12; min -= pad; max += pad;
    const start = data[0]?.time ?? 0, end = Math.max(start + 1, data[data.length - 1]?.time ?? 10);
    const x = (t: number) => l + (t - start) / (end - start) * (w - l - r);
    const y = (v: number) => top + (max - v) / (max - min) * (h - top - b);
    ctx.font = '10px ui-monospace, monospace'; ctx.textAlign = 'right';
    for (let i = 0; i < 4; i++) {
      const v = min + (max - min) * i / 3, yy = y(v);
      ctx.strokeStyle = '#e8edeb'; ctx.beginPath(); ctx.moveTo(l, yy); ctx.lineTo(w - r, yy); ctx.stroke();
      ctx.fillStyle = '#8a9593'; ctx.fillText(v.toFixed(max - min < 2 ? 2 : 1), l - 5, yy + 3);
    }
    ctx.fillStyle = '#8a9593'; ctx.textAlign = 'left'; ctx.fillText(`${start.toFixed(0)} s`, l, h - 4);
    ctx.textAlign = 'right'; ctx.fillText(`${end.toFixed(1)} s`, w - r, h - 4);
    fields.forEach((f, j) => {
      ctx.strokeStyle = colors[j]; ctx.lineWidth = 1.5; ctx.beginPath();
      data.forEach((s, i) => {
        const v = Number(s[f.key]);
        if (i) ctx.lineTo(x(s.time), y(v)); else ctx.moveTo(x(s.time), y(v));
      });
      ctx.stroke();
    });
  }, [samples, fields]);
  return <section className="chart">
    <div className="chart-title"><span>{title}</span><small>{unit}</small></div>
    <canvas ref={ref} aria-label={`${title}曲线`} />
    <div className="legend">{fields.map((f, i) => <span key={f.key}><i style={{ background: colors[i] }} />{f.name}</span>)}</div>
  </section>;
}
