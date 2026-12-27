"""A small stand-in for Open WebUI, the chat page, as far as deleting is concerned.

It keeps the rules that core/chat_page_copy.py depends on, as read from version 0.14.3:
it signs an account in when snflwr.ai vouches for it, shows an account's chats to nobody
but that account, lets nobody else delete them, lets a child do so only as the member of a
group that may, lists 60 at a time, and keeps folders, files and tags when it deletes a user.
"""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from core.chat_page_access import read_grant

EXCHANGE = "/api/v1/auths/oauth/oidc/token/exchange"
PAGE = 60


def exchange(body, ids_by_email, linked):
    """Open WebUI's token exchange: the status, and the account's id or the error.

    ``linked`` holds the ids that were vouched for before, and gets the new one.
    """
    whom = read_grant(body["token"])  # Open WebUI asks the API, which does this
    if whom is None:
        return 400, "Invalid token or unable to validate with provider"
    user_id = linked.get(whom["sub"])
    if user_id not in ids_by_email.values():
        user_id = ids_by_email.get(whom["email"].lower())
    if user_id is None:
        return 403, "User not found. Please sign in via the web interface first."
    linked[whom["sub"]] = user_id
    return 200, user_id


class FakeChatPage:
    def __init__(self, users):
        self.users = users  # id -> role
        self.chats = {}  # id -> owner, used_at, archived, tag
        self.folders = {}  # id -> owner
        self.files = {}  # id -> owner, created_at
        self.tags = set()  # owner, name
        self.groups = {}  # id -> name, created_at, may_delete_chats, members
        self.groups_made = 0
        self.broken = {}  # path prefix -> status code to answer with
        self.stuck = False  # says that it deleted a chat, and keeps it
        self.linked = {}  # an account of snflwr.ai -> its id here
        self.signed_out = []  # accounts whose sign-in was ended
        self.listed = []  # accounts whose chats were asked for
        self.administrators_used = set()
        self.sign_in_seconds = 900
        self.oldest = None  # the account that nobody else may change
        self.server = None
        self.start(0)

    def start(self, port):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _handle(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"null")
                url = urlparse(self.path)
                query = {k: v[0] for k, v in parse_qs(url.query).items()}
                token = (self.headers.get("Authorization") or "")[len("Bearer ") :]
                status, answer = outer.answer(
                    self.command, url.path, query, token, body
                )
                data = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_DELETE = _handle

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.port = self.server.server_port
        self.url = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None

    # -- what is in it ------------------------------------------------------

    def email_of(self, user_id):
        return f"{user_id}@school.example.com"

    def add_child(self, user_id):
        self.users[user_id] = "user"
        return user_id

    def add_chat(self, owner, days_old, archived=False, tag=None):
        chat_id = f"{owner}-{len(self.chats)}"
        self.chats[chat_id] = SimpleNamespace(
            owner=owner,
            used_at=int(time.time() - days_old * 86400),
            archived=archived,
            tag=tag,
        )
        if tag:
            self.tags.add((owner, tag))
        return chat_id

    def add_file(self, owner, days_old):
        file_id = f"file-{len(self.files)}"
        self.files[file_id] = SimpleNamespace(
            owner=owner, created_at=int(time.time() - days_old * 86400)
        )
        return file_id

    def add_group(self, name, seconds_old=0, may_delete_chats=True, members=()):
        self.groups_made += 1
        group_id = f"group-{self.groups_made}"
        self.groups[group_id] = SimpleNamespace(
            name=name,
            created_at=int(time.time() - seconds_old),
            may_delete_chats=may_delete_chats,
            members=set(members),
        )
        return group_id

    def may_delete_chats(self, user_id):
        return self.users.get(user_id) == "admin" or any(
            group.may_delete_chats and user_id in group.members
            for group in self.groups.values()
        )

    def left_of(self, owner):
        """Everything that still belongs to an account."""
        return (
            [i for i, chat in self.chats.items() if chat.owner == owner]
            + [i for i, folder_owner in self.folders.items() if folder_owner == owner]
            + [i for i, file in self.files.items() if file.owner == owner]
            + [name for tag_owner, name in self.tags if tag_owner == owner]
            + [i for i in self.users if i == owner]
        )

    # -- its rules ----------------------------------------------------------

    @staticmethod
    def _account_of(token):
        return token.removeprefix("jwt-") if token.startswith("jwt-") else None

    def answer(self, method, path, query, token, body):
        for prefix, status in self.broken.items():
            if path.startswith(prefix):
                return status, {"detail": "broken"}
        if path == EXCHANGE:
            ids = {self.email_of(user_id): user_id for user_id in self.users}
            status, found = exchange(body, ids, self.linked)
            if status != 200:
                return status, {"detail": found}
            if len(self.users) == 1:
                self.users[found] = "admin"
            return 200, {
                "token": f"jwt-{found}",
                "id": found,
                "email": self.email_of(found),
                "role": self.users[found],
                "expires_at": int(time.time()) + self.sign_in_seconds,
            }
        me = self._account_of(token)
        if path == "/api/v1/auths/signout":
            self.signed_out.append(me)
            return 200, {"status": True}
        role = self.users.get(me)
        if role not in ("admin", "user"):
            return 401, {"detail": "Your session has expired."}
        kind = path.split("/")[3]
        item = path.split("/")[4] if len(path.split("/")) > 4 else ""
        if path == "/api/v1/auths/":
            return 200, {"id": me, "role": role}
        if path == "/api/v1/chats/tags":
            has_chat = any(
                (c.owner, c.tag) == (me, body["name"]) for c in self.chats.values()
            )
            if not has_chat:
                self.tags.discard((me, body["name"]))
            return 200, []
        if path == "/api/v1/chats/all/tags":
            return 200, [{"name": name} for owner, name in self.tags if owner == me]
        if kind == "chats" and method == "DELETE":
            if not self.may_delete_chats(me):
                return 401, {"detail": "You do not have permission."}
            if item:
                if item not in self.chats or self.chats[item].owner != me:
                    return 404, {"detail": "not found"}
                if not self.stuck:
                    del self.chats[item]
                return 200, True
            self.chats = {i: c for i, c in self.chats.items() if c.owner != me}
            return 200, True
        if path in ("/api/v1/chats/", "/api/v1/chats/archived"):
            return 200, self._list_chats(me, path.endswith("archived"), query)
        if path == "/api/v1/folders/":
            return 200, [{"id": i} for i, owner in self.folders.items() if owner == me]
        if path == "/api/v1/files/":
            mine = [
                {"id": i, "created_at": f.created_at}
                for i, f in self.files.items()
                if f.owner == me
            ]
            first = (int(query["page"]) - 1) * PAGE
            return 200, {"items": mine[first : first + PAGE], "total": len(mine)}
        if role != "admin":
            return 401, {"detail": "You do not have permission."}
        self.administrators_used.add(me)
        if kind == "groups":
            return self._groups(method, path, body)
        if method == "DELETE":
            return self._delete(kind, item)
        if kind == "users" and item in self.users:
            if path.endswith("/update"):
                if item == self.oldest:
                    return 403, {"detail": "This action is prohibited."}
                self.users[item] = body["role"]
            return 200, {
                "id": item,
                "email": self.email_of(item),
                "role": self.users[item],
            }
        return 400, {"detail": "We could not find what you're looking for :/"}

    def _groups(self, method, path, body):
        if path == "/api/v1/groups/":
            return 200, [
                {"id": i, "name": group.name, "created_at": group.created_at}
                for i, group in self.groups.items()
            ]
        if path == "/api/v1/groups/create":
            may = bool(body["permissions"].get("chat", {}).get("delete"))
            group_id = self.add_group(body["name"], may_delete_chats=may)
            return 200, {"id": group_id, "name": body["name"]}
        group_id = path.split("/")[5]
        if group_id not in self.groups:
            return 400, {"detail": "Error"}
        if path.endswith("/users/add"):
            self.groups[group_id].members |= set(body["user_ids"]) & set(self.users)
            return 200, {
                "id": group_id,
                "member_count": len(self.groups[group_id].members),
            }
        assert (method, path) == ("DELETE", f"/api/v1/groups/id/{group_id}/delete")
        del self.groups[group_id]
        return 200, True

    def _list_chats(self, me, archived, query):
        self.listed.append(me)
        if archived:
            oldest_first = (query["order_by"], query["direction"]) == (
                "updated_at",
                "asc",
            )
        else:
            assert (query["include_pinned"], query["include_folders"]) == (
                "true",
                "true",
            )
            oldest_first = (query["sort_by"], query["sort_dir"]) == (
                "updated_at",
                "asc",
            )
        assert oldest_first
        mine = [
            {"id": i, "updated_at": c.used_at}
            for i, c in self.chats.items()
            if c.owner == me and c.archived == archived
        ]
        mine.sort(key=lambda chat: chat["updated_at"])
        first = (int(query["page"]) - 1) * PAGE
        return mine[first : first + PAGE]

    def _delete(self, kind, item):
        if self.stuck:
            return 200, True
        if kind == "users":
            self.users.pop(item, None)
            self.chats = {i: c for i, c in self.chats.items() if c.owner != item}
            return 200, True
        store = {"folders": self.folders, "files": self.files}
        if store[kind].pop(item, None) is None:
            return 404, {"detail": "not found"}
        return 200, True
