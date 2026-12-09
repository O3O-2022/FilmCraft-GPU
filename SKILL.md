---
name: filmcraft-gpu
description: FilmCraft 영상 편집기의 렌더링/내보내기를 GPU(렌더러 + NVENC 하드웨어 인코딩 + 하드웨어 디코딩)로 최대한 빠르고 안정적으로 돌리고, 측정으로 증명한다. "FilmCraft 내보내기 빠르게", "FilmCraft GPU 가속", "렌더링 느려", "하드웨어 인코딩", "export 최적화", "FilmCraft 벤치마크", "FilmCraft 설정 튜닝/프록시" 요청에 사용.
---

# filmcraft-gpu

FilmCraft 는 소스가 없으니 `filmcraft-cli` 를 최적 설정으로 구동해서 빠르게 만든다.
도구는 `scripts/fcgpu.py` 하나 (Python 3, `pip install psutil matplotlib Pillow`).

| 명령 | 하는 일 |
|---|---|
| `doctor` | GPU/드라이버, FilmCraft 버전·형식, 성능 설정, 3초 GPU 내보내기로 HW 인코딩 확인, `--media` 디코딩 벤치, 권장 사항 |
| `tune` | 권장 GUI 환경설정 계산 (기본: 미리보기). `--apply` 는 백업 후 `preferences.json` 에 씀 |
| `restore` | `tune --apply` 이전 설정으로 복원 (`--list` 로 백업 목록) |
| `export` | renderer=gpu + gpuRendering=auto + hardwareEncoding=auto + 해상도별 VBR. 진행 표시, 시간 초과/멈춤 감시, 실패 시 CPU 안전 모드로 1회 재시도, `probe` 로 길이·해상도 검증 (불일치 시 종료 코드 3). `--proxies` 로 무거운 소스 프록시 먼저 |
| `bench` | 같은 시퀀스를 cpu / gpu-render / hw-encode / gpu-h264 / gpu-hevc 로 내보내 시간, 실시간 배수, CPU 평균/최대, GPU(장치 + FilmCraft 프로세스 엔진) 측정 → `bench.json`, `bench.png` (`--gif`) |

## 준비

- FilmCraft 설치 (`filmcraft-cli`). 다른 위치면 `--cli 경로` 또는 환경변수 `FILMCRAFT_CLI`.
- 비트레이트 표·프로필·프록시 기준·권장 환경설정은 선택 설정 파일 `fcgpu.json` 으로 바꿀 수 있음 (`fcgpu.example.json`, `--config`).
- NVIDIA 면 `nvidia-smi` 가 있으면 GPU 사용률도 기록. Windows 는 GPU Engine 성능 카운터로 FilmCraft 프로세스만의 3D/인코더 사용률도 기록.

## 작업 순서

```bash
S=~/.claude/skills/filmcraft-gpu/scripts/fcgpu.py
python $S doctor --media 소스.mp4                 # 1) 점검
python $S tune                                   # 2) 미리보기 (항상 먼저)
python $S tune --apply                           #    확인 후 적용 (백업 자동)
python $S export 결과.mp4 --project 작업.fcproj    # 3) 내보내기 (가장 빠름: --format hevc,
                                                 #    소프트웨어 렌더 화질 그대로: --cpu-render)
python $S bench --project 작업.fcproj --gif        # 4) 필요하면 설정별 비교
```

## 규칙

- `tune` 은 **항상 미리보기 먼저** 보여 주고, 사용자가 원할 때만 `--apply`. 적용 전 백업은 자동 (`<데이터폴더>/fcgpu-backups/`), 되돌리기는 `restore`.
- 테스트할 때는 `--data-dir <임시폴더>` 로만 `tune --apply` 하기. 실제 설정은 사용자가 요청할 때만.
- FilmCraft GUI 가 켜져 있으면 `tune --apply`/`restore` 하지 않기 (종료 시 덮어씀).
- 내보낸 파일은 반드시 검증 (`export` 가 자동으로 함). 종료 코드 0 이 아니면 결과를 믿지 않기.
- GUI 실행, `--bridge`, `mediaCache.clean` 은 쓰지 않기.
- 벤치 전에 다른 GPU/인코딩 작업이 돌고 있으면 결과가 오염됨: 표의 "대기 GPU%" 와 FilmCraft 프로세스 엔진 % 를 같이 보기.

## 알아 둘 사실 (v0.12.0 에서 확인)

- 헤드리스 CLI 의 기본 ExportSettings 는 `gpuRendering=off` → GPU 를 쓰려면 명시해야 함 (`export` 가 해 줌).
- NVENC 는 `bitrateMode=crf` 를 거절(`declined`)하고 소프트웨어로 떨어짐 → 빠른 내보내기는 VBR.
- 헤드리스 `prefs.set` 은 그 프로세스 안에서만 적용, 디스크에 저장 안 됨. GUI 설정 파일은 `FILMCRAFT_DATA_DIR` > (설치 폴더 `portable.txt` → `data/`) > `%APPDATA%\FilmCraft\preferences.json`.
- `media.hardwareDecoding`, `media.proresHardwareEncoding`, `memory.ramReservedGb` 는 이 버전에서 연결 안 됨 (`prefs.schema` 의 `wired:false`). 실제 HW 디코딩 스위치는 `playback.hardwareDecoding`.
- AV1 내보내기는 이 빌드에서 사용 불가.
- 프록시는 편집/재생용. 내보내기는 원본으로 렌더링.

자세한 측정값과 그림은 `README.md`.
