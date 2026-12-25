"""Decide which models an installation needs and how to build them.

Kubernetes has no host shell to run deploy.sh in, so a Job installs the models.
Its first container runs this module from the API image, which holds the certified
registry and the tutor's Modelfile. Its second container has the `ollama` client
and only follows the plan written here:

    pull.txt             models to download, one per line
    create/N.modelfile   a model to build
    create/N.name        and the name to give it

Usage: python -m core.inference.model_install OUTPUT_DIR
"""

from __future__ import annotations

import logging
import re
import sys
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from resource_detection import recommend_num_gpu

from core.inference.modelfile import DEFAULT_MODELFILE
from core.serving_plan import CERTIFIED_BACKBONES, GPU_RESERVE_GB, _detect_vram_gb

# "<name>-cpu" is not a published model. It is the public model with `num_gpu 0`,
# built locally so that the tutor can never evict the classifier from the GPU.
_CPU_VARIANT = re.compile(r"^(?P<name>[^:]+)-cpu(:.*)?$")
_CPU_VARIANT_TAGS = {"granite4.1-guardian": "8b-q4_K_M"}


class InstallError(RuntimeError):
    """This configuration cannot serve tutoring, so nothing should be downloaded."""


def _tutor(model: str, vram_gb: float) -> Tuple[str, str]:
    """(base model, Modelfile) for a certified tutor on a card of this size."""
    entry = next(
        (e for e in CERTIFIED_BACKBONES if e.engine == "ollama" and e.model == model),
        None,
    )
    if entry is None:
        raise InstallError(
            f"OLLAMA_DEFAULT_MODEL={model!r} is not a certified tutor, so the app "
            "would keep tutoring off. Certified: "
            + ", ".join(e.model for e in CERTIFIED_BACKBONES if e.engine == "ollama")
        )
    needed = entry.vram_gb + GPU_RESERVE_GB
    if vram_gb < needed:
        raise InstallError(
            f"{model} needs a GPU with {needed:.0f} GB of memory, but "
            f"INFERENCE_VRAM_GB is {vram_gb:g}. Set it to the memory of the GPU that "
            "Ollama runs on."
        )
    text = DEFAULT_MODELFILE.read_text(encoding="utf-8")
    for directive, value in (
        ("FROM", entry.base),
        ("PARAMETER num_ctx", entry.num_ctx),
    ):
        text, count = re.subn(
            rf"^{directive} .*$", f"{directive} {value}", text, flags=re.MULTILINE
        )
        if count != 1:
            raise InstallError(
                f"expected one '{directive}' line in {DEFAULT_MODELFILE}, found {count}"
            )
    layers = recommend_num_gpu(entry.base, vram_gb=vram_gb)
    return entry.base, f"{text.rstrip()}\n\nPARAMETER num_gpu {layers}\n"


def _classifier(model: str) -> Tuple[str, Optional[str]]:
    """(model to pull, Modelfile to build from it or None)."""
    match = _CPU_VARIANT.match(model)
    if not match:
        return model, None
    name = match["name"]
    base = f"{name}:{_CPU_VARIANT_TAGS.get(name, '8b')}"
    return base, f"FROM {base}\nPARAMETER num_gpu 0\nPARAMETER temperature 0\n"


def write_plan(
    out: Path, tutor: str, safety: str, vram_gb: float, checkers: Sequence[str] = ()
) -> None:
    """Write the plan, or raise InstallError before writing anything.

    ``checkers`` are the published models that the other checks call. Empty names
    are settings that are turned off.
    """
    tutor_base, tutor_modelfile = _tutor(tutor, vram_gb)
    safety_base, safety_modelfile = _classifier(safety)

    builds = [(tutor, tutor_modelfile)]
    if safety_modelfile is not None:
        builds.append((safety, safety_modelfile))

    create = out / "create"
    create.mkdir(parents=True, exist_ok=True)
    pulls = dict.fromkeys([tutor_base, safety_base, *filter(None, checkers)])
    (out / "pull.txt").write_text("\n".join(pulls) + "\n", encoding="utf-8")
    for index, (name, modelfile) in enumerate(builds):
        (create / f"{index}.modelfile").write_text(modelfile, encoding="utf-8")
        (create / f"{index}.name").write_text(f"{name}\n", encoding="utf-8")


def _settings() -> Tuple[str, str, List[str]]:
    """(tutor, safety classifier, models of the other checks)."""
    # Importing these starts the safety pipeline, which then reports a missing
    # database, key and Ollama. None of them matters to this job.
    logging.disable(logging.CRITICAL)
    try:
        return _read_settings()
    finally:
        logging.disable(logging.NOTSET)


def _read_settings() -> Tuple[str, str, List[str]]:
    from config import (  # noqa: PLC0415
        GATE_BY_TUTOR,
        safety_config,
        system_config,
    )
    from safety.disclosure_semantic import DISCLOSURE_MODEL  # noqa: PLC0415
    from safety.speech_act_adjudicator import ADJUDICATOR_MODEL  # noqa: PLC0415

    checkers = [
        DISCLOSURE_MODEL,
        ADJUDICATOR_MODEL,
        system_config.GUIDANCE_GATE_MODEL,
        system_config.GUIDANCE_ENFORCER_CONFIRM_MODEL,
        system_config.TOPIC_GATE_MODEL,
    ]
    tutor = system_config.OLLAMA_DEFAULT_MODEL
    # The tutor is built here and can't be downloaded.
    checkers = [model for model in checkers if model not in (tutor, GATE_BY_TUTOR)]
    return tutor, safety_config.SAFETY_MODEL, checkers


def main(argv: Optional[List[str]] = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    tutor, safety, checkers = _settings()
    try:
        write_plan(Path(args[0]), tutor, safety, _detect_vram_gb(), checkers)
    except InstallError as exc:
        print(f"Cannot install the models: {exc}", file=sys.stderr)
        return 1
    others = ", ".join(dict.fromkeys(filter(None, checkers))) or "none"
    print(
        f"Plan written: tutor {tutor}, safety classifier {safety}, other checks {others}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
