# filmcraft-gpu

**FilmCraft 내보내기를 GPU 로 빠르고 안정적으로.** 소스가 없는 FilmCraft 를 `filmcraft-cli` 로 구동하면서
GPU 렌더러 + NVENC 하드웨어 인코딩 + 하드웨어 디코딩을 켜고, 결과를 검증하고, 얼마나 빨라졌는지 측정까지 하는
Claude Code 스킬 + Python CLI (`scripts/fcgpu.py`).

![파이프라인](docs/pipeline.svg)

## 한눈에 보기 (이 PC 에서 실제 측정)

| | CPU 전용 (FilmCraft 기본에 가까움) | `fcgpu export` (GPU+HW HEVC) | 차이 |
|---|---:|---:|---:|
| 4K HEVC 20초 클립 내보내기 | 52.5 초 | **19.7 초** | **2.7배 빠름** |
| 4K, FilmCraft CPU 사용량 (코어·초) | 507.7 | **123.8** | **CPU 일 76% 감소** |
| 데모 프로젝트 1080p 26.8초 | 44.9 초 | **26.8 초** | **1.7배 빠름** |
| 화질 (SSIM, ProRes HQ 기준) | 0.9962 | 0.9961 | 같음 |

<p>
<img src="docs/cpu_timeline_4k.gif" width="560" alt="4K 내보내기 CPU 사용률: CPU 전용 vs GPU+HW HEVC">
<img src="docs/demo.gif" width="320" alt="fcgpu export 로 내보낸 데모 영상 (4배속)">
</p>

왼쪽: 4K 내보내기 동안 FilmCraft 프로세스 CPU 사용률 (주황 = CPU 전용 50.8초, 파랑 = GPU+HW HEVC 19.2초).
오른쪽: `fcgpu export --demo --format hevc` 로 내보낸 데모 영상 (4배속, 21.1초 걸림 = 실시간 1.27배, probe 검증 통과).

## 기능

| 명령 | 하는 일 | 안전장치 |
|---|---|---|
| `doctor` | GPU·드라이버 (nvidia-smi / `Win32_VideoController`), FilmCraft 버전·형식, 성능 설정과 연결 여부, **3초 GPU 내보내기로 HW 인코딩·사용 GPU 확인**, `--media` 디코딩 벤치, 권장 사항 | 읽기만 함 |
| `tune` | RAM 에 맞춘 권장 GUI 환경설정 계산, 현재값과 비교표 | **기본은 미리보기**. `--apply` 는 백업 후 기록, GUI 실행 중이면 거부 |
| `restore` | `tune --apply` 전으로 되돌리기 | 백업에서 복원 (원래 파일이 없었으면 만든 파일 삭제) |
| `export` | renderer=gpu, gpuRendering=auto, hardwareEncoding=auto, 해상도별 VBR 비트레이트로 내보내기, 진행 표시 | 시간 초과·멈춤 감시 → **CPU 안전 모드로 1회 재시도** → `probe` 로 길이·해상도 검증 (불일치 시 종료 코드 3) |
| `export --proxies` | 4K/HEVC/느린 디코딩 소스만 골라 프록시 먼저 생성 (`--project`) | 프로젝트에 프록시 연결 후 저장 |
| `bench` | 같은 시퀀스를 5가지 설정으로 내보내 시간·실시간 배수·CPU 평균/최대·GPU(장치/FilmCraft 프로세스 엔진)·비트레이트·SSIM/PSNR 측정 | 결과마다 probe 검증, `bench.json` + `bench.png` (+ `--gif`) |

## 빠른 시작

```bash
pip install psutil matplotlib Pillow          # ffmpeg 는 --ssim / GIF 에만 필요
cd ~/.claude/skills/filmcraft-gpu

python scripts/fcgpu.py doctor --media 소스.mp4
python scripts/fcgpu.py tune                  # 미리보기 (아무것도 안 바뀜)
python scripts/fcgpu.py tune --apply          # 백업 후 적용 (FilmCraft 를 닫고)
python scripts/fcgpu.py restore               # 되돌리기

python scripts/fcgpu.py export 결과.mp4 --project 작업.fcproj
python scripts/fcgpu.py export 결과.mp4 --project 작업.fcproj --format hevc --proxies
python scripts/fcgpu.py export 데모.mp4 --demo --start 0 --end 10

python scripts/fcgpu.py bench --demo --repeat 2 --gif --ssim
python scripts/fcgpu.py bench --media clip4k.mp4 --configs cpu,gpu-hevc
```

FilmCraft 가 기본 위치가 아니면 `FILMCRAFT_CLI=/경로/filmcraft-cli` 를 지정하세요
(기본 탐색: Windows `C:\Program Files\FilmCraft\`, macOS `/Applications/FilmCraft.app/Contents/MacOS/`, Linux `/usr/bin`, `/usr/local/bin`, `/opt/filmcraft`, 그다음 PATH).

## 벤치마크

**측정 환경**: 노트북, AMD Ryzen AI 7 350 (8코어/16스레드) + Radeon 860M iGPU, NVIDIA GeForce RTX 5070 Ti Laptop GPU 12 GB (드라이버 617.14),
RAM 32 GB, Windows 11 Home 26200, 전원 연결, FilmCraft 0.12.0. 설정마다 2회 실행한 평균. 측정 중 Unreal Editor 가 열려 있어
대기 GPU 사용률이 0~25% 였습니다 (아래 "FilmCraft 3D/인코더" 열은 FilmCraft 프로세스만 따로 잰 값이라 영향 없음).

| 설정 | renderer | gpuRendering | HW 인코딩 | 코덱 |
|---|---|---|---|---|
| `cpu` | software | off | off | H.264 |
| `gpu-render` | gpu | auto | off | H.264 |
| `hw-encode` | software | off | auto (NVENC) | H.264 |
| `gpu-h264` | gpu | auto | auto (NVENC) | H.264 |
| `gpu-hevc` | gpu | auto | auto (NVENC) | HEVC |

### 4K HEVC 클립 (3840x2160, 29.97 fps, 20초, 599 프레임)

테스트 클립은 `ffmpeg -f lavfi -i testsrc2=size=3840x2160:rate=30000/1001:duration=20 ... -c:v hevc_nvenc -b:v 40M` 로 만들었습니다.

![4K 벤치마크](docs/bench_4k.png)

| 설정 | 시간 (초) | 실시간 (x) | CPU 평균 / 최대 (%) | CPU 코어·초 | GPU 장치 평균 / 최대 (%) | FilmCraft 3D (%) | FilmCraft 인코더 (%) | Mbps | SSIM / PSNR |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| cpu | 52.5 | 0.38 | 60.4 / 78.2 | 507.7 | 4.5 / 18.5 | 0.0 | 0.0 | 45.3 | 0.9964 / 48.8 dB |
| gpu-render | 44.9 | 0.45 | 61.2 / 78.3 | 438.0 | 10.0 / 29.0 | 6.9 | 0.0 | 45.3 | 0.9945 / 44.9 dB |
| hw-encode | 20.5 | 0.97 | 63.7 / 79.8 | 209.4 | 9.8 / 24.0 | 0.3 | 47.5 | 46.8 | **0.9967 / 49.3 dB** |
| gpu-h264 | 22.8 | 0.88 | **36.5** / 61.3 | 132.7 | 24.6 / 47.0 | 18.7 | 47.9 | 46.4 | 0.9947 / 44.8 dB |
| **gpu-hevc** | **19.7** | **1.01** | 39.2 / 58.6 | **123.8** | 23.2 / 42.0 | 18.3 | 32.7 | 29.5 | 0.9937 / 43.5 dB |

### FilmCraft 데모 프로젝트 (1920x1080, 23.976 fps, 26.8초, 642 프레임, 효과 포함)

![데모 벤치마크](docs/bench_demo.png)

| 설정 | 시간 (초) | 실시간 (x) | CPU 평균 / 최대 (%) | CPU 코어·초 | GPU 장치 평균 / 최대 (%) | FilmCraft 3D (%) | FilmCraft 인코더 (%) | Mbps | SSIM / PSNR |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| cpu | 44.9 | 0.60 | 57.3 / 72.5 | 411.6 | 15.5 / 27.5 | 0.0 | 0.0 | 16.5 | 0.9962 / 53.7 dB |
| gpu-render | 41.8 | 0.64 | 52.0 / 73.9 | 347.1 | 20.3 / 37.0 | 2.3 | 0.0 | 16.5 | 0.9962 / 53.6 dB |
| hw-encode | 31.2 | 0.86 | 57.7 / 74.0 | 288.1 | 15.7 / 34.0 | 0.1 | 6.8 | 6.3 | 0.9962 / 53.5 dB |
| gpu-h264 | 27.3 | 0.98 | 54.1 / 69.1 | 236.4 | 20.6 / 35.0 | 3.8 | 7.8 | 6.3 | 0.9961 / 53.4 dB |
| **gpu-hevc** | **26.8** | **1.00** | 53.4 / 69.4 | **228.8** | 21.4 / 32.5 | 3.8 | 5.2 | 4.8 | 0.9961 / 53.5 dB |

원본 데이터: [`docs/bench_4k.json`](docs/bench_4k.json), [`docs/bench_demo.json`](docs/bench_demo.json) (샘플 타임라인, perf.stats 단계별 시간, HW 세션 포함).

### 측정에서 알게 된 것

- **가장 큰 효과는 HW 인코딩 (NVENC)**. `perf.stats` 단계별 시간을 보면 소프트웨어 경로는 인코딩 35~50초 + 색 변환 13~20초가 병목이고 (단계는 병렬로 겹침), NVENC 경로는 인코딩 1~3초에 색 변환 0초입니다.
- **GPU 렌더러는 CPU 를 덜어 줍니다**. 4K 에서 CPU 평균 64% → 37%, 코어·초 209 → 133. 데모처럼 합성 효과가 많은 시퀀스는 렌더 대부분이 여전히 CPU 라 효과가 작습니다.
- **HEVC 가 가장 빠르고 파일이 가장 작음** (4K 29.5 Mbps vs H.264 46 Mbps).
- **화질**: 데모는 모든 설정이 SSIM 0.996 으로 같습니다. 4K 테스트 패턴에서는 GPU 렌더러 결과가 소프트웨어 렌더러 기준과 조금 다릅니다 (PSNR 44~45 dB, 눈으로 구분 어려운 수준).
  기준 영상과 같은 픽셀이 필요하면 `export --cpu-render` (= `hw-encode`, 4K 20.5초, SSIM 0.9967, 대신 CPU 64%).
- 실행마다 편차가 있습니다: 다른 앱이 덜 바쁠 때 같은 데모를 돌렸을 때는 cpu 47.1초 → gpu-hevc 21.7초 (2.2배) 였습니다. `--repeat` 로 여러 번 재세요.
- NVENC 는 VBR 목표 비트레이트보다 적게 쓰는 경향이 있습니다 (데모 16 Mbps 목표 → 6.3 Mbps). 단순한 장면에서는 화질 손실이 측정되지 않았습니다.

## 옵션

### `export`

| 옵션 | 기본값 | 설명 |
|---|---|---|
| `out` | | 출력 파일 (.mp4) |
| `--project P` / `--demo` | | 내보낼 프로젝트 (활성 시퀀스) / 내장 데모 |
| `--format h264\|hevc` | h264 | 코덱 (NVENC) |
| `--bitrate KBPS` | 해상도별 자동 | 720p 8 / 1080p 16 / 1440p 24 / 4K 45 Mbps (HEVC 5 / 10 / 15 / 28), 30fps 초과면 x1.5, 최대 = 1.5배 |
| `--crf N` | | CRF 모드 (NVENC 가 거절해서 소프트웨어 인코딩이 됨) |
| `--preset NAME` | | FilmCraft 내보내기 프리셋 (`filmcraft-cli export --list-presets`). 비트레이트는 프리셋 값 사용 |
| `--range` / `--start` / `--end` | entire | 범위 (entire, inOut, workArea, 또는 초 단위) |
| `--scale F` / `--no-audio` | 1.0 | 프레임 크기 배율 / 오디오 빼기 |
| `--cpu-render` | | 렌더는 소프트웨어, 인코딩만 NVENC |
| `--no-gpu` / `--no-retry` | | 처음부터 CPU 모드 / 실패해도 재시도 안 함 |
| `--timeout S` / `--stall S` | 길이x20 (최소 300) / 120 | 감시: 전체 시간 초과 / 출력·CPU 가 멈춘 시간 |
| `--proxies` / `--proxy-preset` | prores_proxy_half | 무거운 소스에 프록시 먼저 (편집용, 내보내기는 원본으로 렌더링) |
| `--max-quality` | | `maxRenderQuality` (스케일링 시에만 의미, 1:1 에서는 측정상 차이 없음) |
| `--data-dir D` | 임시 폴더 | filmcraft-cli 데이터 폴더 (사용자 내보내기 프리셋이 필요할 때 실제 폴더) |
| `--json F` | | 측정 결과 저장 |

종료 코드: `0` 성공·검증 통과, `3` 내보내기 실패 또는 검증 불일치.

### `bench`

| 옵션 | 기본값 | 설명 |
|---|---|---|
| `--project` / `--demo` / `--media F...` | | 미디어 파일이면 임시 프로젝트와 시퀀스를 만들어 사용 |
| `--configs` | 5개 전부 | `cpu,gpu-render,hw-encode,gpu-h264,gpu-hevc` 중 선택 |
| `--repeat N` | 1 | 반복 횟수 (평균) |
| `--out DIR` | out/bench | `bench.json`, `bench.png`, `bench_cpu.gif` |
| `--ssim` | | ProRes 422 HQ 기준 영상 대비 SSIM/PSNR (ffmpeg 필요) |
| `--gif` | | CPU 전용 vs 가장 빠른 설정의 CPU 타임라인 GIF |
| `--keep` / `--quiet` | | 영상 남기기 / 진행 표시 끄기 |
| 범위·비트레이트 옵션 | | `export` 와 같음 |

### `doctor` / `tune` / `restore`

| 명령 | 옵션 | 설명 |
|---|---|---|
| `doctor` | `--media F...`, `--frames N`, `--no-probe`, `--data-dir` | 디코딩 벤치할 파일 / 프레임 수 / 3초 GPU 확인 생략 |
| `tune` | `--apply`, `--force`, `--data-dir` | 적용 / GUI 실행 중에도 강행 / 대상 데이터 폴더 (테스트는 임시 폴더로) |
| `restore` | `--list`, `--backup F`, `--force`, `--data-dir` | 백업 목록 / 특정 백업 |

## tune 이 권장하는 값과 저장 위치

| 키 | FilmCraft 기본 | 권장 (RAM 32 GB) | 비고 |
|---|---|---|---|
| `playback.hardwareDecoding` | auto | auto | 실제로 HW 디코딩을 켜고 끄는 스위치 |
| `media.hardwareDecoding` | true | true | v0.12.0 에서 연결 안 됨 (`wired:false`) |
| `media.proresHardwareEncoding` | true | true | 연결 안 됨 |
| `playback.draftDecode` | false | false | 화질 우선 |
| `media.enableProxies` | false | **true** | 프록시가 붙은 클립은 프록시로 재생 |
| `memory.frameCacheMb` | 768 | **3840** | RAM 의 1/8, 768 MB ~ 16 GB |
| `memory.ramReservedGb` | 4 | **6** | RAM 의 20%, 연결 안 됨 |

- GUI 환경설정 파일: `FILMCRAFT_DATA_DIR` → (설치 폴더에 `portable.txt` 가 있으면 `<설치 폴더>/data`) → `%APPDATA%\FilmCraft\preferences.json`
  (macOS `~/Library/Application Support/FilmCraft`, Linux `$XDG_DATA_HOME/FilmCraft` 으로 추정). 파일이 없으면 FilmCraft 가 만든 전체 기본값 위에 권장값을 얹어 새로 씁니다.
- 백업: `<데이터 폴더>/fcgpu-backups/preferences-YYYYMMDD-HHMMSS.json`.
- **헤드리스 `filmcraft-cli` 는 `preferences.json` 을 읽지도 쓰지도 않습니다** (`prefs.set` 은 그 프로세스 안에서만 유효, `--data-dir` 와 무관).
  그래서 `export`/`bench` 는 실행할 때마다 같은 값을 `prefs.set` 으로 넣고, 항상 임시 `--data-dir` 로 격리해서 실행합니다.

## 알려진 한계

- NVENC 는 `bitrateMode=crf` 를 거절합니다 (`perf.stats` 의 `declined`) → 소프트웨어 인코딩으로 진행됨.
- 이 빌드는 AV1 내보내기를 지원하지 않습니다 (`export.formats` 의 `available:false`).
- `memory.frameCacheMb` 를 바꿔도 헤드리스 디코드 캐시(`cacheBudgetMB` 1074)는 그대로입니다 (GUI 재생용 설정).
- `filmcraft-cli` 는 진행률을 내보내지 않아서, 진행 표시는 경과 시간·출력 크기·CPU·GPU 입니다.
- GPU 가 둘인 노트북에서 FilmCraft 는 NVIDIA 어댑터 하나만 썼습니다 (Windows GPU Engine 카운터: 3d + videoencode 가 같은 어댑터).
  Windows 그래픽 설정에서 `filmcraft.exe`/`filmcraft-cli.exe` 를 "고성능" 으로 두면 확실합니다 (이 도구는 시스템 설정을 바꾸지 않음).

## 관련 저장소

- 이 저장소: **FilmCraft 자체**의 렌더링/내보내기 GPU 최적화 (`filmcraft-gpu`)
- 지도 영상(MAPPED 스타일) 제작은 별도 저장소 **mapping-video** 가 맡는다. 자체 WebGL2 엔진으로 렌더하고, 원하면 FilmCraft 프로젝트로 넘긴다.
