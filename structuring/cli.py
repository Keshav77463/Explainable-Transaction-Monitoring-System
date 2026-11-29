from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

from .detector import detect_structuring, load_config, load_transactions
from .explainer import GroqClient, OllamaClient, explain_flags, facts_for


def _print_console(text: str) -> None:
    """Keep valid LLM Unicode from crashing redirected Windows consoles."""
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    print(text.encode(encoding, errors="backslashreplace").decode(encoding))


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Detect structuring and explain each flag.")
    p.add_argument("--transactions", default="data/transactions.csv")
    p.add_argument("--config", default="data/config.json")
    p.add_argument("--out", default="flags.json")
    p.add_argument("--provider", choices=["groq", "ollama", "template"], default="template",
                   help="template = no LLM calls (default); groq needs GROQ_API_KEY; ollama needs a local server")
    p.add_argument("--model", default=None)
    p.add_argument("--min-interval", type=float, default=2.1, metavar="SECONDS",
                   help="minimum interval between LLM request starts (default: 2.1)")
    p.add_argument("--max-retry-wait", type=float, default=30.0, metavar="SECONDS",
                   help="maximum Retry-After delay to honor before using templates")
    p.add_argument("--require-llm", action="store_true",
                   help="exit with status 2 if any narrative falls back; evidence is still saved")
    a = p.parse_args(argv)

    if any(not math.isfinite(v) or v < 0 for v in (a.min_interval, a.max_retry_wait)):
        p.error("LLM timing options must be finite and nonnegative")
    if a.require_llm and a.provider == "template":
        p.error("--require-llm needs --provider groq or ollama")
    output_path = Path(a.out).resolve()
    if output_path in {Path(a.config).resolve(), Path(a.transactions).resolve()}:
        p.error("--out must not overwrite an input file")
    try:
        cfg = load_config(a.config)
        txns = load_transactions(a.transactions)
    except (OSError, ValueError) as exc:
        p.error(str(exc))
    flags = detect_structuring(txns, cfg)          # <-- the only place a flag decision is made

    client = None
    if a.provider == "groq":
        client = GroqClient(model=a.model) if a.model else GroqClient()
    elif a.provider == "ollama":
        client = OllamaClient(model=a.model) if a.model else OllamaClient()

    explanations = explain_flags(flags, client, min_interval_s=a.min_interval,
                                 max_retry_wait_s=a.max_retry_wait)
    llm_narratives = sum(1 for e in explanations if e.source == "llm")

    out = [
        {**facts_for(f), "narrative": e.narrative, "narrative_source": e.source, "fallback_reason": e.fallback_reason}
        for f, e in zip(flags, explanations)
    ]
    try:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("w", encoding="utf-8") as fh:
            json.dump(out, fh, indent=2)
            fh.write("\n")
    except OSError as exc:
        p.error(f"cannot write output: {exc}")

    _print_console(f"{len(txns)} transactions, {len(flags)} flagged account-episodes "
          f"({len({f.account_id for f in flags})} accounts); {llm_narratives} narratives from LLM, "
          f"{len(flags) - llm_narratives} from template -> {a.out}")
    for f, e in zip(flags, explanations):
        _print_console(f"\n[{f.account_id}] ({e.source}{'; ' + e.fallback_reason if e.fallback_reason else ''})\n{e.narrative}")
    return 2 if a.require_llm and llm_narratives != len(flags) else 0


if __name__ == "__main__":
    sys.exit(main())
