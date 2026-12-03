.PHONY: build build-dmg clean run run-app install test help changelog-check release-notes

PYTHON ?= .venv/bin/python
NOTES_OUTPUT ?= dist/RELEASE_NOTES.md

# Default target
help:
	@echo "MakeProject - Build Targets"
	@echo ""
	@echo "  make build       - Build the .app bundle and create ZIP"
	@echo "  make build-dmg   - Build and create DMG for distribution"
	@echo "  make clean       - Remove build artifacts"
	@echo "  make run         - Run the app directly from source"
	@echo "  make run-app     - Run the built .app bundle"
	@echo "  make install     - Install Python dependencies"
	@echo "  make test        - Run the regression suite"
	@echo "  make changelog-check - Validate changelog and current release notes"
	@echo "  make release-notes   - Write current release notes to dist/RELEASE_NOTES.md"
	@echo ""

# Build the app
build: changelog-check
	@echo "🔨 Building MakeProject..."
	@rm -rf build dist
	@$(PYTHON) -m PyInstaller MakeProject.spec --clean --noconfirm
	@$(PYTHON) scripts/release_notes.py --output "$(NOTES_OUTPUT)"
	@if [ -d "dist/MakeProject.app" ]; then \
		ditto -c -k --sequesterRsrc --keepParent dist/MakeProject.app dist/MakeProject.zip; \
		echo "✓ Build complete!"; \
		echo "  App: dist/MakeProject.app ($$(du -sh dist/MakeProject.app | cut -f1))"; \
		echo "  ZIP: dist/MakeProject.zip ($$(du -sh dist/MakeProject.zip | cut -f1))"; \
		echo "  Release notes: $(NOTES_OUTPUT)"; \
	else \
		echo "❌ Build failed!"; \
		exit 1; \
	fi

# Build and create DMG
build-dmg: build
	@echo "📦 Creating DMG..."
	@VERSION=$$(python3 -c "import re; text=open('makeproject/__init__.py').read(); print(re.search(r'__version__\\s*=\\s*[\"\\']([^\"\\\']+)[\"\\']', text).group(1))"); \
	mkdir -p dist/dmg && \
	cp -R dist/MakeProject.app dist/dmg/ && \
	hdiutil create -volname "MakeProject" -srcfolder dist/dmg -ov -format UDZO "dist/MakeProject-$$VERSION.dmg" && \
	rm -rf dist/dmg && \
	echo "✓ DMG created: dist/MakeProject-$$VERSION.dmg"

# Clean build artifacts
clean:
	@echo "🧹 Cleaning build artifacts..."
	@rm -rf build dist __pycache__ makeproject/__pycache__
	@find . -type d -name "*.egg-info" -exec rm -rf {} + 2>/dev/null || true
	@find . -type f -name "*.pyc" -delete
	@echo "✓ Clean complete"

# Run from source
run:
	@python3 main.py

# Run the built app
run-app:
	@if [ -d "dist/MakeProject.app" ]; then \
		open dist/MakeProject.app; \
	else \
		echo "❌ App not found. Run 'make build' first."; \
		exit 1; \
	fi

# Install dependencies
install:
	@echo "📦 Installing dependencies..."
	@pip install -r requirements.txt
	@echo "✓ Dependencies installed"

# Run the isolated regression suite
test:
	@echo "🧪 Running tests..."
	@QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests -v

# These targets prepare notes locally; publishing remains a separate action.
changelog-check:
	@$(PYTHON) scripts/release_notes.py $(if $(VERSION),--version "$(VERSION)",) --check

release-notes:
	@$(PYTHON) scripts/release_notes.py $(if $(VERSION),--version "$(VERSION)",) --output "$(NOTES_OUTPUT)"

# Quick alias
.PHONY: b c r
b: build
c: clean
r: run
