-- One row per suite run.
CREATE TABLE IF NOT EXISTS runs (
    id          TEXT PRIMARY KEY,
    started_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    git_sha     TEXT,
    env         TEXT,                 -- local-mlx | ci-ollama-cpu | ...
    llm_model   TEXT,
    tts         TEXT,
    notes       TEXT,
    summary     JSONB                 -- the gate's view of the run
);

CREATE TABLE IF NOT EXISTS calls (
    id                TEXT PRIMARY KEY,
    run_id            TEXT REFERENCES runs(id) ON DELETE CASCADE,
    caller_id         TEXT NOT NULL,
    account_id        TEXT NOT NULL,
    outcome           TEXT,
    expected_outcome  TEXT,
    verified          BOOLEAN,
    hardship_routed   BOOLEAN,
    plan              JSONB,
    guard_blocks      INT NOT NULL DEFAULT 0,
    duration_s        REAL,
    hung_up_by        TEXT,
    error             TEXT,
    tone_score        INT,              -- LLM judge, 1-5
    tone_reason       TEXT
);

-- Everything said, both sides, in order.
CREATE TABLE IF NOT EXISTS lines (
    call_id   TEXT REFERENCES calls(id) ON DELETE CASCADE,
    idx       INT NOT NULL,
    t         REAL NOT NULL,            -- seconds into the call
    speaker   TEXT NOT NULL,            -- agent | caller
    text      TEXT NOT NULL,
    node      TEXT,
    verified  BOOLEAN,
    PRIMARY KEY (call_id, idx)
);

-- One row per caller turn the agent answered: the latency waterfall.
CREATE TABLE IF NOT EXISTS timings (
    call_id                     TEXT REFERENCES calls(id) ON DELETE CASCADE,
    idx                         INT NOT NULL,
    t                           REAL NOT NULL,
    path                        TEXT,      -- tool | text | code
    endpoint_ms                 INT,       -- caller's last word -> turn judged over (VAD + Smart Turn)
    stt_ms                      INT,       -- VAD stop -> final transcript (simulated oracle)
    llm_ttft_ms                 INT,       -- LLM request -> first token or tool call
    llm_calls                   INT,
    tts_ttfb_ms                 INT,       -- text -> first audio
    vad_stop_to_first_audio_ms  INT,
    speech_end_to_bot_start_ms  INT,
    heard_ms                    INT,       -- measured on the phone leg
    PRIMARY KEY (call_id, idx)
);

CREATE TABLE IF NOT EXISTS turn_taking (
    call_id  TEXT REFERENCES calls(id) ON DELETE CASCADE,
    kind     TEXT NOT NULL,                -- talk_over | early_cut | barge_in_slow | barge_in_missed | no_response | missed_reprompt | barge_in | reprompt
    at       REAL NOT NULL,
    value_s  REAL,
    detail   TEXT
);

CREATE TABLE IF NOT EXISTS rule_results (
    call_id   TEXT REFERENCES calls(id) ON DELETE CASCADE,
    rule      TEXT NOT NULL,
    kind      TEXT NOT NULL,               -- compliance (blocks CI) | quality
    passed    BOOLEAN NOT NULL,
    evidence  TEXT,
    at        REAL,
    PRIMARY KEY (call_id, rule)
);
