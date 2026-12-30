"""Write the .env file, credentials reference, and initialize the database."""

import itertools
import os
import platform
import re
import secrets
import shlex
from pathlib import Path

from .ui import print_error, print_info, print_success, print_warning


def _path_value(path):
    """A path as .env needs it. The Linux and Mac start script reads .env as a shell
    script, where a space ends the value, and Python reads it with dotenv, so the quotes
    are those that both take the same way. Windows reads the line as it stands.
    """
    path = str(path)
    if platform.system() == "Windows" or shlex.quote(path) == path:
        return path
    if "'" not in path:
        return f"'{path}'"
    return '"' + re.sub(r'([\\"])', r"\\\1", path) + '"'


_ASSIGNMENT = re.compile(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")

# How .env is read and written: a byte that isn't UTF-8 comes out as it went in.
_ENV_TEXT = {"encoding": "utf-8", "errors": "surrogateescape"}


def _env_sections(config):
    """What the installer decides: each section's title and its settings."""
    safety_model = "true" if config.get("ENABLE_SAFETY_MODEL") else "false"
    sections = [
        (
            "Database Configuration",
            {
                "DB_TYPE": config["DATABASE_TYPE"],
                **{
                    name: _path_value(config[name])
                    for name in ("SNFLWR_DATA_DIR", "ENCRYPTION_KEY_PATH", "LOG_PATH")
                    if name in config
                },
            },
        ),
        ("Security Configuration", {"JWT_SECRET_KEY": config["JWT_SECRET_KEY"]}),
    ]
    # Used by the startup scripts
    if "OLLAMA_DEFAULT_MODEL" in config:
        sections.append(
            ("AI Model", {"OLLAMA_DEFAULT_MODEL": config["OLLAMA_DEFAULT_MODEL"]})
        )
    # Context window, probed against THIS machine at install time.
    # Sizing it by formula is what fails: on the reference card arithmetic
    # said 32768 would fit and the load died with 60 MB free, because the
    # compute buffers a forward pass allocates are not in the resident
    # figure. The probe loads the model and makes it answer instead, and the
    # serving plan caps whatever it finds at the largest window a tutoring
    # run has validated.
    if config.get("INFERENCE_NUM_CTX"):
        sections.append(
            (
                "Tutor context window (probed on this machine)",
                {"INFERENCE_NUM_CTX": config["INFERENCE_NUM_CTX"]},
            )
        )
    # IBM Granite Guardian for semantic content classification
    sections.append(
        (
            "Child Safety Model (IBM Granite Guardian)",
            {"ENABLE_SAFETY_MODEL": safety_model},
        )
    )
    return sections


def _new_env(config):
    """The lines of .env for a computer that has none yet."""
    lines = [
        "# snflwr.ai Configuration",
        f"# Generated on {platform.node()} at {os.path.basename(os.getcwd())}",
    ]
    sections = [
        *_env_sections(config),
        ("Redis (one computer needs none)", {"REDIS_ENABLED": "false"}),
    ]
    for title, settings in sections:
        lines += ["", f"# {title}"]
        lines += [f"{name}={value}" for name, value in settings.items()]
    return [*lines, "", "# Optional Settings", "# LOG_LEVEL=INFO"]


def _updated_env(lines, config):
    """The lines of an existing .env with the installer's new answers in them.

    Everything else stays as it is. DB_ENCRYPTION_KEY and MASTER_KEY_PASSPHRASE are in
    this file and nowhere else, and without them nobody can open the family's data.
    """
    answers = {
        name: value
        for _, settings in _env_sections(config)
        for name, value in settings.items()
    }
    outdated = set()
    if "OLLAMA_DEFAULT_MODEL" in config:
        # The window was measured for the model that was chosen before.
        outdated = {"INFERENCE_NUM_CTX"} - answers.keys()

    updated, written = [], set()
    for line in lines:
        match = _ASSIGNMENT.match(line)
        name = match.group(1) if match else None
        if name in outdated:
            continue
        if name not in answers:
            updated.append(line)
        elif name not in written:
            updated.append(f"{name}={answers[name]}")
            written.add(name)
    added = [f"{name}={answers[name]}" for name in answers if name not in written]
    return [*updated, "", "# Added by the installer", *added] if added else updated


def _write_private(path, text):
    """Write a new file that only its owner can read. Raises FileExistsError."""
    descriptor = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", **_ENV_TEXT) as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())


def _back_up(text):
    """Keep ``text`` next to .env, and never in the place of an earlier copy."""
    for number in itertools.count():
        backup_path = Path(f".env.backup.{number}" if number else ".env.backup")
        try:
            _write_private(backup_path, text)
        except FileExistsError:
            continue
        return backup_path


def create_env_file(config):
    """Create .env, or put the installer's answers into the one that is there"""
    env_path = Path(".env")

    if env_path.exists():
        print_info("Updating .env file...")
        before = env_path.read_text(**_ENV_TEXT)
        print_warning(f"Backed up existing .env to {_back_up(before)}")
        lines = _updated_env(before.splitlines(), config)
    else:
        print_info("Creating .env file...")
        lines = _new_env(config)

    # Written in full before it takes the place of the old one, so that a full disk or a
    # power cut can't leave .env without its keys.
    unfinished = Path(f".env.{secrets.token_hex(8)}.tmp")
    try:
        _write_private(unfinished, "\n".join(lines) + "\n")
        os.replace(unfinished, env_path)
    except OSError:
        unfinished.unlink(missing_ok=True)
        raise
    print_success(".env file saved")


def save_credentials_file(config):
    """Save all generated credentials to a human-readable file.

    This gives admins a single reference document they can print or store
    securely (e.g. on a USB drive, in a password manager, or in a safe).
    """
    from datetime import datetime

    creds_path = Path("CREDENTIALS.md")

    with open(creds_path, "w", encoding="utf-8") as f:
        f.write("# snflwr.ai — Generated Credentials\n\n")
        f.write(f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
        f.write(f"Host: {platform.node()}\n\n")
        f.write("**KEEP THIS FILE SECURE.** Store it in a password manager, a safe,\n")
        f.write("or on an encrypted drive. Do NOT commit it to version control.\n\n")
        f.write("---\n\n")

        # Always present
        f.write("## snflwr.ai API\n\n")
        f.write(f"- **JWT Secret Key:** (see .env file)\n")
        f.write("\n")

        # Database
        f.write("## Database\n\n")
        f.write("- **Type:** SQLite\n")
        data_dir = config["SNFLWR_DATA_DIR"]
        f.write(f"- **Data Directory:** `{data_dir}`\n")
        f.write(f"- **Database:** `{data_dir}/snflwr.db`\n\n")

        # Model info
        if "OLLAMA_DEFAULT_MODEL" in config:
            f.write("## AI Model\n\n")
            f.write(f"- **Model:** `{config['OLLAMA_DEFAULT_MODEL']}`\n\n")

        f.write("---\n\n")
        f.write("All of these values are also stored in the `.env` file in your\n")
        f.write(
            "installation directory. This document doesn't hold them: keep a copy\n"
        )
        f.write("of .env somewhere safe. Without it nobody can open your data.\n")

    os.chmod(str(creds_path), 0o600)  # Restrict to owner-only access
    print_success(f"Credentials saved to {creds_path}")

    # Also save a copy to the USB drive if the user chose USB storage
    if config.get("USB_STORAGE"):
        usb_creds_dir = Path(config["SNFLWR_DATA_DIR"])
        if usb_creds_dir.exists():
            import shutil

            usb_creds_path = usb_creds_dir / "CREDENTIALS.md"
            try:
                shutil.copy2(creds_path, usb_creds_path)
                print_success(f"Credentials also saved to USB: {usb_creds_path}")
            except OSError as e:
                print_warning(f"Could not copy credentials to USB drive: {e}")
                print_info(f"  You can manually copy CREDENTIALS.md to {usb_creds_dir}")

    print_warning("Keep a copy of .env somewhere safe — it holds the key to your data!")


def initialize_database():
    """Initialize database schema"""
    print_info("Initializing database...")

    try:
        # Import after .env is created so config picks up the new values
        from storage.database import DatabaseManager
        from storage.db_adapters import DB_ERRORS

        db = DatabaseManager()
        db.initialize_database()
        print_success("Database initialized")
        return True

    except ValueError:
        # storage/encrypted_db_adapter.py: the file is there and the key doesn't open it.
        print_error("There is data of an earlier install here, and this .env can't open it:")
        print_info(f"  {os.environ.get('SNFLWR_DATA_DIR', '')}")
        print_info("To keep that data, copy the .env of the earlier install into this folder")
        print_info("  and start the installer again.")
        print_info("To begin without it, give that folder another name and start again.")
        return False
    except DB_ERRORS as e:
        print_error(f"Database initialization failed: {e}")
        return False
    except ImportError as e:
        print_error(f"Database dependencies missing: {e}")
        return False
