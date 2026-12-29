"""Create one GitHub issue per open ticket. Prints the list; creates nothing without --create."""

import argparse
import json
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

TICKETS = Path(__file__).parents[1] / "docs" / "tickets"
REPO = "luca7ok/Term-Sheet-Tarot"
ROW = re.compile(r"\| \[(W\d-\d\d)\]\((\S+\.md)\) (.+?) \| (\S+) \| (.+?) \|")
# merged, but the ticket index still lists them as ready
MERGED = {"W1-10", "W1-11", "W1-12", "W1-13", "W1-14", "W2-03"}


@dataclass(frozen=True)
class Ticket:
    id: str
    file: str
    title: str
    status: str
    blockers: tuple[str, ...]

    @property
    def labels(self) -> list[str]:
        return ["ticket", f"wave-{self.id[1]}", *([self.status] * self.status.endswith("human"))]

    def body(self) -> str:
        text = (TICKETS / self.file).read_text()
        goal = text.split("**What to build:**")[1].split("\n\n")[0].strip()
        files = text.split("## Files\n")[1].split("\n## ")[0].strip()
        url = f"https://github.com/{REPO}/blob/main/docs/tickets/{self.file}"
        return (
            f"{goal}\n\n**Full ticket:** [{self.file}]({url}). It is the only spec.\n\n"
            f"**Files**\n\n{files}\n\n"
            "Assign yourself before you start, and put `Closes #<this issue>` in the PR."
        )


def open_tickets(skip: set[str]) -> list[Ticket]:
    rows = ROW.findall((TICKETS / "README.md").read_text())
    if len(rows) != len(list(TICKETS.glob("W*.md"))):
        raise SystemExit("the ticket index and the ticket files do not match")
    done = {id for id, _, _, status, _ in rows if status == "done"} | skip
    left = {row[0] for row in rows} - done
    return [
        Ticket(id, file, title, status, tuple(b for b in blocked.split(", ") if b in left))
        for id, file, title, status, blocked in rows
        if id in left
    ]


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, stdout=subprocess.PIPE, text=True).stdout


def create(tickets: list[Ticket]) -> None:
    for label in sorted({label for t in tickets for label in t.labels}):
        gh("label", "create", label, "--force", "--color", "5319e7", "--repo", REPO)
    # a second run continues where the first one stopped
    query = ("--state", "all", "--label", "ticket", "--limit", "500", "--json", "number,title")
    found = json.loads(gh("issue", "list", "--repo", REPO, *query))
    numbers = {issue["title"].split(":")[0]: str(issue["number"]) for issue in found}
    for t in tickets:
        if t.id not in numbers:
            args = (
                "--title",
                f"{t.id}: {t.title}",
                "--body",
                t.body(),
                "--label",
                ",".join(t.labels),
            )
            numbers[t.id] = gh("issue", "create", "--repo", REPO, *args).strip().rsplit("/", 1)[1]
            print(f"#{numbers[t.id]} {t.id}")
            time.sleep(2)  # GitHub limits how fast issues can be created
    for t in tickets:
        if t.blockers:
            blockers = ",".join(numbers[b] for b in t.blockers)
            gh("issue", "edit", numbers[t.id], "--repo", REPO, "--add-blocked-by", blockers)
            time.sleep(1)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--create", action="store_true", help="create the issues on GitHub")
    p.add_argument("--skip", nargs="*", default=[], help="more tickets that are done")
    p.add_argument("--show", help="print the full issue text of one ticket")
    a = p.parse_args()
    tickets = open_tickets(MERGED | set(a.skip))
    for t in tickets:
        if a.show in (None, t.id):
            blocked = ", ".join(t.blockers) or "-"
            print(f"{t.id}: {t.title} [{', '.join(t.labels)}] blocked by: {blocked}")
        if a.show == t.id:
            print("\n" + t.body())
    print(f"\n{len(tickets)} issues")
    if a.create:
        create(tickets)


if __name__ == "__main__":
    main()
