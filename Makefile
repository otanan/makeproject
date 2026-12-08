.PHONY: help install run build run-app test test-browser test-legacy run-legacy changelog-check release-notes clean

PYTHON ?= .venv/bin/python
WORKER_PYTHON ?= $(PYTHON)
VERSION := $(shell node -p "require('./desktop/package.json').version")
NOTES_OUTPUT ?= _AI/release/RELEASE_NOTES.md

help:
	@echo "MakeProject $(VERSION): install, run, build, run-app, test, test-browser, changelog-check, release-notes"
	@echo "Legacy PyQt: run-legacy, test-legacy. Build artifacts stay in desktop/_AI."

install:
	cd desktop && npm ci

run:
	cd desktop && npm run tauri -- dev

# WORKER_PYTHON must have PyInstaller and PyYAML. Release builds must use a
# Python distribution supporting macOS 11; packaging checks every native file.
build: changelog-check
	$(WORKER_PYTHON) desktop/scripts/build-worker.py
	cd desktop && MACOSX_DEPLOYMENT_TARGET=11.0 npm run tauri -- build --bundles app --config '{"bundle":{"createUpdaterArtifacts":false}}'
	$(PYTHON) desktop/scripts/package-app.py

run-app:
	open "desktop/_AI/build/MakeProject.app"

test:
	PYTHONPATH=desktop/backend:desktop/backend/vendor $(PYTHON) -m unittest discover -s desktop/backend -p 'test_*.py'
	$(PYTHON) -m unittest discover -s desktop/tests -p 'test_*.py'

test-browser:
	cd desktop && npm test

run-legacy:
	.venv/bin/python main.py

test-legacy:
	QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests -v

changelog-check:
	$(PYTHON) scripts/release_notes.py --version "$(VERSION)" --check

release-notes:
	$(PYTHON) scripts/release_notes.py --version "$(VERSION)" --output "$(NOTES_OUTPUT)"

clean:
	rm -rf desktop/dist desktop/_AI/worker-build desktop/_AI/worker-dist
