"""routine_tips.py — P-H, the monthly review of a setup against a best-practice collection, for
routine_items.py (CSR #2877). `tips-plan` prints what this run must cover; `ingest-tips` checks the
review file and turns every finding into a ledger item. stdlib only, Python 3.9. Project names live
only in the home-real channels.json (key `tips_review`)."""
import json
import os
import re

import routine_items as ri
from routine_sources import Batch

BASE_AREAS = ("settings", "instructions", "skills", "repeated-failures")
KEYS = ("sev", "area", "path", "quote", "evidence", "tip", "basis", "summary")
EXTRA = ("searched", "new_fact")
SHA = r"[0-9a-f]{40}"
SUMMARY_MAX = 300
# a finding never needs text from these; the tool must not read them or copy a quote from them
SECRET = re.compile(r"(^|/)(\.env[^/]*|\.ssh|\.aws|\.gnupg|\.netrc|id_(rsa|ed25519)[^/]*|[^/]*\.(pem|key|p12)|"
                    r"[^/]*(credential|secret|token|password)[^/]*(?<!\.md)(?<!\.py)(?<!\.sh)(?<!\.js)(?<!\.ts))(/|$)", re.I)

# a value that looks like a credential must not reach the append-only ledger (settings.json `env` can hold one)
VALUE = re.compile(r"\b(sk-|gh[pousr]_|github_pat_|xox[a-z]-|AKIA|AIza|eyJ)[A-Za-z0-9_\-]{12,}|"
                   r"(token|secret|password|passwd|api_?key|credential)[\w\-]*[\"']?\s*[:=]\s*[\"']?[A-Za-z0-9+/_\-.]{12,}|"
                   r"-----BEGIN [A-Z ]*PRIVATE KEY", re.I)


def config():
    """-> (tips_review object, project folders); raise Refuse when it is missing or unusable."""
    c = ri.load_config()
    t = c.get("tips_review") if isinstance(c, dict) else None
    if not isinstance(t, dict):
        raise ri.Refuse("channels.json has no tips_review")
    if not re.match(r"^https://\S+$", t.get("repo") or "") or not re.match("^%s$" % SHA, t.get("baseline_sha") or "") \
            or not re.match(r"^\d{4}-\d\d-\d\d$", t.get("baseline_date") or ""):
        raise ri.Refuse("tips_review needs repo (https), baseline_sha (40 hex) and baseline_date (YYYY-MM-DD)")
    roots = [norm(r) for r in (c.get("project_roots") or []) + (t.get("extra_roots") or [])]
    return t, list(dict.fromkeys(roots))


def norm(p):
    return os.path.normpath(os.path.expanduser(p))


def areas(roots):
    return list(BASE_AREAS) + ["project:%s" % r for r in roots]


def quarter(day):
    return day[:4], (int(day[5:7]) - 1) // 3


def plan(rows, t, want):
    """-> (sha and day reviewed last, {area: full|changed}). Each area is due in full once per calendar quarter, so a
    skipped month cannot skip it; an area that the latest review left out or read only partly is due in full."""
    done = [r for r in rows if r.get("type") == "ingest" and r.get("part") == "H" and r.get("ok")]
    full = {a: t["baseline_date"] for a in want} if not done else {}
    for r in done:
        full.update({a: r["day"] for a, s in r["areas"].items() if s == "full"})
        full = {a: d for a, d in full.items() if r["areas"].get(a, "partial") != "partial"}
    q = quarter(ri.today())
    scope = {a: "changed" if a in full and quarter(full[a]) == q else "full" for a in want}
    return (done[-1]["tips_sha"], done[-1]["day"], scope) if done else (t["baseline_sha"], t["baseline_date"], scope)


def cmd_tips_plan():
    t, roots = config()
    want = areas(roots)
    rows = ri.load_ledger()[0]
    sha, since, scope = plan(rows, t, want)
    print("REPO %s\nREVIEWED_SHA %s\nREVIEWED_ON %s" % (t["repo"], sha, since))
    path, left = review_file()
    print("REVIEW_FILE %s%s" % (path, " (unfinished: continue it)" if left else ""))
    if unreported(rows):
        print("UNREPORTED the latest review is in the ledger but not in a report: run tips-report, then tips-reported")
    for a in want:
        print("AREA %s scope=%s" % (a, scope[a]))
    for s in t.get("failure_sources") or []:
        print("FAILURES %s" % s)
    for d in t.get("decided") or []:
        print("DECIDED %s" % d)
    for i, e in sorted(ri.fold(rows).items()):
        m, st = e["meta"], ri.item_state(e)
        if m.get("kind") == "tip-gap":
            print("KNOWN %s %s | %s | %s | %s | %s" % (i, e["disps"][-1][1].get("disp") if st == "disposed" else "open",
                                                       m.get("area"), m.get("path"), m.get("tip"), m.get("summary")))
        elif m.get("kind") == "finding" and st != "disposed":
            print("OTHER %s | %s | %s" % (i, m.get("path"), m.get("summary")))
    return 0


def review_file():
    """-> (the review file to work on, whether it exists). `.N.ingesting` = taken by an ingest that did not finish; those
    come first, each under its own name, so that nothing is ever renamed over a file with unread findings."""
    left = [n for n in os.listdir(ri.local_dir()) if re.match(r"^tips-review-[0-9-]+\.txt(\.[0-9]+\.ingesting)?$", n)]
    left.sort(key=lambda n: (not n.endswith(".ingesting"), n))
    return ri.lp(left[0] if left else "tips-review-%s.txt" % ri.today()), bool(left)


def take(path):
    """rename the review file to a name nobody else writes to; -> (that name, the plain name)."""
    base = re.sub(r"\.[0-9]+\.ingesting$", "", path)
    n = 1
    while any(os.path.exists("%s.%d.%s" % (base, n, x)) for x in ("ingesting", "done")):
        n += 1
    held = "%s.%d.ingesting" % (base, n)
    os.rename(path, held)
    return held, base


def unreported(rows):
    """-> the latest review row when its findings have not been found in a report yet, else None."""
    last = ri.latest(rows, "ingest", part="H", ok=True)
    return last if last and last["ids"] and not ri.latest(rows, "reported", key=last["key"]) else None


def parse(text, scope, roots, ledger):
    """-> (sha, start day, {area: scope}, findings); raise ValueError on anything missing, duplicated or not backed by the file."""
    sha, day, total, found, seen, cov = None, None, None, [], set(), {}
    for x in (y.strip() for y in text.split("\n")):
        head, _s, rest = x.partition(" ")
        if not x:
            continue
        if head == "TIPS_SHA" and sha is None and re.match("^%s$" % SHA, rest):
            sha = rest
        elif head == "STARTED" and day is None and re.match(r"^\d{4}-\d\d-\d\d$", rest) and rest <= ri.today():
            day = rest
        elif head == "FINDINGS_TOTAL" and total is None and re.match(r"^[0-9]{1,4}$", rest):
            total = int(rest)
        elif head == "COVERED":
            m = re.match(r"^(\S.*?) scope=(full|changed|partial) files=([0-9]+)(?: note=(.+))?$", rest)
            if not m or m.group(1) in cov or m.group(1) not in scope:
                raise ValueError("bad, repeated or unknown COVERED line: %s" % x[:160])
            none, note = int(m.group(3)) == 0, len(m.group(4) or "") >= 10
            if none and m.group(2) == "full" or (none or m.group(2) == "partial") and not note:
                raise ValueError("%s: files=0 or partial needs note=<why>, and files=0 is never full" % m.group(1))
            if scope[m.group(1)] == "full" and m.group(2) == "changed":
                raise ValueError("%s is due in full this quarter" % m.group(1))
            cov[m.group(1)] = m.group(2)
        elif head == "FINDING":
            d = check_finding(json.loads(rest), scope, roots, ledger)
            if d["id"] in seen:
                raise ValueError("the same finding twice: %s" % d["summary"][:80])
            seen.add(d["id"])
            found.append(d)
        else:
            raise ValueError("unexpected line: %s" % x[:120])
    miss = [a for a in scope if a not in cov]
    if sha is None or day is None or miss:
        raise ValueError("missing: %s" % ", ".join([n for n, v in (("TIPS_SHA", sha), ("STARTED", day)) if v is None] + miss))
    if total != len(found):
        raise ValueError("FINDINGS_TOTAL %s != %d findings" % (total, len(found)))
    return sha, day, cov, found


def check_finding(d, scope, roots, ledger):
    """-> the finding with a normalised path and its id; `same_as` names a KNOWN item, `new_fact` raises one again."""
    if not isinstance(d, dict) or any(not isinstance(d.get(k), str) for k in KEYS):
        raise ValueError("FINDING needs string keys %s" % ",".join(KEYS))
    if d["sev"] not in ri.SEV_RANK or d["area"] not in scope or not d["tip"] or not d["summary"] or not d["evidence"]:
        raise ValueError("FINDING sev/area/tip/evidence/summary invalid: %s" % d["summary"][:80])
    if len(d["summary"]) > SUMMARY_MAX:
        raise ValueError("summary over %d characters: %s" % (SUMMARY_MAX, d["summary"][:80]))
    if not re.match(r"^https://\S+$", d["basis"]):
        raise ValueError("basis must be an https URL: %s" % d["summary"][:80])
    if any(VALUE.search(d.get(k) or "") for k in KEYS + EXTRA):
        raise ValueError("a value that looks like a credential: name the key only (%s)" % d["path"])
    d = dict(d, path=norm(d["path"]))
    check_quote(d, roots)
    fact, same = d.get("new_fact") or "", d.get("same_as") or ""
    if same:
        e = ledger.get(same)
        if not e or e["meta"].get("kind") != "tip-gap":
            raise ValueError("same_as is not a KNOWN item: %s" % same)
        if e["meta"].get("area") != d["area"]:
            raise ValueError("same_as names a finding of another area: %s" % same)
    iid = same or ri.item_id("H", "tip-gap", key(d))
    e = ledger.get(iid)
    if e and len(fact) >= 20:  # the same fact a second time leads to the item it already made, and to that item's state
        iid = ri.item_id("H", "tip-gap", key(d) + "\n" + ri.normq(fact))
        e = ledger.get(iid)
    last = e["disps"][-1][1].get("disp") if e and e["disps"] else None
    if last == "dismissed":
        raise ValueError("%s was declined: leave it out, or give new_fact (20+ characters, not used before)" % iid)
    if e and last not in ("fixed",) and e["meta"].get("sev") != d["sev"]:
        raise ValueError("%s is known as sev=%s: keep it, or give new_fact (20+ characters)" % (iid, e["meta"].get("sev")))
    return dict(d, id=iid)


def check_quote(d, roots):
    path = d["path"]
    real = os.path.realpath(path)
    allowed = roots + [os.path.join(ri.home(), ".claude"), ri.local_dir()]
    inside = [any(p == r or p.startswith(r + os.sep) for r in rs) for p, rs in
              ((path, allowed), (real, [os.path.realpath(r) for r in allowed]))]  # a link must not lead outside either
    if not os.path.isabs(path) or not all(inside):
        raise ValueError("path is outside the reviewed folders: %s" % path)
    if d["quote"]:
        if SECRET.search(path) or SECRET.search(real):
            raise ValueError("no quote from a secret file; use an empty quote and searched: %s" % path)
        if not os.path.isfile(real):
            raise ValueError("a quote needs a readable file: %s" % path)
        with open(real, encoding="utf-8", errors="replace") as f:
            if ri.normq(d["quote"]) not in ri.normq(f.read()):
                raise ValueError("quote not found in %s: %s" % (path, d["quote"][:80]))
    elif not os.path.exists(path) or len(d.get("searched") or "") < 10:
        raise ValueError("an empty quote needs an existing path and searched=<where and with which words>: %s" % path)


def key(d):
    return "\n".join((d["area"], ri.normq(d["tip"]), d["path"], ri.normq(d["quote"])))


def cmd_ingest_tips(path):
    t, roots = config()
    with ri.Mutate():
        if path != review_file()[0] or os.path.islink(path) or not os.path.isfile(path):
            raise ri.Refuse("--file must be the existing REVIEW_FILE that tips-plan prints")
        rows = ri.load_ledger()[0]
        if unreported(rows):
            raise ri.Refuse("the previous review is not reported yet: tips-report, then tips-reported")
        # take the file first: a late append by another session makes a new file instead of being filed away unread
        held, base = take(path)
        with open(held, encoding="utf-8") as f:
            text = f.read()
        run_id = ri.current_run(rows)
        b = Batch(rows)
        try:
            sha, day, cov, found = parse(text, plan(rows, t, areas(roots))[2], roots, b.f)
        except ValueError as exc:  # nothing written: fix the review file and run again
            if not os.path.exists(base):
                os.rename(held, base)
            raise ri.Refuse(str(exc))
        for d in found:
            it = ri.make_item("H", "tip-gap", key(d), d["sev"], d["summary"], "%s | %s" % (d["tip"], d["quote"]),
                              **{k: d[k] for k in ("id", "path", "quote", "evidence", "area", "tip", "basis") + EXTRA if d.get(k)})
            b.item(it)
        new = {r["id"] for r in b.items}
        b.commit([{"ts": ri.iso(), "type": "ingest", "run_id": run_id, "part": "H", "ok": True, "count": len(found),
                   "tips_sha": sha, "day": day, "areas": cov, "ids": [d["id"] for d in found], "key": ri.sha1("%d\n%s" % (len(rows), text))}])
        os.rename(held, held[:-len("ingesting")] + "done")
        if not found:
            ri.record_part("H", run_id, True)  # nothing to report; otherwise tips-reported completes the part
    print("INGESTED findings=%d new=%d known=%d" % (len(found), len(new), len(found) - len(new)))
    return cmd_tips_report()


def cmd_tips_report():
    """every finding of the latest review, from the ledger: the report can be made again after any interruption."""
    rows = ri.load_ledger()[0]
    last = ri.latest(rows, "ingest", part="H", ok=True)
    if not last:
        raise ri.Refuse("no review in the ledger yet")
    f = ri.fold(rows)
    for i in last["ids"]:
        m = f[i]["meta"]
        print("ITEM %s %s sev=%s | %s | %s | %s" % (i, ri.item_state(f[i]), m.get("sev"), m.get("area"), m.get("path"), m.get("summary")))
    print("REVIEW %s started=%s tips=%s findings=%d not_fully_read=%s" % (last["key"], last["day"], last["tips_sha"], len(last["ids"]),
          ", ".join(a for a, s in last["areas"].items() if s == "partial") or "none"))
    return 0


def cmd_tips_reported(ref):
    """the part passes only when the report (`CSR #N`) holds the id of every finding of the latest review."""
    m = re.match(r"^CSR #(\d+)$", ref)
    if not m:
        raise ri.Refuse("--ref must be `CSR #N`")
    with ri.Mutate():
        rows = ri.load_ledger()[0]
        last = unreported(rows)
        if not last:
            raise ri.Refuse("no unreported review")
        try:
            texts = ri.board_post(m.group(1))[1]
        except ri.BoardError as exc:
            raise ri.Refuse("board unreachable: %s" % exc)
        if not any(last["key"] in t for t in texts):  # known findings alone could match an older report
            raise ri.Refuse("%s lacks the REVIEW line of this review (%s)" % (ref, last["key"]))
        miss = [i for i in last["ids"] if not any(i in t for t in texts)]
        if miss:
            raise ri.Refuse("%s lacks %d finding(s): %s" % (ref, len(miss), " ".join(miss)))
        ri.append_rows([{"ts": ri.iso(), "type": "reported", "key": last["key"], "ref": ref}])
        ri.record_part("H", ri.current_run(rows), True)
    print("REPORTED %d finding(s) in %s" % (len(last["ids"]), ref))
    return 0
