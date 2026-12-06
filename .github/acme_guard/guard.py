"""acme-guard: Acme's in-house PR reviewer (demo).

Checks the lines a pull request adds against a few house rules, posts one
review with an inline comment per finding, and sets the commit status
`acme-guard` on the PR head: failure when a blocker is found, success otherwise.

Runs on pull_request events and on a `/acme-guard recheck` PR comment.
Every finding carries a hidden marker so other tools can parse it:
<!-- acme-guard:finding rule=ACME-101 severity=blocker -->
"""

import json
import os
import re
import sys
import urllib.request

API = os.environ.get("GITHUB_API_URL", "https://api.github.com")
REPO = os.environ["GITHUB_REPOSITORY"]
TOKEN = os.environ["GH_TOKEN"]

RULES = [
    {
        "id": "ACME-101",
        "severity": "blocker",
        "title": "Personal data in a log line",
        "pattern": re.compile(r"(logger|log)\.\w+\(.*\b(email|password|phone|token)\b", re.I),
        "advice": "Acme policy DP-4 forbids personal data in logs. Log the user id instead.",
    },
    {
        "id": "ACME-204",
        "severity": "blocker",
        "title": "SQL built from a string",
        "pattern": re.compile(r"(text|execute)\(\s*f[\"']|\.format\(.*\b(SELECT|INSERT|UPDATE|DELETE)\b", re.I),
        "advice": "Build queries with SQLAlchemy expressions or bound parameters, never f-strings.",
    },
    {
        "id": "ACME-415",
        "severity": "warning",
        "title": "Naive UTC timestamp",
        "pattern": re.compile(r"datetime\.utcnow\(\)"),
        "advice": "Use `datetime.now(timezone.utc)`; `utcnow()` returns a naive value and is deprecated.",
    },
]
ROUTE = re.compile(r"@bp\.route\(")


def call(method, path, body=None):
    req = urllib.request.Request(
        f"{API}{path}",
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(req) as resp:
        raw = resp.read()
        return json.loads(raw) if raw else None


def added_lines(patch):
    """Yield (new_line_number, text) for each added line of a unified diff."""
    line_no = 0
    for row in patch.splitlines():
        hunk = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)", row)
        if hunk:
            line_no = int(hunk.group(1))
            continue
        if row.startswith("+"):
            yield line_no, row[1:]
            line_no += 1
        elif not row.startswith("-"):
            line_no += 1


def finding_body(rule, extra=""):
    tag = "🛑 blocker" if rule["severity"] == "blocker" else "⚠️ warning"
    return (
        f"**[{tag}] {rule['id']}: {rule['title']}**\n\n{rule['advice']}{extra}\n\n"
        f"<!-- acme-guard:finding rule={rule['id']} severity={rule['severity']} -->"
    )


def main():
    event = json.load(open(os.environ["GITHUB_EVENT_PATH"]))
    if "pull_request" in event:
        number = event["pull_request"]["number"]
    else:
        number = event["issue"]["number"]
        call("POST", f"/repos/{REPO}/issues/comments/{event['comment']['id']}/reactions", {"content": "eyes"})
    pr = call("GET", f"/repos/{REPO}/pulls/{number}")
    sha = pr["head"]["sha"]
    call("POST", f"/repos/{REPO}/statuses/{sha}", {
        "state": "pending", "context": "acme-guard", "description": "Checking house rules",
    })

    files = call("GET", f"/repos/{REPO}/pulls/{number}/files?per_page=100")
    touches_tests = any(f["filename"].startswith("tests") for f in files)
    comments = []
    for f in files:
        if not f["filename"].endswith(".py") or "patch" not in f:
            continue
        route_flagged = False
        for line_no, text in added_lines(f["patch"]):
            for rule in RULES:
                if rule["pattern"].search(text):
                    comments.append({"path": f["filename"], "line": line_no, "side": "RIGHT",
                                     "body": finding_body(rule), "rule": rule})
            if (f["filename"].startswith("app/api/") and ROUTE.search(text)
                    and not touches_tests and not route_flagged):
                rule = {"id": "ACME-310", "severity": "warning", "title": "New API route without a test",
                        "advice": "Every new route under `app/api/` needs a test in `tests.py`."}
                comments.append({"path": f["filename"], "line": line_no, "side": "RIGHT",
                                 "body": finding_body(rule), "rule": rule})
                route_flagged = True

    blockers = sum(1 for c in comments if c["rule"]["severity"] == "blocker")
    warnings = len(comments) - blockers
    if comments:
        rows = "\n".join(
            f"| `{c['rule']['id']}` | {c['rule']['severity']} | {c['rule']['title']} | `{c['path']}:{c['line']}` |"
            for c in comments
        )
        summary = (
            f"### 🛡️ acme-guard: {blockers} blocker(s), {warnings} warning(s) on `{sha[:7]}`\n\n"
            f"| Rule | Severity | Finding | Where |\n|---|---|---|---|\n{rows}\n\n"
            "Fix the blockers before merge. Comment `/acme-guard recheck` to run again.\n\n"
            f"<!-- acme-guard:review sha={sha} blockers={blockers} warnings={warnings} -->"
        )
    else:
        summary = (
            f"### 🛡️ acme-guard: no findings on `{sha[:7]}`\n\nAll house rules pass.\n\n"
            f"<!-- acme-guard:review sha={sha} blockers=0 warnings=0 -->"
        )
    call("POST", f"/repos/{REPO}/pulls/{number}/reviews", {
        "commit_id": sha,
        "event": "COMMENT",
        "body": summary,
        "comments": [{k: c[k] for k in ("path", "line", "side", "body")} for c in comments],
    })
    call("POST", f"/repos/{REPO}/statuses/{sha}", {
        "state": "failure" if blockers else "success",
        "context": "acme-guard",
        "description": f"{blockers} blocker(s), {warnings} warning(s)" if comments else "All house rules pass",
    })
    print(f"acme-guard: {blockers} blockers, {warnings} warnings")
    return 0


if __name__ == "__main__":
    sys.exit(main())
