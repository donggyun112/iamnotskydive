# I Am Not Skydive

**A browser-based reproduction of OpenAI Skydive’s real-time computer control.**

The agent keeps watching the screen as it acts. It can see a line take shape while it’s still drawing it.

<img src="docs/drawing.webp" alt="The agent draws Homer Simpson on the left canvas using the portrait on the right as a reference">

<table>
  <tr>
    <td><img src="docs/breakout.webp" alt="The agent moves the paddle to return the ball in Breakout"></td>
    <td><img src="docs/square.webp" alt="The agent clicks an orange square that jumps to a new position after each click"></td>
    <td><img src="docs/sudoku.webp" alt="The agent fills in the missing digits on a Sudoku board"></td>
  </tr>
</table>

Every app uses the same [engine](engine/) and [system prompt](engine/prompt.txt). Given a [goal](goals/) and screenshots, the model decides where to move the mouse, what to type, and when to wait. There’s no game-specific logic in the controller.

## Observation and execution

The [engine](engine/session.py) captures screenshots continuously. A separate task executes mouse and keyboard commands in order, one line at a time as the model streams them.

![A 600 ms timeline from a drawing session. Five frames became available during the first mouse drag and four during the second.](docs/observation-execution.svg)

Each dot marks a frame that became available during a drawing session. The [scheduler](engine/pace.py) decides when to send the latest frame to the model.

In Breakout, the ball keeps moving while the model thinks. The engine can send a fresh screenshot every 250 ms, with up to four requests in flight. It also reports the median delay from screen capture to the first input over recent turns. That helps the model predict where the ball will be when the paddle moves.

In Sudoku, the board stays still between moves, so the engine sends one request at a time. It keeps the last 30 seconds of [screen history](engine/conversation.py) in context when the token budget allows. The model can retrieve earlier screenshots on demand.

## Run locally

You’ll need macOS, Python 3.12, and Google Chrome. The default model is `gpt-6.1-terra`. OpenAI API charges apply.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m playwright install ffmpeg
```

Set `OPENAI_API_KEY` in your environment or add `OPENAI_API_KEY=your-api-key` to `.env` in the repository root. Then start a session.

```sh
.venv/bin/python launch.py sudoku
```

The launcher opens the app in an isolated browser. A separate window shows the agent’s screen and pointer as it works.

Replace `sudoku` with `bricks`, `pong`, `paint`, or `square` to try another app. To run `jspaint`, place a copy of [JS Paint](https://github.com/1j01/jspaint) in `apps/jspaint/` with `index.html` at the top level.

<details>
<summary>Options and session recordings</summary>

| Option | Effect |
| --- | --- |
| `--goal "..."` | Override the app’s default goal. |
| `--seconds 60` | Stop the session after 60 seconds. |
| `--headless` | Run without the viewer window. |

To use an existing ChatGPT login through `codex-direct`, set `TERRA_CODEX=/path/to/codex-direct`. This requires Node.js.

Each session writes to `runs/<app>-<timestamp>/`. **Recordings include the full app screen. Review them before sharing.**

- Open `replay.html` to replay the screenshots the model saw and the pointer movements.
- `conversation.jsonl` contains the model’s inputs and responses.
- `trace.jsonl` records timestamped events, including requests and input commands.

</details>

<details>
<summary>Use the engine from Python</summary>

```python
import engine

status = await engine.run(page, goal, folder)
```

Pass a Playwright page, a text goal, and the path to an existing empty folder.

**Restrict network access when you create the page.** The engine controls the page you give it. See `open_app` in [`launch.py`](launch.py) for an example that serves only files from the selected app’s directory.

[`engine/__init__.py`](engine/__init__.py) describes each module.

</details>

<details>
<summary>Run the tests</summary>

```sh
.venv/bin/python -m unittest discover -s tests -t .
```

The tests run without a browser or model calls. Earlier experiments are in [`archive/`](archive/).

</details>

---

This is an independent implementation based on Skydive’s observable behavior. It is unaffiliated with OpenAI.
