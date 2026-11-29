# Deterministic detection and LLM narration

All decisions and evidence come from `structuring/detector.py`. `is_candidate`
selects positive credits strictly below the threshold. `_detect_account` checks
the inclusive time window, minimum count and strictly greater aggregate total,
and selects one valid window per overlapping episode. Identical input and config
produce identical flags regardless of input order. Money uses Decimal and time
comparisons use exact timedelta values.

The LLM receives only an account/rule/result summary: count, total, observed
timestamps, elapsed hours and the computed fact that all individual credits are
below the threshold. No transaction rows, counterparties, channels, excluded
deposits or other accounts cross this boundary. Exact evidence stays in JSON.
`detect_structuring` makes flags; `narration_facts` selects allowed facts;
`build_messages` asks only for prose. Provider output cannot modify a flag.

Calls are sequential with configurable pacing and one bounded 429 retry. Errors,
incomplete responses and rejected prose produce a labeled deterministic fallback.
Numeric-token matching, required facts, paragraph limits and a small verdict/intent
filter are defense in depth, not proof of semantic truth: allowed numbers can
still be assigned to the wrong facts. The draft's claim that matching numbers
prevented hallucination was too strong.

An alternative is an LLM candidate generator followed by deterministic verification.
Accounts omitted by the model would never be checked, making false negatives
invisible, and the model would receive the full transaction list. The deterministic
scan is inexpensive enough to check every account directly; the LLM's useful role
is expressing an already computed result in readable language.
