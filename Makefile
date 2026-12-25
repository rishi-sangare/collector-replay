BASELINE ?= qa/baselines/local-mlx.json

.PHONY: db llm-mac llm-ollama test clips suite suite-record report gate baseline psql

db:            ## Postgres on 127.0.0.1:18132
	docker compose -p collector-replay up -d --wait db

llm-mac:       ## local LLM on Apple Silicon, no key (OpenAI-compatible, port 8100)
	uvx --from mlx-lm mlx_lm.server --model mlx-community/Qwen2.5-7B-Instruct-4bit --port 8100

llm-ollama:    ## local LLM in Docker, no key (port 11434); then LLM_BASE_URL=http://127.0.0.1:11434/v1 LLM_MODEL=qwen2.5:7b
	docker run -d --name replay-ollama -p 127.0.0.1:11434:11434 -e OLLAMA_CONTEXT_LENGTH=8192 ollama/ollama
	docker exec replay-ollama ollama pull qwen2.5:7b

test:          ## unit tests, no keys, no LLM
	uv run pytest -q

clips:         ## re-render caller audio after editing harness/callers.yaml (macOS)
	uv run python -m harness.audio

suite: db      ## all 25 callers, grade, store, gate (P="-c c01 -c c21" for a subset)
	GATE_ARGS="--baseline $(BASELINE)" scripts/suite.sh --env local-mlx $(P)

suite-record: db  ## same, and save a stereo WAV of every call under reports/<run>/audio/
	GATE_ARGS="--baseline $(BASELINE)" scripts/suite.sh --env local-mlx --record $(P)

report:
	open reports/latest.html

baseline:      ## make the last run the latency baseline for this machine
	uv run python -m qa.gate --write-baseline $(BASELINE)

psql:
	docker compose -p collector-replay exec db psql -U replay replay
