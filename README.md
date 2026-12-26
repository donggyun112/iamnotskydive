# I Am Not Skydive — Real-time Computer Use Agent

I Am Not Skydive (`iamnotskydive`) is an experimental real-time computer-use agent that explores Skydive-like behavior with off-the-shelf vision-language models. Screen observation, model inference, and GUI execution run independently; newer observations can guide subsequent actions while earlier actions are in progress. The runtime adapts inference concurrency to screen activity and prioritizes movement commands based on newer observations. It is a behavioral reproduction experiment, not an official Skydive implementation or a claim about its internal architecture.

## 실행

macOS, Python 3.12, Google Chrome이 필요하다. 모델은 OpenAI의 `gpt-6.1-terra`이고 API 사용료가 나온다.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m playwright install ffmpeg
export OPENAI_API_KEY=...            # 또는 저장소의 .env 파일에 OPENAI_API_KEY=... 한 줄
.venv/bin/python launch.py sudoku
```

`launch.py 이름`은 `apps/이름`을 외부와 차단된 브라우저에서 열고 `goals/이름`의 목표를 맡긴다. `--goal`로 목표를 바꾸고, `--seconds`로 시간을 제한하고, `--headless`로 화면 창을 끈다. `jspaint`는 [JS Paint](https://github.com/1j01/jspaint)를 `apps/jspaint`에 받아야 한다.

`TERRA_CODEX=/path/to/codex-direct`를 지정하면 API 키 대신 그 프로젝트의 ChatGPT 로그인으로 요청한다. Node.js가 필요하다.

기록은 `runs/이름-시각/`에 남는다. `replay.html`은 전체 재생, `conversation.jsonl`은 모델과 주고받은 내용, `trace.jsonl`은 시각별 사건이다. 화면이 그대로 저장되니 공유할 때 주의한다.

## 코드에서 사용

```python
status = await engine.run(page, goal, folder)
```

`page`는 Playwright 페이지, `folder`는 이미 있는 빈 폴더다. 엔진은 받은 페이지를 그대로 조작한다. 접속할 수 있는 주소를 제한하는 일은 페이지를 여는 쪽의 몫이다(`launch.py`의 `open_app` 참고).

## 동작

- 관찰, 추론, 실행이 따로 돈다. 추론은 명령이 실행되기를 기다리지 않는다.
- 명령은 답변이 나오는 도중에 한 줄씩 바로 실행한다.
- 멈춘 화면에서는 한 번에 하나씩 요청한다. 화면이 스스로 움직이면 최대 4개까지 겹치고, 간격은 측정한 속도에 맞춰 최소 0.25초까지 줄인다.
- 더 최신 화면을 보고 정한 이동이 앞선 이동을 대신한다.
- 요청 하나의 입력은 2만 토큰 이하로 유지한다. 오래된 화면은 번호만 남기고, 모델이 `history item 번호`로 다시 볼 수 있다.
- 첫 요청만 깊게 추론해 `plan` 한 줄을 남긴다. 이후 요청은 추론 없이 바로 답한다.

파일별 역할은 `engine/__init__.py`에 있다.

## 테스트

```sh
.venv/bin/python -m unittest discover -s tests -t .
```

브라우저와 모델 없이 돈다. 이전 실험 코드는 `archive/`에 있다.
