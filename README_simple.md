# m3_simple.py — Chandrayaan-1 M3 데이터 검색 & 다운로드 (경량 버전)

NASA PDS ODE REST API를 사용하여 **Chandrayaan-1 M3(Moon Mineralogy Mapper)** 위성영상을
위도/경도 범위로 검색하고 다운로드하는 **간결한 단일 스크립트**입니다.

고급 기능(ROI 입사각 필터링, ENVI BSQ 파싱 등)이 필요하면 `m3_search.py`를 사용하세요.
이 스크립트는 **검색 → 결과 확인 → 다운로드**의 기본 워크플로우에 집중합니다.

---

## 사전 요구사항

```bash
pip install requests    # 유일한 의존성
pip install pytest      # 테스트 실행 시
```

numpy 등 추가 라이브러리는 필요 없습니다.

---

## 빠른 시작

### 1. 검색 — 위도/경도 범위로 M3 제품 찾기

```bash
# Apollo 11 착륙지 (0.67°N, 23.47°E) 근처 M3 반사율(Level 2) 검색
python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25
```

실행하면 다음과 같이 출력됩니다:

```
Searching M3 REFIMG...
  Lat: [0.00, 2.00]  Lon: [22.00, 25.00]
  Found 12 product(s).

============================================================
  12 M3 product(s)
============================================================

  [1] M3G20090107T130225_V01_RFL
      Center : (1.247N, 24.913E)
      Time   : 2009-01-07T13:02:25
      Orbit  : 629
      Mode   : Global (~140 m/px)
      Label  : https://ode.rsl.wustl.edu/.../M3G20090107T130225_V01_RFL.LBL
      Files  : 6 (234.5 MB)

  [2] M3T20090415T183012_V01_RFL
      Center : (0.690N, 23.470E)
      Time   : 2009-04-15T18:30:12
      Orbit  : 1845
      Mode   : Target (~70 m/px)
      Label  : https://ode.rsl.wustl.edu/.../M3T20090415T183012_V01_RFL.LBL
      Files  : 6 (512.3 MB)

  ...
```

### 2. 해상도 필터링

```bash
# 140 m/px 이하만 (Target@100km + Global@100km + Target@200km)
python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 \
                    --max-resolution 140

# 최고 해상도만 (Target@100km, ~70 m/px)
python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 \
                    --max-resolution 70
```

### 3. 정렬

```bash
# 최신 관측 순
python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 --sort-by time

# 파일 크기 작은 순 (가벼운 제품부터 다운로드하고 싶을 때)
python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 --sort-by size
```

`--sort-by`는 표시 순서와 `--max-download` 선정 순서를 모두 결정합니다.
예를 들어 `--sort-by time --max-download 3`이면 **최신 3개 제품**을 다운로드합니다.

### 4. 결과를 JSON 파일로 저장

```bash
python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 \
                    --save-json results.json
```

### 5. 파일 다운로드

```bash
# 첫 1개 제품의 레이블 파일(.LBL)만 다운로드
python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 \
                    --download --file-filter .LBL

# 첫 1개 제품의 모든 파일 다운로드
python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 \
                    --download

# 고해상도(≤140m) 제품의 브라우즈 이미지(.JPG)만 다운로드
python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 \
                    --max-resolution 140 --download --max-download 0 --file-filter .JPG
```

### 6. 조합 사용

```bash
# 고해상도 CALIMG를 최신 순으로 검색 → JSON 저장 → 최신 3개의 LBL만 다운로드
python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 \
                    --product-type CALIMG --max-resolution 140 --sort-by time \
                    --save-json calimg_hires.json \
                    --download --file-filter .LBL --max-download 3
```

---

## M3 배경지식

### 관측 모드와 공간 해상도

M3의 공간 해상도는 **관측 모드**와 **궤도 고도**, 두 가지에 의해 결정됩니다.

**관측 모드** — 제품 ID의 네 번째 글자(`G` 또는 `T`)로 구분:

| 모드 | ID 접두사 | 밴드 수 | 공간 binning | IFOV |
|------|----------|---------|-------------|------|
| **Global** | `M3G...` | 85 bands | 2×2 binning | ~1.4 mrad |
| **Target** | `M3T...` | 260 bands | binning 없음 | ~0.7 mrad |

**궤도 고도** — 2009년 5월 20일(Optical Period 2, ~orbit 3400) 전후로 변경:

| 시기 | 궤도 고도 | orbit 번호 |
|------|----------|-----------|
| OP1 (초기) | 100 ± 20 km | < 3400 |
| OP2 (후기) | 200 ± 20 km | ≥ 3400 |

해상도 = IFOV × 궤도 고도이므로, **4가지 조합**이 존재합니다:

| 모드 | 궤도 | 해상도 | `resolution_m` |
|------|------|--------|---------------|
| Target | 100 km (< 3400) | **~70 m/px** | 70 |
| Target | 200 km (≥ 3400) | **~140 m/px** | 140 |
| Global | 100 km (< 3400) | **~140 m/px** | 140 |
| Global | 200 km (≥ 3400) | **~280 m/px** | 280 |

명목 궤도 고도는 100 ± 20 km로, 달의 mascon(질량 집중 지역) 등 중력 변이로 인해
실제 고도는 80~120 km 사이에서 변동합니다. 따라서 위 해상도 값들은 명목값이며,
실제로는 ±20% 정도 변동합니다. 그러나 4가지 범주 구분 자체는 M3 문헌에서
표준적으로 사용됩니다.

스크립트는 제품 ID(M3G/M3T)와 orbit 번호를 조합하여 4가지 중 하나로 자동 분류합니다.

### 제품 타입 (Product Type)

| 코드 | 처리 레벨 | 설명 | 기본값 |
|------|----------|------|--------|
| `RAWIMG` | Level 0 | 원시 영상 (DN 값) | |
| `CALIMG` | Level 1B | 보정된 복사휘도 (W/m²/sr/μm) | |
| `CALIV2` | Level 1B v2 | 재처리된 복사휘도 | |
| `CALIV3` | Level 1B v3 | 최신 재처리 복사휘도 | |
| `REFIMG` | Level 2 | **반사율** (열보정 + 광도보정) | **기본값** |

**어떤 제품 타입을 선택해야 하나?**

- **광물 분석, 스펙트럼 비교**: `REFIMG` (반사율) — 광도보정 + 열보정 완료
- **복사 전달 모델링, 자체 보정 적용**: `CALIMG` (복사휘도) — OBS/LOC 기하파일 포함
- **원본 데이터 확인**: `RAWIMG` (원시) — 보정 전 DN 값

### 제품 ID 구조

`M3G20090107T130225_V01_RFL`

| 부분 | 의미 |
|------|------|
| `M3` | Moon Mineralogy Mapper |
| `G` | **Global** 관측 모드 (`T`이면 **Target** 모드) |
| `20090107T130225` | 관측 시각 (UTC): 2009년 1월 7일 13:02:25 |
| `V01` | 처리 버전 |
| `RFL` | 제품 유형 접미사 (RFL=반사율, RDN=복사휘도 등) |

---

## 출력 항목별 설명

```
  [1] M3G20090107T130225_V01_RFL
      Center : (1.247N, 24.913E)
      Time   : 2009-01-07T13:02:25
      Orbit  : 629
      Mode   : Global (~140 m/px)
      Label  : https://ode.rsl.wustl.edu/.../M3G20090107T130225_V01_RFL.LBL
      Files  : 6 (234.5 MB)
```

| 줄 | 설명 |
|----|------|
| `[1] M3G...` | 제품 ID. 구조는 위 "제품 ID 구조" 참조 |
| `Center` | strip 전체 footprint의 중심 위치. M3 strip은 극~극 ~145° 위도를 관통하므로 사용자 ROI 밖일 수 있음 |
| `Time` | 관측 시각 (UTC) |
| `Orbit` | 궤도 번호. 3400 이상이면 200km 궤도 (해상도 절반) |
| `Mode` | 관측 모드와 추정 해상도. 4가지 조합은 위 "관측 모드와 공간 해상도" 참조 |
| `Label` | PDS 레이블 파일(.LBL) URL. 브라우저에서 열면 상세 메타데이터 즉시 확인 가능 |
| `Files` | 파일 수와 합산 크기 |

### Label 파일에 담긴 정보

레이블(.LBL)은 텍스트 파일로, 다음을 포함합니다:

- 관측 시각, 궤도 번호, 관측 모드
- 영상 크기 (라인 수 × 샘플 수 × 밴드 수)
- 데이터 형식 (float32, big-endian 등)
- 태양/관측기 기하정보 (입사각, 방출각, 위상각 등의 **요약값**)

### 제품에 포함된 파일 종류

| 확장자 | 내용 | 크기 예시 |
|--------|------|----------|
| `.IMG` | 메인 데이터 (바이너리, ENVI BSQ 형식) | 50 MB ~ 2.8 GB |
| `.HDR` | ENVI 헤더 (텍스트, 영상 크기/밴드 정보) | ~1 KB |
| `.LBL` | PDS 레이블 (텍스트, 상세 메타데이터) | ~5 KB |
| `.JPG` | 브라우즈 이미지 (미리보기용) | ~200 KB |
| `.TAB` | 테이블 데이터 (시각 정보 등) | ~100 KB |

---

## CLI 옵션 전체 목록

```
필수 인자:
  --minlat FLOAT          남쪽 위도 경계 (-90 ~ 90)
  --maxlat FLOAT          북쪽 위도 경계
  --westlon FLOAT         서쪽 경도 경계 (음수도 가능, 자동으로 0-360 변환)
  --eastlon FLOAT         동쪽 경도 경계

선택 인자:
  --product-type TYPE     제품 타입 (기본: REFIMG)
                          선택 가능: RAWIMG, CALIMG, CALIV2, CALIV3, REFIMG
  --max-resolution METERS 이 해상도(미터) 이하인 제품만 표시 (아래 상세 설명)
  --sort-by FIELD         정렬 기준 (아래 상세 설명)
                          time = 최신 관측 먼저
                          orbit = 높은 궤도 번호 먼저
                          size = 작은 파일 크기 먼저
  --limit INT             최대 검색 결과 수 (기본: 100)
                          ODE API는 이 수를 초과하면 조용히 잘라냅니다.

다운로드:
  --download              검색 후 파일 다운로드 실행
  --max-download INT      다운로드할 최대 제품 수 (기본: 1, 0=전부)
  --file-filter STR       파일명에 이 문자열이 포함된 것만 다운로드
                          예: .LBL, .JPG, .IMG
  --output-dir PATH       다운로드 디렉토리 (기본: ./m3_data)

저장:
  --save-json PATH        검색 결과를 JSON 파일로 저장
```

### `--max-resolution` 해상도 필터링

해상도 필터링은 모드와 궤도를 신경 쓸 필요 없이, **미터 단위 숫자 하나**로 제어합니다:

```bash
python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 --max-resolution 140
```

| `--max-resolution` 값 | 통과하는 제품 | 제외되는 제품 |
|----------------------|-------------|-------------|
| `70` | Target@100km (70m) | 나머지 3종 |
| `140` | Target@100km (70m), Global@100km (140m), Target@200km (140m) | Global@200km (280m) |
| `280` | 전부 통과 | 없음 |

필터링은 ODE 검색 **후** 로컬에서 적용됩니다. 출력 예시:

```
Searching M3 REFIMG...
  Found 12 product(s).
  Resolution filter (≤140 m): kept 8, excluded 4
```

이 필터가 incidence angle 필터와 다른 점은, 해상도는 **제품 단위**로 동일하므로
(같은 strip 내 모든 픽셀의 해상도가 같음) 추가 파일 다운로드 없이
제품 ID와 orbit 번호만으로 판별할 수 있다는 것입니다.

### `--sort-by` 정렬

`--sort-by`를 지정하지 않으면 ODE API가 반환하는 순서 그대로 표시됩니다.
(API 반환 순서는 문서화되어 있지 않아 불확정적입니다.)

| 값 | 정렬 기준 | 순서 | 용도 |
|----|----------|------|------|
| `time` | 관측 시각 | 최신 먼저 | 최근 관측 우선 선택 |
| `orbit` | 궤도 번호 | 높은 번호 먼저 | 미션 후반부 관측 우선 |
| `size` | 파일 합산 크기 | 작은 것 먼저 | 가벼운 제품부터 다운로드 |

정렬은 `--max-resolution` 필터 **후**에 적용됩니다.
따라서 **`--max-download`는 정렬된 순서에서 앞의 N개를 선택**합니다:

```bash
# 고해상도 제품 중 최신 3개를 다운로드
python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 \
                    --max-resolution 140 --sort-by time \
                    --download --max-download 3
```

```
처리 흐름:
  ODE 검색 (12개) → 해상도 필터 (8개) → 시간순 정렬 → 상위 3개 다운로드
```

### `--file-filter` 활용법

| 필터 | 효과 | 용도 |
|------|------|------|
| `.LBL` | 레이블 파일만 (~5 KB) | 메타데이터 확인 |
| `.JPG` | 브라우즈 이미지만 (~200 KB) | 빠른 미리보기 |
| `.IMG` | 바이너리 데이터만 (50 MB~2.8 GB) | 실제 분석용 |
| `.HDR` | ENVI 헤더만 (~1 KB) | 영상 크기/밴드 정보 확인 |
| `_OBS` | OBS 파일만 (CALIMG) | 기하정보 (입사각 등) |
| `_LOC` | LOC 파일만 (CALIMG) | 좌표 정보 (위도/경도) |

```bash
# 레이블만 먼저 받아서 메타데이터 확인
python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 \
                    --download --file-filter .LBL --max-download 0

# 확인 후 원하는 제품의 실제 데이터 다운로드
python m3_simple.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 \
                    --download --file-filter .IMG --max-download 1
```

### 경도(longitude) 입력 규칙

PDS ODE API는 **0~360 범위(양의 동경)**를 사용합니다.
이 스크립트는 음수 경도를 자동으로 변환하므로, 어떤 표기법이든 사용할 수 있습니다:

| 입력 | 자동 변환 | 설명 |
|------|----------|------|
| `--westlon 22` | 22° | 이미 0-360 범위 |
| `--westlon -10` | 350° | 음수 → 양의 동경 |
| `--westlon 370` | 10° | 360 초과 → 래핑 |

변환은 Python의 `% 360` 연산으로 수행됩니다:

```python
westlon = -10.0
westlon % 360   # → 350.0
```

---

## 다운로드 동작 상세

### 디렉토리 구조

```
m3_data/
├── M3G20090107T130225_V01_RFL/     ← 제품 ID별 폴더
│   ├── M3G20090107T130225_V01_RFL.LBL
│   ├── M3G20090107T130225_V01_RFL_QL_B046.JPG
│   └── M3G20090107T130225_V01_RFL_QL_B084.JPG
└── M3T20090415T183012_V01_RFL/
    └── ...
```

### 이미 다운로드된 파일 건너뛰기

같은 이름의 파일이 이미 있으면 `SKIP`으로 건너뜁니다.
재시작 시 처음부터 다시 받을 필요가 없습니다.

```
[1/1] M3G20090107T130225_V01_RFL
  SKIP M3G20090107T130225_V01_RFL.LBL
  GET  M3G20090107T130225_V01_RFL_QL_B046.JPG (0.2 MB)... OK
```

### 스트리밍 다운로드

M3 데이터 파일은 수백 MB~수 GB에 달할 수 있습니다.
이 스크립트는 **스트리밍 방식** (`stream=True` + `iter_content`)으로
1 MB씩 나누어 저장하므로, 메모리 부족 걱정 없이 대용량 파일을 다운로드할 수 있습니다.

---

## JSON 출력 구조

`--save-json results.json`으로 저장된 파일의 구조:

```json
[
  {
    "id": "M3G20090107T130225_V01_RFL",
    "lat": 1.247,
    "lon": 24.913,
    "time": "2009-01-07T13:02:25",
    "orbit": "629",
    "mode": "Global",
    "resolution": "~140 m/px",
    "resolution_m": 140,
    "label_url": "https://ode.rsl.wustl.edu/.../M3G20090107T130225_V01_RFL.LBL",
    "files": [
      {
        "name": "M3G20090107T130225_V01_RFL.IMG",
        "url": "https://pds-imaging.jpl.nasa.gov/.../M3G20090107T130225_V01_RFL.IMG",
        "kb": 240230.4,
        "type": "Product"
      }
    ]
  }
]
```

| 필드 | 타입 | 설명 |
|------|------|------|
| `id` | string | PDS 제품 ID |
| `lat` | float | strip 중심 위도 (°N) |
| `lon` | float | strip 중심 경도 (°E, 0-360) |
| `time` | string | 관측 시각 (UTC) |
| `orbit` | string | 궤도 번호 |
| `mode` | string | `"Global"`, `"Target"`, 또는 `"Unknown"` |
| `resolution` | string | 추정 공간 해상도 (`"~140 m/px"` 등) |
| `resolution_m` | int | 해상도 숫자값 (미터). 70, 140, 280 중 하나. `--max-resolution` 필터링에 사용 |
| `label_url` | string | PDS 레이블 파일(.LBL) URL |
| `files` | array | 제품에 포함된 파일 목록 |
| `files[].name` | string | 파일명 |
| `files[].url` | string | 다운로드 URL |
| `files[].kb` | float | 파일 크기 (KB) |
| `files[].type` | string | 파일 유형 (`"Product"`, `"Browse"` 등) |

---

## 코드 구조 — 함수별 설명

`m3_simple.py`는 4개의 public 함수와 1개의 internal 함수로 구성됩니다 (총 ~260행):

### `search(minlat, maxlat, westlon, eastlon, product_type, limit)`

ODE REST API에 HTTP GET 요청을 보내 M3 제품을 검색합니다.

**동작 흐름:**

```
1. 파라미터 구성 (경도 0-360 정규화 포함)
2. HTTP GET → ODE REST API
3. 에러 확인 (ODE는 에러에도 HTTP 200 반환)
4. 단일 결과 → list 변환 (ODE API 특이사항)
5. 각 제품에서:
   - product ID 추출
   - _parse_mode()로 관측 모드/해상도 판별
   - 파일 목록 파싱 (단일 파일 → list 변환)
   - label URL 추출
6. 제품 딕셔너리 리스트 반환
```

**ODE API 특이사항 처리:**

- **HTTP 200 + JSON 에러**: ODE는 잘못된 요청에도 200을 반환합니다.
  JSON 내 `Error` 키를 별도로 확인합니다.
- **단일 결과 = dict**: 결과가 1개이면 list가 아닌 dict를 반환합니다.
  `isinstance(raw, dict)` 체크로 list로 통일합니다.
- **`KBytes` 필드의 빈 값**: ODE가 `""` 또는 `None`을 반환하는 경우가 있어
  `float(f.get("KBytes", 0) or 0)`으로 안전하게 변환합니다.

### `_parse_mode(product_id, orbit_str)`

제품 ID와 궤도 번호로 관측 모드, 해상도 문자열, 해상도 숫자값(미터)을 판별합니다.

```python
_parse_mode("M3G20090107T130225", "629")   → ("Global", "~140 m/px", 140)
_parse_mode("M3G20090801T120000", "4000")  → ("Global", "~280 m/px", 280)
_parse_mode("M3T20090415T183012", "1845")  → ("Target", "~70 m/px",  70)
_parse_mode("M3T20090601T120000", "4000")  → ("Target", "~140 m/px", 140)
```

**판별 로직:**

```
                    ┌── orbit >= 3400? ──┐
                    │ Yes                │ No
M3T (Target)  →    │ ~140 m/px (140)    │ ~70 m/px  (70)
M3G (Global)  →    │ ~280 m/px (280)    │ ~140 m/px (140)
그 외         →    │ Unknown (0)        │ Unknown (0)
```

`resolution_m` 숫자 값은 `--max-resolution` 필터링에 사용됩니다.

### `display(products)`

검색 결과를 사람이 읽기 쉬운 형태로 출력합니다.
각 제품의 ID, 중심좌표, 관측시각, 궤도, 모드/해상도, 레이블 URL, 파일 수를 표시합니다.

### `download(products, output_dir, max_products, file_filter)`

제품 파일을 로컬 디렉토리에 다운로드합니다.

**동작:**
- `max_products`로 다운로드 수 제한 (기본: 1, 0=전부)
- `file_filter`로 파일명 매칭 (대소문자 무시)
- 이미 존재하는 파일은 건너뜀
- 스트리밍 다운로드 (1 MB chunk)

### `main()`

CLI 인자를 파싱하고 `search()` → `--max-resolution` 필터링 → `--sort-by` 정렬 → `display()` → 필요시 `download()` 순으로 실행합니다.

---

## 다음 단계 — 조명 조건 필터링

이 스크립트는 **위치 기반 검색 + 해상도 필터링 + 다운로드**에 집중합니다.
태양 입사각, 방출각 등 **조명 조건으로 필터링**하려면 두 가지 방법이 있습니다:

### 방법 1: Label 파일(.LBL) 확인

Label URL을 브라우저에서 열거나, `--download --file-filter .LBL`로 다운로드하면
텍스트 파일에서 조명 조건 요약값을 확인할 수 있습니다:

```
INCIDENCE_ANGLE           = 38.72 <deg>
EMISSION_ANGLE            = 5.13 <deg>
PHASE_ANGLE               = 43.85 <deg>
```

단, 이 값은 **strip 전체의 평균**이므로 ROI 내 실제 값과 다를 수 있습니다.

### 방법 2: m3_search.py 사용 (자동 ROI 필터링)

`m3_search.py`는 OBS/LOC 기하파일을 HTTP Range 요청으로 부분 다운로드하여,
**사용자의 관심영역(ROI) 내 픽셀만의 입사각**으로 필터링합니다:

```bash
python m3_search.py --minlat 0 --maxlat 2 --westlon 22 --eastlon 25 \
                    --min-incidence 30 --max-incidence 60
```

상세 동작은 `README.md`를 참조하세요.

---

## 테스트

```bash
# 전체 테스트 (오프라인 + 온라인)
python -m pytest test_m3_simple.py -v

# 오프라인 테스트만 (네트워크 불필요, 24개)
python -m pytest test_m3_simple.py -v -k "not integration"

# 온라인 통합 테스트만 (ODE API 호출, 7개)
python -m pytest test_m3_simple.py -v -k "integration"
```

### 테스트 목록

| 카테고리 | 수 | 내용 |
|---------|-----|------|
| Constants | 3 | ODE URL, 미션/장비 ID, 제품 타입 목록 |
| Longitude | 3 | 음수, 양수, 360 초과 경도 정규화 |
| ParseMode | 7 | Global 저궤도/고궤도, 경계값, Target 저궤도/고궤도, Unknown, 빈 orbit |
| ResolutionFilter | 4 | 70m/140m/280m 필터링, Unknown 제외 |
| SortBy | 3 | time(최신순), orbit(궤도순), size(크기순) 정렬 |
| Display | 2 | 빈 리스트, 단일 제품 (mode/resolution/label 포함) |
| CLI | 2 | 인자 누락 에러, --help 출력 |
| Integration: API | 1 | ODE 서버 접근성 |
| Integration: Search | 2 | Apollo 11 REFIMG/CALIMG 검색 + 신규 필드 검증 |
| Integration: Download | 1 | LBL 파일 다운로드 |
| Integration: JSON | 1 | JSON 저장/로드 |
| Integration: CLI | 2 | CLI 검색, 음수 경도 처리 |

---

## ODE REST API 참고

### 엔드포인트

```
https://oderest.rsl.wustl.edu/live2
```

### M3 검색 파라미터

```python
params = {
    "query": "product",       # 제품 검색
    "results": "fmpc",        # 파일 + 메타데이터 + 풋프린트 + 카운트
    "output": "JSON",         # JSON 응답
    "target": "Moon",         # 달
    "ihid": "CH1-ORB",        # Chandrayaan-1 Orbiter
    "iid": "M3",              # Moon Mineralogy Mapper
    "pt": "REFIMG",           # 제품 타입
    "minlat": 0.0,            # 남쪽 위도
    "maxlat": 2.0,            # 북쪽 위도
    "westlon": 22.0,          # 서쪽 경도 (0-360)
    "eastlon": 25.0,          # 동쪽 경도 (0-360)
    "limit": 100,             # 최대 결과 수
}
```

### 주의사항

| 사항 | 설명 |
|------|------|
| 경도 범위 | 0-360 (양의 동경). 스크립트가 `% 360`으로 자동 변환 |
| 에러 응답 | HTTP 200으로 반환. JSON 내 `Error` 키 확인 필요 |
| 단일 결과 | list가 아닌 dict로 반환됨. 코드에서 자동 처리 |
| limit 미지정 | ~100개 이상이면 조용히 잘림. 명시적 지정 권장 |
| KBytes 필드 | `""` 또는 `None`이 올 수 있음. `or 0`으로 방어 |

---

## 참고 링크

- ODE 웹 인터페이스: https://ode.rsl.wustl.edu/moon/
- ODE REST API: https://oderest.rsl.wustl.edu/live2
- M3 PDS 아카이브: https://pds-imaging.jpl.nasa.gov/volumes/m3.html
- Chandrayaan-1 미션: https://nssdc.gsfc.nasa.gov/nmc/spacecraft/display.action?id=2008-052A
