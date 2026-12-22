"""Agent eval: about 20 realistic requests through the REAL engine, gates, Stream and oni-tools server.

Only the outside world is fake (Messages, Gmail, calendars, Stage, Codex, paid providers): see
:mod:`evals.agent.fakes`. The Vault, board, Calendar and schedule are the real stores in a temporary folder,
seeded with an invented persona (:mod:`evals.agent.persona`). Grading is plain code over what was recorded;
a small Haiku judge is used only for the honesty of a sentence, and every such check is labelled ``judge``.

    python -m evals.agent --list
    python -m evals.agent                          # every case once (spends subscription usage)
    python -m evals.agent --only greeting --repeat 3 --model haiku --json /tmp/out.json
    PYTHONPATH=/path/to/other/checkout/src python -m evals.agent    # the same cases against other Oni code
"""
