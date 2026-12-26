# I Am Not Skydive — Real-time Computer Use Agent

I Am Not Skydive (`iamnotskydive`) is an experimental real-time computer-use agent that explores Skydive-like behavior with off-the-shelf vision-language models. Screen observation, model inference, and GUI execution run independently; newer observations can guide subsequent actions while earlier actions are in progress. The runtime adapts inference concurrency to screen activity and prioritizes movement commands based on newer observations. It is a behavioral reproduction experiment, not an official Skydive implementation or a claim about its internal architecture.

launch.py의 Terra 기본 실행은 멈춘 화면에서는 한 번에 하나씩, 움직이는 화면에서는 최소 250ms 간격으로 겹쳐서 요청하며 앞선 응답이나 이동을 기다리지 않는다. 1201 엔진과 기존 Qwen 실행 경로도 보존한다. macOS, Python 3.12, Google Chrome 또는 Aside 환경을 기준으로 한다. Terra 기본 실행은 OpenAI, 나머지는 OpenRouter의 유료 API를 사용한다. OpenRouter로 Terra를 쓰려면 `TERRA_WS=0`을 지정한다.

## 실행

압축을 푼 디렉터리에서 실행한다. DOT_ENV에는 LLM_API_KEY=값 한 줄이 담긴 별도 파일의 경로를 지정한다.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m playwright install ffmpeg
export DOT_ENV=/absolute/path/to/key.env
python launch.py pong
python launch.py sudoku
```

Pong은 모델이 START GAME 버튼을 누르면 시작한다. 첫 요청 후 시작 대기와 클릭 이후 실행에 각각 65초를 허용한다. 경기의 8서브 시간과 판정 기준은 그대로다. 별도 옵션 없이 `python launch.py pong`으로 실행한다.

1206 줄 단위 DSL은 `openai/gpt-6.1-terra`를 사용한다. 기본 설정에서는 화면에 따라 방식을 바꾼다(`SKYDIVE_ADAPTIVE=1`). 멈춘 화면은 한 번에 하나씩, 움직이는 화면은 동시에 4개까지 추론한다. 요청 한 번의 입력은 2만 토큰 이하이고, 촘촘히 요청할수록 분당 100만 토큰에 맞춰 더 작아진다(0.25초 간격이면 약 4,200토큰, 화면 2장). 넘으면 오래된 화면부터 번호와 시각만 남기며, 모델은 `history item 번호`로 그 화면을 다시 볼 수 있다. 과제의 첫 요청만 `high`로 추론하고, 명령 뒤에 전체 목표와 순서를 `plan` 한 줄로 남긴다. 이후 요청은 추론 없이 바로 답한다. 이동은 나오는 즉시 실행하며 더 최신 화면을 본 이동이 이긴다. 과제별로 1~3판씩 확인한 결과는 스도쿠 완성(10초), 핑퐁 8/8, 1.2초마다 바뀌는 표적 클릭 34/48, 외부 Breakout 원래 속도 85/100(5판, 판마다 12~23개)이다. 집 그리기(`house1206`)는 12초에 완성했다. 늘 250ms마다 겹쳐 요청하던 이전 기본값은 `SKYDIVE_ADAPTIVE=0 SKYDIVE_PREDICT_HOLD=0`으로 선택한다. 이력을 전부 유지하는 단일 추론은 `SKYDIVE_REQUEST_OVERLAP=0 python launch.py pong`으로 선택하며, 이때도 앞선 입력의 실행 결과를 기다리지 않는다. 이전 단일 추론은 `SKYDIVE_REQUEST_OVERLAP=0 SKYDIVE_NO_WAIT=0 RECENT_INPUT_TIMING=0 SKYDIVE_ACCUMULATE_IMAGES=paired python launch.py pong`, 구조 C는 `SKYDIVE_REQUEST_OVERLAP=0 SKYDIVE_NO_WAIT=0 RECENT_INPUT_TIMING=0 SKYDIVE_ACCUMULATE_IMAGES=0 SKYDIVE_LINE_TIMEOUT=0 python launch.py pong`으로 선택한다.

이전 Qwen 줄 단위 DSL은 `INPUT_CONTRACT=legacy python launch.py pong --parallel-dsl`로 실행한다. 이전 사각형 과제는 `python launch.py square --dsl`, 이전 스도쿠와 집 그리기는 각각 `python launch.py sudoku --json`, `python launch.py house1206 --json`으로 실행한다.

macOS에서 Aside를 쓰려면 실행 전에 아래와 같이 설정한다. `BROWSER_EXECUTABLE`을 지정하지 않으면 Chrome을 사용한다.

```sh
export BROWSER_EXECUTABLE=/Applications/Aside.app/Contents/MacOS/Aside
export DOT_ENV="$PWD/.env"
python launch.py stable
```

### Qwen 1206 모드

Qwen 모드는 `qwen/qwen4-35b-a3b`를 사용한다. 실행할 때 한 가지 모드를 고르면 해당 프로세스에서만 적용된다.

| 명령 | 동작 |
|---|---|
| `python launch.py pong --qwen` 또는 `python launch.py house1206 --qwen` | Git 커밋 `c007361`의 1206 엔진을 실행 폴더에 풀어 사용한다. 추론 요청은 최소 700ms 간격으로 한 번에 하나씩 보내고 구조화된 JSON에서 읽은 명령은 스트리밍 중 실행한다. 핑퐁은 현재 게임과 채점기를 사용한다. 해당 Git 이력이 필요하다. |
| `python launch.py house1206 --qwen-parallel` 또는 `python launch.py pong --qwen-parallel` | Git 커밋 `5d9f9f8`의 1206 엔진을 실행 폴더에 풀어 병렬 JSON을 재현한다. 최소 요청 간격 700ms, 최대 2개 추론과 당시의 화면 분석을 사용한다. 해당 Git 이력이 필요하다. 핑퐁은 현재 과제와 채점기를 사용한다. |
| `python launch.py pong --qwen-json` | 구조 C의 단일 추론과 화면 이력을 사용한다. 현재 이미지의 픽셀 좌표로 행동 하나당 JSON 객체 한 줄을 전송한다. 설명과 계획은 요구하지 않는다. 빈 응답은 관찰을 계속하고, 완료할 때는 `done`과 `evidence`를 보낸다. |
| `python launch.py house1206 --qwen-e` | Qwen E 실험용. 직전 관찰과 실행 중간 화면, 현재 화면을 사용한다. [Qwen4 비사고 모드 권장값](https://huggingface.co/Qwen/Qwen4-35B-A3B)과 [Qwen GUI 예시](https://github.com/QwenLM/Qwen3-VL/blob/main/cookbooks/utils/agent_function_call.py)를 적용했다. 한 번에 제스처 하나를 JSONL로 요청하는 것은 이 프로젝트의 선택이다. |
| `python launch.py house1206 --qwen-dsl` | Terra의 시스템 프롬프트, 현재 이미지의 픽셀 좌표, 스트리밍 DSL과 구조 C를 사용한다. 아래 동작은 Qwen DSL에만 적용된다. |

- 마지막 입력이 `click` 또는 `release`이면 실행 결과가 나온 뒤 캡처를 시작한 화면으로 다음 추론을 진행한다. 화면에 효과가 이미 반영됐다는 보장은 없다. 이동의 실행과 추론은 계속 겹칠 수 있다.
- 한 응답에서 `drag`를 포함한 동일 명령 묶음이 연속 두 번 나오거나 드래그 묶음이 네 개에 도달하면 해당 `release`까지 접수하고 스트림을 닫는다. 묶음은 응답 시작 또는 직전 `release` 다음부터 센다. 이후 명령은 이력에 넣거나 자동 재실행하지 않는다. `drag_checkpoint`는 재관찰을 위한 실험 기준으로, 의도한 반복도 끊을 수 있다.
- 성공한 이동 명령에는 좌표를 출력할 때 사용한 이미지 크기 `source_screen`을 함께 보낸다. 현재 화면 크기는 `latest.screen`에 따로 표시한다.
- 같은 응답 또는 같은 응답 묶음이 연속 두 번 이상 반복되면 관찰에 `repeated_output`을 넣는다. `turns_per_cycle`은 한 주기의 응답 수, `cycles`는 반복 횟수다. 빈 응답에서 연속성을 끊는다. `same_final_image`는 매 주기 시작 시점의 최종 이미지 데이터와 현재 이미지가 모두 동일한지 표시한다. 해상도만 달라도 false가 될 수 있다. 반복 구간은 해당 요청에 한해 마지막 한 주기의 모델 출력만 보내며 기존 관찰과 원본 로그를 보존한다. 같은 출력도 화면 크기에 따라 다른 위치를 가리킬 수 있고 반복만으로 입력 성공을 판단하거나 명령을 차단하지 않는다.

`QWEN_OBSERVE=1 python launch.py house1206 --qwen-dsl`은 관찰과 판단을 한 줄 JSON으로 받은 뒤 같은 응답의 두 번째 줄부터 DSL을 실행한다. 첫 줄의 `visible`, `criteria`, `future`는 기존 목표 검증과 계획 갱신 경로로 보낸다. 다음 요청에는 평가 항목 이름과 남은 계획을 포함한다. 첫 관찰과 완료 시점에는 평가 항목이 필요하며, 중간 관찰에서는 빈 목록을 허용한다. 관찰만 보내거나 빈 응답을 보내면 다음 화면을 기다린다. 관찰 검증에 실패하면 뒤따르는 입력을 실행하지 않는다. DSL의 이미지 픽셀 좌표와 프레임 공급 규칙을 유지한다. 기본값은 꺼짐이고 두 옵션을 함께 켜면 `QWEN_OBSERVE`가 우선한다.

`QWEN_INTENT=1 python launch.py house1206 --qwen-dsl`은 각 동작 앞에 목적을 `intent TEXT` 한 줄로 쓰도록 요청하는 실험이다. 기본값은 꺼짐이다. 목적은 응답 원문에 남고 입력으로 실행되지 않는다. 누락해도 유효한 명령은 실행한다. 한 응답 안의 드래그 반복 검사는 목적을 제외하고, 응답 간 원문 비교에는 목적이 포함된다.

`QWEN_OBSERVE=1 QWEN_HELD_BUTTONS=1 python launch.py house1206 --qwen-dsl`은 캡처 시작 시 실행기가 보유한 마우스 버튼을 `latest.held_buttons`로 전달한다. 빈 목록은 보유한 버튼이 없다는 뜻이다. 기록이 없는 프레임에서는 필드를 생략한다. 기본값은 꺼짐이며 버튼 유지와 해제 동작은 그대로다.

`QWEN_DECISION=1`은 Qwen 하이브리드에서 관찰 JSON의 `decision`을 검사한다. `act`에는 같은 응답에서 뒤따르는 DSL 명령이 하나 이상 필요하다. 누락되면 다음 관찰의 `previous_format_error`에 사유가 전달된다. `observe`는 입력 없이 다음 화면을 요청하며, `done`은 관찰에 적힌 근거와 기존 완료 검증을 사용한다. 두 경우 모두 JSON 뒤에 명령을 붙이지 않는다. 완전히 빈 응답도 기존처럼 재관찰로 처리한다. 기본값은 꺼짐이다.

`QWEN_BATCH=1`은 위 하이브리드 모드에서 화면에 보이는 독립 동작을 한 응답에 묶도록 요청한다. 기존 드래그 재관찰 기준은 유지한다. 요청 겹침은 별도로 `SKYDIVE_REQUEST_OVERLAP=1`로 켠다.

`--qwen`은 실행 폴더의 단일 JSON 엔진에 `qwen_motion.md` 지침과 구조 C의 화면 선별을 적용한다. 직전 관찰 1장, 입력 요청 이후 달라진 중간 화면 최대 2장, 최신 화면 1장을 시간순으로 제공한다. 각 이미지 앞에 프레임 번호와 실행 시작 기준 캡처 시각(ms)을 표시한다. 모델이 직접 움직임을 추정하며 실행기는 속도나 도착점을 제공하지 않는다. `visual_context` 로그에서 요청별 프레임 번호를 확인할 수 있다.

`QWEN_NO_GEOMETRY=1 python launch.py house1206 --qwen`은 JSON 요청에서 자동 사각 영역과 인접 모서리 좌표 계산을 생략한다. 실행 이력과 화면 변화 피드백은 유지한다.

다른 과제에서도 같은 옵션을 쓸 수 있다. 두 옵션은 `INPUT_CONTRACT` 환경 변수보다 우선하며 다른 출력 형식 옵션과 함께 쓸 수 없다. `house1206`은 기본 시간 제한이 없으므로 유료 요청을 중단하려면 Ctrl+C를 누른다.

### 이전 명령의 실행 지연을 전달하는 1206 JSON 실험

기본값은 꺼짐이다. `RECENT_INPUT_TIMING=1 python launch.py house1206 --json`으로 켠다. 이 옵션은 모델을 바꾸지 않는다.

`previous_input_timing`은 이전 요청에서 준비된 최근 명령 최대 5개의 캡처 시작, 명령 준비, 실행 시작, 실행기 결과 수신 시각을 세션 시작 기준 밀리초로 제공한다. 확인되지 않은 시각은 생략한다. 결과 수신은 화면 반영을 보장하지 않는다. 캡처부터 실행 시작까지의 표본 수와 최솟값·중앙값·최댓값을 함께 보내며, 표본이 3개 미만이면 `few_samples`를 표시한다. 첫 요청에는 표본 수가 0이고 지연값은 없다.

### 실행 결과를 확인하는 DSL 실험 1206

```sh
python launch.py square --parallel-dsl
python launch.py bricks --parallel-dsl
python launch.py delayed --parallel-dsl
python launch.py paint --parallel-dsl
python launch.py house1206 --jsonl
```

레거시 형식을 비교하려면 INPUT_CONTRACT=legacy로 설정하고 같은 과제에서 `--parallel-dsl`과 `--jsonl`을 번갈아 쓴다. `--jsonl`은 한 줄에 JSON 객체 하나를 받고 줄이 완성되면 기존 실행기로 전달한다. 화면, 대화 이력, 실행과 추론의 중첩 조건은 같다. `--json`은 기존 판단·관찰 스키마를 사용하는 별도 실행 방식이다.

```jsonl
{"action":"click","x":80,"y":50,"prediction":{"expected":"Tool selected","unchanged":"Document intact"}}
```

동작은 `click`, `move`, `drag`, `key`, `type`, `scroll`, `inspect`를 지원한다. 드래그에는 시작점 `x,y`, 끝점 `toX,toY`와 `expected_effect`를 쓴다. 계획은 `{"action":"plan","value":"..."}`, 대기는 `{"action":"wait"}`, 종료는 `{"action":"done","evidence":"..."}`로 표현한다.

기존 실행 옵션 이름인 `--parallel-dsl`을 유지한다. Chrome과 1206 엔진에서 추론 요청은 한 번에 하나만 진행한다. 생성 중에도 완성된 명령부터 실행한다. 마지막 입력 하나가 남으면 새 프레임으로 다음 추론을 한 번 앞당길 수 있다. `inputs_unfinished_at_capture`는 캡처 시작 시점에 처리가 끝나지 않은 입력 번호다. 결과에 의존하는 행동은 새 관찰을 기다린다.

앞당긴 추론의 첫 입력은 이전 입력의 전달 결과와 그 이후 캡처한 화면을 확인한 뒤 실행한다. 이전 입력이 실패했거나 관찰 이후 큰 화면 변화가 감지되면 제안을 폐기한다. 이때 독립적인 포인터 동작만 허용하며 중복 입력과 미완료 상태의 종료를 계속 차단한다. 입력 전달이 확인돼도 앱의 렌더링이 끝났다는 보장은 없다.

전체 이력과 저널은 로컬에 보관한다. DSL 행동 요청은 이전 행동 턴의 텍스트와 모델 출력 원문을 순서대로 이어 붙인다. 이전 화면은 제외하고 최신 화면 한 장만 보낸다. 이전 출력에는 실행되지 않은 제안도 있으므로 실제 전달 여부는 실행 결과로 확인한다.

각 턴의 상태에는 목표, 입력 상태, 캡처 시작 전 결과가 나온 최근 12개 명령과 이후 입력이 포함된다. 캡처 종료와 판단 시점의 입력 상태는 직전 상태와 달라졌을 때만 추가한다. `start_ms`는 입력 시작, `receipt_ms`는 실행 결과 기록, `capture_ms`는 캡처 시작, `current_ms`는 판단 준비 시각이다. 모두 세션 시작 기준 밀리초다. 계획, 실패·보류 피드백, 움직임 정보는 있을 때만 보낸다.

아래 예시는 두 구간을 따로 드래그한다. 같은 응답에서 이어지는 명령은 줄이 완성되는 즉시 처리한다. 예측 없이 실행 명령만 보내는 방식도 지원한다.

`expect 예상 변화 | 유지할 상태`는 바로 다음 입력 하나의 예측만 기록한다. 예측 문장은 과거 모델 출력에 남고, 현재 상태에는 예측 문장과 효과 불일치 기록을 따로 넣지 않는다.

실시간 포인터 추적에서는 `move350,620`처럼 좌표 한 줄만 보낸다. 1206 DSL에서 버튼이 올라와 있고 최소 이동 시간이 0이면 예측이 없는 이동은 중간 좌표를 생략한다. 경로가 중요한 경우에는 드래그를 사용한다.

레거시 모드에서만 이동 후 화면 변화가 있을 때 `motion_cues`로 특징점의 위치와 초당 속도 추정치를 최대 6개 제공한다. `INPUT_CONTRACT=skydive`는 모델용 운동 힌트를 계산하거나 전달하지 않는다. 이전 실험의 `SKYDIVE_NO_CUES` 값과 무관하다. 선택형 화면 연속성 검사는 실행기 내부에서만 동작한다.

```text
expect First segment appears | Existing marks stay
drag 220,300 350,210 along_path
expect Second segment appears | First segment stays
drag 350,210 480,300 along_path
```

기존 DSL에서 좌표는 전체 화면 기준 0~1000이다. 한 줄짜리 드래그는 시작점, 끝점, 예상 변화 범위(`along_path`, `beyond_path`, `other`)를 받는다. 기존 `moveX,Y` → `drag` → `moveX,Y` → `release` 방식도 지원한다. `+` 접두사는 사용하지 않는다. 다음 위치를 화면에서 새로 확인해야 하면 응답을 끝낸다.

입력을 제출하기 시작한 응답이 끝날 때까지 다른 응답의 입력은 끼어들 수 없다. 앞선 요청의 입력을 관찰하지 못한 화면에는 기존 의존성 검사를 적용한다. 클릭이나 드래그 해제 등 처리 대기 중인 동작이 4개 쌓이면 다음 동작을 받기 전에 응답을 닫는다. 드래그 중간의 이동은 개수에 포함하지 않는다.

명령이 거부되거나 형식 오류가 나면 해당 DSL 스트림을 닫는다. 조기 종료 시 마지막 사용량 통계가 누락될 수 있다. 누른 상태로 응답이 끊기면 이미 받은 이동 뒤에 해제를 예약한다. 이미 실행된 입력은 되돌리지 않는다.

확대 화면은 요청 직후 한 번만 제공한다. 새 입력이 승인되기 전까지 차단된 동작 중 최근 세 종류의 대상과 횟수, 사유를 `withheld_inputs`로 전달한다. 마지막 동작이 두 번 이상 차단되면 모델에 보내는 계획을 비워 다른 방법을 찾도록 한다. 계획만 출력한 다음에는 계획을 생략하고 명령이나 상태를 바로 보내도록 요청한다.

`plan TEXT`는 명령 앞이나 뒤에 한 번만 쓴다. `done EVIDENCE` 앞에는 `plan`을 한 번만 허용한다. 이때 계획은 갱신하지 않는다. 입력 명령이나 `expect`와 종료 선언을 한 응답에 섞을 수 없다. `wait`는 단독으로만 허용하며 입력 없이 다음 관찰로 넘어간다. 형식 오류가 나면 해당 줄에서 실행을 멈추고 다음 요청에 `previous_format_error`를 전달한다.

1206 DSL의 `inspect`는 입력 없이 다음 전체 화면을 창 원본 크기로 보낸다. 기존 `inspect X,Y`도 전체 화면을 요청한다. 브라우저 창은 1376×890이고, 평소에는 이를 1024×660, JPEG 품질 60으로 줄여 보내며 상세 관찰은 1376×890을 그대로 쓴다. 기존 모드에서는 창 크기와 0~1000 입력 좌표는 유지한다. 캡처 실패 시 `detail_fallback`을 기록하고 기본 해상도로 관찰한다. 고정 해상도 이미지나 캔버스의 원래 픽셀보다 더 세밀한 정보는 복원할 수 없다.

1206 DSL에서 `done EVIDENCE`는 모델이 화면을 보고 내린 완료 판단이다. 정상적으로 끝난 응답에 대해 기존 입력 상태와 화면 변경 검사를 거쳐 종료한다. 추가 화면 캡처나 별도 모델 검증을 요청하지 않는다. 실제 결과는 최종 화면과 로그에서 확인할 수 있다.

복구 중에도 종료까지 DSL을 유지한다. 반복 입력이 차단되면 이전 화면에서 만든 계획과 종료 판단을 보류하고 다른 입력은 기존 검사에 넘긴다. 경로 분포 불일치가 확인되면 이전 화면의 미제출 명령도 보류한다. 대기열에 들어간 명령은 유지한다.

#### 1206 줄 단위 DSL의 입력 계약

launch.py의 줄 단위 DSL은 기본적으로 `INPUT_CONTRACT=skydive`를 사용한다. `INPUT_CONTRACT=legacy`를 선택하면 Qwen을 사용한다. 위의 좌표 드래그는 한 동작으로 끝난다. `moveX,Y` 다음의 `drag`는 같은 응답에서 이동과 해제가 필요하고, 응답이 끊기면 자동 해제를 예약한다.

`INPUT_CONTRACT=skydive python launch.py house1206 --parallel-dsl`로 재현 모드를 선택한다. JSON과 JSONL에는 적용할 수 없다. 두 모드는 같은 줄의 의미를 자동으로 바꾸지 않는다. Pong은 `INPUT_CONTRACT=skydive python launch.py pong --parallel-dsl`로 실행한다.

- 단일 화면에서는 현재 그림의 픽셀 좌표를 사용한다. 왼쪽 위는 (0,0)이고 가로·세로 크기 미만의 정수를 쓴다. `inspect`로 확대된 그림에서는 확대된 픽셀, 일반 그림으로 돌아오면 일반 픽셀을 쓴다. `move668,595` 다음 줄에 `click`을 쓰면 현재 위치에서 클릭한다.
- 커서는 그림에 표시한다. `latest`에는 화면 크기와 캡처 당시 수정 키만 담는다. 성공한 입력은 `confirmed_commands`에 시작 시각과 명령으로 표시한다. 입력칸에 포커스가 없을 때 넣은 글자에는 `text_field_focused: false`를 붙인다. 입력은 막지 않으며, 다른 출처의 프레임처럼 확인할 수 없으면 적지 않는다. 실패·중단 결과와 사용자 개입 알림은 따로 전달한다. 실행기 상세 상태와 결과 시각은 내부 기록에 남긴다.
- 명령만 출력하거나 빈 응답으로 다음 관찰을 요청할 수 있다. 나중에도 필요한 새 관찰이 있을 때만 입력 명령 뒤에 `plan`으로 시작하는 한 줄을 남기도록 안내한다. 이 줄은 실행 입력이 아니며 모델 응답 이력에 남는다.
- 직전 관찰 그림과 현재 그림 사이에 첫 입력 예약부터 다음 추론까지 바뀐 중간 화면을 최대 두 장 추가한다. 캡처 시각순으로 배치하고 현재 그림의 픽셀로 조작한다. 입력 완료 전 캡처로 추론을 시작하면 남은 실행 구간도 계속 관찰한다. 중간 그림은 한 요청에서만 보내고 더 오래된 대화는 텍스트로 참조한다. 이 범위는 재현 구현에서 정한 값이다.

- 재현 모드의 `current_utc`는 요청 준비 시점의 UTC 벽시계다. 경과 시간은 같은 세션의 단조 시각끼리 계산한다. `browser_capture_rtt_ms`는 기본 스크린샷 요청부터 JPEG 수신까지의 왕복 시간이다. 브라우저 처리와 인코딩을 포함하고 추가 inspect 캡처는 제외한다. 프레임 연령에 이미 포함되며 API 지연이나 순수 네트워크 지연을 나타내지 않는다. 측정값이 없으면 생략한다. `receipt_ms`는 실행기 내부에 남긴다.
- `RECENT_INPUT_TIMING=1`이면 관찰에 `input_delay_ms`를 넣는다. 화면 캡처 시작부터 그 화면을 본 응답의 첫 명령이 실행되기 시작할 때까지 걸린 시간이며, 최근 5개의 중앙값이다. 실행되지 않고 교체된 이동은 세지 않고, 표본이 3개보다 적으면 생략한다. 이때 시스템 프롬프트는 지연을 직접 추정하라는 설명 대신 이 값을 쓰라고 안내한다. launch.py의 Terra 기본값이며 `RECENT_INPUT_TIMING=0`으로 끈다.
- 재현 모드의 `drag`와 `drag left`는 현재 위치에서 왼쪽 버튼을 누른다. `right`와 `middle`도 지원한다. 좌표를 붙인 드래그는 거부한다. `hold Shift` 등 수정 키와 기존 단일 키를 누를 수 있다. 응답 종료, 화면 관찰, 이동, 대기를 거쳐 유지하며 `release`로 세션이 누른 키와 버튼을 모두 놓는다. 세션 종료 시에도 정리한다.
- 시스템 프롬프트는 실행기의 키와 버튼 목록을 사용한다. 독립된 드래그마다 `move → drag → move → release`를 한 줄씩 보낸다. 다시 `drag`를 보내도 버튼은 계속 눌려 있다. 재현 모드에서 실행 대기열이 가득 차면 다음 입력을 받기 전에 자리가 날 때까지 기다린다. `release`는 이 용량 제한에서 제외한다.
- `sleep[MS]`는 실행 순서가 왔을 때부터 상대 대기한다. 생략 시 32ms, 허용 범위는 0~10000ms이고 `sleep12.5`처럼 소수를 쓸 수 있다. 실제 타이머 정밀도는 보장하지 않는다. 두 모드의 `wait`는 입력 없이 다음 관찰로 넘어간다.
- 테스트에서는 같은 이벤트 루프에서 `await session.user_input(scope)`으로 개입을 알린다. 기본 설정에서는 실제 사용자 입력을 수집하지 않는다. `pointer`는 클릭과 버튼 누르기 시작에, `keyboard`와 `all`은 키보드와 마우스 입력에 적용한다. 후자는 유지 중인 입력도 해제한다. 이미 실행된 부분은 남고 중단 결과는 `interrupted`, `code=user_input`으로 전달한다. 충돌하지 않는 대기열 입력은 계속될 수 있다. 재시도 전 새 화면과 의도를 확인하도록 안내하며 자동 재시도하지 않는다.
- 개입 알림은 유휴 상태에도 다음 관찰에 나타난다. 같은 범위의 `since`를 유지하고 `latest`를 갱신한다. 테스트 공급자가 `session.clear_user_input(scope)`로 표시를 종료한다. 실제 제품의 표시 기간은 미확인이다. 시각은 세션 시작 기준 단조 시계의 ms다. `start_ms`는 실행 시작, `receipt_ms`는 실행기 결과이며 화면 반영 시각은 알 수 없다. 내부 로그의 `capture_ms`와 `inputs_unfinished_at_capture`를 함께 확인한다.

재현 모드는 정상 종료된 빈 응답을 새 관찰 요청으로 처리한다. 스트림 종료 표시와 `finish_reason=stop`이 모두 필요하다. 아무 입력도 예약하지 않고 기존 hold를 유지한다. 모델에 `plan`이나 `expect`를 요구하지 않으며 기존 문법은 허용한다. `move473,900`과 `moveX473,900`을 같은 좌표로 읽는다. 숫자가 없는 `moveX,900`은 거부한다. 재현 파서는 모델 호환을 위해 `move 473 900`도 같은 범위 검사 후 허용한다. 공백 문법은 실제 Skydive에서 확인되지 않았다.

#### 시각과 작업 이력

아래 문법·시간 단위·저장 범위는 1206 재현 모드에서 선택한 규칙이다.

- `wait 2500.5`는 세션의 `current_ms`가 2500.5에 도달할 때까지 대기한다. 이미 지났으면 바로 진행한다. `sleep2500`은 실행 순서가 왔을 때부터 2500ms를 센다. 둘 다 hold를 유지한다. 마지막 명령이 절대 대기라면 대기가 끝나고 캡처한 화면으로 다음 추론을 시작한다. 인자 없는 `wait`는 기존 다음 관찰 요청이다.
- 메모나 이력 명령은 응답 한 줄에 단독으로 쓴다. 스트림이 정상 종료되면 처리하며 다음 관찰의 `task_result`에서 결과를 확인한다. 마우스·키보드 실행 이력에는 넣지 않는다.
- `memo write phase 지붕 완료`, `memo append phase 창문 확인 필요`, `memo list`, `memo read phase`, `memo search 지붕`을 지원한다. 이름은 문자·숫자·밑줄·점·하이픈 최대 64자, 한 번에 2048자, 메모당 4096자다. write는 덮어쓰고 append는 줄을 추가한다. 목록은 최대 32개다.
- `history items`, `history search Shift`, `history item 3`은 목표와 원문 응답을 검색한다. 목록은 최근 8개, 본문은 목록에서 256자, 단건에서 4096자까지다. 미실행·중단된 출력도 있으므로 실행 결과와 화면을 따로 확인한다.
- 기본 메모는 실행 폴더의 `notes.sqlite3`에 저장하고 이력은 현재 대화에서 찾는다. 실행을 넘어 이어갈 때만 운영자가 `SKYDIVE_TASK_DB`에 같은 작업 전용 SQLite 파일의 절대 경로를 지정한다. 상위 폴더는 미리 준비한다. 목표·원문 응답과 메모가 로컬에 평문으로 남고 조회한 정보가 모델 요청에 포함될 수 있다. 비밀정보를 기록하거나 서로 다른 작업에서 공유하지 않는다. 이전 스크린샷과 브라우저 상태는 복원하지 않는다.

재현 모드의 `command_results`에서 `stale_context`는 관찰이나 실행 이력이 바뀌어 해당 제안을 건너뛰었다는 뜻이다. 앞선 입력은 이미 실행됐을 수 있다. 누를 자리의 모습이 모델이 본 화면과 달라져 누르지 않은 클릭과 그 뒤에 취소된 명령도 `stale_context`로 전달하고, 그 클릭은 이유와 함께 `withheld_inputs`에 넣는다. `SKYDIVE_APPEND_HISTORY=1`이면 이렇게 건너뛴 명령은 한 요청에서만 알리고 다음 요청부터 뺀다. 최신 화면에서 대상과 의도를 확인한 뒤 재시도 여부를 결정한다. 캡처 당시 미완료 입력과 중복된 경우는 `pending_at_capture`, 사용자 개입은 NACK로 구분한다. 이 구분은 재현 쪽의 설계다.

다음 옵션은 재현 모드에서만 사용하며 launch.py의 Terra 기본값은 `TERRA_WS`, `SKYDIVE_REQUEST_OVERLAP`, `SKYDIVE_NO_WAIT`, `SKYDIVE_NEWER_MOVE`, `SKYDIVE_REPLACE_QUEUED_MOVE`, `SKYDIVE_APPEND_HISTORY`, `SKYDIVE_LINE_TIMEOUT`, `RECENT_INPUT_TIMING`, `SKYDIVE_ADAPTIVE`, `SKYDIVE_PREDICT_HOLD` 활성화와 `SKYDIVE_REQUEST_INTERVAL_MS=250`, `SKYDIVE_HISTORY_MAX=2`, `SKYDIVE_ACCUMULATE_IMAGES=latest`다. 마지막 두 옵션은 `SKYDIVE_REQUEST_OVERLAP`, `SKYDIVE_NO_WAIT`, `SKYDIVE_APPEND_HISTORY` 중 하나라도 끄면 켜지 않는다. 아래의 기본 OFF는 엔진을 직접 실행할 때의 값이다.

| 옵션 | 바뀌는 부분 |
|---|---|
| `SKYDIVE_SPLIT_OBSERVATIONS=1` | 한 요청에서 그림마다 별도 user 메시지를 사용한다. 이미지 선택, 시각 라벨, 텍스트 순서와 추론 일정은 그대로 둔다. 이전 그림이 빠진 텍스트 전용 메시지도 유지한다. 로컬 대화는 추론 단위로 저장하며 전송 메시지 수는 `split_observations`에 기록한다. `SKYDIVE_ACCUMULATE_IMAGES`와 별개이며 그림마다 새 추론을 호출하지 않는다. |
| `SKYDIVE_ACCUMULATE_IMAGES=paired` | 일반 관찰은 1024×660으로 보낸다. 최신 캡처보다 650ms 이상 앞선 프레임 중 가장 최근 한 장을 시각과 함께 추가한다. 같은 JPEG이거나 이전 프레임이 없으면 생략한다. inspect는 고해상도 한 장을 유지한다. 이전 관찰도 누적되므로 장기 작업에서는 문맥 한도에 유의한다. |
| `SKYDIVE_DELTA_HISTORY=1` | 기본 OFF. paired, latest, full에서 과거 화면만 압축한다. 직전 이미지와 같으면 시각과 동일 표시를 남긴다. 변경 영역이 화면 절반 미만이고 전송량이 줄면 좌상단 픽셀 좌표와 크기를 붙여 PNG로 보낸다. 부분 이미지 7장 뒤 다음 변화나 해상도 변경 시 전체 화면을 보낸다. 현재 요청의 관찰과 저장 원본은 유지한다. 모델이 부분 이미지를 해석해야 하며 토큰 절감은 보장되지 않는다. |
| `SKYDIVE_ACCUMULATE_IMAGES=latest` | 기본 OFF. Terra C에서 추론마다 새 관찰로 최신 화면 한 장만 추가한다. 실행 중간 화면 묶음은 생략하며 빈 응답 뒤에도 이전 관찰과 이미지를 유지한다. 요청 전체 이미지 수는 누적되므로 긴 작업에서는 전송량과 문맥 한도에 유의한다. |
| `SKYDIVE_ACCUMULATE_IMAGES=full` | 기본 OFF. Terra 단일 추론 실험에서 현재 문맥의 과거 user 메시지 전체와 비어 있지 않은 assistant 출력을 순서대로 유지한다. 중간 이미지도 제거하지 않는다. 1 모드의 픽셀 제한이 없어 긴 세션에서는 전송량과 문맥 한도에 유의한다. |
| `SKYDIVE_LINE_TIMEOUT=1` | launch.py의 Terra 기본값. Terra 단일 추론에서 전송 호출부터 4초 안에 첫 줄 경계나 정상 종료를 받지 못하면 해당 요청을 중단하고 다음 관찰로 재판단한다. 보유 입력, 미완료 명령, 작업 결과나 상세 관찰이 있을 때는 적용하지 않는다. 중단된 응답은 빈 응답으로 기록하지 않는다. |

| `SKYDIVE_ACCUMULATE_IMAGES=1` | 과거 관찰과 실행 중간 이미지를 시간순으로 누적한다. 빈 응답 뒤 다음 관찰과 그림·관찰 정보·지시문이 같고 capture_ms와 current_ms만 다르면 최신 관찰만 전송한다. 명령이나 메모를 남긴 턴, 화면이나 실행 결과가 달라진 관찰은 유지한다. 원본 대화 기록은 그대로 남긴다. 과거 이미지 예산은 600만 픽셀이며 각 턴의 화면 크기로 계산한다. 확대 턴의 중간 이미지도 확대 크기로 계산한다. 초과 시 오래된 그림과 해당 그림의 시각 라벨부터 제외하고 관찰 텍스트와 응답은 유지한다. 현재 요청의 새 그림 1~3장은 별도다. 이 예산은 실험용이며 실제 모델 토큰 한도나 Skydive 보존 정책을 의미하지 않는다. |
| `SKYDIVE_NEWER_MOVE=1` | 요청 겹침을 함께 켰을 때만 작동한다. `0`이면 앞 이동이 접수되기 전에 만든 요청의 이동은 버리므로, 앞 이동을 아는 답만 목표를 바꾼다. 캡처 당시 미완료 입력이 없고 키나 버튼을 누르지 않은 상태에서, 요청 중 추가된 입력이 모두 더 이른 요청과 프레임에서 나온 독립 이동이면 개수와 관계없이 최신 요청의 첫 이동을 허용한다. 앞선 이동이 대기 중이거나 실행 중이면 그 뒤에 예약하고 성공 확인 후에만 실행한다. 동일 좌표 중복과 사용자 개입 검사는 유지한다. 스트리밍 중 뒤따르는 명령은 별도로 보류하므로 이동만 실행될 수 있다. |
| `SKYDIVE_EARLY_OBSERVE=1` | 기본 OFF. Skydive 단일 추론에서 응답이 끝나면 여러 입력이 남아 있어도 직전 요청보다 새 프레임으로 다음 추론을 시작할 수 있다. 빈 응답 뒤에도 관찰을 이어간다. 캡처는 앞선 응답이 끝나기 전일 수 있다. `pending_at_capture`와 `pending_now`는 각각 캡처 당시와 요청 구성 당시의 미완료 입력 수다. `withheld_inputs`에는 직전 턴의 보류 대상과 이유를 담는다. 이미 제출한 명령은 유지하고 새 입력의 실행 전 검사도 유지한다. inspect, 절대시각 대기, 반복 복구, Qwen DSL의 클릭·해제 대기는 기존 규칙을 따른다. 병렬 요청 모드에는 적용되지 않는다. |
| `SKYDIVE_RECHECK_EFFECT=1` | 기본 OFF. 이전 화면과 확인된 입력을 바탕으로 예상한 변화가 최신 화면과 일치하는지 비교하도록 안내한다. 빈 응답도 허용하며 별도 상태 기록이나 계획 출력을 요구하지 않는다. |
| `TERRA_CODEX=/path/to/codex-direct` | 기본 OFF. API 키 대신 `codex-direct`의 `src/session.ts`로 ChatGPT 로그인을 써서 Terra를 호출한다. 공식 API가 아니며 ChatGPT 계정의 사용 한도를 쓴다. temperature와 출력 길이 제한은 보내지 않는다. `TERRA_CODEX_MODEL=gpt-6-luna`처럼 다른 모델을 고를 수 있다. |
| `SKYDIVE_PREDICT_HOLD=1` | 기본 OFF. 입력 전에 결과를 예측하고, 보낸 뒤에는 예측이 맞는 동안 그대로 두며, 지금 상태로 목표를 이룰 수 없거나 아직 못 본 결과와 상관없는 일이 남았을 때만 다시 입력하라는 일반 지침을 시스템 프롬프트에 영어로 넣는다. |
| `SKYDIVE_REPLACE_QUEUED_MOVE=1` | 기본 OFF. `SKYDIVE_NEWER_MOVE=1` 조건을 통과한 새 이동이 접수되면 아직 시작하지 않은 단 하나의 대기 이동을 교체한다. 선행 성공을 기다리는 이동과 별도 실행 검사가 있는 경우는 교체하지 않는다. 실행 중인 이동은 기존대로 성공을 기다린다. |
| `SKYDIVE_REQUEST_OVERLAP=1` | 새 프레임으로 최소 700ms 간격에 최대 두 추론 요청을 진행한다. 간격은 로컬 요청 작업을 시작하는 시점 기준이다. 진행 중인 응답은 다음 요청에 포함되지 않는다. 완료된 대화는 요청 번호순으로 정렬한다. 입력 이력이 바뀌면 기존 실행기가 늦은 제안을 보류할 수 있다. 기존 이동 보류 완화 옵션과 독립적이며 느린 추론 교체는 적용하지 않는다. |
| `SKYDIVE_NO_WAIT=1` | 기본 OFF. 단일 추론에서는 클릭·키·드래그를 포함한 앞선 입력이 끝나지 않았어도 다음 추론을 시작하고 새 명령을 바로 접수한다. 접수한 명령은 순서대로 실행하며, 미완료 입력 수를 `pending_at_capture`와 `pending_now`로 알린다. 미완료 입력이 있을 때의 종료 선언은 보류한다. 모델이 마지막에 쓴 `wait ABSOLUTE_MS`는 기다린다. 요청 겹침과 `SKYDIVE_NEWER_MOVE=1`을 함께 켰을 때, 버튼이나 키를 누르지 않은 이동은 앞선 이동의 완료나 앞선 응답의 종료를 기다리지 않는다. 더 최신 화면에서 나온 이동이 이기고, 늦게 도착한 이전 요청의 이동은 버린다. 이때 클릭, 키, 드래그는 앞선 입력의 결과를 확인한 뒤 실행한다. 두 구조 모두 미완료 입력과 중복된 명령은 실행기가 그 줄만 빼고 나머지를 이어서 실행한다. 중복은 커서가 이미 향하는 곳으로의 이동, 같은 위치의 클릭, 같은 위치에서 시작한 같은 버튼의 드래그, 같은 키·텍스트·스크롤이다. |
| `SKYDIVE_ADAPTIVE=1` | 기본 OFF. launch.py의 Terra 기본값 위에서 화면에 따라 추론 방식을 바꾼다. 화면이 멈춰 있으면 한 번에 하나씩 추론한다(작업). 이때 `wait`나 빈 답이 오면 화면이 바뀌거나 2초가 지날 때까지 요청을 쉰다(관측). 자기 입력과 무관한 변화가 0.5초 이어지면 겹침 추론으로 바꾸고(추적), 간격은 가장 빠른 물체가 화면의 15%를 움직이는 시간과 새 변화가 생기는 주기의 절반, 그 주기에서 측정한 입력 지연을 뺀 시간 중 가장 짧은 것으로 정하며(`SKYDIVE_REQUEST_INTERVAL_MS`보다 짧거나 답 하나가 걸리는 시간보다 길어지지 않고, 측정이 부족하면 가장 짧은 간격을 쓴다), 1초 동안 변화가 없으면 돌아온다. 입력이 상한을 넘어 오래된 답을 빼더라도 가장 최근의 `plan` 줄이 있는 답은 남긴다. 앞선 입력의 실행 결과를 기다리지 않는다. 추적 중의 클릭, 키, 드래그만 예외로, 앞 입력의 결과 화면을 본 뒤 실행한다. 전환은 `pace`로 기록한다. |
| `SKYDIVE_SHOW_RESULTS=1` | 기본 OFF. `SKYDIVE_ADAPTIVE=1`에서 화면이 멈춰 있을 때만 작동한다. 최근 명령 24개까지, 각 명령이 끝난 직후의 포인터 주변을 작게 잘라 한 장으로 최신 요청에만 붙인다. 성공 여부는 판정하지 않고 저장되는 대화에도 넣지 않는다. 실패한 입력을 모르고 되풀이하는 일을 줄인다. |
| `SKYDIVE_RESULT_NOTES=1` | 기본 OFF. `TERRA_WS=1`과 `SKYDIVE_ADAPTIVE=1`이 필요하고 화면이 멈춰 있을 때만 작동한다. 명령 요청과 별도의 요청으로 작업 메모와 할 일 목록을 만들어 다음 명령 요청에 붙인다. 명령 요청은 메모를 기다리지 않는다. 코드는 목록을 저장하고 보여 주기만 하며 완료 여부로 명령이나 종료를 막지 않는다. |
| `SKYDIVE_PROMPT=/절대/경로.md` | 기본 OFF. `SKYDIVE_ADAPTIVE=1`이 필요하다. 저장소 밖에 둔 Skydive 시스템 프롬프트로 실행하고, 그 프롬프트가 설명하는 작업, 파일, 이력 명령을 처리한다. 어떤 화면에서든 받은 관측을 모두 받은 자리에 그대로 둔다. 화면 변화는 요청 간격만 바꾼다. 빨리 변할수록 촘촘히 요청하고, 멈춰 있으면 하나씩 요청한다. 그림을 따로 끼워 넣지 않는다. `history item`은 글만 돌려준다. 화면에 그리는 잉크, `confirm`, 음성은 지원하지 않는다. |
| `SKYDIVE_REQUEST_INTERVAL_MS=250` | 요청 겹침의 최소 간격(ms). 기본값은 700이고 이때 동시 추론은 2개까지다. 700보다 작으면 4개까지 보낸다. |
| `SKYDIVE_HISTORY_MAX=2` | `SKYDIVE_APPEND_HISTORY=1`에서 최근 관찰을 이 수만큼만 보낸다. 0은 제한 없음(기본값). 요청이 잦을 때 분당 토큰 한도를 넘지 않게 한다. |
| `TERRA_WS=1` | OpenAI Responses WebSocket으로 Terra 줄 DSL을 호출한다. 동시 요청마다 전용 연결을 쓰며 연결 4개를 미리 연다. `OPENAI_API_KEY`가 없으면 `LLM_API_KEY`를 쓴다. 연결이 끊기면 재연결하지 않고 세션을 끝낸다. |
| `TERRA_WS_CHAIN=1` | `TERRA_WS=1`에서 같은 연결의 마지막 응답 뒤에 새 항목만 보낸다. 이력이 달라졌으면 전체를 보낸다. |
| `SKYDIVE_UNCAPPED_REQUESTS=1` | 요청 겹침 모드에서 동시 추론 2개 제한을 해제한다. 기본값은 꺼짐이다. 700ms 최소 간격, 새 프레임 조건, inspect 대기와 실행 검사는 유지한다. 응답이 느릴수록 미완료 요청이 쌓여 API 사용량과 보류가 늘 수 있다. |
| `SKYDIVE_APPEND_HISTORY=1` | Terra 요청 겹침 실험용이다. 이미지 누적이 latest, paired, full이고 델타 압축이 꺼졌을 때만 적용한다. 관찰은 요청 준비 시점에, 비어 있지 않은 응답은 수신 완료 시점에 이력 끝에 붙인다. 관찰 번호와 직전 응답들의 원본 요청 번호를 다음 관찰에 표시한다. 저장된 턴은 기존 요청 번호순으로 유지한다. 문맥 초기화 시 캐시 재사용 구간이 끊길 수 있고 미완료 관찰도 포함하므로 입력 토큰이 늘 수 있다. |
| `SKYDIVE_VIEWER_INPUT=1` | 별도 실시간 보기 창의 게임 영역에 한해 브라우저가 전달한 이벤트 범위를 실행기에 알린다. 포인터 이동은 pointer, 누른 채 이동·버튼 누름·휠은 all, 영역 포커스 중 키 누름은 keyboard다. 실제 키 값과 포인터 좌표를 전달하거나 게임에 재생하지 않는다. 알림은 범위별 마지막 이벤트 후 1초 타이머로 숨긴다. 이 시간은 재현용 선택이다. 창 밖·주소창·다른 앱·헤드리스 단독 실행에는 적용하지 않는다. |
| `SKYDIVE_MOVE_OVERLAP=1` | 직전 이동 하나가 미완료였던 화면에서 추론을 시작한 경우, 실행 성공과 후속 화면을 확인한 뒤 키와 버튼을 누르지 않은 다음 이동 한 건에 한해 화면 변화에 따른 보류를 완화한다. 중복·사용자 개입 검사는 유지한다. 이전 화면에 근거해 잘못 이동할 수 있다. |
| `SKYDIVE_MOVE_EXPIRY=off/age/visual` | 위 완화 옵션이 허용하는 이동에만 적용한다. `age`는 원본 캡처 시작부터 검사 시점까지 1000ms 이상이면 보류한다. `visual`은 인접 프레임 픽셀 변화가 20%를 넘거나 첫 움직임 특징을 추적하다 놓치면 보류한다. 초기 특징이 모호하면 추적 실패로 간주하지 않는다. 두 방식 모두 아직 제출하지 않은 이동을 보류하고 다음 화면에서 다시 판단한다. |

`move_check` 기록은 위 검사 대상에만 남는다. `age_ms`는 검사 시작 시 프레임 연령, `check_ms`는 검사 소요 시간이다. `reason`이 비어 있어도 후속 중복 검사가 실행을 막을 수 있다. 캡처 때 미완료 입력이 없으면 이 검사는 호출되지 않는다. 별도 게임 상태를 조회하거나 이미 시작한 입력을 취소하지 않는다.

#### Skydive 사용자 관측 기록 — 유휴 중 `scope=all`

사용자가 공유한 자연 발생 사례 1건이다. 당시 에이전트가 실행 중인 명령과 보유한 입력은 없었고, 시험을 위해 자동으로 입력을 유발하지 않았다. 아래 시각은 Skydive에 표시된 초 단위 원문이다.

| Frame time | 관찰에 표시된 알림 |
|---|---|
| 23992.225868 | `NACK user-input scope=all since=23992.122325 latest=23992.122325` |
| 23993.275867 | `NACK user-input scope=all since=23992.122325 latest=23992.314009` |
| 23993.509200 | `NACK user-input scope=all since=23992.122325 latest=23992.314009` |
| 23993.942532 | 알림 없음 |

앞의 세 프레임에서 `since`는 같았고, 두 번째와 세 번째 프레임의 `latest`는 첫 프레임보다 늦었다. 네 번째 프레임에서는 알림이 보이지 않았다. 이 기록만으로는 알림이 사라진 정확한 시각이나 TTL, 이벤트 수, 구체적인 버튼·키 동작, 명령 중단·부분 실행 또는 hold 해제 여부를 알 수 없다. 재현 실행기의 기존 회귀 테스트는 합성 이벤트로 수행했으며 실제 사용자 입력 처리는 검증하지 않았다.

#### 여러 범위의 개입 알림

사용자가 공유한 Skydive 관찰에서 실행 중인 명령과 hold가 없던 Frame 30457.205394에 두 알림이 함께 보였다.

```text
NACK user-input scope=pointer since=30456.543683 latest=30456.751129
NACK user-input scope=all since=30456.849202 latest=30456.951964
```

별도 사례에서 move 시작 30501.039676 이후 click 결과는 interrupted / user_input이었고 다음 관찰에 두 범위가 함께 있었다. 당시 hold는 없었다. 사용자는 새 화면에서 우측 조작이 끝난 것을 확인하고 왼쪽을 다시 클릭했다. 클릭 시작 시각, 중단 원인이 된 범위, 부분 실행 여부는 확인할 수 없다.

재현기는 합성 이벤트의 첫 중단 사유를 명령에 남기고 관찰에는 표시 중인 범위별 알림을 함께 보낸다. pointer만으로는 기존 Shift를 유지한다. 실행 중 keyboard 또는 all이 추가되면 해당 명령의 버튼 정리를 마친 뒤 남은 hold를 해제한다. 실행 전의 오래된 알림은 이 판단에서 제외한다. 이는 모의 실행기의 선택이다. 실제 Skydive에서 클릭의 수식키가 충돌하는지, 동시 입력의 처리·해제 순서와 알림 표시 기간은 미확인이다.

### 집 그리기 기본 실험 1206

아래 외부 그림판 설치를 마친 다음 Google Chrome이 설치된 macOS에서 가상 환경을 활성화하고 `python launch.py house1206`을 실행한다. `DOT_ENV`는 위와 같이 지정한다.

이 명령은 `versions/1206`에 보존한 원본 실행 스크립트와 엔진, JS Paint를 사용한다. 도구 모음은 2.5배이고 줄 단위 DSL을 사용한다. Chrome 보기 창이 열리며 `BROWSER_EXECUTABLE`, `HEADLESS`, `--dsl`을 지원하지 않는다.

**시간 제한 없이 유료 요청이 계속될 수 있다.** 수동으로 중단하려면 터미널에서 Ctrl+C를 누른다. 창을 닫아도 작업이 계속될 수 있다. 정상 종료 시 출력된 폴더의 `paint-fast-1206/`에서 `end.jpg`, `screen.webm`, `trace.jsonl`을 확인한다.

#### 1206 입력 결과 검증과 복구

선택형 JSON 모드에서는 현재 화면과 함께 이전 응답 텍스트, 당시 턴·프레임 번호, 캡처 시각, 미완료 입력 번호와 피드백을 전달한다. 현재 요청에 누적 실행 기록을 한 번만 넣는다.

JSON 모드에서는 첫 입력을 실행기에 전달한 순간부터 다음 추론의 화면을 고를 때까지를 한 구간으로 본다. 도중에 추가 명령이 들어와도 시작 시점은 유지한다. 입력 완료를 기다리지 않고 구간이 끝나면 과거 화면 후보를 비운다.

관측부가 포인터 이동으로 분류한 프레임과 밝기 차이가 36을 넘는 픽셀이 12개 미만인 프레임은 과거 화면 후보에서 제외한다. 변화가 한 번 더 일어났을 때만 직전 장면을 후보로 남긴다.

입력 전달 뒤 처음 캡처한 화면에서 입력 전과 비교해 대상 영역이 12픽셀 이상 달라지면 클릭 결과를 가장 먼저, 드래그와 경로 입력 결과를 그다음으로 고른다. 같은 우선순위에서는 최근 결과를 선택한다. 나머지 후보는 국소 변화량이 큰 순서로 고른다. 두 번째 후보는 가능하면 입력 완료 번호가 다른 장면을 선택한다. 이 기준은 작은 상태 변화를 보여주기 위한 것이며 앱이 의도대로 동작했는지는 모델이 판단한다.

선택된 과거 화면은 프레임 번호, 캡처 시각, 입력 상태와 함께 시간순으로 보낸다. 확대 이미지를 포함해 요청당 최대 3장이고 최신 전체 화면을 마지막에 둔다. 같은 장면이 계속되면 과거 화면을 추가하지 않는다. 최신 화면은 입력 결과 확인을 위해 항상 유지한다.

모델은 캡처 시작 시각 `capture_ms`와 입력 결과 시각 `receipt_ms`를 비교한다. 입력 결과가 더 늦거나 캡처 시작 시점의 `inputs_unfinished_at_capture`에 포함된 입력은 그 화면으로 판단하지 않는다. 밀리초 단위로 시각이 같을 때도 이 목록으로 구분한다. 결과가 필요한 경우 `commands: []`로 다음 화면을 요청하고 독립적인 작업은 계속할 수 있다. 입력 전달 이후에도 화면에서 앱의 반응을 확인한다.

첫 요청과 전체 목표를 재검토하는 요청에서는 관찰 내용을 먼저 생성한다. 목표 기준이 정해진 일반 요청에서는 `decision`을 먼저 생성해 완성된 명령부터 실행하고, 그 뒤에 요청 시점의 화면 설명과 다음 계획을 받는다. 뒤쪽 설명이 잘리거나 모순되어도 이미 실행된 입력은 되돌릴 수 없다. 종료는 전체 응답과 관찰 근거를 확인한 뒤에만 허용한다.

`python launch.py house1206`으로 실행하면 입력 결과 검증과 복구가 항상 동작한다. 판단에 사용한 화면을 캡처할 때 아직 전달이 끝나지 않은 이전 요청의 키, 텍스트, 스크롤 입력을 다시 제안하면 실제 전송값을 비교해 중복을 보류한다. 전달 후 캡처한 화면에서 다시 제안하면 허용한다. 같은 응답 안의 반복에는 이 검사를 적용하지 않는다.

`ACK`는 입력 전달, `observed_frame`은 전달 이후 처음 캡처를 시작한 화면 번호다. 드래그의 `path_effect`는 픽셀 변화가 `expected_effect`의 경로 분포와 일치하면 `verified`, 연속 두 화면에서 어긋나면 `contradicted`로 기록한다. 변화가 없거나 다른 입력과 겹쳐 판정하기 어려우면 `unknown`으로 둔다. 모순이 확인되면 `effect_mismatch`를 이력에 남긴다.

다음 정규 요청에 관찰 기록을 전달하고, 확인 전 화면에 근거한 계획 갱신과 종료 판단을 보류한다. 검증기는 명령 순서로 의존성을 추정하거나 대기 중인 입력을 취소하지 않는다. 기존 입력 의존성 검사는 유지한다. 화면 변화만으로 실제 작업의 성공 여부를 확정할 수 없다.

### 1201 과제별 실행 방식

실행기가 과제 이름으로 기본 모드를 한 번 선택한다. 실행 중에는 모드를 바꾸지 않는다. `--dsl` 또는 `--json`으로 직접 선택할 수 있다.

| 과제 | 기본 모드 | 실행 방식 |
| --- | --- | --- |
| pong, bricks, square, sudoku, house1206 | 1206 줄 단위 DSL | Terra와 구조 C를 사용한다. |
| pulse | DSL | 한 번에 요청 하나, 응답당 한 명령. 클릭이 끝난 뒤 캡처한 화면에서 다음 표적을 찾는다. |
| jspaint, paint, delayed, stable, move, vanish | JSON | 추론 요청을 한 번에 하나씩 처리한다. 목표별 근거와 다음 계획을 유지하고 독립적인 입력을 한 응답에 묶는다. |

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
