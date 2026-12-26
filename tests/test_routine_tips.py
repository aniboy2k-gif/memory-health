#!/usr/bin/env python3
"""Tests for routine_tips.py (P-H, CSR #2877). Synthetic fixtures only.
Run: /usr/bin/python3 -m unittest tests/test_routine_tips.py"""
import json
import os
import shutil
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_routine_items as tri

OLD, NEW = "a" * 40, "b" * 40


class TestTips(tri.Base):
    def setUp(self):
        super().setUp()
        self.proj = os.path.join(self.t, "proj")
        self.doc = os.path.join(self.proj, "CLAUDE.md")
        self.write(self.doc, "# demo\nRun the tests with `make tset`.\n")
        self.day = tri.time.strftime("%Y-%m-%d", tri.time.gmtime(self.now))
        self.tips()

    def tips(self, **over):
        t = {"repo": "https://example.com/tips", "baseline_sha": OLD, "baseline_date": self.day, "extra_roots": [],
             "decided": ["effort setting — kept (CSR #1)"]}
        t.update(over)
        self.config(project_roots=[self.proj], tips_review=t)

    def areas(self):
        return ["settings", "instructions", "skills", "repeated-failures", "project:" + self.proj]

    def review(self, findings=None, scope="full", total=None, skip=None, extra=""):
        fs = [self.finding()] if findings is None else findings
        out = ["TIPS_SHA " + NEW, "STARTED " + self.day] + ["FINDING " + json.dumps(f) for f in fs]
        out += ["COVERED %s scope=%s files=2" % (a, scope) for a in self.areas() if a != skip]
        out += ["FINDINGS_TOTAL %d" % (len(fs) if total is None else total)] + ([extra] if extra else [])
        p = os.path.join(self.local, "tips-review-2026-10-01.txt")
        self.write(p, "\n".join(out) + "\n")
        return p

    def finding(self, **over):
        d = {"sev": "medium", "area": "project:" + self.proj, "path": self.doc, "quote": "make tset", "evidence": "CLAUDE.md:2",
             "tip": "run the tests works on the first try", "basis": "https://example.com/docs", "summary": "test command is misspelled"}
        d.update(over)
        return d

    def ingest(self, *a, **k):
        """ingest a review and complete its report."""
        out = self.ok("ingest-tips", "--file", self.review(*a, **k)).stdout
        if "findings=0" not in out:
            self.csr(77, self.ok("tips-report").stdout)
            self.ok("tips-reported", "--ref", "CSR #77")
        return out

    def refused(self, path, word):
        before = self.ledger_bytes()
        p = self.run_ri("ingest-tips", "--file", path)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn(word, p.stderr)
        self.assertEqual(before, self.ledger_bytes())
        self.assertFalse(os.path.exists(os.path.join(self.local, "part-H-last")))

    def test_h_is_due_only_when_configured(self):
        self.assertIn("H", self.ok("start", "--force").stdout.split("DUE_PARTS=")[1])
        self.config()
        self.assertNotIn("H", self.ok("start", "--force").stdout.split("DUE_PARTS=")[1])

    def test_part_passes_only_after_a_complete_report(self):
        run = self.start()  # only H is due: the other parts have fresh stamps
        two = [self.finding(), self.finding(quote="Run the tests")]
        self.assertIn("new=2", self.ok("ingest-tips", "--file", self.review(two)).stdout)
        stamp = os.path.join(self.local, "part-H-last")
        self.assertFalse(os.path.exists(stamp))
        self.assertIn("UNREPORTED", self.ok("tips-plan").stdout)
        self.assertEqual(self.run_ri("status", "--run", run).returncode, 2)  # due part without PASS
        self.assertIn("not reported yet", self.run_ri("ingest-tips", "--file", self.review(two)).stderr)
        ids = [r["id"] for r in self.items("tip-gap")]
        self.csr(5, " ".join(ids))  # an older report that names the same findings
        self.assertIn("lacks the REVIEW line", self.run_ri("tips-reported", "--ref", "CSR #5").stderr)
        line = [x for x in self.ok("tips-report").stdout.split("\n") if x.startswith("REVIEW ")][0]
        self.csr(5, "table with only %s\n%s" % (ids[0], line))
        p = self.run_ri("tips-reported", "--ref", "CSR #5")
        self.assertIn("lacks 1 finding(s): %s" % ids[1], p.stderr)
        self.assertFalse(os.path.exists(stamp))
        self.csr(5, self.ok("tips-report").stdout)
        self.ok("tips-reported", "--ref", "CSR #5")
        self.assertTrue(os.path.exists(stamp))
        self.assertNotIn("UNREPORTED", self.ok("tips-plan").stdout)
        self.assertEqual(self.run_ri("status", "--run", run).returncode, 1)  # open items keep the run open

    def test_interrupted_ingest_and_late_append_lose_nothing(self):
        self.start("--force")
        f = self.review()
        held = f + ".1.ingesting"
        os.rename(f, held)  # the process died while it held the file
        self.write(f, "FINDING late text of another session\n")  # and that session appended by the old name
        self.assertIn(held + " (unfinished", self.ok("tips-plan").stdout)
        self.assertIn("REVIEW_FILE", self.run_ri("ingest-tips", "--file", f).stderr)  # not before the older one
        self.ok("ingest-tips", "--file", held)
        self.assertTrue(os.path.exists(f + ".2.done"))
        with open(f) as h:
            self.assertIn("late text", h.read())
        self.csr(77, self.ok("tips-report").stdout)
        self.ok("tips-reported", "--ref", "CSR #77")
        self.assertIn(f + " (unfinished", self.ok("tips-plan").stdout)
        self.assertEqual(self.run_ri("ingest-tips", "--file", f).returncode, 1)  # refused, and still there
        self.assertTrue(os.path.exists(f))

    def test_no_findings_is_a_valid_result(self):
        self.start("--force")
        self.assertIn("findings=0", self.ingest([]))

    def test_refusals_write_nothing(self):
        self.start("--force")
        self.refused(self.review(skip="skills"), "missing: skills")
        self.refused(self.review(total=3), "FINDINGS_TOTAL")
        self.refused(self.review([self.finding(quote="not in the file")]), "quote not found")
        self.refused(self.review([self.finding(quote="")]), "searched")
        self.refused(self.review([self.finding(basis="a blog")]), "https URL")
        self.refused(self.review([self.finding(summary="x" * 301)]), "summary over")
        self.refused(self.review([self.finding(), self.finding()]), "twice")
        self.refused(self.review([self.finding(area="other")]), "invalid")
        self.refused(self.review(extra="and one more thing"), "unexpected line")
        self.refused(self.review(skip="skills", extra="COVERED skills scope=full files=00 note=ten characters"), "never full")
        self.refused(self.review(skip="skills", extra="COVERED skills scope=partial files=0"), "needs note")
        outside = os.path.join(self.t, "tips-review-2026-10-01.txt")
        shutil.copy(self.review(), outside)
        self.refused(outside, "REVIEW_FILE")
        other = os.path.join(self.local, "tips-review-2026-10-02.txt")
        shutil.copy(self.review(), other)
        self.refused(other, "REVIEW_FILE")
        os.remove(other)
        self.refused(self.review([self.finding(evidence="")]), "invalid")
        self.refused(self.review(extra="COVERED other scope=full files=1"), "unknown COVERED")

    def test_secret_and_outside_files_are_refused(self):
        self.start("--force")
        for name in (".env", ".env.bak", "tokens/app.json", "credentials.json", "credentials-prod.json", "credentials.csv", "my-secrets", ".app_token_a", "server.pem"):
            p = os.path.join(self.proj, name)
            self.write(p, "make tset\n")
            self.refused(self.review([self.finding(path=p)]), "secret file")
        link = os.path.join(self.proj, "notes.md")
        os.symlink(os.path.join(self.proj, ".env"), link)
        self.refused(self.review([self.finding(path=link)]), "secret file")
        out = os.path.join(self.proj, "linked.md")
        self.write(os.path.join(self.t, "logs", "b.md"), "make tset\n")
        os.symlink(os.path.join(self.t, "logs", "b.md"), out)
        self.refused(self.review([self.finding(path=out)]), "outside the reviewed folders")
        self.refused(self.review([self.finding(path=self.log)]), "outside the reviewed folders")
        self.refused(self.review([self.finding(path=self.proj + "/../logs/a.log")]), "outside the reviewed folders")
        ok = os.path.join(self.proj, "skill-token-calibration.md")  # an ordinary file whose name mentions tokens
        self.write(ok, "make tset\n")
        self.ingest([self.finding(path=ok)])

    def test_credential_values_never_reach_the_ledger(self):
        self.start("--force")
        fake = "gh" + "p_" + "a1B2" * 9
        self.write(self.doc, '"API_TOKEN": "%s"\n' % fake)
        self.refused(self.review([self.finding(quote=fake)]), "looks like a credential")
        self.refused(self.review([self.finding(quote="API_TOKEN", summary='"APP_SECRET": "%s" in plain text' % ("ab12" * 4))]), "credential")
        self.ingest([self.finding(quote="API_TOKEN", summary="a token value is stored in plain text")])

    def test_partly_read_area_stays_due_in_full(self):
        self.start("--force")
        line = "COVERED skills scope=partial files=0 note=the volume was not mounted"
        self.ingest(skip="skills", extra=line)
        out = self.ok("tips-plan").stdout
        self.assertIn("AREA skills scope=full", out)
        self.assertIn("AREA settings scope=changed", out)

    def test_review_file_is_continued_then_closed(self):
        self.start("--force")
        f = self.review()
        self.assertIn(f + " (unfinished", self.ok("tips-plan").stdout)
        self.ok("ingest-tips", "--file", f)
        self.assertFalse(os.path.exists(f))
        self.assertNotIn("unfinished", self.ok("tips-plan").stdout)

    def test_report_can_be_made_again_with_known_findings(self):
        self.start("--force")
        first = self.ingest()
        again = self.ingest([self.finding(), self.finding(quote="Run the tests")])
        self.assertIn("new=1 known=1", again)
        rep = self.ok("tips-report").stdout
        self.assertEqual(rep.count("ITEM "), 2)
        self.assertIn(rep, again)
        self.assertIn("findings=1", first)

    def test_nothing_changed_is_a_valid_changed_review(self):
        self.start("--force")
        self.ingest([])
        line = "COVERED skills scope=changed files=0 note=no tip and no file changed"
        self.ingest([], scope="changed", skip="skills", extra=line)
        self.assertEqual(self.ok("tips-plan").stdout.count("scope=changed"), 5)

    def test_project_that_was_away_is_due_in_full(self):
        self.start("--force")
        self.ingest([])
        t = json.loads(open(os.path.join(self.local, "channels.json")).read())["tips_review"]
        self.config(project_roots=[], tips_review=t)
        p = self.review([], scope="changed", skip="project:" + self.proj)
        self.ok("ingest-tips", "--file", p)
        self.tips()
        self.assertIn("AREA project:%s scope=full" % self.proj, self.ok("tips-plan").stdout)

    def test_known_finding_keeps_its_severity(self):
        self.start("--force")
        self.ingest()
        p = self.run_ri("ingest-tips", "--file", self.review([self.finding(sev="high")]))
        self.assertIn("known as sev=medium", p.stderr)
        f = self.finding(sev="high", new_fact="data was lost because of this last week")
        self.assertIn("new=1", self.ingest([f]))

    def test_missing_thing_needs_where_it_was_searched(self):
        self.start("--force")
        f = self.finding(path=self.proj, quote="", searched="git grep -n 'npm test' in the whole project", summary="no test command")
        self.assertIn("new=1", self.ingest([f]))

    def test_scope_is_full_once_per_quarter_and_for_a_new_project(self):
        self.tips(baseline_date="2026-07-31")
        self.assertEqual(self.ok("tips-plan").stdout.count("scope=full"), 5)
        self.start("--force")
        self.refused(self.review(scope="changed"), "due in full")
        self.ingest()
        out = self.ok("tips-plan").stdout
        self.assertEqual((out.count("scope=changed"), out.count("scope=full")), (5, 0))
        self.assertIn("REVIEWED_SHA " + NEW, out)
        other = os.path.join(self.t, "other")
        os.makedirs(other)
        self.tips(extra_roots=[other, self.proj])  # one new project, one listed twice
        out = self.ok("tips-plan").stdout
        self.assertIn("AREA project:%s scope=full" % other, out)
        self.assertEqual(out.count("AREA project:%s " % self.proj), 1)

    def test_declined_finding_needs_a_new_fact(self):
        self.start("--force")
        self.ingest([self.finding(sev="high")])
        iid = self.items("tip-gap")[0]["id"]
        self.ok("dispose", iid, "--disp", "dismissed", "--reason", "the owner decided to keep it this way")
        out = self.ok("tips-plan").stdout
        self.assertIn("KNOWN %s dismissed" % iid, out)
        self.assertIn("DECIDED effort setting", out)
        again = self.finding(tip="the same thing in other words", same_as=iid)
        for f in (self.finding(), again):
            p = self.run_ri("ingest-tips", "--file", self.review([f]))
            self.assertEqual(p.returncode, 1)
            self.assertIn("was declined", p.stderr)
        again["new_fact"] = "the command failed in two sessions this month"
        self.assertIn("new=1", self.ingest([again]))
        self.assertEqual(len(self.items("tip-gap")), 2)
        second = self.items("tip-gap")[1]["id"]
        self.ok("dispose", second, "--disp", "dismissed", "--reason", "the owner declined it a second time")
        self.assertIn("was declined", self.run_ri("ingest-tips", "--file", self.review([again])).stderr)  # same fact again
        self.assertIn("another area", self.run_ri("ingest-tips", "--file", self.review(
            [self.finding(area="settings", same_as=iid)])).stderr)

    def test_same_as_joins_reworded_findings(self):
        self.start("--force")
        self.assertIn("ITEM H:tip-gap:", self.ingest())
        iid = self.items("tip-gap")[0]["id"]
        f = self.finding(tip="other words", quote="Run the tests", same_as=iid)
        self.assertIn("new=0 known=1", self.ingest([f]))
        fix = ("dispose", iid, "--disp", "fixed", "--ref", "https://example.com/x/pull/1")
        self.assertIn("still contains", self.run_ri(*fix).stderr)
        self.assertEqual(self.run_ri("dispose", iid, "--disp", "verified", "--reason", "x" * 30).returncode, 1)
        self.ok(*fix, "--reason", "the command now exists, so the text is right")
        self.assertIn("new=1", self.ingest([f]))  # seen again after a fix
        f["same_as"] = "H:tip-gap:nope"
        p = self.run_ri("ingest-tips", "--file", self.review([f]))
        self.assertIn("same_as is not a KNOWN item", p.stderr)


if __name__ == "__main__":
    unittest.main()
