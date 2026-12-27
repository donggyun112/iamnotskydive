# I Am Not Skydive

**A real-time computer-use agent.** It watches a screen, thinks and moves the mouse at the same time, using an off-the-shelf vision-language model.

<img src="docs/drawing.webp" alt="오른쪽 그림을 보고 그림판에 심슨을 그리는 장면">

<table>
  <tr>
    <td><img src="docs/breakout.webp" alt="벽돌깨기에서 공을 연속으로 받아내는 장면"></td>
    <td><img src="docs/square.webp" alt="사각형을 누를 때마다 새 자리에 나타나는 사각형을 따라가 누르는 장면"></td>
    <td><img src="docs/sudoku.webp" alt="스도쿠의 빈칸을 채우는 장면"></td>
  </tr>
</table>

모델은 화면 사진만 보고 마우스와 키보드로만 조작합니다. 게임별 코드는 없습니다.

## 어떻게 빠른가

```mermaid
flowchart LR
    screen[화면 관찰] -->|최신 화면| model[모델 추론<br>최대 4개 겹침]
    model -->|명령 한 줄씩| input[마우스 · 키보드]
    input -.->|화면이 바뀜| screen
```

- **셋이 따로 돕니다.** 명령이 실행되는 동안에도 화면을 보고 다음 판단을 합니다.
- **답을 다 기다리지 않습니다.** 모델이 명령을 한 줄 쓸 때마다 바로 실행합니다.
- **화면에 맞춰 속도를 바꿉니다.** 멈춘 화면은 한 번에 하나씩, 움직이는 화면은 최소 0.25초 간격으로 묻습니다.
- **앞을 내다봅니다.** 이전 화면과 입력 지연 시간을 함께 받아, 입력이 들어갈 때의 화면을 예측합니다.
- **지난 화면을 기억합니다.** 멈춘 화면은 약 30초 전까지 들고 있고, 더 오래된 화면은 모델이 직접 다시 꺼내 봅니다.

## 실행

macOS, Python 3.12, Google Chrome이 필요합니다. 모델은 OpenAI의 `gpt-6.1-terra`이고 API 사용료가 나옵니다.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m playwright install ffmpeg
export OPENAI_API_KEY=...            # 또는 .env 파일에 OPENAI_API_KEY=... 한 줄
.venv/bin/python launch.py sudoku
```

`sudoku` 대신 `pong`, `bricks`, `paint`, `square`를 넣을 수 있습니다. `jspaint`는 [JS Paint](https://github.com/1j01/jspaint)를 `apps/jspaint`에 받아야 합니다.

<details>
<summary>옵션과 기록</summary>

- `--goal "..."`: 할 일을 직접 정합니다. `--seconds 60`: 시간을 제한합니다. `--headless`: 화면 창을 끕니다.
- `TERRA_CODEX=/path/to/codex-direct`: API 키 대신 그 프로젝트의 ChatGPT 로그인으로 요청합니다. Node.js가 필요합니다.
- 기록은 `runs/이름-시각/`에 남습니다. `replay.html`은 전체 재생, `conversation.jsonl`은 모델과 주고받은 내용, `trace.jsonl`은 시각별 사건입니다. **화면이 그대로 저장되니 공유할 때 주의하세요.**

</details>

<details>
<summary>코드에서 사용</summary>

```python
status = await engine.run(page, goal, folder)
```

`page`는 Playwright 페이지, `folder`는 이미 있는 빈 폴더입니다. 엔진은 받은 페이지를 그대로 조작하므로, 접속할 수 있는 주소는 페이지를 여는 쪽에서 제한해야 합니다(`launch.py`의 `open_app` 참고). 파일별 역할은 `engine/__init__.py`에 있습니다.

</details>

<details>
<summary>테스트</summary>

```sh
.venv/bin/python -m unittest discover -s tests -t .
```

브라우저와 모델 없이 돕니다. 이전 실험 코드는 `archive/`에 있습니다.

</details>

---

Skydive의 동작을 따라 해 보는 실험입니다. 공식 구현이 아니며, Skydive의 내부 구조를 주장하지 않습니다.
