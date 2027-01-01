# I Am Not Skydive

**A reproduction of OpenAI Skydive’s real-time computer control, for a browser page or a whole Mac.**

The agent keeps watching the screen as it acts. It can see a line take shape while it’s still drawing it.

> “On English Wikipedia, look up the heights in meters of the Burj Khalifa, the Eiffel Tower and the Statue of Liberty. Then open excalidraw.com and draw them as three bars side by side, standing on one line and true to scale. Write the name and height under each bar and make the tallest one red.”

<img src="docs/buildings.webp" alt="The agent reads three Wikipedia articles in Chrome, then draws three bars to scale in Excalidraw and labels them with the heights of the buildings">

One request on a Mac, done in 37 seconds. The clip runs in real time and is put together from the screens the model received, with the agent’s pointer in pink.

> “If I could drive to the Moon at 100 km/h without stopping, how many days would it take? Look up the distance on English Wikipedia in Chrome, work it out in the Calculator app, then open the Moon’s photo large and write the answer on it.”

<img src="docs/moon.webp" alt="A request is typed into the field at the top of a Mac’s screen. The agent reads the distance on Wikipedia, opens Calculator and divides it, then writes “About 160.3 days” over a large photo of the Moon">

The agent works across apps and can write and draw over whatever is on your screen. This one took 21 seconds and is a screen recording in real time, with the file names in Spotlight taken out. You type into the small field at the top, and its color and the pointer’s are up to you.

<sub>Moon photo: [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Moon_merged_small.jpg), uploaded by Mkfairdpm, [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/)</sub>

<img src="docs/drawing.webp" alt="The agent draws Homer Simpson on the left canvas using the portrait on the right as a reference">

<table>
  <tr>
    <td><img src="docs/breakout.webp" alt="The agent moves the paddle to return the ball in Breakout"></td>
    <td><img src="docs/square.webp" alt="The agent clicks an orange square that jumps to a new position after each click"></td>
    <td><img src="docs/sudoku.webp" alt="The agent thinks about an easy puzzle on sudoku.com, then fills in every missing digit without a mistake"></td>
  </tr>
</table>

Every app uses the same [engine](engine/) and [system prompt](engine/prompt.txt). Given a [goal](goals/) and screenshots, the model decides where to move the mouse, what to type, and when to wait. There’s no game-specific logic in the controller.

## Observation and execution

The [engine](engine/__init__.py) keeps taking screenshots while the mouse moves. The [request loop](engine/requests.py) sends selected frames to the model and queues each command as it arrives. The [executor](engine/session.py) runs those commands in order.

![The model issues two drags after seeing frame 122. The engine sends frame 153 during the first drag and frame 185 after both drags finish.](docs/control-loop.svg)

The model requested both drags in one response to frame 122. When the engine sent **frame 153** to the model, the first drag was still in progress and the second was already in the queue.

<details>
<summary>See the measured timing for both drags</summary>

Each dot marks the moment a screenshot became available. In this 600 ms excerpt, the first drag ran from 79 to 301 ms. Frame 153 was ready at 140 ms and the engine sent it at 145 ms.

![Five frames became available during the first drag and four during the second. Frame 153 was ready at 140 ms.](docs/observation-execution.svg)

</details>

In Breakout, the ball keeps moving while the model thinks. The [scheduler](engine/pace.py) can send a fresh screenshot every 250 ms, with up to six requests in flight. An input decided on a screen that is already out of date is dropped, and the model is told why. The engine also reports the median delay from screen capture to the first input over recent turns. That helps the model predict where the ball will be when the paddle moves.

In Sudoku, the board stays still between moves, so the engine normally sends one request at a time. The model reasons before its first reply to a new goal and answers every later screen right away. When a step needs working out, it replies `think`, and the engine lets it reason before the next reply. No other screens go out until then, unless you add something to the goal.

The engine keeps the last 30 seconds of [screen history](engine/conversation.py) in context when the token budget allows. The model can retrieve earlier screenshots on demand.

## Install

```sh
curl -fsSL https://raw.githubusercontent.com/donggyun112/iamnotskydive/main/install.sh | sh
```

This puts the app into Applications and opens it. You’ll need a Mac with Apple silicon and macOS 15 or later. So far it has only been tried on macOS 27. Choose in the settings what does the work, and allow Screen Recording and Accessibility when macOS asks. [How to use it](#work-on-the-mac-itself) is below.

Apple hasn’t checked this app, and macOS won’t warn you about that when you install it this way. The app sees your whole screen, sends it to the model you choose, and uses your mouse and keyboard. [install.sh](install.sh) and the source are here to read first.

## Run locally

You’ll need macOS, Python 3.12, Google Chrome, and Xcode’s command line tools. The default model is `gpt-6.1-terra`. OpenAI API charges apply.

```sh
make setup
```

This installs the Python packages in `.venv`. `make` alone lists the other commands.

Set `OPENAI_API_KEY` in your environment or add `OPENAI_API_KEY=your-api-key` to `.env` in the repository root. Then start a session.

```sh
.venv/bin/python launch.py sudoku
```

The launcher opens the app in an isolated browser. A separate window shows the agent’s screen and pointer as it works.

Replace `sudoku` with `bricks`, `pong`, `paint`, or `square` to try another app. To run `jspaint`, place a copy of [JS Paint](https://github.com/1j01/jspaint) in `apps/jspaint/` with `index.html` at the top level.

### Work on the Mac itself

The agent can also work on your whole main screen, with a pointer of its own. This needs [Rust](https://rustup.rs) for the input library, which uses [Cua](https://github.com/trycua/cua). The first start builds it.

```sh
make mac
```

The first time, the settings open. Choose there what does the work: an API key of OpenAI or Anthropic, your ChatGPT plan, or Claude Code or Codex on its own login. Claude Code and Codex go step by step, which is too slow for games. Keys are kept in the macOS Keychain. Click the icon in the menu bar to change your choice later, open the settings or quit.

A small field appears on the screen. Type what to do and press Enter, or press the microphone and say it. The microphone stays on until you press it again, and the agent decides from your words when to start. The square button stops the agent and the microphone. Drag the field to the left, the middle or the right below the menu bar.

To make an app of it for your own Mac, run `make app`. Then drag `build/I Am Not Skydive.app` to Applications. It asks for its own permissions, again after each new build unless you ran `make certificate` once before, and keeps its sessions in `~/Library/Application Support/I Am Not Skydive/runs/`. It does not read `.env`: put the API key in its settings.

Voice needs macOS 26. Your Mac turns the speech into text itself, and only the text is sent to the model. The agent hears everyone near the microphone, and videos too.

Allow Screen Recording, Accessibility and, for voice, the microphone for your terminal when macOS asks. Everything visible on the screen is sent to the model and saved in `runs/`. The agent can click and type in any app it sees, including a terminal. It borrows your own pointer for the Dock, the menu bar, the desktop and drags inside browsers.

<details>
<summary>Start on the Mac from the command line</summary>

With a goal, the work starts at once and without the field.

```sh
.venv/bin/python launch_mac.py "Open the Calculator and work out 47 × 23 - 18"
```

These options count for one start and leave the settings as they are. With the field, they go in `ARGS`: `make mac ARGS='--agent claude'`.

| Option | Effect |
| --- | --- |
| `--agent claude` or `--agent codex` | Let Claude Code or Codex do the work on its own login. |
| `--chatgpt` | Use your ChatGPT plan. The browser asks you to sign in the first time. |
| `--model claude-opus-5-6` | Pick the model. Without the two above, a Claude model through its API, with the key from the settings or `ANTHROPIC_API_KEY` in `.env`. |
| `--seconds 60` | Stop after 60 seconds. |

The ChatGPT sign-in is kept in `~/Library/Application Support/I Am Not Skydive/`. Sign out in the settings.

</details>

<details>
<summary>Options of the browser apps and session recordings</summary>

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
make test
```

`make test_desktop` runs one file of them. The tests run without a browser or model calls. Earlier experiments are in [`archive/`](archive/).

</details>

---

This is an independent implementation based on Skydive’s observable behavior. It is unaffiliated with OpenAI.

Released under the [MIT License](LICENSE).
