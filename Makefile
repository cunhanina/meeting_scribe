.PHONY: setup run app test clean

setup:
	@chmod +x setup.sh scripts/build_macos_app.sh
	@./setup.sh

run:
	@uv run main.py

app:
	@./scripts/build_macos_app.sh
	@open "dist/Meeting Scribe.app"

test:
	@uv run pytest -v

clean:
	@rm -rf dist audio/bin recordings .pytest_cache
