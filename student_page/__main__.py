"""``python -m student_page serve``, and the accounts of students."""

import argparse
import logging
import sys

import uvicorn

from student_page import config, passwords
from student_page.store import Layout, Store, StoreError, sign_in_name
from student_page.web import make_app


def main(arguments: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    # It would write a line for each message of each student.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    command = _parser().parse_args(arguments)
    try:
        if command.name_of_command == "serve":
            _serve()
        else:
            _change_accounts(command)
    except (config.ConfigError, StoreError, OSError) as problem:
        print(f"student_page: {problem}", file=sys.stderr)
        return 1
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="student_page")
    commands = parser.add_subparsers(dest="name_of_command", required=True)
    commands.add_parser("serve", help="show the page to students, until stopped")
    add = commands.add_parser(
        "add-student",
        help="add a student; the password is read from the standard input",
    )
    add.add_argument("--name", required=True, help="what the student types to sign in")
    add.add_argument(
        "--snflwr-user",
        required=True,
        help="the id under which snflwr-api knows them (child_profiles.owui_user_id)",
    )
    add.add_argument(
        "--layout", required=True, choices=list(Layout), help="how the page looks"
    )
    password = commands.add_parser(
        "set-password",
        help="give a student a new password, read from the standard input, "
        "and sign them out",
    )
    password.add_argument("--name", required=True)
    remove = commands.add_parser(
        "remove-student", help="delete a student with all their chats"
    )
    remove.add_argument("--name", required=True)
    return parser


def _serve() -> None:
    settings = config.Config.from_environment()
    app = make_app(settings, Store(config.data_file(), config.key()))
    # One process: it knows by itself in which chats the tutor is writing.
    uvicorn.run(
        app,
        host=settings.host,
        port=settings.port,
        log_config=None,
        access_log=False,
        server_header=False,
        ws="none",
        # Which address a request comes from is not used anywhere.
        proxy_headers=False,
    )


def _change_accounts(command: argparse.Namespace) -> None:
    store = Store(config.data_file(), config.key())
    try:
        if command.name_of_command == "add-student":
            store.add_student(
                command.name,
                command.snflwr_user,
                Layout(command.layout),
                _hash_from_input(),
            )
            return
        found = store.student_named(sign_in_name(command.name))
        if found is None:
            raise StoreError("there is no student with this name")
        snflwr_user = found[0].snflwr_user
        if command.name_of_command == "set-password":
            store.change_account(snflwr_user, password_hash=_hash_from_input())
        else:
            store.remove_student(snflwr_user)
    finally:
        store.close()


def _hash_from_input() -> str:
    password = sys.stdin.read().rstrip("\r\n")
    try:
        passwords.check_new(password)
    except ValueError as problem:
        raise StoreError(str(problem)) from problem
    return passwords.hash_of(password)


if __name__ == "__main__":
    sys.exit(main())
