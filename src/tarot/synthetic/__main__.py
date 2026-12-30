import argparse
import sys

from tarot.synthetic.sft import export_sft
from tarot.synthetic.term_sheets import write_corpus


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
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
