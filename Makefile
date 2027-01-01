# `make` lists the commands. Options go through ARGS: make sudoku ARGS='--seconds 60'
PY := .venv/bin/python
NAME := I Am Not Skydive
BRIDGE := native/target/release/libcuabridge.dylib
APPS := $(notdir $(wildcard goals/*))
TESTS := $(patsubst tests/%.py,%,$(wildcard tests/test_*.py))

.PHONY: help setup mac native app certificate test $(APPS) $(TESTS)

help:
	@awk -F ':.*## ' '/^[a-z]+:.*## / {printf "make %-12s %s\n", $$1, $$2}' Makefile
	@echo 'make <app>        work in the browser on one of: $(APPS)'
	@echo 'make test_<name>  one file of tests/'

setup: .venv/.ready  ## Python and its packages in .venv

mac: .venv/.ready $(BRIDGE)  ## the field on the screen, for work on the whole Mac
	$(PY) launch_mac.py $(ARGS)

$(APPS): .venv/.ready
	$(PY) launch.py $@ $(ARGS)

native: $(BRIDGE)  ## the input library, needs Rust and Xcode's command line tools

app: .venv/bin/pyinstaller $(BRIDGE)  ## build/I Am Not Skydive.app
	@if pgrep -qf '$(CURDIR)/build/$(NAME).app/'; then echo 'Quit $(NAME) first, it runs from build/.'; exit 1; fi
	.venv/bin/pyinstaller --noconfirm --distpath build app.spec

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
