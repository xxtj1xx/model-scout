"""Evaluate local proposals against an accepted review without writing a project."""
import json

import patch_lab
import project_files as files
import projects
import work_store as store


def preview(project, key):
    project, key = store.ident(project), store.ident(key)
    with store.lock("review-" + key):
        record = patch_lab.load(project, key)
        check = record.get("test") or {}
        paths = record["applied"]
        if (record["status"] != "applied" or not check.get("passed") or not paths
                or record.get("checkedPaths", record["selected"]) != paths):
            raise ValueError("Choose a fully applied review with a passing check")
        current, _, _, _ = files.scan(projects.get(project))
        if any(path not in current for path in paths):
            raise ValueError("An applied file is now excluded or unavailable")
        sources = {path: record["edits"][path]["before"] for path in paths}
        expected = {path: record["edits"][path]["afterDigest"] for path in paths}
    body = "\n\n".join(f"FILE {path}\n{text}" for path, text in sources.items())
    prompt = f"Task\n{record['goal']}\n\nSource excerpts\n{body}\n\nCheck results\n"
    if len(body) > 9400:
        raise ValueError("Choose a smaller fix · replay needs the complete original files")
    version = files.digest(json.dumps([patch_lab.SYSTEM, prompt, expected, 768], sort_keys=True).encode())
    return dict(ref=dict(project=project, id=key, version=version), prompt=prompt,
                sources=sources, expected=expected, check=check["check"])


def resolve(ref):
    if not isinstance(ref, dict):
        raise ValueError("Preview the accepted fix first")
    case = preview(ref.get("project"), ref.get("id"))
    if ref != case["ref"]:
        raise ValueError("Review changed · preview the accepted fix again")
    return case


def grade(case, text):
    """Only the original in-memory sources can be addressed by model output."""
    def source(path):
        if path not in case["sources"]:
            raise ValueError("Outside the replay")
        return case["sources"][path].encode(), 0

    try:
        edits = patch_lab._proposal_text(text)
        result = patch_lab.render_edits(edits, source)
    except (TypeError, ValueError, RecursionError):
        return False, "Invalid edit"
    if set(result) != set(case["expected"]):
        return False, "Different files"
    if any(item["afterDigest"] != case["expected"][path] for path, item in result.items()):
        return False, "Different result"
    return True, "Exact match"
