#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
if [[ $(id -u) == 0 ]]; then echo 'STOP: run as normal user'; exit 1; fi
ROOT="$HOME/alfaro-voice-pilot-v02"
mkdir -p -m 700 "$ROOT"
[[ ! -L "$ROOT" ]] || exit 1
exec 9>"$ROOT/run.lock"
flock -n 9 || { echo 'STOP: another voice job is running'; exit 1; }
cd "$ROOT"
export HF_HOME="$ROOT/hf-cache"
export HF_HUB_DISABLE_TELEMETRY=1
export PIP_CACHE_DIR="$ROOT/pip-cache"
export OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
export PYTHONUTF8=1
unset HF_TOKEN HUGGING_FACE_HUB_TOKEN OPENAI_API_KEY OPENROUTER_API_KEY
CFG='hf://mehdi-hf/pocket-tts-farsi/farsi.yaml@3c59d06b3177b21c5cd0df9e9e3e899f4d361c1c'
MODE="$1"
if [[ "$MODE" == smoke ]]; then
  [[ $# == 1 ]] || exit 2
  [[ $(df -Pm "$ROOT" | awk 'NR==2 {print $4}') -ge 10240 ]] || { echo 'STOP: less than 10 GiB free'; exit 1; }
  [[ $(awk '/MemAvailable:/ {print $2}' /proc/meminfo) -ge 3145728 ]] || { echo 'STOP: insufficient available memory'; exit 1; }
  python3 -m venv "$ROOT/venv"
  "$ROOT/venv/bin/python" -m pip install --disable-pip-version-check --index-url https://download.pytorch.org/whl/cpu torch
  "$ROOT/venv/bin/python" -m pip install --disable-pip-version-check 'pocket-tts==4.0.1' soundfile
  "$ROOT/venv/bin/python" -m pip check
  "$ROOT/venv/bin/python" -c 'import torch; assert torch.version.cuda is None, "CPU-only torch required"; print("CPU_RUNTIME_OK",torch.__version__)'
  "$ROOT/venv/bin/python" -m pip freeze > "$ROOT/installed-versions.txt"
  VOICE='hf://mehdi-hf/pocket-tts-farsi/example_voice.wav@daa5e0efc5864994cd87db7c2c944cba60cb0b93'
  TEXT='سلام. این نخستین آزمایش موتور صدای آلفارو است.'
elif [[ "$MODE" == personal ]]; then
  [[ $# == 4 && "$4" == --consent ]] || { echo 'Usage: personal /path/own.wav "Persian text" --consent'; exit 2; }
  [[ -f "$ROOT/smoke.ok" ]] || { echo 'STOP: smoke test not completed'; exit 1; }
  VOICE=$(realpath -- "$2")
  [[ -f "$VOICE" && "$VOICE" == *.wav ]] || { echo 'STOP: local WAV required'; exit 1; }
  TEXT="$3"
  export HF_HUB_OFFLINE=1
  "$ROOT/venv/bin/python" - "$VOICE" "$TEXT" <<'PY'
import sys, os, soundfile as sf
p,t=sys.argv[1:]
assert 0 < len(t.strip()) <= 300, "text length"
assert os.stat(p).st_size <= 20*1024*1024, "reference too large"
i=sf.info(p)
assert i.format=="WAV" and 3 <= i.duration <= 60 and 1 <= i.channels <= 2, "reference format/duration"
PY
else
  echo 'Usage: smoke OR personal /path/own.wav "Persian text" --consent'
  exit 2
fi
RUN=$(mktemp -d "$ROOT/run.XXXXXX")
OUT="$RUN/generated-ai.wav"
echo "VOICE_ENGINE_START mode=$MODE"
"$ROOT/venv/bin/pocket-tts" generate --config "$CFG" --voice "$VOICE" \
  --text "$TEXT" --temperature 0.3 --eos-threshold -2 \
  --frames-after-eos 0 --output-path "$OUT"
"$ROOT/venv/bin/python" - "$OUT" <<'PY'
import sys, soundfile as sf, numpy as np
p=sys.argv[1]
x,sr=sf.read(p,dtype="float32")
assert x.size and np.isfinite(x).all(), "invalid samples"
duration=len(x)/sr
rms=float(np.sqrt(np.mean(x*x)))
assert 0.3 <= duration <= 120 and rms > 0.0001, "invalid duration or silence"
print(f"WAV_OK duration_s={duration:.2f} sample_rate={sr} rms={rms:.5f}")
PY
if [[ "$MODE" == smoke ]]; then touch "$ROOT/smoke.ok"; fi
echo "VOICE_ENGINE_PASS"
echo "SYNTHETIC_AUDIO=$OUT"
echo 'No live service or Alfaro data changed.'
