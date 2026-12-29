"""Pure routing for both commands and buttons. No I/O or Telegram rendering."""
import re
from typing import NamedTuple


class Action(NamedTuple):
    name: str
    target: int | None = None


DRAFT_ACTIONS = {"send", "safe", "extra", "cancel"}
READER_ACTIONS = {"write", "sun", "cat", "yay", "skip"}
COMMANDS = {"/help": "help", "/start": "start", "/stop": "stop", "/myfeedback": "mine",
            "/share": "share", "/delete": "delete", "/cancel": "cancel_input"}


def parse_callback(data, *, pilot=False):
    if pilot:
        if not data.startswith("p."):
            return Action("bad_button")
        data = data[2:]
    if pilot and data in ("read", "wait", "unwait", "back", "example", "demosun", "democat"):
        return Action(data)
    if data in ("mine", "share", "erase"):
        return Action(data)
    if data == "cancel":  # legacy deletion keyboard
        return Action("keep")
    match = re.fullmatch(r"([a-z]+):([1-9][0-9]{0,17}|0)", data)
    if match:
        name, number = match.groups()
        if pilot and name in ("withdraw", "report") and number != "0":
            return Action(name, int(number))
        if name in ("erase", "keep") or (number != "0" and name in DRAFT_ACTIONS | READER_ACTIONS):
            return Action(name, int(number))
    return Action("bad_button")


def route(stage, active, text, *, callback=None, explicit_reply=False, admin=False, pilot=False):
    """active=None means unregistered. Only an explicit selection may start a signed reply."""
    if callback is not None:
        event = parse_callback(callback, pilot=pilot)
    elif text.startswith("/"):
        cmd = text.split(maxsplit=1)[0].split("@")[0].lower()
        if pilot and cmd in ("/read", "/privacy"):
            event = Action(cmd[1:])
        else:
            event = Action("stats" if cmd == "/stats" and admin else COMMANDS.get(cmd, "unknown"))
    elif explicit_reply:
        event = Action("unverified")
    else:
        event = Action("input" if text else "empty")

    name = event.name
    if name in ("help", "start", "stop", "stats", "mine", "privacy"):
        return event
    if name == "delete":
        return event if active is not None else Action("no_profile")
    if name in ("erase", "keep"):
        # Unnumbered buttons are valid solely for the pre-upgrade pending request.
        expected = "delete" if event.target is None else f"delete:{event.target}"
        return event if stage == expected else Action("stale_confirmation")
    if name in ("cancel_input", "withdraw", "report") and active is not None:
        return event
    if not active:
        return Action("inactive")

    state, _, target = stage.partition(":")
    if state == "delete":
        return Action("pending_delete")
    if name == "unverified":
        return Action("reset_reply" if state == "reply" else "unverified")
    if name == "input":
        if state == "reply" and re.fullmatch(r"[1-9][0-9]{0,17}", target):
            return Action("text", int(target))
        return Action({"writing": "draft", "preview": "pending_draft"}.get(state, "idle"))
    if name == "share" and stage == "preview":
        return Action("resume_draft")
    if name == "share" and state not in ("", "writing"):
        return Action("busy")
    if name == "write" and stage not in ("", "writing", "preview", f"reply:{event.target}"):
        return Action("busy")
    if name in DRAFT_ACTIONS and state != "preview":
        return Action("stale_draft")
    return event
