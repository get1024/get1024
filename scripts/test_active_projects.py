from datetime import datetime, timezone
import unittest
from update_active_projects import rank, render, replace_section, START, END

NOW = datetime(2026, 12, 30, tzinfo=timezone.utc)
RECENT = "2026-12-29T10:00:00Z"
OLDER = "2026-12-25T10:00:00Z"

def repo(name, **overrides):
    return dict(name=name, owner={"login":"get1024"}, private=False,
                fork=False, archived=False, disabled=False, default_branch="main",
                pushed_at=RECENT, description="A useful project", **overrides)

def commit(sha, date=RECENT, login="get1024", kind="User", parents=1):
    return {"sha": sha, "author": {"login": login, "type":kind},
            "commit":{"author":{"name":login}, "committer":{"date":date}},
            "parents":[{}] * parents}

class TestProfile(unittest.TestCase):
    def test_rank_rolling_window_and_filters(self):
        repos = [repo("a"), repo("b"), repo("c"), repo("d"), repo("e"), repo("get1024")]
        for name, key in [("fork", "fork"), ("archive", "archived"), ("private", "private")]:
            candidate = repo(name)
            candidate[key] = True
            repos.append(candidate)
        old = repo("old")
        old["pushed_at"] = "2026-10-01T00:00:00Z"
        repos.append(old)
        commits = {
            "a": [commit("a1"), commit("a2"), commit("a2"),
                  commit("a3", login="github-actions[bot]", kind="Bot"), commit("a4", parents=2)],
            "b": [commit("b1", OLDER), commit("b2", OLDER)],
            "c": [commit("c1")], "d": [commit("d1")], "e":[commit("e1", OLDER)],
        }
        def fake(path, **params):
            if path.startswith("/users/"):
                return repos
            name = path.split("/")[3]
            self.assertEqual(params["sha"], "main")
            self.assertEqual(params["since"], "2026-11-30T00:00:00Z")
            self.assertEqual(params["until"], "2026-12-30T00:00:00Z")
            return commits[name]
        rows = rank(NOW, fake)
        self.assertEqual([(r[2]["name"], r[0]) for r in rows], [("a", 2), ("b", 2), ("c", 1), ("d", 1)])

    def test_empty_or_one_active_project(self):
        def empty(path, **params):
            return [repo("a")] if path.startswith("/users/") else []
        self.assertEqual(rank(NOW, empty), [])
        self.assertIn("No qualifying", render([]))
        def one(path, **params):
            return [repo("a")] if path.startswith("/users/") else [commit("a1")]
        self.assertEqual(len(rank(NOW, one)), 1)

    def test_readme_only_changes_marked_content(self):
        before = "# Bio\n\n" + START + "\nold\n" + END + "\n\n## Research & creative work\nKeep exactly.\n"
        after = replace_section(before, "new")
        self.assertEqual(after, before.replace("\nold\n", "\nnew\n"))
        self.assertEqual(replace_section(after, "new"), after)
        for invalid in ("old", END + START, START + START + END):
            with self.assertRaises(ValueError):
                replace_section(invalid, "new")

    def test_render_public_metadata_safely(self):
        r = repo("new")
        r["description"] = "<script> [foo](https://evil.example)\n**untrusted**"
        output = render([(1, RECENT, r)])
        self.assertIn("https://github.com/get1024/new", output)
        self.assertNotIn("<script>", output)
        self.assertNotIn("[foo](https://evil.example)", output)
        self.assertIn("&lt;script&gt;", output)

if __name__ == "__main__":
    unittest.main()
