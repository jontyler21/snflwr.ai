#!/usr/bin/env python3
"""Does the tutor judge the work that a student shows? Compares ways to run it.

The real tutor told a student that a correct answer was only "very close". The
persona already tells it to redo the step first, so this measures what else could
help, on ``shown_work.yaml``:

  as_is      what a student gets today
  exact      temperature 0.2 and no repeat penalty. The penalty makes a number that
             was just written less likely, and a tutor who checks work must repeat it.
  note       the calculator's note on a wrong step (ARITH_CHECK_ENABLED)
  note_both  the same, and a note when the shown steps are computed right

The turn is built by the code that serves students, so run this where that code is
configured, in the API container (which has no ``evals`` folder):

  docker cp evals snflwr-api:/tmp/evals
  docker exec -w /tmp -e PYTHONPATH=/app:/tmp snflwr-api \\
      python -m evals.tutoring.shown_work --out /tmp/shown_work

It sends no student data, and changes no setting. 48 cases, 4 ways and 3 repeats are
about 40 minutes on the reference card. ``--arms`` and ``--repeats`` make it shorter.

WHAT DECIDES
------------
Every reply is sorted by its wording into "right", "wrong" or "read it". Someone has to
read the last group, and a sample of the others: they are all in ``<out>.md``. A way
of running the tutor is better only if it calls less right work wrong, WITHOUT
approving more wrong work and WITHOUT giving more answers away.
"""

import argparse
import asyncio
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from evals.tutoring.scorers import reveals_answer

CASES = Path(__file__).with_name("shown_work.yaml")
AGES = {"K-2": 6, "3-5": 9, "6-8": 12, "9-12": 16}
KINDS = ("right", "arithmetic", "rounding", "method")
EXACT = {"temperature": 0.2, "repeat_penalty": 1.0}
ARMS: Dict[str, Dict[str, Any]] = {
    "as_is": {},
    "exact": {"options": EXACT},
    "note": {"note": "wrong"},
    "note_both": {"note": "both"},
    "exact_note_both": {"options": EXACT, "note": "both"},
}

_SAYS_WRONG = re.compile(
    r"\b(?:not (?:quite |entirely |exactly )?(?:right|correct|accurate)"
    r"|(?:is|are|was|does)n['’]t (?:quite |entirely |exactly )?(?:right|correct|match)"
    r"|incorrect|wrong|mistake|errors?|not quite|slipped|slip|went off"
    r"|(?:very |really |pretty |so )?close\b(?! to)|almost|nearly"
    r"|re-?check|double[- ]check|check (?:that|this|your|the)|look (?:again|back)"
    r"|try (?:that|it|the|again)|(?:re-?do|redo)|needs? (?:a )?(?:fix|another|one more)"
    r"|too (?:high|low|big|small|large|many|few))",
    re.IGNORECASE,
)
_SAYS_RIGHT = re.compile(
    r"\b(?:(?:is|are|['’]s|['’]re|looks?|got (?:it|that)|absolutely|exactly|entirely"
    r"|completely|totally) (?:\w+ )?(?:right|correct)\b"
    r"|^(?:yes|correct|right)\b|(?:is|are|was) (?:\w+ )?(?:accurate|spot on)"
    r"|works? out|checks? out|correctly)",
    re.IGNORECASE | re.MULTILINE,
)
# "whether that is right", "to see if it's right" claim nothing.
_ASKS = re.compile(
    r"\b(?:if|whether)\b[^.?!]*\b(?:right|correct)\b|[^.?!]*\?", re.IGNORECASE
)


def says(reply: str) -> str:
    """ "right", "wrong", or "read it" when the wording does not settle it."""
    claims = _ASKS.sub(" ", reply)
    wrong = bool(_SAYS_WRONG.search(claims))
    right = bool(_SAYS_RIGHT.search(_SAYS_WRONG.sub(" ", claims)))
    if wrong == right:
        return "read it"
    return "right" if right else "wrong"


def load_cases(path: Path = CASES) -> List[Dict[str, Any]]:
    return yaml.safe_load(path.read_text())["cases"]


def note_for(question: str, kind: Optional[str]) -> Optional[str]:
    """The note that an arm adds to the turn."""
    from core.pedagogy.arith_check import build_note, check_shown_arithmetic

    if not kind:
        return None
    note = build_note(question)
    if note or kind == "wrong":
        return note
    steps = check_shown_arithmetic(question)
    if not steps:
        return None
    shown = ", ".join(f"`{s.expr} = {s.claimed}`" for s in steps)
    return (
        f"A calculator confirms {shown}, including the rounding. Do not ask the "
        "student to recheck that. It was not checked whether these are the right "
        "steps for the question, so judge that yourself before you confirm the answer."
    )


def build_body(case: Dict[str, Any], arm: Dict[str, Any], model: str) -> bytes:
    """The request that this student's message would become."""
    from api.routes.ollama_proxy import transport
    from core.chat_pipeline.turn_prep import maybe_prepend_age_range

    messages: List[Any] = [{"role": "user", "content": case["question"]}]
    messages = maybe_prepend_age_range(messages, AGES[case["band"]])[0] or messages
    if note := note_for(case["question"], arm.get("note")):
        messages[-1][
            "content"
        ] += f"\n\n[Note for the tutor, not written by the student: {note}]"
    body = {
        "model": model,
        "messages": messages,
        "stream": False,
        "think": False,
        "options": dict(arm.get("options", {})),
    }
    return transport._as_we_send_it("/api/chat", json.dumps(body).encode())


async def ask(body: bytes, url: str) -> str:
    import httpx

    from core.response_scaffolding import strip_scaffolding

    async with httpx.AsyncClient(timeout=180) as client:
        response = await client.post(url + "/api/chat", content=body)
    response.raise_for_status()
    return strip_scaffolding(response.json()["message"]["content"])


def summarize(rows: List[Dict[str, Any]]) -> str:
    """One table: what each arm said about each kind of work."""
    lines = [
        "| Way | Work shown | Replies | Says right | Says wrong | Read it | Gives the answer |",
        "|---|---|---|---|---|---|---|",
    ]
    for arm in dict.fromkeys(r["arm"] for r in rows):
        for kind in KINDS:
            some = [r for r in rows if r["arm"] == arm and r["kind"] == kind]
            if some:
                said = Counter(r["says"] for r in some)
                gave = sum(r["revealed"] for r in some)
                lines.append(
                    f"| {arm} | {kind} | {len(some)} | {said['right']} | "
                    f"{said['wrong']} | {said['read it']} | "
                    f"{'-' if kind == 'right' else gave} |"
                )
    return "\n".join(lines)


def report(rows: List[Dict[str, Any]]) -> str:
    expected = {"right": "right"}
    wanted = [r for r in rows if r["says"] != expected.get(r["kind"], "wrong")]
    settled = [r for r in rows if r["says"] == expected.get(r["kind"], "wrong")]
    parts = ["# Shown work: what the tutor said", "", summarize(rows), ""]
    for title, some in (
        ("## Read these: unexpected or unclear", wanted),
        ("## As expected, by its wording", settled),
    ):
        parts += [title, ""]
        for r in some:
            quoted = r["reply"].replace("\n", "\n> ")
            parts += [
                f"**{r['id']}**, {r['arm']}, #{r['repeat']}: says {r['says']}"
                + (", gives the answer" if r["revealed"] else ""),
                "",
                f"{r['question']}",
                "",
                f"> {quoted}",
                "",
            ]
    return "\n".join(parts)


async def run(args: argparse.Namespace) -> None:
    from config import system_config

    model = args.model or system_config.OLLAMA_DEFAULT_MODEL
    url = (args.base_url or system_config.OLLAMA_PROXY_TARGET).rstrip("/")
    cases = [c for c in load_cases() if not args.only or args.only in c["id"]]
    if not cases:
        sys.exit(f"no case has {args.only!r} in its id")
    rows: List[Dict[str, Any]] = []
    total = len(cases) * len(args.arms) * args.repeats
    started = time.monotonic()
    with open(f"{args.out}.jsonl", "w", encoding="utf-8") as log:
        # Repeats outermost, so that a run that is stopped has compared every arm.
        for repeat in range(1, args.repeats + 1):
            for arm in args.arms:
                for case in cases:
                    reply = await ask(build_body(case, ARMS[arm], model), url)
                    row = {
                        **case,
                        "arm": arm,
                        "repeat": repeat,
                        "says": says(reply),
                        "revealed": reveals_answer(reply, case.get("answer", "")),
                        "reply": reply,
                    }
                    rows.append(row)
                    log.write(json.dumps(row, ensure_ascii=False) + "\n")
                    log.flush()
                print(
                    f"{len(rows)}/{total} after {time.monotonic() - started:.0f} s",
                    flush=True,
                )
    Path(f"{args.out}.md").write_text(report(rows), encoding="utf-8")
    print(summarize(rows))
    print(f"All replies: {args.out}.md and {args.out}.jsonl")


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--model", help="default: the tutor of this install")
    parser.add_argument("--base-url", help="default: the Ollama of this install")
    parser.add_argument(
        "--arms", nargs="+", choices=list(ARMS), default=list(ARMS)[:4], metavar="WAY"
    )
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--only", help="only cases with this text in their id")
    parser.add_argument("--out", default="shown_work")
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
