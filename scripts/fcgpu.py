"""FilmCraft 를 GPU 로 빠르고 안정적으로 내보내기 (filmcraft-cli 를 최적 설정으로 구동)

  python fcgpu.py doctor  [--media a.mp4 ...]            # GPU/드라이버/설정 점검 + 권장 사항
  python fcgpu.py tune    [--apply] [--data-dir DIR]      # 권장 환경설정 (기본: 미리보기만)
  python fcgpu.py restore [--data-dir DIR] [--list]       # tune --apply 이전으로 되돌리기
  python fcgpu.py export  out.mp4 (--project p.fcproj | --demo) [--format hevc] [--proxies]
  python fcgpu.py bench   (--project p.fcproj | --demo | --media clip.mp4) [--configs ...]

FilmCraft 위치: --cli > 환경변수 FILMCRAFT_CLI > 설정 파일 "cli" > 기본 설치 경로 / PATH.
설정 파일 (선택): --config > FCGPU_CONFIG > ./fcgpu.json > 사용자 설정 폴더/fcgpu/config.json
                 (형식은 fcgpu.example.json 참고)
"""
import argparse
import datetime
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

TICKS_PER_SECOND = 254016000000
SCRIPT_DIR = Path(__file__).resolve().parent

DEFAULT_CLI = {
    "Windows": [r"C:\Program Files\FilmCraft\filmcraft-cli.exe"],
    "Darwin": ["/Applications/FilmCraft.app/Contents/MacOS/filmcraft-cli"],
    "Linux": ["/usr/bin/filmcraft-cli", "/usr/local/bin/filmcraft-cli", "/opt/filmcraft/filmcraft-cli"],
}

# 내보내기 프로필: 프로젝트 렌더러 / gpuRendering / 하드웨어 인코딩 / 하드웨어 디코딩 / 코덱
PROFILES = {
    "cpu":        {"renderer": "software", "gpu": "off",  "hwenc": "off",  "hwdec": False, "format": "h264"},
    "gpu-render": {"renderer": "gpu",      "gpu": "auto", "hwenc": "off",  "hwdec": True,  "format": "h264"},
    "hw-encode":  {"renderer": "software", "gpu": "off",  "hwenc": "auto", "hwdec": True,  "format": "h264"},
    "gpu-h264":   {"renderer": "gpu",      "gpu": "auto", "hwenc": "auto", "hwdec": True,  "format": "h264"},
    "gpu-hevc":   {"renderer": "gpu",      "gpu": "auto", "hwenc": "auto", "hwdec": True,  "format": "hevc"},
}
LABELS = {
    "cpu": "CPU 전용", "gpu-render": "GPU 렌더", "hw-encode": "HW 인코딩",
    "gpu-h264": "GPU+HW H.264", "gpu-hevc": "GPU+HW HEVC",
}

# 출력 세로 해상도별 목표 비트레이트 kbps (H.264, HEVC). HW 인코더는 CRF 를 거절하므로 VBR 로.
BITRATES = [(720, 8000, 5000), (1080, 16000, 10000), (1440, 24000, 15000),
            (2160, 45000, 28000), (4320, 120000, 75000)]

# 설정 파일로 바꿀 수 있는 값의 기본값. 키 설명은 fcgpu.example.json.
CONFIG = {
    "cli": None,                      # filmcraft-cli 경로
    "data_dir": None,                 # GUI 데이터 폴더 (tune/restore/doctor)
    "high_fps_multiplier": 1.5,       # 30fps 초과일 때 비트레이트 배수
    "max_bitrate_ratio": 1.5,         # VBR 최대 비트레이트 = 목표 x 이 값
    "proxy": {"preset": "prores_proxy_half", "min_height": 2160, "min_decode_ratio": 2.0},
    "prefs": {},                      # tune 권장값 덮어쓰기 {"memory.frameCacheMb": 8192, ...}
    "gui_process_names": ["filmcraft.exe", "filmcraft"],
    "bench": {"configs": "cpu,gpu-render,hw-encode,gpu-h264,gpu-hevc", "out": "out/bench"},
}
CONFIG_PATH = None


def config_candidates(explicit=None):
    if explicit:
        return [Path(explicit)]
    env = os.environ.get("FCGPU_CONFIG")
    if env:
        return [Path(env)]
    if platform.system() == "Windows":
        user = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        user = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return [Path.cwd() / "fcgpu.json", user / "fcgpu" / "config.json"]


def load_config(explicit=None):
    """설정 파일을 찾아 CONFIG / BITRATES / PROFILES / LABELS 에 반영. 없으면 기본값 그대로."""
    global CONFIG_PATH, BITRATES
    for path in config_candidates(explicit):
        if not path.exists():
            if explicit or os.environ.get("FCGPU_CONFIG"):
                raise SystemExit(f"[오류] 설정 파일이 없어요: {path}")
            continue
        try:
            data = json.loads(path.read_text("utf-8"))
        except ValueError as e:
            raise SystemExit(f"[오류] 설정 파일 JSON 오류 ({path}): {e}")
        for k, v in data.items():
            if k.startswith("_"):
                continue                                   # "_comment" 같은 메모용 키
            if k == "bitrates":
                BITRATES = sorted(tuple(x) for x in v)
            elif k == "profiles":
                for name, prof in v.items():
                    base = dict(PROFILES.get(name, PROFILES["gpu-h264"]))
                    base.update({x: y for x, y in prof.items() if x != "label"})
                    PROFILES[name] = base
                    LABELS[name] = prof.get("label", LABELS.get(name, name))
            elif isinstance(CONFIG.get(k), dict):
                CONFIG[k] = dict(CONFIG[k], **v)
            elif k in CONFIG:
                CONFIG[k] = v
            else:
                print(f"[알림] 설정 파일의 모르는 키 무시: {k}")
        CONFIG_PATH = path
        return path
    return None


# ---------------------------------------------------------------- 공통

def find_cli():
    env = os.environ.get("FILMCRAFT_CLI") or CONFIG.get("cli")
    if env:
        return env
    for p in DEFAULT_CLI.get(platform.system(), []):
        if Path(p).exists():
            return p
    return shutil.which("filmcraft-cli") or shutil.which("filmcraft-cli.exe")


CLI = None


def cli_path():
    global CLI
    if CLI is None:
        CLI = find_cli()
        if not CLI or not Path(CLI).exists():
            raise SystemExit("[오류] filmcraft-cli 를 못 찾았어요. 환경변수 FILMCRAFT_CLI 로 위치를 알려 주세요.")
    return CLI


def cli(*args, input_text=None, timeout=120):
    """filmcraft-cli 한 번 실행 -> (returncode, stdout, stderr)."""
    proc = subprocess.run([cli_path(), *args], input=input_text.encode("utf-8") if input_text else None,
                          capture_output=True, timeout=timeout)
    return proc.returncode, proc.stdout.decode("utf-8", "replace"), proc.stderr.decode("utf-8", "replace")


def cli_json(*args, timeout=120):
    code, out, err = cli("--compact", *args, timeout=timeout)
    if code != 0:
        raise RuntimeError(f"filmcraft-cli {' '.join(args)} 실패: {err.strip() or out.strip()}")
    return json.loads(out)


def script_text(commands):
    return "\n".join(json.dumps({"id": c, "params": p}, ensure_ascii=False) for c, p in commands) + "\n"


def parse_run(out):
    return [json.loads(x) for x in out.splitlines() if x.startswith("{")]


def run(commands, *extra, timeout=600):
    """run - 로 명령 여러 개 -> 결과 목록 (하나라도 실패하면 예외)."""
    code, out, err = cli("--compact", *extra, "run", "-", input_text=script_text(commands), timeout=timeout)
    results = parse_run(out)
    bad = [r for r in results if not r.get("ok")]
    if bad or code != 0:
        raise RuntimeError(f"FilmCraft 명령 실패: {bad or err.strip()}")
    return [r.get("result") for r in results]


def isolated_data_dir():
    """헤드리스 실행용 임시 데이터 폴더 (실제 환경설정/프리셋 폴더는 건드리지 않음)."""
    return tempfile.mkdtemp(prefix="fcgpu-data-")


def ram_gb():
    try:
        import psutil
        return psutil.virtual_memory().total / 2**30
    except ImportError:
        return 16.0


def fmt_s(x):
    return "-" if x is None else f"{x:.1f}"


def utf8_stdout():
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")


# ---------------------------------------------------------------- 소스 (프로젝트 / 데모 / 미디어 파일)

class Source:
    """--project / --demo / --media 를 filmcraft-cli 인자로 바꿔 줌."""

    def __init__(self, project=None, demo=False, media=None, data_dir=None):
        self.data_dir = data_dir or isolated_data_dir()
        self.temp_project = False
        if media:
            self.project = self._project_from_media(media)
            self.temp_project = True
            self.label = ", ".join(Path(m).name for m in media)
        elif project:
            self.project = str(Path(project).resolve())
            self.label = Path(project).name
        elif demo:
            self.project = None
            self.label = "FilmCraft 데모 프로젝트"
        else:
            raise SystemExit("[오류] --project, --demo, --media 중 하나를 지정해 주세요.")

    def args(self):
        base = ["--data-dir", self.data_dir]
        return base + (["--project", self.project] if self.project else ["--demo"])

    def _project_from_media(self, media):
        files = [str(Path(m).resolve()) for m in media]
        for f in files:
            if not Path(f).exists():
                raise SystemExit(f"[오류] 미디어 파일이 없어요: {f}")
        proj = str(Path(tempfile.mkdtemp(prefix="fcgpu-proj-")) / "bench.fcproj")
        res = run([("file.newProject", {"name": "fcgpu"}), ("file.import", {"paths": files})],
                  "--data-dir", self.data_dir, "--save-as", proj)
        items = res[1]["items"]
        run([("file.newSequence", {"name": "fcgpu", "fromItems": items})],
            "--data-dir", self.data_dir, "--project", proj, "--save")
        return proj

    def sequence(self):
        return cli_json(*self.args(), "inspect", "sequence")

    def resolve(self, params):
        return cli_json(*self.args(), "exec", "export.resolve", json.dumps(params))


# ---------------------------------------------------------------- 측정 (CPU / GPU 샘플러)

PS_GPU_SAMPLER = r"""
param([int]$ProcId)
while ($true) {
  if (-not (Get-Process -Id $ProcId -ErrorAction SilentlyContinue)) { break }
  $s = (Get-Counter -Counter "\GPU Engine(pid_$($ProcId)_*)\Utilization Percentage" -ErrorAction SilentlyContinue).CounterSamples
  $o = @{}
  foreach ($x in $s) {
    if ($x.InstanceName -match 'luid_(0x[0-9a-f]+_0x[0-9a-f]+).*engtype_(.+)$') {
      $k = "$($Matches[1])/$($Matches[2])"; $o[$k] = [double]$o[$k] + $x.CookedValue
    }
  }
  ($o | ConvertTo-Json -Compress)
  [Console]::Out.Flush()
}
"""


class Sampler:
    """FilmCraft 프로세스 트리의 CPU% (psutil), GPU 사용률 (nvidia-smi), 프로세스별 GPU 엔진 (Windows)."""

    def __init__(self, pid, interval=0.5):
        self.pid, self.interval = pid, interval
        self.t0 = time.time()
        self.cpu = []        # (t, 전체 CPU 대비 %)
        self.nv = []         # (t, gpu%, enc%, dec%)
        self.engines = []    # (t, {"luid/engtype": %})
        self._stop = threading.Event()
        self._threads = []
        self._procs = []

    def start(self):
        self._threads.append(threading.Thread(target=self._cpu_loop, daemon=True))
        if shutil.which("nvidia-smi"):
            p = subprocess.Popen(["nvidia-smi", "--query-gpu=utilization.gpu,utilization.encoder,utilization.decoder",
                                  "--format=csv,noheader,nounits", f"-lms={int(self.interval * 1000)}"],
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            self._procs.append(p)
            self._threads.append(threading.Thread(target=self._nv_loop, args=(p,), daemon=True))
        if platform.system() == "Windows" and shutil.which("powershell"):
            p = subprocess.Popen(["powershell", "-NoProfile", "-Command",
                                  f"& {{{PS_GPU_SAMPLER}}} -ProcId {self.pid}"],
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            self._procs.append(p)
            self._threads.append(threading.Thread(target=self._eng_loop, args=(p,), daemon=True))
        for t in self._threads:
            t.start()
        return self

    def _cpu_loop(self):
        try:
            import psutil
        except ImportError:
            return
        n = psutil.cpu_count() or 1
        try:
            root = psutil.Process(self.pid)
        except psutil.Error:
            return
        known = {}
        while not self._stop.is_set():
            try:
                procs = [root] + root.children(recursive=True)
            except psutil.Error:
                break
            total = 0.0
            for p in procs:
                if p.pid not in known:
                    known[p.pid] = p
                    p.cpu_percent(None)   # 첫 호출은 기준점
                    continue
                try:
                    total += known[p.pid].cpu_percent(None)
                except psutil.Error:
                    pass
            self.cpu.append((time.time() - self.t0, total / n))
            self._stop.wait(self.interval)

    def _nv_loop(self, p):
        for line in p.stdout:
            parts = [x.strip() for x in line.split(",")]
            try:
                self.nv.append((time.time() - self.t0, *[float(x) for x in parts[:3]]))
            except ValueError:
                pass
            if self._stop.is_set():
                break

    def _eng_loop(self, p):
        for line in p.stdout:
            line = line.strip()
            if line.startswith("{"):
                try:
                    self.engines.append((time.time() - self.t0, json.loads(line)))
                except ValueError:
                    pass
            if self._stop.is_set():
                break

    def last(self):
        cpu = self.cpu[-1][1] if self.cpu else None
        gpu = self.nv[-1][1] if self.nv else None
        return cpu, gpu

    def stop(self):
        self._stop.set()
        for p in self._procs:
            try:
                p.terminate()
            except OSError:
                pass
        for t in self._threads:
            t.join(timeout=2)

    def summary(self):
        def avg_peak(xs):
            xs = [x for x in xs if x is not None]
            return (sum(xs) / len(xs), max(xs)) if xs else (None, None)
        cpu = [c for t, c in self.cpu[1:]] or [c for t, c in self.cpu]
        s = {"cpu_avg": avg_peak(cpu)[0], "cpu_peak": avg_peak(cpu)[1]}
        if self.nv:
            for i, k in enumerate(["gpu", "enc", "dec"], start=1):
                a, p = avg_peak([row[i] for row in self.nv])
                s[f"{k}_avg"], s[f"{k}_peak"] = a, p
        eng = {}
        for _, d in self.engines:
            for k, v in d.items():
                eng.setdefault(k, []).append(v)
        n = max(1, len(self.engines))
        s["engines"] = {k: {"avg": sum(v) / n, "peak": max(v)} for k, v in sorted(eng.items())}
        # 이 프로세스만의 GPU 엔진 사용률 (모든 어댑터 합): 다른 앱의 GPU 사용과 섞이지 않음
        for key, names in [("proc_3d", ("3d",)), ("proc_enc", ("videoencode", "video codec engine")),
                           ("proc_dec", ("videodecode",)), ("proc_compute", ("compute",))]:
            series = [sum(v for k, v in d.items() if k.split("/", 1)[1].startswith(names)) for _, d in self.engines]
            if series:
                s[f"{key}_avg"], s[f"{key}_peak"] = avg_peak(series)
        s["timeline"] = {"cpu": [[round(t, 2), round(c, 1)] for t, c in self.cpu],
                         "gpu": [[round(r[0], 2), r[1], r[2], r[3]] for r in self.nv]}
        return s


def gpu_baseline(seconds=2.0):
    """내보내기 전 GPU 사용률 (다른 앱이 GPU 를 쓰고 있는지)."""
    if not shutil.which("nvidia-smi"):
        return None
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits",
                              "-lms=250"], capture_output=True, text=True, timeout=seconds).stdout
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b"").decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
    vals = [float(x) for x in out.split() if x.replace(".", "").isdigit()]
    return sum(vals) / len(vals) if vals else None


# ---------------------------------------------------------------- 내보내기 한 번 (감시 + 측정)

def perf_prefs(profile=None):
    """헤드리스 실행에 같은 프로세스 안에서 적용할 환경설정 (디스크에는 저장 안 됨)."""
    hw = True if profile is None else profile["hwdec"]
    return {"playback.hardwareDecoding": "auto" if hw else "off", "media.hardwareDecoding": hw,
            "memory.frameCacheMb": recommended_frame_cache()}


def pick_bitrate(height, fps, fmt):
    for h, h264, hevc in BITRATES:
        if height <= h:
            break
    kbps = hevc if fmt == "hevc" else h264
    if fps and fps > 31:
        kbps = int(kbps * CONFIG["high_fps_multiplier"])
    return kbps


def build_export(out, profile, base, max_quality=False):
    """file.exportMedia 매개변수 (wait=true)."""
    p = dict(base)
    p.update({"path": str(out), "wait": True, "hardwareEncoding": profile["hwenc"]})
    if "preset" not in base:
        p.setdefault("format", profile["format"])
    settings = dict(p.pop("settings", {}))
    settings["gpuRendering"] = profile["gpu"]
    if max_quality:
        settings["maxRenderQuality"] = True
    p["settings"] = settings
    return p


def kill_tree(proc):
    try:
        import psutil
        root = psutil.Process(proc.pid)
        for c in root.children(recursive=True):
            c.kill()
        root.kill()
    except Exception:
        proc.kill()


def export_once(src, out, profile, base, timeout, stall, progress=True, max_quality=False):
    """filmcraft-cli 로 한 번 내보내고 시간/CPU/GPU/perf.stats 를 모아 돌려줌."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    cmds = [("prefs.set", {"values": perf_prefs(profile)}),
            ("file.projectSettings.general", {"renderer": profile["renderer"]}),
            ("file.exportMedia", build_export(out, profile, base, max_quality)),
            ("perf.stats", {})]
    log_dir = Path(tempfile.mkdtemp(prefix="fcgpu-run-"))
    so, se = open(log_dir / "out.txt", "wb"), open(log_dir / "err.txt", "wb")
    t0 = time.time()
    proc = subprocess.Popen([cli_path(), "--compact", *src.args(), "run", "-"], stdin=subprocess.PIPE,
                            stdout=so, stderr=se)
    proc.stdin.write(script_text(cmds).encode("utf-8"))
    proc.stdin.close()
    sampler = Sampler(proc.pid).start()
    status, last_size, last_change = "ok", -1, time.time()
    while proc.poll() is None:
        time.sleep(0.5)
        now = time.time()
        size = sum(f.stat().st_size for f in out.parent.glob(out.stem + "*") if f.is_file())
        if size != last_size:
            last_size, last_change = size, now
        cpu, gpu = sampler.last()
        if progress:
            msg = (f"\r  [진행] {now - t0:6.1f}s | 출력 {size / 2**20:7.1f} MB | "
                   f"CPU {fmt_s(cpu):>5}% | GPU {fmt_s(gpu):>5}%   ")
            print(msg, end="", flush=True)
        if now - t0 > timeout:
            status = f"시간 초과 ({timeout:.0f}s)"
        elif now - last_change > stall and (cpu is None or cpu < 2.0):
            status = f"멈춤 감지 ({stall:.0f}s 동안 출력/CPU 변화 없음)"
        if status != "ok":
            kill_tree(proc)
            break
    proc.wait()
    wall = time.time() - t0
    sampler.stop()
    so.close()
    se.close()
    if progress:
        print()
    results = parse_run((log_dir / "out.txt").read_text("utf-8", "replace"))
    err = (log_dir / "err.txt").read_text("utf-8", "replace").strip()
    by_id = {r["id"]: r for r in results}
    exp, stats = by_id.get("file.exportMedia"), by_id.get("perf.stats")
    if status == "ok" and (proc.returncode != 0 or not exp or not exp.get("ok")):
        status = f"실패: {(exp or {}).get('error') or err or f'exit {proc.returncode}'}"
    r = {"status": status, "wall_s": wall, "returncode": proc.returncode, "stderr": err[-2000:]}
    if exp and exp.get("ok"):
        res = exp["result"].get("result") or {}
        r.update({"export_s": res.get("seconds"), "render_fps": res.get("render_fps"),
                  "frames": res.get("frames"), "bytes": res.get("bytes"),
                  "offline": exp["result"].get("offlineMedia")})
    if stats and stats.get("ok"):
        st = stats["result"]
        r["hw_encode"] = st["export"]["hardware"]
        r["hw_decode"] = {k: st["decode"]["hardware"][k] for k in ("enabled", "frames", "softwareFrames", "fallbacks")}
        r["stages_ms"] = st["export"]["stages"]
    r.update(sampler.summary())
    shutil.rmtree(log_dir, ignore_errors=True)
    return r


# ---------------------------------------------------------------- 검증

def verify(out, expected):
    """probe 로 길이/해상도 확인 -> (ok, 메시지)."""
    if not Path(out).exists():
        return False, "출력 파일이 없어요"
    try:
        info = cli_json("probe", str(out))
    except Exception as e:
        return False, f"probe 실패: {e}"
    v = info.get("video") or {}
    dur = (info.get("duration") or 0) / TICKS_PER_SECOND
    exp_w, exp_h, exp_dur, fps = expected["width"], expected["height"], expected["seconds"], expected["fps"]
    tol = max(1.5 / fps, 0.05)
    problems = []
    if v.get("width") != exp_w or v.get("height") != exp_h:
        problems.append(f"해상도 {v.get('width')}x{v.get('height')} (예상 {exp_w}x{exp_h})")
    if abs(dur - exp_dur) > tol:
        problems.append(f"길이 {dur:.3f}s (예상 {exp_dur:.3f}s)")
    detail = f"{v.get('codec')} {v.get('width')}x{v.get('height')} {dur:.3f}s {(v.get('bitrate') or 0) / 1e6:.1f} Mbps"
    return (not problems), ("; ".join(problems) + f" -> {detail}") if problems else detail


def expected_output(resolved):
    o = resolved["output"]
    fps = float(o["fps"])
    frames = resolved.get("frames")
    secs = frames / fps if frames else resolved["range"]["seconds"]
    return {"width": o["width"], "height": o["height"], "fps": fps, "seconds": secs,
            "frames": frames, "targetKbps": o.get("targetKbps")}


# ---------------------------------------------------------------- export

def base_params(args):
    p = {}
    if args.preset:
        p["preset"] = args.preset
    if args.range:
        p["range"] = args.range
    if args.start is not None or args.end is not None:
        p["range"] = "custom"
        p["startSeconds"] = args.start or 0.0
        if args.end is not None:
            p["endSeconds"] = args.end
    if args.scale:
        p["scale"] = args.scale
    if args.no_audio:
        p["audio"] = False
    return p


def apply_rate(p, args, height, fps, fmt):
    """해상도별 비트레이트 (프리셋을 쓰면 프리셋 값을 존중, --bitrate/--crf 가 있으면 그것)."""
    if args.crf is not None:
        p.update({"bitrateMode": "crf", "crf": args.crf})
    elif args.bitrate or not args.preset:
        kbps = args.bitrate or pick_bitrate(height, fps, fmt)
        p.update({"bitrateMode": "vbr1Pass", "bitrateKbps": kbps})
        p.setdefault("settings", {})["maxBitrateKbps"] = int(kbps * CONFIG["max_bitrate_ratio"])
    return p


def heavy_items(src):
    """프록시가 도움이 되는 무거운 미디어 (기본: 4K 이상 / HEVC / 디코딩이 실시간 2배보다 느린 것)."""
    min_h, ratio = CONFIG["proxy"]["min_height"], CONFIG["proxy"]["min_decode_ratio"]
    status = cli_json(*src.args(), "exec", "media.status")
    heavy = []
    for m in status:
        if m.get("status") != "online" or m.get("proxy") or not m.get("path"):
            continue
        try:
            v = cli_json("probe", m["path"]).get("video") or {}
        except Exception:
            continue
        if not v:
            continue
        fr = v.get("frame_rate") or {}
        fps = fr.get("num", 30) / max(1, fr.get("den", 1))
        if v.get("height", 0) >= min_h or "HEVC" in (v.get("codec") or "") or bench_decode_fps(m["path"]) < fps * ratio:
            heavy.append(m["item"])
    return heavy


def decode_fps_from(text):
    """bench-decode 출력 '... → 97.9 fps ...' 에서 fps."""
    try:
        return float(text.split("→")[1].split("fps")[0])
    except (IndexError, ValueError):
        return 0.0


def bench_decode_fps(path, frames=120):
    code, out, _ = cli("bench-decode", str(path), "--frames", str(frames), timeout=300)
    return decode_fps_from(out) if code == 0 else 0.0


def make_proxies(src, preset):
    if not src.project:
        print("[알림] --demo 는 합성 영상이라 프록시를 건너뛰어요.")
        return
    items = heavy_items(src)
    if not items:
        print("[프록시] 무거운 미디어가 없어서 건너뛰어요.")
        return
    print(f"[프록시] {len(items)}개 클립 -> {preset} 만드는 중...")
    run([("media.createProxies", {"items": items, "preset": preset, "attach": True, "wait": True})],
        *src.args(), "--save", timeout=3600)
    print("[프록시] 완료 (편집/재생용. 내보내기는 원본 해상도로 렌더링해요)")


def cmd_export(args):
    src = Source(args.project, args.demo, data_dir=args.data_dir)
    out = Path(args.out).resolve()
    fmt = args.format or ("hevc" if out.suffix.lower() == ".hevc" else "h264")
    profile = dict(PROFILES["gpu-hevc" if fmt == "hevc" else "gpu-h264"])
    safe = dict(PROFILES["cpu"], format=fmt)
    if args.cpu_render:
        profile = dict(PROFILES["hw-encode"], format=fmt)
    if args.no_gpu:
        profile = safe

    if args.proxies:
        make_proxies(src, args.proxy_preset or CONFIG["proxy"]["preset"])

    base = base_params(args)
    if not args.preset:
        base["format"] = fmt
    resolved = src.resolve(dict(base, path=str(out)))
    expected = expected_output(resolved)
    base = apply_rate(base, args, expected["height"], expected["fps"], fmt)
    seq_secs = expected["seconds"]
    timeout = args.timeout or max(300.0, seq_secs * 20)
    print(f"[내보내기] {src.label} -> {out.name}")
    print(f"  출력 {expected['width']}x{expected['height']} @ {expected['fps']:.3f} fps, "
          f"{expected['frames']} 프레임 ({seq_secs:.1f}s), "
          f"{'CRF ' + str(base['crf']) if 'crf' in base else str(base.get('bitrateKbps', '프리셋')) + ' kbps'}")
    if args.crf is not None and profile["hwenc"] == "auto":
        print("  [알림] HW 인코더는 CRF 를 거절해요 -> 이 설정은 소프트웨어 인코딩으로 진행돼요.")

    attempts = [("가속", profile)] + ([] if args.no_retry or profile is safe else [("안전 모드(CPU)", safe)])
    for i, (name, prof) in enumerate(attempts):
        print(f"[{i + 1}/{len(attempts)}] {name}: renderer={prof['renderer']} gpuRendering={prof['gpu']} "
              f"hardwareEncoding={prof['hwenc']} hwDecode={prof['hwdec']}")
        r = export_once(src, out, prof, base, timeout, args.stall, max_quality=args.max_quality)
        if r["status"] != "ok":
            print(f"  [실패] {r['status']}")
            continue
        ok, detail = verify(out, expected)
        hw = r.get("hw_encode") or {}
        print(f"  {r['wall_s']:.1f}s (실시간 {seq_secs / r['wall_s']:.2f}x) | CPU 평균 {fmt_s(r.get('cpu_avg'))}% "
              f"최대 {fmt_s(r.get('cpu_peak'))}% | GPU 평균 {fmt_s(r.get('gpu_avg'))}% | "
              f"HW 인코딩 세션 {hw.get('sessions', 0)} (거절 {hw.get('declined', 0)})")
        if prof["hwenc"] == "auto" and hw.get("declined") and not hw.get("sessions"):
            print("  [알림] HW 인코딩이 거절돼 소프트웨어로 인코딩했어요 (형식/CRF/해상도 확인).")
        if r.get("offline"):
            print(f"  [경고] 오프라인 미디어: {r['offline']}")
        if ok:
            print(f"[ok] 검증 통과: {detail}\n     {out}")
            if args.json:
                Path(args.json).write_text(json.dumps(dict(r, verified=detail), ensure_ascii=False, indent=2), "utf-8")
            return 0
        print(f"  [검증 실패] {detail}")
    print("[오류] 내보내기에 실패했어요.")
    return 3


# ---------------------------------------------------------------- bench

def cmd_bench(args):
    src = Source(args.project, args.demo, args.media, data_dir=args.data_dir)
    names = [c.strip() for c in (args.configs or CONFIG["bench"]["configs"]).split(",") if c.strip()]
    unknown = [n for n in names if n not in PROFILES]
    if unknown:
        raise SystemExit(f"[오류] 모르는 설정: {unknown} (가능: {', '.join(PROFILES)})")
    out_dir = Path(args.out or CONFIG["bench"]["out"]).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    base = base_params(args)
    resolved = src.resolve(dict(base, format="h264", path=str(out_dir / "x.mp4")))
    expected = expected_output(resolved)
    secs = expected["seconds"]
    timeout = args.timeout or max(600.0, secs * 30)
    print(f"[벤치] {src.label}: {expected['width']}x{expected['height']} @ {expected['fps']:.3f} fps, "
          f"{expected['frames']} 프레임 ({secs:.1f}s), 설정 {len(names)}개 x {args.repeat}회")

    ref = make_reference(src, base, out_dir, timeout, args.stall) if args.ssim else None
    cores = logical_cores()
    rows = []
    for name in names:
        prof = PROFILES[name]
        p = apply_rate(dict(base, format=prof["format"]), args, expected["height"], expected["fps"], prof["format"])
        for k in range(args.repeat):
            base_gpu = gpu_baseline()
            print(f"- {name} ({LABELS[name]}) #{k + 1}  [대기 GPU {fmt_s(base_gpu)}%]")
            out = out_dir / f"bench_{name}_{k + 1}.mp4"
            r = export_once(src, out, prof, p, timeout, args.stall, progress=not args.quiet)
            ok, detail = verify(out, expected) if r["status"] == "ok" else (False, r["status"])
            r.update({"config": name, "label": LABELS[name], "run": k + 1, "profile": prof,
                      "verified": ok, "verify": detail, "gpu_idle_before": base_gpu,
                      "realtime_x": secs / r["wall_s"] if r["wall_s"] else None,
                      "cpu_core_s": (r["cpu_avg"] or 0) / 100 * cores * r["wall_s"] if r.get("cpu_avg") else None,
                      "mbps": r["bytes"] * 8 / 1e6 / secs if r.get("bytes") else None})
            if ref and ok:
                r.update(quality(out, ref))
            rows.append(r)
            q = f" | SSIM {r['ssim']:.4f} PSNR {r['psnr']:.2f}dB" if r.get("ssim") else ""
            print(f"  {r['wall_s']:.1f}s | 실시간 {r['realtime_x']:.2f}x | CPU {fmt_s(r.get('cpu_avg'))}/"
                  f"{fmt_s(r.get('cpu_peak'))}% | GPU {fmt_s(r.get('gpu_avg'))}/{fmt_s(r.get('gpu_peak'))}%{q} | "
                  f"{'검증 ok' if ok else '검증 실패: ' + detail}")
            if not args.keep:
                out.unlink(missing_ok=True)
    if ref and not args.keep:
        ref.unlink(missing_ok=True)

    report = {"created": datetime.datetime.now().isoformat(timespec="seconds"),
              "machine": machine_info(), "filmcraft": filmcraft_version(), "source": src.label,
              "sequence": expected, "configs": rows, "summary": summarize(rows)}
    (out_dir / "bench.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    print_table(report["summary"])
    chart(report, out_dir / "bench.png")
    print(f"[ok] {out_dir / 'bench.json'}\n[ok] {out_dir / 'bench.png'}")
    if args.gif:
        timeline_gif(report, out_dir / "bench_cpu.gif")
        print(f"[ok] {out_dir / 'bench_cpu.gif'}")
    return 0 if all(r["verified"] for r in rows) else 3


def logical_cores():
    try:
        import psutil
        return psutil.cpu_count() or os.cpu_count() or 1
    except ImportError:
        return os.cpu_count() or 1


def make_reference(src, base, out_dir, timeout, stall):
    """화질 비교 기준: ProRes 422 HQ (CPU 경로) 로 한 번 내보내기."""
    if not shutil.which("ffmpeg"):
        print("[알림] ffmpeg 가 없어 SSIM/PSNR 측정을 건너뛰어요.")
        return None
    ref = out_dir / "reference.mov"
    print("- 기준 영상 (ProRes 422 HQ) 만드는 중...")
    r = export_once(src, ref, dict(PROFILES["cpu"], format="prores"),
                    dict(base, format="prores", proresProfile="hq"), timeout, stall, progress=False)
    if r["status"] != "ok":
        print(f"  [알림] 기준 영상 실패 ({r['status']}) -> 화질 측정 생략")
        return None
    return ref


def quality(out, ref):
    """ffmpeg ssim/psnr (기준 = ProRes HQ)."""
    graph = "[0:v]split[a0][a1];[1:v]split[b0][b1];[a0][b0]ssim;[a1][b1]psnr"
    p = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(out), "-i", str(ref),
                        "-lavfi", graph, "-f", "null", "-"], capture_output=True, text=True, errors="replace")
    res = {}
    for line in p.stderr.splitlines():
        if "SSIM" in line and "All:" in line:
            res["ssim"] = float(line.split("All:")[1].split()[0])
        if "PSNR" in line and "average:" in line:
            v = line.split("average:")[1].split()[0]
            res["psnr"] = float(v) if v != "inf" else 99.0
    return res


def summarize(rows):
    """설정별 평균 (반복 실행 합치기)."""
    out = []
    for name in dict.fromkeys(r["config"] for r in rows):
        rs = [r for r in rows if r["config"] == name and r["status"] == "ok"]
        if not rs:
            out.append({"config": name, "label": LABELS[name], "ok": False})
            continue

        def mean(k):
            xs = [r.get(k) for r in rs if r.get(k) is not None]
            return sum(xs) / len(xs) if xs else None
        hw = rs[-1].get("hw_encode") or {}
        out.append({"config": name, "label": LABELS[name], "ok": all(r["verified"] for r in rs),
                    "seconds": mean("wall_s"), "realtime_x": mean("realtime_x"),
                    "cpu_avg": mean("cpu_avg"), "cpu_peak": mean("cpu_peak"),
                    "gpu_avg": mean("gpu_avg"), "gpu_peak": mean("gpu_peak"), "enc_avg": mean("enc_avg"),
                    "proc_3d_avg": mean("proc_3d_avg"), "proc_3d_peak": mean("proc_3d_peak"),
                    "proc_enc_avg": mean("proc_enc_avg"), "proc_dec_avg": mean("proc_dec_avg"),
                    "gpu_idle_before": mean("gpu_idle_before"), "bytes": mean("bytes"), "mbps": mean("mbps"),
                    "cpu_core_s": mean("cpu_core_s"), "ssim": mean("ssim"), "psnr": mean("psnr"),
                    "hw_encode_sessions": hw.get("sessions"),
                    "hw_encode_declined": hw.get("declined")})
    return out


def print_table(summary):
    print("\n| 설정 | 시간(s) | 실시간(x) | CPU 평균/최대(%) | CPU 코어·초 | GPU 장치 평균/최대(%) "
          "| FilmCraft 3D(%) | FilmCraft 인코더(%) | Mbps | SSIM | HW 인코딩 |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|")
    for s in summary:
        if not s.get("seconds"):
            print(f"| {s['config']} | 실패 | | | | | | | | | |")
            continue
        ssim = f"{s['ssim']:.4f}" if s.get("ssim") else "-"
        print(f"| {s['config']} | {s['seconds']:.1f} | {s['realtime_x']:.2f} | {fmt_s(s['cpu_avg'])} / "
              f"{fmt_s(s['cpu_peak'])} | {fmt_s(s.get('cpu_core_s'))} | {fmt_s(s['gpu_avg'])} / {fmt_s(s['gpu_peak'])} | "
              f"{fmt_s(s.get('proc_3d_avg'))} | {fmt_s(s.get('proc_enc_avg'))} | {fmt_s(s.get('mbps'))} | {ssim} | "
              f"{'예' if s.get('hw_encode_sessions') else '아니오'} |")


# 차트 색 (밝은 배경, 한 색 = 한 지표)
C_SURF, C_TEXT, C_MUTED, C_GRID = "#fcfcfb", "#0b0b0b", "#52514e", "#e4e3df"
C_BLUE, C_ORANGE, C_AQUA, C_VIOLET = "#2a78d6", "#eb6834", "#1baf7a", "#6250d6"


def _mpl():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    for f in ["Malgun Gothic", "AppleGothic", "NanumGothic", "Noto Sans CJK KR"]:
        if any(f == x.name for x in font_manager.fontManager.ttflist):
            plt.rcParams["font.family"] = f
            break
    plt.rcParams["axes.unicode_minus"] = False
    return plt


def _style(ax, plt):
    ax.set_facecolor(C_SURF)
    for s in ["top", "right", "left"]:
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color(C_GRID)
    ax.tick_params(colors=C_MUTED, length=0)
    ax.grid(axis="x", color=C_GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def chart(report, path):
    """설정별 내보내기 시간 + CPU 평균/최대 (두 패널, 축 하나씩)."""
    try:
        plt = _mpl()
    except ImportError:
        print("[알림] matplotlib 이 없어 차트를 건너뛰어요 (pip install matplotlib).")
        return
    rows = [s for s in report["summary"] if s.get("seconds")]
    labels = [s["label"] for s in rows][::-1]
    has_gpu = any(s.get("proc_3d_avg") is not None for s in rows)
    fig, axes = plt.subplots(1, 3 if has_gpu else 2, figsize=(15 if has_gpu else 11, 0.6 * len(rows) + 2.2),
                             facecolor=C_SURF)
    a1, a2 = axes[0], axes[1]
    y = range(len(rows))
    secs = [s["seconds"] for s in rows][::-1]
    a1.barh(y, secs, color=C_BLUE, height=0.55)
    for i, (v, s) in enumerate(zip(secs, rows[::-1])):
        a1.text(v, i, f"  {v:.1f}s  ({s['realtime_x']:.2f}x)", va="center", color=C_TEXT, fontsize=9)
    a1.set_yticks(list(y), labels, color=C_TEXT)
    a1.set_xlim(0, max(secs) * 1.35)
    a1.set_title("내보내기 시간 (초, 짧을수록 좋음)", loc="left", color=C_TEXT, fontsize=11)
    _style(a1, plt)
    h = 0.36
    avg = [s["cpu_avg"] or 0 for s in rows][::-1]
    peak = [s["cpu_peak"] or 0 for s in rows][::-1]
    a2.barh([i + h / 2 for i in y], avg, height=h - 0.04, color=C_BLUE, label="평균")
    a2.barh([i - h / 2 for i in y], peak, height=h - 0.04, color=C_ORANGE, label="최대")
    for i in y:
        a2.text(avg[i], i + h / 2, f" {avg[i]:.0f}%", va="center", color=C_TEXT, fontsize=8)
        a2.text(peak[i], i - h / 2, f" {peak[i]:.0f}%", va="center", color=C_TEXT, fontsize=8)
    a2.set_yticks(list(y), [""] * len(rows))
    a2.set_xlim(0, 110)
    a2.set_title("FilmCraft CPU 사용률 (전체 코어 대비 %)", loc="left", color=C_TEXT, fontsize=11)
    a2.legend(frameon=False, loc="lower right", labelcolor=C_TEXT)
    _style(a2, plt)
    if has_gpu:
        a3 = axes[2]
        g3d = [s.get("proc_3d_avg") or 0 for s in rows][::-1]
        genc = [s.get("proc_enc_avg") or 0 for s in rows][::-1]
        a3.barh([i + h / 2 for i in y], g3d, height=h - 0.04, color=C_AQUA, label="3D (렌더)")
        a3.barh([i - h / 2 for i in y], genc, height=h - 0.04, color=C_VIOLET, label="비디오 인코더")
        for i in y:
            a3.text(g3d[i], i + h / 2, f" {g3d[i]:.0f}%", va="center", color=C_TEXT, fontsize=8)
            a3.text(genc[i], i - h / 2, f" {genc[i]:.0f}%", va="center", color=C_TEXT, fontsize=8)
        a3.set_yticks(list(y), [""] * len(rows))
        a3.set_xlim(0, max(10, max(g3d + genc) * 1.3))
        a3.set_title("FilmCraft 프로세스 GPU 엔진 평균 %", loc="left", color=C_TEXT, fontsize=11)
        a3.legend(frameon=False, loc="lower right", labelcolor=C_TEXT)
        _style(a3, plt)
    m = report["machine"]
    seq = report["sequence"]
    fig.suptitle(f"{report['source']} · {seq['width']}x{seq['height']} {seq['seconds']:.1f}s · "
                 f"{m.get('cpu', '')} · {', '.join(m.get('gpus', []))}", x=0.01, ha="left",
                 color=C_MUTED, fontsize=9)
    fig.tight_layout(rect=(0, 0, 1, 0.94))
    fig.savefig(path, dpi=150, facecolor=C_SURF)
    plt.close(fig)


def timeline_gif(report, path, a="cpu", b=None, frames=40):
    """두 설정의 CPU% 시간 흐름을 애니메이션으로 (기본: cpu vs 가장 빠른 설정)."""
    plt = _mpl()
    from PIL import Image
    runs = {r["config"]: r for r in report["configs"] if r["status"] == "ok" and r["run"] == 1}
    if a not in runs:
        return
    b = b or min((r for r in runs.values() if r["config"] != a), key=lambda r: r["wall_s"])["config"]
    ra, rb = runs[a], runs[b]
    tmax = max(ra["wall_s"], rb["wall_s"])
    imgs = []
    for k in range(1, frames + 1):
        t = tmax * k / frames
        fig, ax = plt.subplots(figsize=(7, 3.2), facecolor=C_SURF)
        for r, c in [(ra, C_ORANGE), (rb, C_BLUE)]:
            pts = [(x, y) for x, y in r["timeline"]["cpu"] if x <= t]
            if pts:
                ax.plot([p[0] for p in pts], [p[1] for p in pts], color=c, linewidth=2,
                        label=f"{r['label']} ({r['wall_s']:.1f}s)")
            if t >= r["wall_s"]:
                ax.axvline(r["wall_s"], color=c, linewidth=1, linestyle=":")
        ax.set_xlim(0, tmax * 1.02)
        ax.set_ylim(0, 105)
        ax.set_xlabel("경과 시간 (초)", color=C_MUTED)
        ax.set_ylabel("CPU %", color=C_MUTED)
        ax.set_title(f"FilmCraft 내보내기 CPU 사용률  t={t:4.1f}s", loc="left", color=C_TEXT, fontsize=11)
        ax.legend(frameon=False, loc="upper right", labelcolor=C_TEXT)
        _style(ax, plt)
        ax.grid(axis="y", color=C_GRID, linewidth=0.8)
        fig.tight_layout()
        fig.canvas.draw()
        imgs.append(Image.frombuffer("RGBA", fig.canvas.get_width_height(), fig.canvas.buffer_rgba()).convert("RGB"))
        plt.close(fig)
    imgs = [im.quantize(colors=64) for im in imgs]
    imgs[0].save(path, save_all=True, append_images=imgs[1:] + [imgs[-1]] * 15, duration=90, loop=0)


# ---------------------------------------------------------------- doctor

def run_quiet(cmd, timeout=20):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, errors="replace")
        return p.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def gpu_info():
    gpus = []
    if shutil.which("nvidia-smi"):
        out = run_quiet(["nvidia-smi", "--query-gpu=name,driver_version,memory.total,pstate,power.limit",
                         "--format=csv,noheader"])
        for line in out.splitlines():
            n, d, mem, ps, pl = [x.strip() for x in line.split(",")] + [""] * (5 - len(line.split(",")))
            gpus.append({"name": n, "driver": d, "memory": mem, "pstate": ps, "power_limit": pl, "source": "nvidia-smi"})
    if platform.system() == "Windows":
        out = run_quiet(["powershell", "-NoProfile", "-Command",
                         "Get-CimInstance Win32_VideoController | Select-Object Name,DriverVersion,AdapterRAM "
                         "| ConvertTo-Json -Compress"])
        try:
            data = json.loads(out) if out else []
            for v in data if isinstance(data, list) else [data]:
                if not any(g["name"] == v["Name"] for g in gpus):
                    gpus.append({"name": v["Name"], "driver": v.get("DriverVersion"), "source": "Win32_VideoController"})
                else:
                    next(g for g in gpus if g["name"] == v["Name"])["wddm_driver"] = v.get("DriverVersion")
        except ValueError:
            pass
    elif platform.system() == "Darwin":
        out = run_quiet(["system_profiler", "SPDisplaysDataType"])
        gpus += [{"name": l.split(":", 1)[1].strip(), "source": "system_profiler"}
                 for l in out.splitlines() if "Chipset Model" in l]
    elif shutil.which("lspci"):
        gpus += [{"name": l.split(": ", 1)[-1], "source": "lspci"}
                 for l in run_quiet(["lspci"]).splitlines() if "VGA" in l or "3D" in l]
    return gpus


def machine_info():
    cpu = platform.processor()
    if platform.system() == "Windows":
        cpu = run_quiet(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor).Name"]) or cpu
    try:
        import psutil
        cores = f"{psutil.cpu_count(logical=False)}C/{psutil.cpu_count()}T"
    except ImportError:
        cores = str(os.cpu_count())
    return {"os": f"{platform.system()} {platform.release()} ({platform.version()})", "cpu": cpu.strip(),
            "cores": cores, "ram_gb": round(ram_gb(), 1), "gpus": [g["name"] for g in gpu_info()]}


def filmcraft_version():
    try:
        return cli("--version", timeout=30)[1].strip()
    except Exception:
        return None


def prefs_schema():
    """성능 관련 환경설정 키: 현재 값(헤드리스 기본값) + 실제로 연결돼 있는지(wired)."""
    d = cli_json("exec", "prefs.schema")
    keys = {}
    for c in d["categories"]:
        for f in c["fields"]:
            if f["key"] in PERF_KEYS:
                keys[f["key"]] = {"value": f["value"], "wired": f.get("wired"), "label": f["label"]}
    return keys


PERF_KEYS = ["media.hardwareDecoding", "playback.hardwareDecoding", "playback.draftDecode",
             "media.proresHardwareEncoding", "media.enableProxies", "memory.frameCacheMb",
             "memory.ramReservedGb", "mediaCache.maxSizeGb", "mediaCache.management"]


def probe_gpu_path(seconds=3.0):
    """데모 프로젝트를 몇 초만 GPU+HW 로 내보내 실제로 HW 인코딩/GPU 가 쓰이는지 확인."""
    src = Source(demo=True)
    out = Path(tempfile.mkdtemp(prefix="fcgpu-probe-")) / "probe.mp4"
    r = export_once(src, out, PROFILES["gpu-h264"], {"range": "custom", "startSeconds": 0.0,
                                                     "endSeconds": seconds, "format": "h264"},
                    timeout=180, stall=60, progress=False)
    shutil.rmtree(out.parent, ignore_errors=True)
    return r


def cmd_doctor(args):
    print("== 시스템")
    m = machine_info()
    print(f"  OS   {m['os']}\n  CPU  {m['cpu']} ({m['cores']}), RAM {m['ram_gb']} GB")
    gpus = gpu_info()
    for g in gpus:
        extra = ", ".join(f"{k}={g[k]}" for k in ("driver", "memory", "pstate", "power_limit") if g.get(k))
        print(f"  GPU  {g['name']}  ({extra}) [{g['source']}]")
    try:
        import psutil
        bat = psutil.sensors_battery()
    except (ImportError, AttributeError):
        bat = None
    print("\n== FilmCraft")
    print(f"  CLI  {cli_path()}\n  버전 {filmcraft_version()}")
    formats = {f["id"]: f for f in cli_json("exec", "export.formats")}
    print("  형식 " + ", ".join(f"{k}{'' if formats[k]['available'] else '(불가)'}" for k in ("h264", "hevc", "av1", "prores")
                              if k in formats))
    stats = cli_json("exec", "perf.stats")
    hwd = stats["decode"]["hardware"]
    print(f"  디코딩 백엔드 {hwd['backend']} (HW {'켜짐' if hwd['enabled'] else '꺼짐'}), "
          f"H.264 스레드 {stats['decode']['h264Threads']}, 디코드 캐시 {stats['decode']['cacheBudgetMB']:.0f} MB")
    print("\n== 성능 관련 환경설정 (헤드리스 기본값 / GUI 저장값)")
    schema = prefs_schema()
    saved = flatten(load_prefs_file(prefs_file(args.data_dir)) or {})
    for k, v in schema.items():
        cur = saved.get(k, v["value"])
        print(f"  {k:30} {json.dumps(cur):>8}  {'' if v['wired'] else '(이 버전에서 효과 없음)'}")
    print(f"  GUI 환경설정 파일: {prefs_file(args.data_dir)} {'(있음)' if saved else '(아직 없음 = 기본값)'}")

    probe = None
    if not args.no_probe:
        print("\n== GPU 경로 확인 (데모 3초 GPU+HW 내보내기)")
        probe = probe_gpu_path()
        hw = probe.get("hw_encode") or {}
        print(f"  상태 {probe['status']}, {probe['wall_s']:.1f}s, HW 인코딩 세션 {hw.get('sessions', 0)} "
              f"(거절 {hw.get('declined', 0)}), CPU 평균 {fmt_s(probe.get('cpu_avg'))}%")
        active = {k: v for k, v in probe.get("engines", {}).items() if v["peak"] > 0.5}
        for k, v in active.items():
            print(f"  GPU 엔진 {k:32} 평균 {v['avg']:5.1f}% 최대 {v['peak']:5.1f}%")
        luids = sorted({k.split("/")[0] for k in active})
        if luids:
            enc = any("videoencode" in k for k in active)
            print(f"  -> 실제로 쓴 GPU 어댑터: {', '.join(luids)}"
                  f"{' (videoencode 가 있는 쪽 = HW 인코더 GPU)' if enc else ''}")

    bench = []
    for media in args.media or []:
        print(f"\n== 디코딩 벤치: {media}")
        try:
            v = cli_json("probe", media).get("video") or {}
            print(f"  {v.get('codec')} {v.get('width')}x{v.get('height')} {v.get('pixel_format')}")
        except Exception as e:
            v = {}
            print(f"  probe 실패: {e}")
        code, out, err = cli("bench-decode", media, "--frames", str(args.frames), timeout=600)
        print("  " + (out.strip() or err.strip()).replace("\n", "\n  "))
        fps = decode_fps_from(out) if code == 0 else 0.0
        fr = v.get("frame_rate") or {}
        bench.append((media, fps, fr.get("num", 30) / max(1, fr.get("den", 1)), v))

    print("\n== 권장 사항")
    recs = recommendations(gpus, formats, stats, schema, saved, probe, bench, bat)
    for i, r in enumerate(recs, 1):
        print(f"  {i}. {r}")
    return 0


def recommendations(gpus, formats, stats, schema, saved, probe, bench, bat):
    recs = []
    if len(gpus) > 1 and platform.system() == "Windows":
        recs.append("GPU 가 여러 개예요: Windows 설정 > 디스플레이 > 그래픽에서 filmcraft.exe / filmcraft-cli.exe 를 "
                    "'고성능'으로 지정하면 외장 GPU 를 확실히 써요 (이 도구는 시스템 설정을 바꾸지 않아요).")
    if probe:
        hw = probe.get("hw_encode") or {}
        if hw.get("sessions"):
            recs.append("HW 인코딩 정상: `fcgpu.py export` 는 gpuRendering=auto + hardwareEncoding=auto 로 내보내요 "
                        "(FilmCraft 기본 ExportSettings 는 gpuRendering=off).")
        else:
            recs.append("HW 인코딩이 동작하지 않았어요: GPU 드라이버를 업데이트하거나 `export --no-gpu` 를 쓰세요.")
    recs.append("CRF 는 HW 인코더가 거절해 소프트웨어로 떨어져요. 빠른 내보내기는 VBR 비트레이트로 "
                "(1080p H.264 16 Mbps / HEVC 10 Mbps, 4K 45 / 28 Mbps).")
    if formats.get("hevc", {}).get("available") and (not probe or (probe.get("hw_encode") or {}).get("sessions")):
        recs.append("HEVC 는 같은 화질에 더 작은 파일: `export --format hevc` (HW HEVC 인코더).")
    if not formats.get("av1", {}).get("available"):
        recs.append("이 FilmCraft 빌드는 AV1 내보내기를 지원하지 않아요.")
    fc = saved.get("memory.frameCacheMb", schema.get("memory.frameCacheMb", {}).get("value"))
    if fc and fc < recommended_frame_cache():
        recs.append(f"GUI 프레임 캐시 {fc} MB -> {recommended_frame_cache()} MB 권장 (RAM {ram_gb():.0f} GB): "
                    f"`fcgpu.py tune` 으로 확인 후 `--apply`.")
    if not saved.get("media.enableProxies", False):
        recs.append("무거운 4K/HEVC 소스는 프록시로 편집하세요: `export --proxies` 또는 tune 으로 media.enableProxies 켜기.")
    for media, fps, src_fps, v in bench:
        if fps and fps < src_fps * 2:
            recs.append(f"{Path(media).name}: 디코딩 {fps:.0f} fps (원본 {src_fps:.2f} fps 의 2배 미만) -> 프록시 권장.")
        elif fps:
            recs.append(f"{Path(media).name}: 디코딩 {fps:.0f} fps 로 충분히 빨라요 (프록시 불필요).")
    unwired = [k for k, v in schema.items() if not v["wired"]]
    if unwired:
        recs.append(f"이 버전에서 연결 안 된(효과 없는) 설정: {', '.join(unwired)}")
    if bat is not None and not bat.power_plugged:
        recs.append("배터리로 동작 중이에요: 노트북 GPU 는 전원 연결 시 훨씬 빨라요.")
    base = gpu_baseline()
    if base is not None and base > 30:
        recs.append(f"지금 다른 앱이 GPU 를 {base:.0f}% 쓰고 있어요: 벤치/내보내기 전에 닫으면 더 정확하고 빨라요.")
    return recs


# ---------------------------------------------------------------- tune / restore

def default_data_dir():
    """GUI 데이터 폴더: FILMCRAFT_DATA_DIR > 설치 폴더의 portable.txt -> data/ > OS 기본 위치."""
    env = os.environ.get("FILMCRAFT_DATA_DIR")
    if env:
        return Path(env)
    if CONFIG.get("data_dir"):
        return Path(os.path.expandvars(os.path.expanduser(CONFIG["data_dir"])))
    exe = CLI or find_cli()
    if exe and (Path(exe).parent / "portable.txt").exists():
        return Path(exe).parent / "data"
    system = platform.system()
    if system == "Windows":
        return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "FilmCraft"
    if system == "Darwin":
        return Path.home() / "Library" / "Application Support" / "FilmCraft"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "FilmCraft"


def prefs_file(data_dir=None):
    return Path(data_dir or default_data_dir()) / "preferences.json"


def load_prefs_file(path):
    try:
        return json.loads(Path(path).read_text("utf-8"))
    except (OSError, ValueError):
        return None


def flatten(d, prefix=""):
    out = {}
    for k, v in d.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict) and v and key.count(".") == 0:
            out.update(flatten(v, key + "."))
        else:
            out[key] = v
    return out


def set_dotted(d, key, value):
    cat, name = key.split(".", 1)
    d.setdefault(cat, {})[name] = value


def recommended_frame_cache():
    """프레임 캐시: RAM 의 1/8, 768 MB ~ 16 GB, 256 MB 단위."""
    mb = int(ram_gb() * 1024 / 8) // 256 * 256
    return max(768, min(16384, mb))


def recommended_prefs():
    ram = ram_gb()
    rec = {
        "playback.hardwareDecoding": "auto",
        "media.hardwareDecoding": True,
        "media.proresHardwareEncoding": True,
        "playback.draftDecode": False,          # 화질 우선 (느린 PC 에서만 true)
        "media.enableProxies": True,            # 프록시가 붙은 클립은 프록시로 재생
        "memory.frameCacheMb": recommended_frame_cache(),
        "memory.ramReservedGb": max(4, min(16, round(ram * 0.2))),
    }
    rec.update(CONFIG["prefs"])          # 설정 파일의 "prefs" 가 우선
    return rec


def gui_running():
    try:
        import psutil
        names = {n.lower() for n in CONFIG["gui_process_names"]}
        return any((p.info["name"] or "").lower() in names
                   for p in psutil.process_iter(["name"]))
    except ImportError:
        return False


def cmd_tune(args):
    path = prefs_file(args.data_dir)
    current = load_prefs_file(path)
    schema = prefs_schema()
    flat = flatten(current or {})
    rec = recommended_prefs()
    print(f"[tune] 환경설정 파일: {path} {'(있음)' if current else '(없음 -> FilmCraft 기본값과 비교)'}")
    print(f"       RAM {ram_gb():.1f} GB 기준\n")
    print(f"  {'키':30} {'현재':>10}    {'권장':>10}")
    changes = {}
    for k, v in rec.items():
        cur = flat.get(k, schema.get(k, {}).get("value"))
        mark = "  " if cur == v else "->"
        note = "" if schema.get(k, {}).get("wired", True) else "  (이 버전에서 효과 없음)"
        print(f"  {k:30} {json.dumps(cur):>10} {mark} {json.dumps(v):>10}{note}")
        if cur != v:
            changes[k] = v
    print("\n  프로젝트/내보내기 (export 명령이 매번 적용): renderer=gpu, gpuRendering=auto, "
          "hardwareEncoding=auto, VBR 비트레이트")
    print("  참고: 헤드리스 filmcraft-cli 는 preferences.json 을 읽지 않아요. fcgpu export/bench 는 같은 값을 "
          "실행마다 prefs.set 으로 적용해요.")
    if not changes:
        print("\n[ok] 이미 권장값이에요.")
        return 0
    if not args.apply:
        print(f"\n[미리보기] 바뀔 항목 {len(changes)}개. 적용하려면 --apply (백업을 먼저 저장해요).")
        return 0
    if gui_running() and not args.force:
        raise SystemExit("[오류] FilmCraft 가 실행 중이에요. 종료할 때 설정을 덮어쓸 수 있으니 닫고 다시 하세요 (--force 로 무시).")
    backup = save_backup(path, current)
    print(f"\n[백업] {backup}")
    new = full_prefs(current, changes)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.fcgpu-tmp")
    tmp.write_text(json.dumps(new, ensure_ascii=False, indent=2), "utf-8")
    os.replace(tmp, path)
    print(f"[ok] {len(changes)}개 적용 -> {path}\n     되돌리기: python fcgpu.py restore" +
          (f" --data-dir \"{args.data_dir}\"" if args.data_dir else ""))
    return 0


def full_prefs(current, changes):
    """기존 파일이 있으면 그 위에 덮어쓰고, 없으면 FilmCraft 가 만든 전체 기본값 위에 덮어씀."""
    if current is None:
        res = run([("prefs.set", {"values": changes})], "--data-dir", isolated_data_dir())
        return res[0]
    new = json.loads(json.dumps(current))
    for k, v in changes.items():
        set_dotted(new, k, v)
    return new


def backup_dir(path):
    return Path(path).parent / "fcgpu-backups"


def save_backup(path, current):
    d = backup_dir(path)
    d.mkdir(parents=True, exist_ok=True)
    b = d / f"preferences-{datetime.datetime.now():%Y%m%d-%H%M%S}.json"
    b.write_text(json.dumps({"path": str(path), "existed": current is not None, "content": current,
                             "created": datetime.datetime.now().isoformat(timespec="seconds")},
                            ensure_ascii=False, indent=2), "utf-8")
    return b


def cmd_restore(args):
    path = prefs_file(args.data_dir)
    backups = sorted(backup_dir(path).glob("preferences-*.json"))
    if args.list or not backups:
        print("\n".join(str(b) for b in backups) or f"[알림] 백업이 없어요 ({backup_dir(path)})")
        return 0 if backups or args.list else 1
    b = Path(args.backup) if args.backup else backups[-1]
    data = json.loads(b.read_text("utf-8"))
    if gui_running() and not args.force:
        raise SystemExit("[오류] FilmCraft 가 실행 중이에요. 닫고 다시 하세요 (--force 로 무시).")
    if data["existed"]:
        path.write_text(json.dumps(data["content"], ensure_ascii=False, indent=2), "utf-8")
        print(f"[ok] 복원: {b.name} -> {path}")
    else:
        path.unlink(missing_ok=True)
        print(f"[ok] 원래 파일이 없었어요 -> tune 이 만든 {path} 를 지웠어요 (기본값으로 돌아감)")
    return 0


# ---------------------------------------------------------------- main

def main():
    global CLI
    utf8_stdout()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", help="설정 파일 (JSON). 기본: FCGPU_CONFIG, ./fcgpu.json, 사용자 설정 폴더")
    ap.add_argument("--cli", help="filmcraft-cli 경로 (FILMCRAFT_CLI 보다 우선)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("doctor", help="GPU/드라이버/설정 점검 + 권장 사항")
    d.add_argument("--media", nargs="*", help="디코딩 벤치할 미디어 파일")
    d.add_argument("--frames", type=int, default=300, help="디코딩 벤치 프레임 수")
    d.add_argument("--no-probe", action="store_true", help="3초 GPU 내보내기 확인 건너뛰기")
    d.add_argument("--data-dir", help="GUI 데이터 폴더 (기본: FILMCRAFT_DATA_DIR 또는 OS 기본 위치)")

    t = sub.add_parser("tune", help="권장 환경설정 (기본: 미리보기)")
    t.add_argument("--apply", action="store_true", help="백업 후 preferences.json 에 쓰기")
    t.add_argument("--force", action="store_true", help="FilmCraft 실행 중이어도 진행")
    t.add_argument("--data-dir", help="대상 데이터 폴더 (테스트용 임시 폴더 지정 가능)")

    r = sub.add_parser("restore", help="tune --apply 이전 설정으로 되돌리기")
    r.add_argument("--data-dir")
    r.add_argument("--list", action="store_true", help="백업 목록만")
    r.add_argument("--backup", help="특정 백업 파일")
    r.add_argument("--force", action="store_true")

    def add_source(p, media=False):
        g = p.add_mutually_exclusive_group(required=True)
        g.add_argument("--project", help="FilmCraft 프로젝트 (.fcproj)")
        g.add_argument("--demo", action="store_true", help="내장 데모 프로젝트")
        if media:
            g.add_argument("--media", nargs="+", help="미디어 파일 -> 임시 프로젝트/시퀀스로 벤치")
        p.add_argument("--data-dir", help="filmcraft-cli --data-dir (기본: 격리된 임시 폴더. "
                                          "사용자 내보내기 프리셋을 쓰려면 실제 데이터 폴더)")

    def add_range(p):
        p.add_argument("--preset", help="내보내기 프리셋 이름 (export --list-presets)")
        p.add_argument("--range", choices=["entire", "inOut", "workArea"])
        p.add_argument("--start", type=float, help="시작 (초)")
        p.add_argument("--end", type=float, help="끝 (초)")
        p.add_argument("--scale", type=float, help="프레임 크기 배율 (0.5 = 절반)")
        p.add_argument("--no-audio", action="store_true")
        p.add_argument("--bitrate", type=int, help="목표 비트레이트 kbps (기본: 해상도별 자동)")
        p.add_argument("--crf", type=int, help="CRF (HW 인코더가 거절 -> 소프트웨어 인코딩)")
        p.add_argument("--timeout", type=float, help="감시 시간 초과 (초, 기본: 길이 x20, 최소 300)")
        p.add_argument("--stall", type=float, default=120, help="출력/CPU 변화 없을 때 중단까지 (초)")

    e = sub.add_parser("export", help="GPU + HW 인코딩으로 내보내기 (실패 시 안전 모드 재시도, probe 검증)")
    e.add_argument("out")
    add_source(e)
    add_range(e)
    e.add_argument("--format", choices=["h264", "hevc"], help="코덱 (기본 h264)")
    e.add_argument("--max-quality", action="store_true",
                   help="maxRenderQuality 켜기 (스케일링할 때만 의미, 1:1 에서는 측정상 차이 없음)")
    e.add_argument("--cpu-render", action="store_true",
                   help="렌더는 CPU(소프트웨어 렌더러 화질 그대로), 인코딩만 HW (CPU 사용률은 높아짐)")
    e.add_argument("--no-gpu", action="store_true", help="처음부터 CPU 안전 모드")
    e.add_argument("--no-retry", action="store_true", help="실패해도 재시도 안 함")
    e.add_argument("--proxies", action="store_true", help="무거운 미디어에 프록시 먼저 만들기 (--project)")
    e.add_argument("--proxy-preset", help="프록시 프리셋 (기본: 설정 파일 proxy.preset = prores_proxy_half. "
                                          "예: prores_proxy_quarter, prores_lt_half, h264_quarter, h264_half)")
    e.add_argument("--json", help="결과(측정값)를 JSON 으로 저장")

    b = sub.add_parser("bench", help="여러 설정으로 같은 내보내기 -> bench.json + 차트")
    add_source(b, media=True)
    add_range(b)
    b.add_argument("--configs", help="쉼표 구분 설정 이름 (기본: cpu,gpu-render,hw-encode,gpu-h264,gpu-hevc, "
                                     "설정 파일의 profiles 로 추가 가능)")
    b.add_argument("--repeat", type=int, default=1)
    b.add_argument("--out", help="결과 폴더 (기본: out/bench)")
    b.add_argument("--keep", action="store_true", help="벤치 영상 파일 남기기")
    b.add_argument("--gif", action="store_true", help="CPU 사용률 타임라인 GIF 도 만들기")
    b.add_argument("--ssim", action="store_true", help="ProRes HQ 기준 영상 대비 SSIM/PSNR 화질 측정 (ffmpeg 필요)")
    b.add_argument("--quiet", action="store_true", help="진행 표시 끄기")

    args = ap.parse_args()
    load_config(args.config)
    if args.cli:
        CLI = args.cli
    fn = {"doctor": cmd_doctor, "tune": cmd_tune, "restore": cmd_restore,
          "export": cmd_export, "bench": cmd_bench}[args.cmd]
    try:
        sys.exit(fn(args))
    except KeyboardInterrupt:
        sys.exit(130)
    except RuntimeError as e:
        raise SystemExit(f"[오류] {e}")


if __name__ == "__main__":
    main()
