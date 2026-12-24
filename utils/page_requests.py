"""Tell the chat page's own requests from what a child typed.

Open WebUI asks the tutor for chat titles, tags, search terms and follow-up questions
under the child's name, with the child's words quoted inside. Its templates all start
like this. A child can type the same words, so such a message is never left unchecked
or unsaved. It is only not presented, or reported, as a second message.
"""

_PREFIX = "### Task:"


def is_page_request(text: str) -> bool:
    return text.lstrip().startswith(_PREFIX)
