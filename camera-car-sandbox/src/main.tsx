import { createRoot } from 'react-dom/client';
import App from './App';
import type { Simulation } from './sim/engine';
import type { ExperimentConfig, RunResult, SearchState } from './sim/types';

declare global {
  interface Window {
    __sandbox?: {
      sim: Simulation;
      defaultConfig: ExperimentConfig;
      run: (config: ExperimentConfig) => Promise<RunResult>;
      search: (config: ExperimentConfig, cancelled?: () => boolean) => Promise<SearchState>;
    };
  }
}

createRoot(document.getElementById('root')!).render(<App />);
