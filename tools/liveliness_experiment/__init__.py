"""The liveliness experiments E1 (memory ablation) and E2 (model ceiling on the interactive sites).

Design, cases and every data substitution: docs/reference/AGENT_LIVELINESS_BRAINSTORM.md §5.1.
Read-only on the databases (a scratch copy is never written); model calls go through tools/llm_compare and
the arms are judged by the production gates, not by a reimplementation of them.

    python3 -m tools.liveliness_experiment.run e1 --models go:glm-5.3-flash
    python3 -m tools.liveliness_experiment.run e2 --models go:glm-5.3-flash go:muse-spark-1.3-contributor go:glm-5.3
"""
