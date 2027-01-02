import argparse
import sys
from pathlib import Path

from anthropic import Anthropic

from tarot.ingest.chunk import qwen_token_counter
from tarot.policy import Policy, check_policy
from tarot.synthetic import reword
from tarot.synthetic.sft import export_sft
from tarot.synthetic.term_sheets import write_corpus


def _reword(args: list[str]) -> None:
    p = argparse.ArgumentParser(prog="python -m tarot.synthetic reword")
    p.add_argument("--n", type=int, default=3000)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--per-type", type=int, default=300)
    p.add_argument("--out", type=Path, default=Path("data/synthetic/reworded.jsonl"))
    a = p.parse_args(args)
    reword.require_permission()
    dropped = reword.reword(Anthropic(), a.n, a.seed, a.per_type, a.out)
    print(f"wrote {a.out}, dropped {dict(dropped)}")


def _label_real(args: list[str]) -> None:
    p = argparse.ArgumentParser(prog="python -m tarot.synthetic label-real")
    p.add_argument("raw_dir", type=Path, help="crawled filings, without the G1 and G3 ones")
    p.add_argument("--g3-dir", type=Path, required=True, help="the reserved G3 filings")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--per-type", type=int, default=40)
    p.add_argument("--out", type=Path, default=Path("data/synthetic/real.jsonl"))
    a = p.parse_args(args)
    reword.require_permission()
    dropped = reword.label_real(
        Anthropic(),
        a.raw_dir,
        reword.load_reserved(g3_folder=a.g3_dir),
        qwen_token_counter(),
        lambda text: check_policy(text, Policy.prompt_injection).flagged,
        a.per_type,
        a.seed,
        a.out,
    )
    print(f"wrote {a.out}, dropped {dict(dropped)}")


def _export_mixed(args: list[str]) -> None:
    p = argparse.ArgumentParser(prog="python -m tarot.synthetic export-mixed")
    folder = Path("data/synthetic")
    p.add_argument("--synthetic", type=Path, default=folder / "sft.jsonl")
    p.add_argument("--reworded", type=Path, default=folder / "reworded.jsonl")
    p.add_argument("--real", type=Path, default=folder / "real.jsonl")
    p.add_argument("--out", type=Path, default=folder / "lora_a.jsonl")
    p.add_argument("--readme", type=Path, default=reword.README)
    p.add_argument("--check", action="store_true", help="only compare the README with the file")
    a = p.parse_args(args)
    if a.check:
        reword.check_readme(a.reworded, a.real, a.out, a.readme)
        print(f"{a.readme} matches {a.out}")
        return
    reserved = reword.load_reserved()
    n = reword.export_mixed(a.synthetic, a.reworded, a.real, a.out, reserved, a.readme)
    print(f"wrote {n} rows to {a.out}")


_COMMANDS = {"reword": _reword, "label-real": _label_real, "export-mixed": _export_mixed}


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    if args and args[0] in _COMMANDS:
        _COMMANDS[args[0]](args[1:])
        return
    if args[:1] == ["export-sft"]:
        p = argparse.ArgumentParser(prog="python -m tarot.synthetic export-sft")
        p.add_argument("--n", type=int, default=50)
        p.add_argument("--seed", type=int, default=0)
        p.add_argument("--out", default="data/synthetic/sft.jsonl")
        a = p.parse_args(args[1:])
        written, skipped = export_sft(a.n, a.seed, a.out)
        print(f"wrote {written} rows, skipped {skipped} duplicate prompts to {a.out}")
        return
    p = argparse.ArgumentParser(prog="python -m tarot.synthetic")
    p.add_argument("--n", type=int, default=50)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--out", default="data/synthetic/term_sheets")
    p.add_argument("--split", choices=("train", "eval"), default="train")
    a = p.parse_args(args)
    print(f"wrote {write_corpus(a.n, a.seed, a.out, split=a.split)} documents to {a.out}")


if __name__ == "__main__":
    main()
