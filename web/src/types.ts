export type Kind = 'Start' | 'Cut' | 'Jump cut' | 'Transition';

export interface Word { w: string; start: number; end: number; src?: string }

export interface Frame { id: string; frame: number; t: number; file: string; thumb: string; sheet?: number }

export interface Scene {
  n: number;
  start_frame: number;
  end_frame: number;
  start: number;
  end: number;
  duration: number;
  kind: Kind;
  detail: string;
  label: string;
  span: [number, number] | null;
  confidence: number;
  found_by: string[];
  words: number[];
  text: string;
  frames: Frame[];
  poster?: string;
  poster_thumb?: string;
  clip?: string | null;
  motion?: number;
  description: string;
  notes: string;
  register?: string;
}

export interface Source {
  path: string; name: string; fps: number; frames: number; width: number; height: number; duration: number;
  vcodec: string; has_audio: boolean; audio_codec: string; audio_rate: number; audio_channels: number; size_bytes: number;
}

export interface Stats {
  scenes: number; cuts: number; jump_cuts: number; transitions: number; avg_scene_s: number; edits_per_s: number;
  ai_frames: number; words?: number; speech_s?: number; words_per_s?: number; first_word_s?: number; last_word_s?: number;
}

export interface Sheet { file: string; scenes: [number, number]; frames: number }

export interface Project {
  id: string;
  base: string;
  app: string;
  created: string;
  updated: string;
  status: string;
  folder: string;
  source: Source;
  stats: Stats;
  transcription: { model?: string; device?: string; aligned?: boolean; aligner?: string; error?: string; words_aligned?: number; language?: string; timing_note?: string };
  audio: { files?: Record<string, string>; note?: string };
  clips: { encoder?: string; count?: number };
  sheets: Sheet[];
  files: Record<string, string>;
  errors: string[];
  scenes: Scene[];
  words: Word[];
  video_exists: boolean;
  cutouts?: number;
}

export interface LibraryEntry {
  id: string; name: string; video: string; folder: string; created: string; updated: string; status: string;
  scenes: number; duration: number; words: number; width: number; height: number; poster: string | null;
  errors: number; exists: boolean;
}

export interface JobLog { t: number; level: string; msg: string }

export interface Job {
  id: string; title: string; videos: string[]; status: 'queued' | 'running' | 'done' | 'error' | 'cancelled';
  index: number; total: number; video: string | null; stage: string; stage_label: string; pct: number; msg: string;
  overall: number; plan: string[]; done_stages: Record<string, { secs: number; msg: string }>; logs: JobLog[];
  projects: string[]; errors: string[]; created: number; started: number | null; finished: number | null;
  rev?: number; updated?: number; heartbeat?: number; now?: number; log_file?: string;
}

export interface Settings {
  output: 'next_to_video' | 'library';
  transcribe: boolean;
  language: 'en' | 'multi';
  precise_timing: boolean;
  aligner: 'w2v' | 'mms';
  audio_formats: string[];
  frame_size: number;
  max_frames_per_scene: number;
  clips: boolean;
  timeline: boolean;
  jump_cuts: boolean;
  hover_preview: boolean;
}

export interface SystemInfo {
  python?: string; platform?: string; app_folder?: string; ffmpeg?: string | null; torch?: string; cuda?: boolean;
  gpu?: string; vram_gb?: number; onnxruntime?: string; onnx_providers?: string[]; video_encoder?: string;
  disk_free_gb?: number; models_downloaded?: string[]; torch_error?: string; onnxruntime_error?: string;
}

export interface CutPerson { n: number; box: [number, number, number, number]; score: number; label: string }

export interface CutResult {
  superseded?: boolean;
  token: string; mode: 'subject' | 'select'; style: 'real' | 'toon'; auto_style?: boolean; size: [number, number]; source: string;
  bbox: [number, number, number, number]; box: number[] | null; people: CutPerson[]; found: CutPerson[];
  note: string; frame: string; secs: number; device: string; preview: string;
}

export interface CutStatus { msg: string; since: number; models: Record<string, boolean>; loaded: string[]; device: string }
