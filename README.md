# Qwen 화면 제어 1201

1201 엔진과 1202 실험의 격자·스도쿠, 기존 5종의 게임 소스를 담았다. macOS, Python 3.12, Google Chrome 또는 Aside 환경을 기준으로 한다. OpenRouter의 유료 API를 사용한다.

## 실행

압축을 푼 디렉터리에서 실행한다. DOT_ENV에는 LLM_API_KEY=값 한 줄이 담긴 별도 파일의 경로를 지정한다.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m playwright install ffmpeg
export DOT_ENV=/absolute/path/to/key.env
python launch.py pulse
python launch.py sudoku
```

macOS에서 Aside를 쓰려면 실행 전에 아래와 같이 설정한다. `BROWSER_EXECUTABLE`을 지정하지 않으면 Chrome을 사용한다.

```sh
export BROWSER_EXECUTABLE=/Applications/Aside.app/Contents/MacOS/Aside
export DOT_ENV="$PWD/.env"
python launch.py stable
```

### 실행 결과를 확인하는 DSL 실험 1206

```sh
python launch.py square --parallel-dsl
python launch.py delayed --parallel-dsl
python launch.py paint --parallel-dsl
```

기존 실행 옵션 이름인 `--parallel-dsl`을 유지한다. Chrome과 1206 엔진에서 추론 요청은 한 번에 하나만 진행한다. 생성 중에도 완성된 명령부터 실행하고, 응답이 끝나면 마지막 입력 처리 후 캡처를 시작한 화면과 실행 이력을 다음 요청에 전달한다. 캡처 도중 마지막 입력이 끝났다면 다음 화면을 기다린다. 앱의 렌더링 완료까지 보장하지는 않는다.

전체 이력과 저널은 로컬에 보관한다. 모델에는 캡처 시작 전 결과가 나온 최근 12개 명령과 이후 입력, 해당 명령의 효과 불일치 기록을 보낸다. `start_ms`는 실행기가 입력을 시작한 시각, `receipt_ms`는 결과를 기록한 시각이다. 둘 다 `capture_ms`와 같은 세션 시작 기준 밀리초다.

아래 예시는 컨트롤을 선택하고 두 구간을 따로 드래그한다.

```text
move80,50
click
move220,300
drag
move350,210
release
move350,210
drag
move480,300
release
```

좌표는 전체 화면 기준 0~1000이다. `drag`는 현재 위치에서 버튼을 누르고 `release`는 버튼을 놓는다. 누른 채 여러 번 이동할 수 있다. 좌표 없는 클릭과 드래그는 같은 응답의 이동 위치를 사용한다. `+` 접두사는 사용하지 않는다. 다음 위치를 화면에서 새로 확인해야 하면 응답을 끝낸다.

입력을 제출하기 시작한 응답이 끝날 때까지 다른 응답의 입력은 끼어들 수 없다. 앞선 요청의 입력을 관찰하지 못한 화면에는 기존 의존성 검사를 적용한다. 클릭이나 드래그 해제 등 처리 대기 중인 동작이 4개 쌓이면 다음 동작을 받기 전에 응답을 닫는다. 드래그 중간의 이동은 개수에 포함하지 않는다.

명령이 거부되거나 형식 오류가 나면 해당 DSL 스트림을 닫는다. 조기 종료 시 마지막 사용량 통계가 누락될 수 있다. 누른 상태로 응답이 끊기면 이미 받은 이동 뒤에 해제를 예약한다. 이미 실행된 입력은 되돌리지 않는다.

`wait`는 입력을 보내지 않고 다음 관찰로 넘어간다. 마지막 `plan TEXT`는 계획만 갱신한다. `done EVIDENCE`와 `blocked REASON`은 단독으로만 허용한다. DSL의 완료 근거는 모델의 자체 보고다. 실제 성공 여부는 채점 기록과 마지막 화면을 확인한다.

복구 중에도 종료까지 DSL을 유지한다. 반복 입력이 차단되면 이전 화면에서 만든 계획과 종료 판단을 보류하고 다른 입력은 기존 검사에 넘긴다. 경로 분포 불일치가 확인되면 이전 화면의 미제출 명령도 보류한다. 대기열에 들어간 명령은 유지한다.

### 집 그리기 기본 실험 1206

아래 외부 그림판 설치를 마친 다음 Google Chrome이 설치된 macOS에서 가상 환경을 활성화하고 `python launch.py house1206`을 실행한다. `DOT_ENV`는 위와 같이 지정한다.

이 명령은 `versions/1206`에 보존한 원본 실행 스크립트와 엔진, JS Paint를 사용한다. 도구 모음은 2.5배이고 JSON 요청은 한 번에 하나씩 보낸다. 원본에는 다음 계획 12개 제한이 없다. Chrome 보기 창이 열리며 `BROWSER_EXECUTABLE`, `HEADLESS`, `--dsl`을 지원하지 않는다.

**시간 제한 없이 유료 요청이 계속될 수 있다.** 수동으로 중단하려면 터미널에서 Ctrl+C를 누른다. 창을 닫아도 작업이 계속될 수 있다. 정상 종료 시 출력된 폴더의 `paint-fast-1206/`에서 `end.jpg`, `screen.webm`, `trace.jsonl`을 확인한다.

#### 1206 입력 결과 검증과 복구

첫 요청과 전체 목표를 재검토하는 요청에서는 관찰 내용을 먼저 생성한다. 목표 기준이 정해진 일반 요청에서는 `decision`을 먼저 생성해 완성된 명령부터 실행하고, 그 뒤에 요청 시점의 화면 설명과 다음 계획을 받는다. 뒤쪽 설명이 잘리거나 모순되어도 이미 실행된 입력은 되돌릴 수 없다. 종료는 전체 응답과 관찰 근거를 확인한 뒤에만 허용한다.

`python launch.py house1206`으로 실행하면 입력 결과 검증과 복구가 항상 동작한다. 판단에 사용한 화면을 캡처할 때 아직 전달이 끝나지 않은 이전 요청의 키, 텍스트, 스크롤 입력을 다시 제안하면 실제 전송값을 비교해 중복을 보류한다. 전달 후 캡처한 화면에서 다시 제안하면 허용한다. 같은 응답 안의 반복에는 이 검사를 적용하지 않는다.

`ACK`는 입력 전달, `observed_frame`은 전달 이후 처음 캡처를 시작한 화면 번호다. 드래그의 `path_effect`는 픽셀 변화가 `expected_effect`의 경로 분포와 일치하면 `verified`, 연속 두 화면에서 어긋나면 `contradicted`로 기록한다. 변화가 없거나 다른 입력과 겹쳐 판정하기 어려우면 `unknown`으로 둔다. 모순이 확인되면 `effect_mismatch`를 이력에 남긴다.

다음 정규 요청에 관찰 기록을 전달하고, 확인 전 화면에 근거한 계획 갱신과 종료 판단을 보류한다. 검증기는 명령 순서로 의존성을 추정하거나 대기 중인 입력을 취소하지 않는다. 기존 입력 의존성 검사는 유지한다. 화면 변화만으로 실제 작업의 성공 여부를 확정할 수 없다.

### 1201 과제별 실행 방식

실행기가 과제 이름으로 기본 모드를 한 번 선택한다. 실행 중에는 모드를 바꾸지 않는다. `--dsl` 또는 `--json`으로 직접 선택할 수 있다.

| 과제 | 기본 모드 | 실행 방식 |
| --- | --- | --- |
| pulse, square | DSL | 한 번에 요청 하나, 응답당 한 명령. 클릭이 끝난 뒤 캡처한 화면에서 다음 표적을 찾는다. |
| jspaint, paint, sudoku, delayed, stable, move, vanish | JSON | 추론 요청을 한 번에 하나씩 처리한다. 목표별 근거와 다음 계획을 유지하고 독립적인 입력을 한 응답에 묶는다. |

JSON의 다음 계획 목록은 응답당 최대 12개다. 실행 이력과 전체 목표는 계속 전달한다. 기존 버전에서 기본값으로 실행한 pulse와 square를 재현하려면 `--json`을 명시한다.

```sh
python launch.py pulse
python launch.py pulse --json
python launch.py paint
```

그림판은 원본 ZIP에 빠져 있어 로컬 실험용으로 추가했다. 선, 사각형, 타원, 실행 취소를 제공한다. 주택 그리기 목표는 `goals/paint`에 있다. 제한 시간은 90초다. 실행 후 `end.jpg`에서 각 요소의 위치와 연결을 확인한다. 그림판에는 자동 채점 기능이 없다.

실험용 `PAINT_ANCHORS=1 python launch.py paint`는 JSON 모드에서 실행이 확인된 드래그 경로를 현재 화면과 대조한다. 가로·세로 이동량이 각각 80 이상이고 중간 9개 지점 중 8개 이상이 어두우면 해당 선 위의 좌표를 모델에 알려 준다. 흰 바탕에 진한 선을 쓰는 이 그림판에 맞춘 방식이다. 중복 입력과 지연이 관찰돼 기본값은 꺼짐이다.

DSL 모드는 `click 363,668`, `move 100,200`, `drag 100,200 300,400`, `key Enter`, `text 5`, `wait`, `done 화면에서 확인한 근거`를 지원한다. 줄바꿈이나 정상 종료 신호가 오면 명령을 검증한다. 화면 관찰과 입력 실행은 계속 독립적으로 진행한다. 클릭 후에는 입력 처리가 끝난 뒤 캡처를 시작한 화면으로 다음 추론을 요청한다. 앱의 처리 결과는 화면에서 다시 확인해야 한다. `done`은 모델의 완료 판단이므로 실제 점수는 `grade.jsonl`에서 확인한다.

### 외부 그림판 실험

[JS Paint](https://github.com/1j01/jspaint) 원본을 한 번 설치한다. 앱 파일은 이 저장소에서 제외한다. 아래 명령은 실험에 사용한 커밋의 파일만 복사한다.

```sh
mkdir -p runs/external
git init -q runs/external/jspaint
git -C runs/external/jspaint fetch --depth=1 https://github.com/1j01/jspaint.git 53be67ab8c47cc0d2168899e7481bc04839c4c81
mkdir apps/jspaint && git -C runs/external/jspaint archive FETCH_HEAD | tar -xf - -C apps/jspaint
```

`python launch.py jspaint`로 실행한다. 앱은 외부 통신이 차단된 새 브라우저 환경에서 열린다. 모델은 화면을 보고 도구와 색을 직접 고른다. `goals/jspaint`의 증기기관차 과제는 120초 동안 진행하며 모델이 먼저 완료를 선언할 수 있다. 최종 화면에서 차체와 운전실의 윤곽과 채색, 창문, 굴뚝과 연기 두 개, 바퀴 세 개와 노란 축, 배경을 확인한다. 자동 채점은 없다.

증기기관차 과제에서는 왼쪽 도구 모음과 도구 옵션을 CSS로 2배 확대한다. 캔버스 크기와 하단 색상표는 유지하고 캔버스 시작 위치는 오른쪽으로 이동한다. 앱 소스는 변경하지 않는다.

### 실행 기록

기존 게임은 stable, move, vanish, delayed, square 중 하나를 인자로 준다. 예를 들어 python launch.py delayed --signal C 로 시작한다. pulse는 60초 경기와 종료 처리 여유 3초를 두며 paint는 90초, jspaint는 120초, 그 외 과제는 45초다. 게임은 1000×1000 화면에서 실행하고 별도 창에 실시간으로 표시한다. 이 창은 보기 전용이며 창 크기를 바꿔도 게임 좌표는 유지된다. 창 없이 실행하려면 `HEADLESS=1`을 지정한다. runs 아래 출력 폴더에 process.log, 실행 하위 폴더에 screen.webm, end.jpg, grade.jsonl, trace.jsonl이 저장된다. 같은 게임을 다시 실행하면 새 폴더가 생긴다.

첫 pulse와 sudoku 실행 후 python inspectgame.py 로 채점 기록을 확인할 수 있다. render.py와 save.py는 1202 당시 영상의 첫 클릭에 맞춘 보조 자료다. 재실행 영상은 screen.webm에서 확인한다. versions/1201 안의 과거 감사·실험용 파일은 이전 로그나 별도 앱이 필요할 수 있다. 과거 로그, API 키, 설치된 라이브러리와 브라우저는 제외했다.
