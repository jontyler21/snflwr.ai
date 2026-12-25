"""Let a link open the chat page but not write in it.

Open WebUI's page acts on the query of its address, for shortcuts in a browser. What a
child writes can alarm a parent, so only the child may write it.

Run while the home image is built, and at each start by the simple start scripts
(frontend/open-webui/docker-compose.yaml). It puts a few lines at the top of the page that open the
plain chat page for such a link. School servers do the same in enterprise/nginx/nginx.conf
and enterprise/k8s/ingress.yaml, with the same pattern.
"""

import sys
from pathlib import Path

PAGE = Path("/app/build/index.html")

# Page addresses that act on their query. /auth passes on the address in ?redirect=,
# so that one may not have a query of its own.
PATTERN = (
    r"^/(auth/?\?(.*[&?]|.*%3[fF]|[^=]*%)|(index\.html|watch/?|notes/new/?)?\?.)"
)

_SCRIPT = """
		<script>
			// snflwr.ai: a link may open the chat page but not write in it.
			if (new RegExp(String.raw`%s`).test(location.pathname + '?' + location.search.slice(1))) {
				history.replaceState(null, '', '/');
			}
		</script>"""


def with_plain_links(page: str) -> str:
    """The page with our lines first, so that they run before any of its own."""
    ours = _SCRIPT % PATTERN
    if ours in page:
        return page
    start, head, rest = page.partition("<head>")
    if not head or "<head>" in rest or "<script" in start:
        raise ValueError("Open WebUI's page has changed: plain_links.py doesn't fit")
    return start + head + ours + rest


if __name__ == "__main__":
    try:
        PAGE.write_text(
            with_plain_links(PAGE.read_text(encoding="utf-8")), encoding="utf-8"
        )
    except (OSError, ValueError) as error:
        sys.exit(str(error))
