# `make` lists the commands. What they need is installed and built first, so setup and native are not in the list.
PY := .venv/bin/python
NAME := I Am Not Skydive
BRIDGE := native/target/release/libcuabridge.dylib
TESTS := $(patsubst tests/%.py,%,$(wildcard tests/test_*.py))

.PHONY: help setup mac native app release certificate test $(TESTS)

help:
	@awk -F ':.*## ' '/^[a-z]+:.*## / {printf "make %-12s %s\n", $$1, $$2}' Makefile

setup: .venv/.ready

mac: .venv/.ready $(BRIDGE)  ## start it, the rest is in its settings
	$(PY) launch_mac.py $(ARGS)

native: $(BRIDGE)

app: .venv/bin/pyinstaller $(BRIDGE)  ## build/I Am Not Skydive.app
	@if pgrep -qf '$(CURDIR)/build/$(NAME).app/'; then echo 'Quit $(NAME) first, it runs from build/.'; exit 1; fi
	.venv/bin/pyinstaller --noconfirm --distpath build app.spec

# A Python and packages that run on macOS 15, which Homebrew's do not. The Python is fetched anew: one that is already here can
# be old, and it names the home folder it is in. install.sh has to name the sum.
release: $(BRIDGE)  ## build/release/I-Am-Not-Skydive.zip for other Macs, needs uv
	UV_PYTHON_INSTALL_DIR="$$(mktemp -d)" uv venv -q --clear --managed-python --python 3.12 build/release/venv
	MACOSX_DEPLOYMENT_TARGET=15.0 VIRTUAL_ENV=build/release/venv uv pip install -q --only-binary :all: --python-platform aarch64-apple-darwin --requirements requirements.txt pyinstaller
	build/release/venv/bin/pyinstaller --noconfirm --log-level ERROR --distpath build/release --workpath build/release/work app.spec
	ditto -c -k --keepParent 'build/release/$(NAME).app' build/release/I-Am-Not-Skydive.zip
	shasum -a 256 build/release/I-Am-Not-Skydive.zip

certificate:  ## once, so that macOS keeps the app's permissions after a new build
	native/certificate.sh

test: .venv/.ready  ## all tests, the files side by side
	@$(MAKE) --no-print-directory -k -j4 $(TESTS)

# A file that passes shows how many tests it ran, one that fails shows all it printed, in one piece.
$(TESTS): .venv/.ready
	@out=$$($(PY) -m unittest tests.$@ 2>&1) && echo "$@: $$(echo "$$out" | grep '^Ran ')" || { echo "$$out"; exit 1; }

.venv/bin/python:
	python3.12 -m venv .venv

.venv/.ready: requirements.txt | .venv/bin/python
	$(PY) -m pip install -r requirements.txt
	$(PY) -m playwright install ffmpeg
	@touch $@

.venv/bin/pyinstaller: | .venv/.ready
	$(PY) -m pip install pyinstaller

# rustup puts cargo in a folder that not every shell looks in. Cargo leaves an unchanged library as old as it was, hence touch.
$(BRIDGE): native/build.sh native/build.rs native/Cargo.toml native/Cargo.lock native/cua.patch native/listen.swift native/src/lib.rs
	PATH="$$PATH:$$HOME/.cargo/bin" native/build.sh
	@touch $@
