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

### 단일 추론 실험

기본 모드는 JSON 응답을 사용하고 요청을 최대 두 개까지 동시에 보낸다. `--dsl`을 붙이면 한 번에 한 요청만 보내고 응답마다 한 줄 명령을 받는다. 두 명령은 각각 유료 API로 한 판씩 실행한다.

```sh
python launch.py pulse
python launch.py pulse --dsl
```

DSL 모드는 `click 363,668`, `move 100,200`, `drag 100,200 300,400`, `key Enter`, `text 5`, `wait`, `done 화면에서 확인한 근거`를 지원한다. 줄바꿈이나 정상 종료 신호가 오면 명령을 검증한다. 화면 관찰과 입력 실행은 계속 독립적으로 진행한다. 클릭 후에는 입력 처리가 끝난 뒤 캡처를 시작한 화면으로 다음 추론을 요청한다. 앱의 처리 결과는 화면에서 다시 확인해야 한다. `done`은 모델의 완료 판단이므로 실제 점수는 `grade.jsonl`에서 확인한다.

기존 게임은 stable, move, vanish, delayed, square 중 하나를 인자로 준다. 예를 들어 python launch.py delayed --signal C 로 시작한다. pulse는 60초 경기와 종료 처리 여유 3초를 두며 나머지는 45초다. 게임은 1000×1000 화면에서 실행하고 별도 창에 실시간으로 표시한다. 이 창은 보기 전용이며 창 크기를 바꿔도 게임 좌표는 유지된다. 창 없이 실행하려면 `HEADLESS=1`을 지정한다. runs 아래 출력 폴더에 process.log, 실행 하위 폴더에 screen.webm, end.jpg, grade.jsonl, trace.jsonl이 저장된다. 같은 게임을 다시 실행하면 새 폴더가 생긴다.

첫 pulse와 sudoku 실행 후 python inspectgame.py 로 채점 기록을 확인할 수 있다. render.py와 save.py는 1202 당시 영상의 첫 클릭에 맞춘 보조 자료다. 재실행 영상은 screen.webm에서 확인한다. versions/1201 안의 과거 감사·실험용 파일은 이전 로그나 별도 앱이 필요할 수 있다. 그림판 앱, 과거 로그, API 키, 설치된 라이브러리와 브라우저는 제외했다.
