.PHONY: demo demo-build demo-clips example up down logs health test clean

# Payload selection — all three aliases resolve to the same thing:
#   make demo JSON=examples/hero/script.json
#   make demo PAYLOAD=examples/hero/script.json
#   make example SLUG=hero
PAYLOAD ?=
JSON ?=
SLUG ?=
RESOLVED_PAYLOAD = $(if $(PAYLOAD),$(PAYLOAD),$(if $(JSON),$(JSON),$(if $(SLUG),examples/$(SLUG)/script.json,)))
PAYLOAD_ENV = $(if $(strip $(RESOLVED_PAYLOAD)),PAYLOAD=$(strip $(RESOLVED_PAYLOAD)),)

demo:            ## pull prebuilt image, render the bundled procedural demo, stop
	$(PAYLOAD_ENV) ./scripts/demo.sh

demo-build:      ## build from source instead of pulling (slower first time)
	BUILD=1 $(PAYLOAD_ENV) ./scripts/demo.sh

demo-clips:      ## render the bundled video-clips payload (sample_assets/clips/raw)
	PAYLOAD=sample_assets/demo_payload_clips.json ./scripts/demo.sh

example:         ## render a bundled example: make example SLUG=motivational-quote
	@test -n "$(SLUG)" || { echo "usage: make example SLUG=<slug>   (see examples/README.md)"; exit 2; }
	@test -f "examples/$(SLUG)/script.json" || { echo "no such example: examples/$(SLUG)/script.json"; exit 2; }
	PAYLOAD=examples/$(SLUG)/script.json ./scripts/demo.sh

up:              ## pull + start the engine in the background
	docker compose pull --quiet engine || docker compose pull engine
	docker compose up -d

down:            ## stop and remove the container
	docker compose down

logs:            ## follow engine logs
	docker compose logs -f engine

health:          ## check the engine is alive
	curl -fsS http://127.0.0.1:5000/health

test:            ## run the test suite locally (needs requirements-dev.txt)
	python -m pytest -q

clean:           ## remove generated sample output (sudo if container wrote root files)
	rm -rf sample_assets/final sample_assets/cache
