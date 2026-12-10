<p align="center">
  <img src="docs/header.svg" alt="FilmCraft-GPU" width="960">
</p>

# FilmCraft-GPU

[![Discord](https://img.shields.io/badge/Discord-%EC%B0%B8%EC%97%AC%ED%95%98%EA%B8%B0-5865F2?style=for-the-badge&logo=discord&logoColor=white)](https://discord.gg/fQasmAYw9D)

FilmCraft의 헤드리스 `filmcraft-cli`로 내보낼 때 GPU 렌더러와 하드웨어 인코딩을 켜고, 결과 파일을 검증하고, 걸린 시간과 CPU·GPU 사용량을 기록하는 Python CLI입니다.

GPU 가속은 FilmCraft에 원래 있는 기능입니다. 이 도구는 그 기능을 더 빠르게 만들지 않습니다. 대신 스크립트나 일괄 내보내기에서 GPU 설정을 빠짐없이 적용하고, 실패나 소프트웨어 인코딩으로 넘어간 경우를 잡아내고, 어떤 설정이 내 PC에서 가장 나은지 측정합니다.

<sub>English summary is at the [bottom](#english).</sub>

## 특징

- **GPU 설정 자동 적용**: `renderer=gpu`, `gpuRendering=auto`, `hardwareEncoding=auto`와 해상도별 VBR 비트레이트를 한 번에 넣습니다. `filmcraft-cli`는 기본값이 `gpuRendering=off`이고 GUI 환경설정(`preferences.json`)도 읽지 않아서, 그냥 실행하면 CPU로 내보냅니다.
- **실패에 강함**: 시간 초과나 멈춤을 감지하면 CPU 안전 모드로 한 번 더 시도하고, 끝나면 `probe`로 길이와 해상도를 확인합니다. 결과가 맞지 않으면 종료 코드 `3`을 돌려줍니다.
- **측정**: 같은 시퀀스를 여러 설정으로 내보내 시간, 실시간 배수, CPU·GPU 사용률, 비트레이트, SSIM/PSNR을 표와 차트로 남깁니다.
- **안전한 설정 변경**: `tune`은 기본이 미리보기입니다. `--apply`로 적용하면 먼저 백업하고, `restore`로 되돌릴 수 있습니다.
- **설정 파일**: 비트레이트 표, 내보내기 프로필, 프록시 기준, 권장 환경설정을 `fcgpu.json`으로 바꿀 수 있습니다.

![파이프라인](docs/pipeline.svg)

### 언제 쓰나

- 쓸 만한 경우: `filmcraft-cli`로 내보내기를 자동화하거나 여러 프로젝트를 한꺼번에 내보낼 때, 무인 실행에서 실패를 잡아야 할 때, GPU·코덱·비트레이트 설정을 숫자로 비교하고 싶을 때.
- 필요 없는 경우: FilmCraft GUI에서 가끔 직접 내보낸다면, 내보내기 설정에서 GPU 렌더링과 하드웨어 인코딩을 켜는 것으로 충분합니다.

## 요구 사항

| 항목 | 내용 |
|---|---|
| FilmCraft | `filmcraft-cli`가 포함된 버전. 0.12.0에서 확인했습니다. |
| Python | 3.9 이상, `psutil` `matplotlib` `Pillow` (`requirements.txt`) |
| GPU | 하드웨어 인코더가 있는 GPU. NVIDIA NVENC(RTX 5070 Ti Laptop, 드라이버 617.14)에서 측정했습니다. 다른 제조사는 FilmCraft의 `hardwareEncoding=auto` 지원 여부에 따릅니다. |
| OS | Windows 11에서 측정. macOS·Linux는 경로 탐색과 CPU 측정까지 동작하고, 프로세스별 GPU 엔진 측정은 Windows에서만 됩니다. |
| 선택 | `nvidia-smi`(GPU 사용률 기록), `ffmpeg`(`--ssim`, GIF) |

GPU가 없거나 하드웨어 인코더가 거절되면 소프트웨어 인코딩으로 진행하고 그 사실을 출력합니다.

## 설치

```bash
git clone https://github.com/O3O-2022/FilmCraft-GPU.git
cd FilmCraft-GPU
pip install -r requirements.txt
```

`filmcraft-cli`는 아래 순서로 찾습니다.

1. `--cli 경로` 옵션
2. 환경 변수 `FILMCRAFT_CLI`
3. 설정 파일의 `"cli"`
4. 기본 설치 위치: Windows `C:\Program Files\FilmCraft\`, macOS `/Applications/FilmCraft.app/Contents/MacOS/`, Linux `/usr/bin`, `/usr/local/bin`, `/opt/filmcraft`
5. `PATH`

## 빠른 시작

```bash
python scripts/fcgpu.py doctor                            # GPU, 드라이버, FilmCraft 설정 점검
python scripts/fcgpu.py export out.mp4 --project edit.fcproj
python scripts/fcgpu.py export out.mp4 --project edit.fcproj --format hevc
```

설치만 확인하고 싶다면 FilmCraft 내장 데모 프로젝트로 10초만 내보내 보세요.

```bash
python scripts/fcgpu.py export demo.mp4 --demo --start 0 --end 10
```

## 사용 예

```bash
# 4K·HEVC 소스는 프록시를 먼저 만든 뒤 내보내기 (프록시는 편집용, 내보내기는 원본으로 렌더링)
python scripts/fcgpu.py export out.mp4 --project edit.fcproj --format hevc --proxies

# 소프트웨어 렌더러와 같은 픽셀이 필요할 때: 렌더는 CPU, 인코딩만 하드웨어
python scripts/fcgpu.py export out.mp4 --project edit.fcproj --cpu-render

# FilmCraft 내보내기 프리셋 사용 (비트레이트는 프리셋 값)
python scripts/fcgpu.py export out.mp4 --project edit.fcproj --preset "YouTube 1080p"

# 설정별 비교: 2회 반복, 화질(SSIM/PSNR), CPU 타임라인 GIF
python scripts/fcgpu.py bench --project edit.fcproj --repeat 2 --ssim --gif
python scripts/fcgpu.py bench --media clip4k.mp4 --configs cpu,gpu-hevc

# GUI 환경설정: 미리보기 → 적용(백업) → 되돌리기. FilmCraft를 닫고 실행하세요.
python scripts/fcgpu.py tune
python scripts/fcgpu.py tune --apply
python scripts/fcgpu.py restore
```

## 설정

설정 파일은 없어도 됩니다. 쓰려면 `fcgpu.example.json`을 `fcgpu.json`으로 복사하고 필요한 키만 남기세요.
파일은 `--config 경로` → `FCGPU_CONFIG` → `./fcgpu.json` → 사용자 설정 폴더(`%APPDATA%\fcgpu\config.json`, `~/.config/fcgpu/config.json`) 순서로 찾습니다.
`--config`와 `--cli`는 명령 이름 앞에 씁니다: `python scripts/fcgpu.py --config my.json export ...`

```json
{
  "cli": "D:/Apps/FilmCraft/filmcraft-cli.exe",
  "bitrates": [[1080, 20000, 12000], [2160, 60000, 35000]],
  "profiles": {
    "gpu-hevc-sw-decode": { "label": "GPU+HW HEVC (SW 디코딩)", "renderer": "gpu", "gpu": "auto",
                            "hwenc": "auto", "hwdec": false, "format": "hevc" }
  },
  "proxy": { "preset": "h264_half", "min_height": 1440 },
  "prefs": { "memory.frameCacheMb": 8192 },
  "bench": { "configs": "cpu,gpu-hevc,gpu-hevc-sw-decode" }
}
```

| 키 | 기본값 | 설명 |
|---|---|---|
| `cli` | 자동 탐색 | `filmcraft-cli` 경로 |
| `data_dir` | OS 기본 위치 | `tune`/`restore`/`doctor`가 다루는 GUI 데이터 폴더 |
| `bitrates` | 720p 8 / 1080p 16 / 1440p 24 / 4K 45 / 8K 120 Mbps (HEVC 5 / 10 / 15 / 28 / 75) | `[세로 해상도 이하, H.264 kbps, HEVC kbps]` 목록 |
| `high_fps_multiplier` | 1.5 | 30fps 초과일 때 비트레이트 배수 |
| `max_bitrate_ratio` | 1.5 | VBR 최대 비트레이트 = 목표 × 이 값 |
| `profiles` | 아래 5개 | 프로필 추가 또는 덮어쓰기. `bench --configs`와 설정의 `bench.configs`에서 이름으로 씁니다. |
| `proxy` | `prores_proxy_half`, 2160, 2.0 | 프록시 프리셋, 프록시 대상 최소 세로 해상도, 디코딩 속도 기준(원본 fps의 몇 배 미만이면 프록시) |
| `prefs` | `{}` | `tune` 권장값 덮어쓰기 |
| `gui_process_names` | `filmcraft.exe`, `filmcraft` | 실행 중이면 `tune --apply`를 막을 GUI 프로세스 이름 |
| `bench` | 5개 전부, `out/bench` | `bench`의 기본 설정 목록과 결과 폴더 |

기본 프로필:

| 이름 | renderer | gpuRendering | HW 인코딩 | HW 디코딩 | 코덱 |
|---|---|---|---|---|---|
| `cpu` | software | off | off | off | H.264 |
| `gpu-render` | gpu | auto | off | on | H.264 |
| `hw-encode` | software | off | auto | on | H.264 |
| `gpu-h264` | gpu | auto | auto | on | H.264 |
| `gpu-hevc` | gpu | auto | auto | on | HEVC |

<details>
<summary><b>명령별 옵션 전체</b></summary>

### `export`

| 옵션 | 기본값 | 설명 |
|---|---|---|
| `out` | | 출력 파일 (.mp4) |
| `--project P` / `--demo` | | 내보낼 프로젝트(활성 시퀀스) / 내장 데모 |
| `--format h264\|hevc` | h264 | 코덱 |
| `--bitrate KBPS` | 해상도별 자동 | 목표 비트레이트 |
| `--crf N` | | CRF 모드. 하드웨어 인코더가 거절해서 소프트웨어 인코딩이 됩니다. |
| `--preset NAME` | | FilmCraft 내보내기 프리셋 (`filmcraft-cli export --list-presets`) |
| `--range` / `--start` / `--end` | entire | entire, inOut, workArea 또는 초 단위 범위 |
| `--scale F` / `--no-audio` | 1.0 | 프레임 크기 배율 / 오디오 제외 |
| `--cpu-render` | | 렌더는 소프트웨어, 인코딩만 하드웨어 |
| `--no-gpu` / `--no-retry` | | 처음부터 CPU 모드 / 실패해도 재시도 안 함 |
| `--timeout S` / `--stall S` | 길이×20 (최소 300) / 120 | 전체 시간 제한 / 출력·CPU 변화가 없을 때 중단까지 |
| `--proxies` / `--proxy-preset` | `prores_proxy_half` | 무거운 소스에 프록시 먼저 만들기 |
| `--max-quality` | | `maxRenderQuality` (스케일링할 때만 의미 있음) |
| `--data-dir D` | 임시 폴더 | `filmcraft-cli` 데이터 폴더. 사용자 내보내기 프리셋을 쓰려면 실제 폴더를 지정합니다. |
| `--json F` | | 측정 결과 저장 |

종료 코드: `0` 성공·검증 통과, `3` 내보내기 실패 또는 검증 불일치.

### `bench`

| 옵션 | 기본값 | 설명 |
|---|---|---|
| `--project` / `--demo` / `--media F...` | | 미디어 파일을 주면 임시 프로젝트와 시퀀스를 만듭니다. |
| `--configs` | 5개 전부 | 쉼표로 구분한 프로필 이름 |
| `--repeat N` | 1 | 반복 횟수(평균) |
| `--out DIR` | `out/bench` | `bench.json`, `bench.png`, `bench_cpu.gif` |
| `--ssim` | | ProRes 422 HQ 기준 영상 대비 SSIM/PSNR (ffmpeg 필요) |
| `--gif` | | CPU 전용과 가장 빠른 설정의 CPU 타임라인 GIF |
| `--keep` / `--quiet` | | 영상 남기기 / 진행 표시 끄기 |

범위·비트레이트 옵션은 `export`와 같습니다.

### `doctor` / `tune` / `restore`

| 명령 | 옵션 | 설명 |
|---|---|---|
| `doctor` | `--media F...`, `--frames N`, `--no-probe`, `--data-dir` | 디코딩 벤치할 파일 / 프레임 수 / 3초 GPU 확인 생략 |
| `tune` | `--apply`, `--force`, `--data-dir` | 적용 / GUI 실행 중에도 강행 / 대상 데이터 폴더 |
| `restore` | `--list`, `--backup F`, `--force`, `--data-dir` | 백업 목록 / 특정 백업으로 복원 |

GUI 환경설정 파일은 `FILMCRAFT_DATA_DIR` → 설정의 `data_dir` → (설치 폴더에 `portable.txt`가 있으면 `<설치 폴더>/data`) → OS 기본 위치(`%APPDATA%\FilmCraft`, `~/Library/Application Support/FilmCraft`, `$XDG_DATA_HOME/FilmCraft`) 순서로 찾습니다.
백업은 `<데이터 폴더>/fcgpu-backups/`에 저장됩니다.

</details>

## 벤치마크

비교 기준인 "CPU 전용"은 `filmcraft-cli`를 아무 설정 없이 실행했을 때(`gpuRendering=off`, 하드웨어 인코딩 꺼짐)에 가까운 경로입니다. FilmCraft GUI에서 GPU 렌더링과 하드웨어 인코딩을 켜고 내보내면 `gpu-hevc`와 비슷한 속도가 나올 것으로 보며(직접 비교하지는 않았습니다), 이 도구가 그보다 빠르게 만들지는 않습니다.

노트북 한 대에서 설정마다 2회 실행한 평균입니다. 환경: AMD Ryzen AI 7 350 (8C/16T), NVIDIA GeForce RTX 5070 Ti Laptop GPU 12 GB, RAM 32 GB, Windows 11, 전원 연결, FilmCraft 0.12.0.

| | CPU 전용 (CLI 기본에 가까움) | `gpu-hevc` | 차이 |
|---|---:|---:|---:|
| 4K HEVC 20초 클립 | 52.5초 | **19.7초** | 2.7배 빠름 |
| 4K, FilmCraft CPU 사용량 (코어·초) | 507.7 | **123.8** | 76% 감소 |
| 데모 프로젝트 1080p 26.8초 | 44.9초 | **26.8초** | 1.7배 빠름 |
| 화질 (SSIM, ProRes HQ 기준, 데모) | 0.9962 | 0.9961 | 같음 |

![4K 벤치마크](docs/bench_4k.png)

<p>
<img src="docs/cpu_timeline_4k.gif" width="560" alt="4K 내보내기 CPU 사용률: CPU 전용 vs GPU+HW HEVC">
<img src="docs/demo.gif" width="320" alt="fcgpu export로 내보낸 데모 영상 (4배속)">
</p>

<details>
<summary><b>설정별 전체 결과</b></summary>

4K HEVC 클립 (3840×2160, 29.97 fps, 20초). 테스트 클립은 `ffmpeg -f lavfi -i testsrc2=size=3840x2160:rate=30000/1001:duration=20 -c:v hevc_nvenc -b:v 40M`으로 만들었습니다.

| 설정 | 시간 (초) | 실시간 (x) | CPU 평균 / 최대 (%) | CPU 코어·초 | FilmCraft 3D (%) | FilmCraft 인코더 (%) | Mbps | SSIM / PSNR |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| cpu | 52.5 | 0.38 | 60.4 / 78.2 | 507.7 | 0.0 | 0.0 | 45.3 | 0.9964 / 48.8 dB |
| gpu-render | 44.9 | 0.45 | 61.2 / 78.3 | 438.0 | 6.9 | 0.0 | 45.3 | 0.9945 / 44.9 dB |
| hw-encode | 20.5 | 0.97 | 63.7 / 79.8 | 209.4 | 0.3 | 47.5 | 46.8 | 0.9967 / 49.3 dB |
| gpu-h264 | 22.8 | 0.88 | 36.5 / 61.3 | 132.7 | 18.7 | 47.9 | 46.4 | 0.9947 / 44.8 dB |
| **gpu-hevc** | **19.7** | **1.01** | 39.2 / 58.6 | **123.8** | 18.3 | 32.7 | 29.5 | 0.9937 / 43.5 dB |

FilmCraft 데모 프로젝트 (1920×1080, 23.976 fps, 26.8초, 효과 포함)

| 설정 | 시간 (초) | 실시간 (x) | CPU 평균 / 최대 (%) | CPU 코어·초 | FilmCraft 3D (%) | FilmCraft 인코더 (%) | Mbps | SSIM / PSNR |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| cpu | 44.9 | 0.60 | 57.3 / 72.5 | 411.6 | 0.0 | 0.0 | 16.5 | 0.9962 / 53.7 dB |
| gpu-render | 41.8 | 0.64 | 52.0 / 73.9 | 347.1 | 2.3 | 0.0 | 16.5 | 0.9962 / 53.6 dB |
| hw-encode | 31.2 | 0.86 | 57.7 / 74.0 | 288.1 | 0.1 | 6.8 | 6.3 | 0.9962 / 53.5 dB |
| gpu-h264 | 27.3 | 0.98 | 54.1 / 69.1 | 236.4 | 3.8 | 7.8 | 6.3 | 0.9961 / 53.4 dB |
| **gpu-hevc** | **26.8** | **1.00** | 53.4 / 69.4 | **228.8** | 3.8 | 5.2 | 4.8 | 0.9961 / 53.5 dB |

원본 데이터: [`docs/bench_4k.json`](docs/bench_4k.json), [`docs/bench_demo.json`](docs/bench_demo.json)

</details>

측정에서 확인한 점:

- 가장 큰 차이는 하드웨어 인코딩에서 납니다. 소프트웨어 경로는 인코딩과 색 변환이 병목이고, NVENC 경로는 둘 다 거의 사라집니다.
- GPU 렌더러는 시간보다 CPU 부담을 줄입니다(4K에서 CPU 평균 64% → 37%). 합성 효과가 많은 시퀀스는 렌더 대부분이 여전히 CPU에서 돕니다.
- HEVC가 가장 빠르고 파일도 가장 작습니다(4K 29.5 Mbps, H.264는 46 Mbps).
- 4K 테스트 패턴에서는 GPU 렌더러 결과가 소프트웨어 렌더러와 조금 다릅니다(PSNR 44~45 dB). 같은 픽셀이 필요하면 `--cpu-render`를 쓰세요.
- 실행마다 편차가 있으니 비교할 때는 `--repeat`로 여러 번 재세요.

## 알려진 한계

- 하드웨어 인코더는 `bitrateMode=crf`를 거절하고 소프트웨어 인코딩으로 넘어갑니다. 빠른 내보내기는 VBR을 쓰세요.
- FilmCraft 0.12.0은 AV1 내보내기를 지원하지 않습니다.
- `filmcraft-cli`는 진행률을 알려 주지 않아서, 진행 표시는 경과 시간·출력 크기·CPU·GPU 사용률입니다.
- 헤드리스 `filmcraft-cli`는 `preferences.json`을 읽지 않습니다. 그래서 `export`/`bench`는 실행할 때마다 같은 값을 넣고, 임시 데이터 폴더에서 격리해 실행합니다.
- GPU가 둘인 노트북은 Windows 그래픽 설정에서 `filmcraft.exe`, `filmcraft-cli.exe`를 "고성능"으로 두면 외장 GPU를 확실히 씁니다. 이 도구는 시스템 설정을 바꾸지 않습니다.

## Claude Code 스킬로 쓰기

이 저장소는 그대로 [Claude Code](https://claude.com/claude-code) 스킬이기도 합니다(`SKILL.md`). 스킬 폴더에 클론하면 "FilmCraft 내보내기 빠르게" 같은 요청에 이 도구를 씁니다.

```bash
git clone https://github.com/O3O-2022/FilmCraft-GPU.git ~/.claude/skills/filmcraft-gpu
```

## English

**FilmCraft-GPU** is a Python CLI that drives FilmCraft's headless `filmcraft-cli` with the GPU renderer and hardware encoding enabled, verifies the output with `probe`, and measures time, CPU and GPU usage. GPU acceleration is FilmCraft's own feature; this tool does not make it faster. It makes sure scripted and batch exports actually use it (the CLI defaults to `gpuRendering=off` and ignores the GUI preferences), catches failures and silent software fallbacks, and benchmarks settings.

```bash
pip install -r requirements.txt
python scripts/fcgpu.py doctor
python scripts/fcgpu.py export out.mp4 --project edit.fcproj --format hevc
python scripts/fcgpu.py bench --project edit.fcproj --repeat 2 --ssim
```

- Falls back to a CPU-only export once on timeout or stall; exits with code `3` if the result does not match the expected length and resolution.
- `tune` previews recommended GUI preferences and only writes them with `--apply`, after taking a backup (`restore` undoes it).
- Bitrate tables, export profiles, proxy rules and preference overrides live in an optional `fcgpu.json` (see `fcgpu.example.json`).
- Measured on an RTX 5070 Ti Laptop GPU (NVENC): a 20 s 4K HEVC clip exported in 19.7 s, versus 52.5 s on the CPU-only path that the CLI uses by default. A GUI export with GPU settings turned on should be in the same range as the GPU result (not measured).

## 라이선스

[MIT](LICENSE)
