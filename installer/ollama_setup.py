"""Ollama install/start/model-pull flow and the snflwr.ai model wrapper."""

import os
import platform
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

from .platform_utils import _refresh_windows_path
from .ui import (
    ask_question,
    ask_yes_no,
    print_error,
    print_header,
    print_info,
    print_success,
    print_warning,
)


def check_ollama_installed():
    """Check if Ollama is installed"""
    return shutil.which("ollama") is not None


def install_ollama():
    """Install Ollama based on the current platform"""
    system = platform.system()

    if system == "Linux":
        print_info("Installing Ollama via official install script...")
        try:
            subprocess.run(
                ["bash", "-c", "curl -fsSL https://ollama.com/install.sh | sh"],
                check=True,
            )
            print_success("Ollama installed successfully")
            return True
        except subprocess.CalledProcessError:
            print_error("Automatic Ollama installation failed")
            print_info("Please install manually: https://ollama.com/download/linux")
            return False

    elif system == "Darwin":
        # Check if Homebrew is available
        if shutil.which("brew"):
            print_info("Installing Ollama via Homebrew...")
            try:
                subprocess.run(["brew", "install", "ollama"], check=True)
                print_success("Ollama installed successfully")
                return True
            except subprocess.CalledProcessError:
                pass

        print_info("Installing Ollama via official install script...")
        try:
            subprocess.run(
                ["bash", "-c", "curl -fsSL https://ollama.com/install.sh | sh"],
                check=True,
            )
            print_success("Ollama installed successfully")
            return True
        except subprocess.CalledProcessError:
            print_error("Automatic Ollama installation failed")
            print_info("Please install manually: https://ollama.com/download/mac")
            return False

    elif system == "Windows":
        # Try winget first (available on Windows 10 1709+ and Windows 11)
        if shutil.which("winget"):
            print_info("Installing Ollama via winget...")
            try:
                subprocess.run(
                    [
                        "winget",
                        "install",
                        "Ollama.Ollama",
                        "-e",
                        "--accept-source-agreements",
                    ],
                    check=True,
                )
                # Refresh PATH so the current process can find the new binary
                _refresh_windows_path()
                print_success("Ollama installed successfully")
                return True
            except subprocess.CalledProcessError:
                pass

        print_error("Automatic Ollama installation failed")
        print_info(
            "Please download and install from: https://ollama.com/download/windows"
        )
        print_info("After installing, re-run this installer")
        return False

    else:
        print_error(f"Unsupported platform: {system}")
        print_info("Please install Ollama manually: https://ollama.com/download")
        return False


def ensure_ollama_running():
    """Ensure the Ollama service is running, start it if needed"""
    # Check if already running
    try:
        urllib.request.urlopen("http://localhost:11434/api/tags", timeout=3)
        print_success("Ollama service is running")
        return True
    except (urllib.error.URLError, OSError):
        pass

    print_info("Starting Ollama service...")

    system = platform.system()

    def _api_reachable():
        try:
            urllib.request.urlopen("http://localhost:11434/api/tags", timeout=3)
            return True
        except (urllib.error.URLError, OSError):
            return False

    if system == "Linux":
        # Try systemctl first
        try:
            subprocess.run(["systemctl", "start", "ollama"], check=False)
            time.sleep(3)
            if _api_reachable():
                print_success("Ollama service started via systemd")
                return True
        except FileNotFoundError:
            pass

    elif system == "Windows":
        # On Windows, Ollama runs as a background app from the user's Start Menu.
        # Try launching 'ollama app' via the installed shortcut.
        app_dir = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama"
        app_exe = app_dir / "ollama app.exe"
        if app_exe.exists():
            try:
                kwargs = {
                    "stdout": subprocess.DEVNULL,
                    "stderr": subprocess.DEVNULL,
                }
                kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
                subprocess.Popen([str(app_exe)], **kwargs)
                time.sleep(3)
                if _api_reachable():
                    print_success("Ollama app started")
                    return True
            except OSError:
                pass

    # Fall back to starting ollama serve in the background
    try:
        kwargs = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if system == "Windows":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        else:
            # Else it ends with this terminal.
            kwargs["start_new_session"] = True
        subprocess.Popen(["ollama", "serve"], **kwargs)
    except FileNotFoundError:
        print_error("Could not start Ollama - binary not found")
        return False

    # Wait for it to come up
    for i in range(15):
        time.sleep(2)
        try:
            urllib.request.urlopen("http://localhost:11434/api/tags", timeout=3)
            print_success("Ollama service started")
            return True
        except (urllib.error.URLError, OSError):
            pass

    print_error("Ollama service did not start within 30 seconds")
    print_info("Try starting manually: ollama serve")
    return False


def pull_default_model(model="gemma4:e4b"):
    """Pull the default AI model via Ollama"""
    print_info(f"Checking for model '{model}'...")

    try:
        result = subprocess.run(
            ["ollama", "list"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=True,
        )
        # Match the exact model name at the start of a line to avoid
        # false positives like "gemma4:e4b-instruct" matching "gemma4:e4b"
        for line in result.stdout.splitlines():
            # ollama list output: "NAME  ID  SIZE  MODIFIED"
            line_model = line.split()[0] if line.strip() else ""
            if line_model == model:
                print_success(f"Model '{model}' is already available")
                return True
    except (subprocess.CalledProcessError, IndexError):
        pass

    print_info(f"Pulling model '{model}' (this may take several minutes)...")
    try:
        subprocess.run(["ollama", "pull", model], check=True)
        print_success(f"Model '{model}' downloaded successfully")
        return True
    except subprocess.CalledProcessError:
        print_error(f"Failed to pull model '{model}'")
        print_info(f"You can retry later with: ollama pull {model}")
        return False


def _detect_vram_gb() -> float:
    """Total VRAM in GB via nvidia-smi, or 0.0 when there is no usable GPU."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if out.returncode == 0 and out.stdout.strip():
            return int(out.stdout.strip().splitlines()[0]) / 1024.0
    except Exception:  # noqa: BLE001 - no GPU is a normal outcome, not an error
        pass
    return 0.0


def _certified_wrapper_name(base_model: str) -> str:
    """Resolve the certified wrapper name for a base model, defaulting to 'snflwr.ai'."""
    try:
        from core.serving_plan import CERTIFIED_BACKBONES  # noqa: PLC0415

        for entry in CERTIFIED_BACKBONES:
            if entry.base == base_model:
                return entry.model
    except Exception:  # noqa: BLE001
        pass
    return "snflwr.ai"


def build_snflwr_wrapper(base_model: str, target_model: Optional[str] = None) -> bool:
    """Build the certified tutor wrapper model on top of a base model.

    Reads models/Snflwr_AI_Kids.modelfile, substitutes the FROM line with
    the chosen base, and runs `ollama create <target_model> -f <tmpfile>`.

    Returns True on success, False on any failure (caller should fall back
    to using the base model directly).
    """
    wrapper_name = target_model or _certified_wrapper_name(base_model)
    repo_root = Path(__file__).resolve().parent.parent
    modelfile_src = repo_root / "models" / "Snflwr_AI_Kids.modelfile"
    if not modelfile_src.is_file():
        print_warning(f"Modelfile not found at {modelfile_src}")
        return False

    print_info(f"Building '{wrapper_name}' on top of '{base_model}'...")

    # Substitute FROM line
    try:
        original = modelfile_src.read_text(encoding="utf-8")
    except OSError as exc:
        print_warning(f"Could not read modelfile: {exc}")
        return False

    rewritten_lines = []
    for line in original.splitlines():
        if line.startswith("FROM "):
            rewritten_lines.append(f"FROM {base_model}")
        else:
            rewritten_lines.append(line)
    rewritten = "\n".join(rewritten_lines) + "\n"

    # gemma4 ships `PARAMETER num_gpu 0` in its OWN manifest and `FROM` inherits
    # it, so without this the tutor runs on CPU even on a machine with a large
    # idle GPU — roughly 20x slower, and completely silent. deploy.sh and
    # start_snflwr.sh have overridden it since 2026-09-09; this path did NOT,
    # so anyone installing via the Python installer got a CPU-pinned tutor on a
    # perfectly good card. Fixed 2026-09-10.
    #
    # COMPUTED, never hardcoded: forcing all layers onto a card too small for
    # them means the runner will not start, and a slow tutor beats no tutor.
    # recommend_num_gpu() returns 0 whenever the fit is not comfortable.
    try:
        from resource_detection import recommend_num_gpu  # noqa: PLC0415

        num_gpu = recommend_num_gpu(base_model, vram_gb=_detect_vram_gb())
        rewritten += f"\nPARAMETER num_gpu {num_gpu}\n"
        if num_gpu:
            print_info("Tutor will run on the GPU (overriding the inherited num_gpu 0)")
        else:
            print_info("Tutor will run on CPU (no GPU detected, or too little VRAM)")
    except Exception as exc:  # noqa: BLE001 - placement is an optimisation
        print_warning(
            f"Could not compute GPU placement ({exc}); leaving the base default"
        )

    import tempfile

    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".modelfile", delete=False, encoding="utf-8"
    ) as tmp:
        tmp.write(rewritten)
        tmp_path = tmp.name

    try:
        subprocess.run(
            ["ollama", "create", wrapper_name, "-f", tmp_path],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        print_success(f"'{wrapper_name}' built successfully")
        return True
    except subprocess.CalledProcessError as exc:
        print_warning(f"Failed to build '{wrapper_name}' wrapper")
        if exc.stderr:
            print_info(exc.stderr.strip())
        return False
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


class UnsupportedHardwareError(RuntimeError):
    """Raised when no supported backbone fits this machine.

    Deliberately fatal rather than a downgrade: see choose_model.
    """


def _model_of_the_operator() -> str:
    """The base model that the environment names, or "" to use the certified tutor's.

    Accepts BASE_MODEL or a legacy OLLAMA_DEFAULT_MODEL with a raw base tag. 'snflwr.ai'
    and the certified tutor's name are wrappers, not a base. Such a choice wins even on
    a computer that is too small: the operator asked for it.
    """
    from core.serving_plan import is_certified  # noqa: PLC0415

    env_base = os.getenv("BASE_MODEL")
    if env_base:
        return env_base
    env_model = os.getenv("OLLAMA_DEFAULT_MODEL")
    if env_model and env_model != "snflwr.ai" and not is_certified(env_model):
        return env_model
    return ""


def refuse_a_computer_that_cannot_tutor() -> None:
    """Raise UnsupportedHardwareError if no certified tutor fits the graphics card.

    Asked first, before anything is installed. Whether enough of the card is free is
    asked later, by choose_model.
    """
    from core.serving_plan import (  # noqa: PLC0415
        _certified_for,
        _detect_vram_gb,
        hardware_refusal,
    )

    vram_gb = _detect_vram_gb()
    if not _model_of_the_operator() and _certified_for("ollama", vram_gb) is None:
        raise UnsupportedHardwareError(hardware_refusal(vram_gb))


def _unload_idle_models() -> None:
    """Ollama would unload them itself to make room for the tutor."""
    try:
        listed = subprocess.run(
            ["ollama", "ps"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        for line in listed.stdout.splitlines()[1:]:
            if line.strip():
                subprocess.run(
                    ["ollama", "stop", line.split()[0]], capture_output=True, check=False
                )
    except OSError:
        pass  # the check of the free memory says what is wrong


def choose_model(total_ram_gb: Optional[float] = None) -> str:
    """The base model the certified tutor is built on, or refuse.

    Returns the base tag to pull, or raises UnsupportedHardwareError when no
    certified backbone fits this hardware.

    Reads core/serving_plan.CERTIFIED_BACKBONES -- the same registry the serving
    plan enforces at request time -- so the installer cannot configure a tutor
    the quality floor will then refuse. It used to delegate to the hardware
    ladder, which picks a base variant by size; the two disagreed, and the floor
    always won.

    Checked BEFORE the pull on purpose: refusing after an ~8 GB download is a
    worse experience than refusing up front.

    The user-facing chat model is always 'snflwr.ai', a wrapper around this base.
    """

    chosen = _model_of_the_operator()
    if chosen:
        print_info(f"Using the base model that your settings name: {chosen}")
        return chosen

    # THE TUTOR IS ONE MODEL (2026-09-20, owner decision on measured quality).
    # This used to print a MENU of gemma4 variants sized by RAM -- every entry of
    # which the quality floor now refuses, because only `snflwr.ai-31b` has a
    # sealed tutoring run (31b scored 88.8 vs e4b 80.3, and cut wrong content
    # 17 -> 4 on the same 121 probes). It also passed vram_gb=0.0, so it sized a
    # GPU tutor on RAM and always landed on e4b.
    #
    # There is no menu now: the registry says what the tutor is, or the box does
    # not tutor. Offering a choice between models we have measured as worse at
    # withholding homework answers is not a choice worth presenting for a
    # children's product.
    from core.serving_plan import (  # noqa: PLC0415 - keep installer import-light
        GPU_RESERVE_GB,
        _certified_for,
        _detect_vram_gb,
        detect_free_vram_gb,
        free_vram_refusal,
        hardware_refusal,
    )

    try:
        vram_gb = float(_detect_vram_gb())
    except Exception:  # noqa: BLE001 - no GPU is an answer, not an error
        vram_gb = 0.0

    entry = _certified_for("ollama", vram_gb)
    if entry is None:
        raise UnsupportedHardwareError(hardware_refusal(vram_gb))

    _unload_idle_models()
    free_gb = detect_free_vram_gb()
    if free_gb is not None and not entry.windows_that_fit(free_gb):
        raise UnsupportedHardwareError(free_vram_refusal(entry, free_gb))

    print_info(
        f"Tutor: {entry.model} (certified {entry.sealed_on}), built on {entry.base}.\n"
        f"Detected {vram_gb:.1f} GB VRAM; this backbone needs "
        f"{entry.vram_gb + GPU_RESERVE_GB:.1f} GB.\n"
    )
    return entry.base


def setup_ollama(total_ram_gb: Optional[float] = None) -> str:
    """Full Ollama setup: install, start, pull base, and build snflwr.ai.

    Returns the model tag to write into OLLAMA_DEFAULT_MODEL — typically
    'snflwr.ai' (the wrapper), falling back to the raw base tag if the
    wrapper build fails. Returns '' on failure/skip so callers know to
    leave the .env unset.
    """
    print_header("Ollama Setup")

    print("""
snflwr.ai uses Ollama to run AI models locally.
The AI runs on this machine, so chats are not sent to a cloud AI service.
    """)

    # Step 1: Check/install Ollama
    if check_ollama_installed():
        print_success("Ollama is installed")
    else:
        print_warning("Ollama is not installed")
        if ask_yes_no("Install Ollama now?", default=True):
            if not install_ollama():
                print_warning("Skipping Ollama setup - you can install it later")
                return ""
        else:
            print_warning("Skipping Ollama setup")
            print_info("Install Ollama later from: https://ollama.com/download")
            return ""

    # Step 2: Ensure Ollama is running
    if not ensure_ollama_running():
        print_warning("Could not start Ollama service")
        print_info("Start it manually with: ollama serve")
        return ""

    # Step 3: Choose and pull a base model.
    # UnsupportedHardwareError is fatal by design (approach C, 2026-09-10): it
    # fires BEFORE the multi-GB pull, and there is no safe smaller backbone to
    # substitute. Catching it to install something smaller would reinstate
    # exactly the silent downgrade we removed.
    try:
        base_model = choose_model(total_ram_gb)
    except UnsupportedHardwareError as exc:
        print_error(str(exc))
        raise
    if not pull_default_model(base_model):
        print_warning(
            f"Base model pull failed - you can retry with: ollama pull {base_model}"
        )
        return base_model  # fall back to base so .env records something usable

    # Step 4: Build the certified tutor wrapper. This is what kids see in the
    # Open WebUI dropdown — never the raw base-model tag.
    wrapper_name = _certified_wrapper_name(base_model)
    if build_snflwr_wrapper(base_model, target_model=wrapper_name):
        print_success("Ollama setup complete")
        return wrapper_name

    # Wrapper build failed — fall back to the raw base so chat still works
    print_warning(
        f"{wrapper_name} wrapper build failed — falling back to base model. "
        f"Kids will see '{base_model}' in the dropdown until rebuilt."
    )
    return base_model


def setup_safety_model(ollama_available: bool = True) -> bool:
    """Ask if children will use the system and optionally pull the safety model.

    The safety model (IBM Granite Guardian — granite4.1-guardian:8b-q4_K_M by
    default) powers the ML-based semantic classifier in the content-safety
    pipeline. Without it the deterministic pattern-matching stages still
    protect, but the LLM layer adds significantly deeper coverage.

    Returns True if the safety model should be enabled.
    """
    safety_model = os.getenv("SAFETY_MODEL", "granite4.1-guardian:8b-q4_K_M")
    # Notices a child telling us about abuse, grooming or self-harm.
    disclosure_model = os.getenv("DISCLOSURE_MODEL", "gemma4:e4b")
    print_header("Child Safety Configuration")

    print(f"""
snflwr.ai includes a multi-layer content safety pipeline that filters
every message for age-inappropriate content, PII, and harmful material.

If children will be using this system, it also needs two AI safety models.
{safety_model} checks every message and reply for harmful content.
{disclosure_model} notices when a child is telling the tutor about abuse,
grooming or self-harm, so that a parent can be told.
    """)

    enable = ask_yes_no("Will children be using this system?", default=True)

    if not enable:
        print_info("Safety models will not be downloaded.")
        print_info("Deterministic content filters are still active.")
        return False

    if not ollama_available:
        print_warning(
            "Ollama is not available - safety models cannot be downloaded now."
        )
        print_info("After installing Ollama, run:")
        print_info(f"  ollama pull {safety_model}")
        print_info(f"  ollama pull {disclosure_model}")
        return True  # Mark as enabled so .env records it for startup scripts

    print_info(f"Downloading safety model ({safety_model})...")
    if pull_default_model(safety_model):
        print_success("Safety model installed - semantic content classifier is active")
    else:
        print_warning("Safety model download failed. Children cannot chat without it.")

    print_info(f"Downloading disclosure model ({disclosure_model})...")
    if not pull_default_model(disclosure_model):
        print_warning(
            "Disclosure model download failed. Without it, a child telling the "
            "tutor about abuse or grooming can go unnoticed."
        )

    return True


def probe_context_window(
    model: str, base_url: str = "http://localhost:11434"
) -> Optional[int]:
    """Largest context window this machine can actually serve, or None.

    Only windows that leave the card some room are tried: loading one that does
    not can freeze the desktop the installer is running on. Each is then loaded
    for real, because a window that fits on paper may still fail.
    """
    try:
        from core.context_probe import DEFAULT_CANDIDATES, OllamaContextEngine, probe
        from core.serving_plan import CERTIFIED_BACKBONES, detect_free_vram_gb
    except ImportError:  # installer running without the app package on the path
        return None

    candidates = DEFAULT_CANDIDATES
    entry = next((e for e in CERTIFIED_BACKBONES if e.model == model), None)
    free_gb = detect_free_vram_gb()
    if entry is not None and free_gb is not None:
        candidates = entry.windows_that_fit(free_gb)
        if not candidates:
            # Most likely the tutor itself is loaded. The default is the smallest
            # certified window, so there is nothing safer to measure.
            print_info(
                "Graphics memory is in use; the default context window will be used"
            )
            return None

    print_info("Measuring the largest context window this machine can serve...")
    try:
        found = probe(OllamaContextEngine(base_url), model, candidates)
    except Exception as exc:  # noqa: BLE001 - never fail an install over this
        print_warning(f"Context probe failed ({exc}); the default window will be used")
        return None
    if found:
        print_success(f"Context window: {found} tokens")
    else:
        print_warning("No context window loaded; the default will be used")
    return found
