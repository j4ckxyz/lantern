# Everyday commands. See AGENTS.md for what each part is.

PY ?= .venv/bin/python
PI ?=
INSTALL_ARGS ?=

.PHONY: setup test lint copy-check ui ui-test bundle dev fake deploy display-shots screen screen-test screen-shots

setup:            ## a development environment: Python venv and the UI's packages
	python3 -m venv .venv && $(PY) -m pip install -q -e ".[dev]"
	cd ui && npm install

test: lint copy-check  ## everything that runs without hardware
	$(PY) -m pytest -q
	cd ui && npm test

lint:
	$(PY) -m pyflakes src tests
	bash -n device/install.sh device/build-bundle.sh device/kiosk.sh
	sh -n device/console.sh

copy-check:       ## British English copy has no em dashes, anywhere a person reads
	@! grep -rn --include='*.ts' --include='*.tsx' --include='*.css' --include='*.html' --include='*.md' --include='*.py' --include='*.sh' \
		--include='*.rs' --include='*.slint' \
		$$(printf '\xe2\x80\x94') ui/src ui/index.html docs src device screen/src screen/ui screen/README.md screen/device README.md AGENTS.md PLAN.md \
		|| (echo "em dash found (above): use a colon, comma or full stop instead" && false)

ui:
	cd ui && npm run build

ui-test:
	cd ui && npm test && npm run e2e

fake:             ## a stand-in Hermes on 127.0.0.1:9119 (user ada, password pw)
	$(PY) -m lantern fakehermes --port 9119

dev:              ## the service in development mode; open the Vite dev server (cd ui && npm run dev)
	LANTERN_HOME=/tmp/lantern-dev $(PY) -m lantern run --dev

display-shots:    ## the small display's sample screens at 320x240 (and a few light and portrait), into docs/images/small-display
	mkdir -p docs/images/small-display
	for scene in reply long page thinking working media approval pressed approval-long holding listening sliding \
			transcribing voice-error offline setup pairing rest lock empty uncalibrated calibrate check \
			button button-empty button-approval button-choosing keyboard keyboard-approval keyboard-listening \
			typing question keyboard-empty fresh fresh-button chats \
			watch watch-empty elsewhere; do \
		$(PY) -m lantern display --demo $$scene --theme dark --size 320x240 \
			--png docs/images/small-display/$$scene.png >/dev/null 2>&1 || exit 1; \
	done
	for scene in reply approval listening button-approval; do \
		$(PY) -m lantern display --demo $$scene --theme light --size 320x240 \
			--png docs/images/small-display/$$scene-light.png >/dev/null 2>&1 || exit 1; \
		$(PY) -m lantern display --demo $$scene --theme dark --size 240x320 \
			--png docs/images/small-display/$$scene-portrait.png >/dev/null 2>&1 || exit 1; \
	done

screen:           ## the native screen (screen/, docs/native-ui.md), a release build
	cd screen && cargo build --release

screen-test:      ## its formatting, lints and tests
	cd screen && cargo fmt --check && cargo clippy --all-targets -- -D warnings && cargo test

screen-shots: screen  ## its screenshot tour at four sizes, into /tmp/lantern-screen-shots (stop make fake and make dev first)
	bash screen/shots.sh /tmp/lantern-screen-shots

bundle:
	bash device/build-bundle.sh

deploy: bundle    ## make deploy PI=desk [INSTALL_ARGS=--small-display]  (over Tailscale SSH)
	@test -n "$(PI)" || (echo "usage: make deploy PI=<desk's tailnet name>" && false)
	f=$$(ls -t dist/lantern-*-arm64.tar.zst | head -n1); \
	scp "$$f" device/install.sh $(PI):/tmp/ && \
	ssh $(PI) "sudo bash /tmp/install.sh --bundle /tmp/$$(basename $$f) --yes $(INSTALL_ARGS)"
