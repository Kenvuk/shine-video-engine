.PHONY: demo demo-clips up down logs health test lint clean

demo:            ## pull/start, render the bundled procedural demo, stop
	./scripts/demo.sh

demo-clips:      ## same, but render the video-clips payload (bundled clips/raw)
	PAYLOAD=sample_assets/demo_payload_clips.json ./scripts/demo.sh

up:              ## start the engine in the background
	docker compose up -d --build

down:            ## stop and remove the container
	docker compose down

logs:            ## follow engine logs
	docker compose logs -f engine

health:          ## check the engine is alive
	curl -fsS http://127.0.0.1:5000/health

test:            ## run the test suite locally (needs requirements-dev.txt)
	python -m pytest -q

clean:           ## remove generated sample output
	rm -rf sample_assets/final sample_assets/cache
