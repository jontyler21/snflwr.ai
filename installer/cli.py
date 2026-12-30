"""Installer orchestration: next-steps summary and the main() entrypoint."""

import os
import subprocess
import sys
from pathlib import Path

from .config import create_env_file, initialize_database, save_credentials_file
from .dependencies import check_dependencies, ensure_venv
from .deployment import setup_family_deployment, setup_security
from .detection import check_python_version, check_system_requirements
from .firewall import configure_firewall
from .ollama_setup import (
    UnsupportedHardwareError,
    check_ollama_installed,
    probe_context_window,
    refuse_a_computer_that_cannot_tutor,
    setup_ollama,
    setup_safety_model,
)
from .platform_utils import start_command
from .rclone_setup import setup_offhost_backup
from .shortcuts import create_desktop_shortcut, launch_snflwr
from .ui import (
    ask_yes_no,
    print_error,
    print_header,
    print_warning,
)
from .validation import run_validation


def show_next_steps(config):
    """Show next steps to user"""
    print_header("Installation Complete!")

    print("snflwr.ai is ready to use!\n")

    print("Next Steps:\n")

    print("1. Start the application:")
    print(f"   {start_command()}\n")

    print("2. Open snflwr.ai in your browser:")
    print("   http://localhost:3000")
    print("   (opens automatically when you start the application)\n")

    print("3. Open the parent dashboard:")
    print("   http://localhost:39150/dashboard\n")

    data_dir = os.environ.get("SNFLWR_DATA_DIR", "")
    if "SnflwrAI" in data_dir:
        print("4. Your data is stored at:")
        print(f"   {data_dir}")
        print("   The key that opens it is in the .env file. Without that key nobody")
        print("   can open your data, so keep a copy of .env somewhere else.")
        if config.get("USB_STORAGE"):
            print("   Don't put that copy on the USB drive, and encrypt the drive:")
            print("   study notes on it are plain text files. Read")
            print("   docs/deployment/USB_DEPLOYMENT_GUIDE.md")
        print()

    if not check_ollama_installed():
        print("\nOllama Setup (required for AI):")
        print("   Visit https://ollama.com/download")
        print("   Then run this installer again.\n")

    print("Security Reminders:")
    print("  Keep your .env file secure (contains secrets)")
    print("  Back up your database regularly")
    print("  Keep a copy of .env somewhere else: it holds the key to your data\n")


def set_up_alerts():
    """Ask for the email settings and for an adult who is told about harm at home.

    Without email no alert reaches a parent, and children under 13 can't chat. Both can
    be skipped here and done later with the start script.
    """
    print_header("Safety Alerts")
    scripts = Path(__file__).resolve().parent.parent / "scripts"
    home_setup = str(scripts / "home_setup.py")
    for command in (
        # Alerts need a secret that this one makes. The start script would do it later.
        [str(scripts / "start_settings.py")],
        [home_setup, "email", "--env-file", ".env"],
        [home_setup, "contact", "--env-file", ".env", "--api-container="],
    ):
        subprocess.run(
            [sys.executable, *command],
            env={**os.environ, "SNFLWR_SETUP_COMMAND": start_command()},
            check=False,
        )


def main():
    """Main installer flow"""
    print_header("snflwr.ai Interactive Installer")

    print("""
Welcome to snflwr.ai - K-12 Safe AI Learning Platform

This installer sets up snflwr.ai on a family's own computer. The questions take
a few minutes. The AI models that it downloads are about 35 GB.

Setting up a school? Stop here (Ctrl+C) and follow enterprise/README.md.
    """)

    # Pre-flight checks
    if not check_python_version():
        sys.exit(1)
    try:
        refuse_a_computer_that_cannot_tutor()
    except UnsupportedHardwareError as error:
        print_error(str(error))
        sys.exit(1)

    # Ensure we're inside a venv (creates one and re-launches if needed)
    ensure_venv()

    # System requirements check (RAM, GPU, disk, Docker)
    total_ram_gb = check_system_requirements()

    # Firewall — ensure localhost ports are allowed before services start
    configure_firewall()

    if not check_dependencies():
        sys.exit(1)

    # Ollama setup (install, start service, pull model)
    try:
        chosen_model = setup_ollama(total_ram_gb=total_ram_gb)
    except UnsupportedHardwareError:
        # setup_ollama said what is missing.
        sys.exit(1)
    probed_ctx = probe_context_window(chosen_model) if chosen_model else None
    if not chosen_model:
        print_warning(
            "Ollama setup incomplete - AI features will not work until Ollama is configured"
        )
        if not ask_yes_no("Continue with the rest of the setup anyway?", default=True):
            sys.exit(1)

    # Child safety -- ask whether to download the LLM safety model
    safety_model_enabled = setup_safety_model(ollama_available=bool(chosen_model))

    # Off-host backup tooling (optional, opt-in via .env)
    setup_offhost_backup()

    # Where the data is kept, and its secrets
    config = setup_family_deployment()
    config.update(setup_security())

    # Record the chosen model so startup scripts use it
    if chosen_model:
        config["OLLAMA_DEFAULT_MODEL"] = chosen_model

    if probed_ctx:
        config["INFERENCE_NUM_CTX"] = probed_ctx

    # Record child safety model preference
    config["ENABLE_SAFETY_MODEL"] = safety_model_enabled

    # Create .env file
    create_env_file(config)

    # Save credentials reference file
    save_credentials_file(config)

    # Initialize database
    if not initialize_database():
        sys.exit(1)

    # Validate installation
    if run_validation():
        # Create desktop shortcut and launcher automatically
        create_desktop_shortcut()

        set_up_alerts()

        show_next_steps(config)

        # Offer to auto-launch
        if ask_yes_no("Start snflwr.ai now?", default=True):
            launch_snflwr()

        return 0
    else:
        print_error("\nSome validation checks failed. Please review errors above.")
        return 1
