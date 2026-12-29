"""Private per-user favorites, task defaults, comparison votes and prompt templates."""

from contextlib import contextmanager
import fcntl
import secrets

import catalog
import inventory

TASKS = (
    "balanced",
    "coding",
    "reasoning",
    "summarize",
    "vision",
    "speech",
    "transcribe",
    "private",
    "downloaded",
    "npu",
)
VOTE_TASKS = ("balanced", "coding", "reasoning", "summarize", "vision", "private")
MAX_VOTES = 250
MAX_PROMPTS = 40


@contextmanager
def edit(name):
    directory = catalog.state_dir()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (directory / (name + ".lock")).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = directory / (name + ".json")
        value = load(name)
        yield value
        catalog.save(path, value)


def load(name):
    path = catalog.state_dir() / (name + ".json")
    if path.is_symlink():
        raise ValueError("Cannot safely read local " + name)
    if not path.exists():
        return {}
    data = inventory.small_json(path, limit=2**21)
    if data is None:
        raise ValueError("Cannot safely read local " + name)
    if name == "prompts":
        if len(data) > MAX_PROMPTS or not all(inventory.UID.fullmatch(key) for key in data):
            raise ValueError("Invalid prompt library")
        return {key: validate_template(value) for key, value in data.items()}
    if name == "choices":
        favorites = data.get("favorites", [])
        if (
            not isinstance(favorites, list)
            or not all(isinstance(k, str) for k in favorites)
            or not isinstance(data.get("defaults", {}), dict)
            or not isinstance(data.get("votes", []), list)
        ):
            raise ValueError("Local choices are unreadable")
    return data


def profile(models):
    """Resolve stored choices against current files. A replaced model gets a fresh vote history."""
    try:
        data = load("choices")
        favorites = data.get("favorites", [])
        defaults = data.get("defaults", {})
        votes = data.get("votes", [])
        active = [key for key in favorites if isinstance(key, str) and key in models]
        selected = {
            goal: key for goal, key in defaults.items() if goal in TASKS and isinstance(key, str)
        }
        signatures = (
            {m.key: m.signature for m in models.values() if m.verified and m.complete} if votes else {}
        )
        counts = {}
        for vote in votes[-MAX_VOTES:]:
            if not isinstance(vote, dict) or vote.get("goal") not in VOTE_TASKS:
                continue
            for side in ("wins", "losses"):
                entry = vote.get(side)
                if (
                    not isinstance(entry, list)
                    or len(entry) != 2
                    or not all(isinstance(x, str) for x in entry)
                ):
                    continue
                if signatures.get(entry[0]) != entry[1]:
                    continue
                stats = counts.setdefault(vote["goal"], {}).setdefault(entry[0], dict(wins=0, losses=0))
                stats[side] += 1
        import vitals
        result=dict(favorites=active, defaults=selected, ratings=counts, votes=len(votes))
        usage=vitals.usage(models)
        if usage:result["usage"]=usage
        return result
    except (ValueError, OSError):
        return dict(favorites=[], defaults={}, ratings={}, votes=0, error="Local choices unavailable")


def checked_model(models, key, signature):
    model = models.get(key)
    if (
        not model
        or not model.complete
        or not model.verified
        or not signature
        or model.signature != signature
    ):
        raise ValueError("Model changed · rescan Library before choosing")
    return model


def choice(op, *args):
    import routing

    models = inventory.discover()
    with edit("choices") as data:
        if op == "favorite":
            key, value = args
            if key not in models or value not in ("on", "off"):
                raise ValueError("Unknown favorite")
            keys = [k for k in data.get("favorites", []) if k != key]
            if value == "on":
                keys.append(key)
            data["favorites"] = keys[-512:]
            message = "Added to favorites" if value == "on" else "Removed from favorites"
        elif op == "default":
            goal, key = args
            if goal not in TASKS:
                raise ValueError("This goal uses automatic ranking")
            defaults = data.setdefault("defaults", {})
            if key:
                model = models.get(key)
                if not model or not model.complete or not routing.match_goal(model, goal):
                    raise ValueError("Choose a compatible local model")
                defaults[goal] = key
            else:
                defaults.pop(goal, None)
            message = "Task default saved" if key else "Automatic selection restored"
        elif op == "vote":
            goal, winner, winning_signature, other, other_signature = args
            if goal not in VOTE_TASKS or winner == other:
                raise ValueError("Choose two different models for this task")
            first = checked_model(models, winner, winning_signature)
            second = checked_model(models, other, other_signature)
            if not all(routing.match_goal(m, goal) for m in (first, second)):
                raise ValueError("Incompatible comparison")
            votes = data.get("votes", [])
            votes.append(
                dict(goal=goal, wins=[winner, winning_signature], losses=[other, other_signature])
            )
            data["votes"] = votes[-MAX_VOTES:]
            message = "Choice saved locally · recommendations updated"
        elif op == "reset-votes":
            data["votes"] = []
            message = "Comparison history cleared"
        else:
            raise ValueError("Unknown selection")
    return dict(message=message, personal=profile(models))


def adjust(profile, goal, key, value, reason):
    """A default wins only among eligible routes. Ratings provide a bounded preference."""
    if goal not in TASKS:
        return value, reason
    if profile.get("defaults", {}).get(goal) == key:
        return value + 400, "Your default · " + reason
    count=profile.get("usage",{}).get(goal,{}).get(key,0)
    if count:
        value+=15*count/(count+4)
        reason=f"Used {count} times · "+reason
    stats = profile.get("ratings", {}).get(goal, {}).get(key)
    if stats:
        wins, losses = stats["wins"], stats["losses"]
        value += 48 * (wins - losses) / (wins + losses + 2)
        if wins > losses:
            reason = f"Your pick {wins}/{wins + losses} · " + reason
    return value, reason


def validate_template(value):
    if not isinstance(value, dict):
        raise ValueError("Invalid prompt")
    name, text = value.get("name", ""), value.get("text", "")
    if not isinstance(name, str) or not isinstance(text, str):
        raise ValueError("Invalid prompt")
    if any(0xD800 <= ord(c) <= 0xDFFF for c in name + text):
        raise ValueError("Invalid text encoding")
    name = " ".join(name.split())
    text = text.strip()
    if not 1 <= len(name) <= 60 or not 1 <= len(text) <= 3000 or "\0" in text or not name.isprintable():
        raise ValueError("Use a name of 1–60 characters and a prompt of 1–3000 characters")
    return dict(name=name, text=text)


def templates(request):
    """Only this stdin endpoint reads saved text. The dashboard and logs never include it."""
    op = request.get("action")
    if op == "list":
        data = load("prompts")
    else:
        with edit("prompts") as data:
            if op == "save":
                template = validate_template(request)
                if len(data) >= MAX_PROMPTS:
                    raise ValueError("Prompt library full · delete a template first")
                if any(v["name"].casefold() == template["name"].casefold() for v in data.values()):
                    raise ValueError("That name is taken · choose a different name")
                key = secrets.token_hex(8)
                data[key] = template
            elif op == "delete":
                key = request.get("id")
                if not isinstance(key, str) or key not in data or not inventory.UID.fullmatch(key):
                    raise ValueError("Template no longer available")
                del data[key]
            else:
                raise ValueError("Unknown prompt action")
    return dict(entries=[dict(id=k, **v) for k, v in data.items()])
