.PHONY: demo demo-build demo-clips up down logs health test clean

demo:            ## pull prebuilt image, render the bundled procedural demo, stop
	./scripts/demo.sh

demo-build:      ## build from source instead of pulling (slower first time)
	BUILD=1 ./scripts/demo.sh

demo-clips:      ## render the bundled video-clips payload (sample_assets/clips/raw)
	PAYLOAD=sample_assets/demo_payload_clips.json ./scripts/demo.sh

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
