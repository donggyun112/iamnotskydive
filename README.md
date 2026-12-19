# Qwen 화면 제어 1201

1201 엔진과 1202 실험의 격자·스도쿠, 기존 5종의 게임 소스를 담았다. 엔진은 그대로 두고 실행기에서 게임을 선택하도록 구성했다. macOS, Python 3.12, Google Chrome 환경을 기준으로 한다. OpenRouter의 유료 API를 사용한다.

## 실행

압축을 푼 디렉터리에서 실행한다. DOT_ENV에는 LLM_API_KEY=값 한 줄이 담긴 별도 파일의 경로를 지정한다.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
export DOT_ENV=/absolute/path/to/key.env
python launch.py pulse
python launch.py sudoku
```

기존 게임은 stable, move, vanish, delayed, square 중 하나를 인자로 준다. 예를 들어 python launch.py delayed --signal C 로 시작한다. pulse는 60초 경기와 종료 처리 여유 3초를 두며 나머지는 45초다. Chrome은 화면 없이 실행된다. runs 아래 출력 폴더에 process.log, 실행 하위 폴더에 screen.webm, end.jpg, grade.jsonl, trace.jsonl이 저장된다. 같은 게임을 다시 실행하면 새 폴더가 생긴다.

첫 pulse와 sudoku 실행 후 python inspectgame.py 로 채점 기록을 확인할 수 있다. render.py와 save.py는 1202 당시 영상의 첫 클릭에 맞춘 보조 자료다. 재실행 영상은 screen.webm에서 확인한다. versions/1201 안의 과거 감사·실험용 파일은 이전 로그나 별도 앱이 필요할 수 있다. 그림판 앱, 과거 로그, API 키, 설치된 라이브러리와 브라우저는 제외했다.
