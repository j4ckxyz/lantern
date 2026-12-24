# Everyday commands. See AGENTS.md for what each part is.

PY ?= .venv/bin/python
PI ?=
INSTALL_ARGS ?=

.PHONY: setup test lint copy-check bundle dev fake deploy screen screen-test screen-shots

setup:            ## a development environment: a Python venv (screen/README.md for Rust)
	python3 -m venv .venv && $(PY) -m pip install -q -e ".[dev]"

test: lint copy-check  ## everything that runs without hardware
	$(PY) -m pytest -q

lint:
	$(PY) -m pyflakes src tests
	bash -n device/install.sh device/build-bundle.sh device/touch.sh screen/device/install.sh
	sh -n device/console.sh screen/device/lantern-screen-use

copy-check:       ## British English copy has no em dashes, anywhere a person reads
	@! grep -rn --include='*.md' --include='*.py' --include='*.sh' \
		--include='*.rs' --include='*.slint' \
		$$(printf '\xe2\x80\x94') docs src device screen/src screen/ui screen/README.md screen/device README.md AGENTS.md PLAN.md \
		|| (echo "em dash found (above): use a colon, comma or full stop instead" && false)

fake:             ## a stand-in Hermes on 127.0.0.1:9119 (user ada, password pw)
	$(PY) -m lantern fakehermes --port 9119

dev:              ## the service in development mode; then open a window on it (screen/README.md)
	LANTERN_HOME=/tmp/lantern-dev $(PY) -m lantern run --dev

screen:           ## the screen (screen/, docs/native-ui.md), a release build
	cd screen && cargo build --release

screen-test:      ## its formatting, lints and tests
	cd screen && cargo fmt --check && cargo clippy --all-targets -- -D warnings && cargo test

screen-shots: screen  ## its screenshot tour at four sizes, into /tmp/lantern-screen-shots (stop make fake and make dev first)
	bash screen/shots.sh /tmp/lantern-screen-shots

bundle:           ## the release for the Pi: the service and the screen (needs cargo-zigbuild)
	bash device/build-bundle.sh

deploy: bundle    ## make deploy PI=desk [INSTALL_ARGS=...]  (over Tailscale SSH)
	@test -n "$(PI)" || (echo "usage: make deploy PI=<desk's tailnet name>" && false)
	f=$$(ls -t dist/lantern-*-arm64.tar.zst | head -n1); \
	scp "$$f" device/install.sh $(PI):/tmp/ && \
	ssh $(PI) "sudo bash /tmp/install.sh --bundle /tmp/$$(basename $$f) --yes $(INSTALL_ARGS)"
