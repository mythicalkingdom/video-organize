"""python3 -m unittest discover tests"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import courses  # noqa: E402
import fixes  # noqa: E402
import runtimes  # noqa: E402
import scan  # noqa: E402


class FixTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = temp.name
        real = fixes.JOURNAL_DIR
        fixes.JOURNAL_DIR = os.path.join(self.dir, "journal")
        self.addCleanup(setattr, fixes, "JOURNAL_DIR", real)

    def make(self, name, text=""):
        path = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)
        return path

    def test_add_dot(self):
        for before, after in (("A 1963mp4", "A 1963.mp4"), ("B S01E36 mp4", "B S01E36.mp4"),
                              ("C - [dvd]mkv", "C - [dvd].mkv"), ("D.mp4", None), ("mp4", None)):
            got = fixes.add_dot(os.path.join(self.dir, before))
            self.assertEqual(got and os.path.basename(got), after, before)

    def test_apply_then_undo(self):
        old = self.make("Film 1963mp4", "data")
        journal, done = fixes.apply(fixes.plan("no_dot", [old]))
        new = os.path.join(self.dir, "Film 1963.mp4")
        self.assertEqual(done, [(old, new)])
        self.assertTrue(os.path.isfile(new))
        self.assertEqual(fixes.last_journal(), (journal, [(old, new)], []))
        fixes.undo(journal)
        self.assertTrue(os.path.isfile(old))
        self.assertFalse(os.path.exists(new))
        self.assertIsNone(fixes.last_journal())

    def test_never_overwrites(self):
        old = self.make("Filmmp4", "broken name")
        other = self.make("film.mp4", "keep me")
        changes = fixes.plan("no_dot", [old])
        self.assertIn("taken", changes[0].problem)
        self.assertEqual(fixes.apply(changes), (None, []))
        with open(other) as f:
            self.assertEqual(f.read(), "keep me")

    def test_two_files_wanting_one_name(self):
        changes = fixes.plan("no_dot", [self.make("Xmp4"), self.make("X mp4")])
        self.assertEqual([bool(c.problem) for c in changes], [False, True])

    def movies(self, paths, items=None):
        real = fixes.jellyfin_items
        fixes.jellyfin_items = lambda *types: items or {}
        self.addCleanup(setattr, fixes, "jellyfin_items", real)
        return fixes.plan("loose_movie", paths)

    def test_movie_folder_move_and_undo(self):
        video = self.make("general/Heat - [dvd].mp4")
        self.make("general/Heat - [dvd].nfo")
        self.make("general/Heat - [dvd].en.srt")
        self.make("general/Heat 2 - [dvd].nfo")
        item = {"Name": "Heat", "ProductionYear": 1995, "ProviderIds": {"Tmdb": "949"}}
        change, = self.movies([video], {video: item})
        folder = os.path.join(self.dir, "general", "Heat (1995) [tmdbid-949]")
        self.assertEqual(change.new, os.path.join(folder, "Heat (1995) [tmdbid-949] - dvd.mp4"))
        journal, _ = fixes.apply([change])
        self.assertEqual(sorted(os.listdir(folder)), [f"Heat (1995) [tmdbid-949] - dvd{e}"
                                                      for e in (".en.srt", ".mp4", ".nfo")])
        fixes.undo(journal)
        self.assertFalse(os.path.exists(folder))
        self.assertTrue(os.path.isfile(video))

    def test_two_versions_share_a_folder(self):
        files = [self.make("g/Up.mp4"), self.make("g/Up - [bluray].mp4")]
        item = {"Name": "Up", "ProviderIds": {"Tmdb": "1"}}
        changes = self.movies(files, {f: item for f in files})
        self.assertEqual([c.problem for c in changes], ["", ""])
        self.assertEqual(len(fixes.apply(changes)[1]), 2)

    def test_chapter_brackets_are_not_versions(self):
        files = [self.make("w/Bible - [01 Intro].mp4"), self.make("w/Bible - [02 Errors].mp4")]
        changes = self.movies(files)
        self.assertNotEqual(os.path.dirname(changes[0].new), os.path.dirname(changes[1].new))

    def test_parts_and_wrong_matches_are_held_back(self):
        part, odd = self.make("g/Show Disc 2.mp4"), self.make("g/Snow White (1987).mp4")
        item = {"Name": "Snow White and the Seven Dwarfs", "ProductionYear": 1937, "ProviderIds": {"Tmdb": "408"}}
        first, second = self.movies([part, odd], {part: item, odd: item})
        self.assertIn("parts", first.problem)
        self.assertIn("year differs", second.note)

    def test_episode_names(self):
        real = fixes.settings.load
        fixes.settings.load = lambda: {"folders": [{"path": os.path.join(self.dir, "tv"), "kind": "tv"},
                                                   {"path": os.path.join(self.dir, "gc"), "kind": "courses"}]}
        self.addCleanup(setattr, fixes.settings, "load", real)
        files = [self.make("tv/Get Smart/Season_02/Get Smart Episode 05 Mr Big.mp4"),
                 self.make("gc/Greek 101/TGC_2280_Lect14_Greek101.m4v"),
                 self.make("tv/Rocky/ROCKY_Title1.mp4"),
                 self.make("tv/Show/Season_01/Show Episode 2.mp4")]
        self.make("tv/Show/Season_01/Show S01E02.mp4")
        real_items = fixes.jellyfin_items
        fixes.jellyfin_items = lambda types=(): {}
        self.addCleanup(setattr, fixes, "jellyfin_items", real_items)
        changes = fixes.plan("episode_name", files)
        self.assertEqual([os.path.basename(c.new) for c in changes[:2]],
                         ["Get Smart S02E05 Mr Big.mp4", "Greek 101 S01E14.m4v"])
        self.assertEqual([bool(c.problem) for c in changes], [False, False, True, True])

    def test_season_folder_move_and_undo(self):
        old = self.make("tv/Show/Season_01/Show S12E01.mp4")
        other = self.make("tv/Show/Season_03/Show S00E02.mp4")
        self.make("tv/Show/Season_00/Show S00E02 - [dvd].mp4")
        changes = fixes.plan("season_folder", [old, other])
        self.assertEqual([c.note for c in changes], ["", "that season already has this episode"])
        journal, _ = fixes.apply(changes[:1])
        self.assertTrue(os.path.isfile(os.path.join(self.dir, "tv/Show/Season_12/Show S12E01.mp4")))
        self.assertFalse(os.path.exists(os.path.dirname(old)))
        fixes.undo(journal)
        self.assertTrue(os.path.isfile(old))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "tv/Show/Season_12")))

    def test_show_name(self):
        from collections import Counter
        self.assertEqual(scan.show_name(Counter({"Saturday_Night_live_": 8, "Saturday_Night_Live_": 2}), "SNL"),
                         "Saturday Night Live")
        self.assertEqual(scan.show_name(Counter({"Star_Trek_": 5, "Star Trek ": 3, "Trek ": 6}), "x"), "Star Trek")
        self.assertIsNone(scan.show_name(Counter({"Same_Name_": 3}), "x"))
        real = fixes.settings.load
        fixes.settings.load = lambda: {"folders": [{"path": os.path.join(self.dir, "tv"), "kind": "tv"}]}
        self.addCleanup(setattr, fixes.settings, "load", real)
        files = [self.make(f"tv/S/Season_01/{n}.mp4") for n in
                 ("The Show S01E01", "The Show S01E02", "the show S01E03", "Show S01E04")]
        changes = fixes.plan("show_name", files[2:])
        self.assertEqual([c.problem for c in changes], ["", ""])
        journal, done = fixes.apply(changes)
        season = os.path.dirname(files[0])
        self.assertEqual(sorted(os.listdir(season)), [f"The Show S01E0{n}.mp4" for n in range(1, 5)])
        fixes.undo(journal)
        self.assertIn("the show S01E03.mp4", os.listdir(season))

    def test_course_files_and_undo(self):
        import json
        page = ('<div data-bv-product-id="12"></div><script id="course-schema" type="application/ld+json" x-init="() => x($el)">'
                + json.dumps({"name": "Course", "description": "About <b>it</b>", "hasPart": [
                    {"@type": "Episode", "name": f"L{n}", "description": f"D & {n}"} for n in (1, 2)]})
                + "</script>")
        course = courses.parse(page)
        self.assertEqual((course.number, course.plot, course.lectures[1]), ("12", "About it", ("L2", "D & 2", "")))
        folder = os.path.dirname(self.make("Course (TGC0012)/Course S01E01.mp4"))
        self.make("Course (TGC0012)/Course S01E02.mp4")
        self.make("Course (TGC0012)/Course S01E03.mp4")
        broken = self.make("Course (TGC0012)/Course S01E02.nfo", "<oops")
        writes, warnings = courses.plan(folder, course)
        self.assertEqual(len(writes), 3)        # show, lecture 1 and the broken lecture 2
        self.assertIn("different edition", warnings[0])
        os.remove(os.path.join(folder, "Course S01E03.mp4"))
        old = self.make("Course (TGC0012)/Course S01E01.nfo",
                        "<episodedetails><title>L1</title><plot>D</plot><tvdbid>7</tvdbid></episodedetails>")
        course.lectures[0] = ("L1", "D and a great deal more than before", "31")
        writes, warnings = courses.plan(folder, course)
        self.assertEqual(warnings, [])
        self.assertIn("plot", dict((p, label) for p, label, _ in writes)[old])
        self.assertEqual(courses.write(writes), 3)
        with open(old) as f:
            text = f.read()
        self.assertIn("<tvdbid>7</tvdbid>", text)
        self.assertIn("<runtime>31</runtime>", text)
        self.assertTrue(courses.nfo_is_good(broken))
        fixes.undo(fixes.last_journal()[0])
        with open(old) as f:
            self.assertNotIn("runtime", f.read())
        with open(broken) as f:
            self.assertEqual(f.read(), "<oops")
        self.assertFalse(os.path.exists(os.path.join(folder, "tvshow.nfo")))
        with self.assertRaises(courses.CourseError):
            courses.plan(os.path.dirname(self.make("Other (TGC99)/x S01E01.mp4")), course)

    def test_course_update_sets_titles_from_nfo(self):
        self.make("C/Course S01E02.nfo", "<episodedetails><title>Two</title><plot>P</plot>"
                  "<season>1</season><episode>2</episode></episodedetails>")
        video = self.make("C/Course S01E02.mp4")
        folder, changed = os.path.dirname(video), {}

        class Fake:
            server_path = local_path = staticmethod(lambda p: p)
            refresh = staticmethod(lambda item: None)
            get = staticmethod(lambda path: [{"Id": "u"}])
            set_fields = staticmethod(lambda user, item, fields: changed.update({item: fields}))

            def items(self, **query):
                show = query["IncludeItemTypes"] == "Series"
                return [{"Id": "s", "Path": folder}] if show else [{"Id": "e", "Path": video}]

        self.assertEqual(courses.update_jellyfin(Fake(), [folder], pause=0), 1)
        self.assertEqual(changed, {"e": {"Name": "Two", "Overview": "P", "ParentIndexNumber": 1,
                                         "IndexNumber": 2}})

    def test_set_stray_aside_and_undo(self):
        real = fixes.settings.load
        fixes.settings.load = lambda: {"folders": [{"path": os.path.join(self.dir, "tv"), "kind": "tv"}]}
        self.addCleanup(setattr, fixes.settings, "load", real)
        old = self.make("tv/Show/Season_01/Show S01E01.bak", "keep")
        root = os.path.join(self.dir, "tv")
        guide = self.make("tv/Show/guide.PDF")
        journal, done = fixes.apply(fixes.plan("stray", [old, guide]))
        new = os.path.join(root, "_set_aside", "Show", "Season_01", "Show S01E01.bak")
        self.assertEqual(done, [(old, new)])
        self.assertTrue(os.path.isfile(os.path.join(root, "_set_aside", ".ignore")))
        self.assertEqual(list(scan.walk([root])), [guide])
        fixes.undo(journal)
        self.assertTrue(os.path.isfile(old))
        self.assertFalse(os.path.exists(os.path.join(root, "_set_aside")))

    def test_running_time_verdicts(self):
        judge = runtimes.judge
        self.assertEqual(judge(51, [102], [("old", [55])]), ("wrong match", "old", True))
        self.assertEqual(judge(100, [], [("old", [100])])[1:], ("old", True))
        self.assertEqual(judge(100, [101], [("other", [100])])[1], None)
        self.assertEqual(judge(90, [150], [("a", [90]), ("b", [91])])[2], False)
        self.assertEqual(judge(90, [150], [("a", [130])])[1], None)
        self.assertEqual(judge(90, [], [])[0], "no running times to compare")

    def test_scan_without_jellyfin(self):
        files = [self.make("movies/Onemp4"), self.make("movies/Two.mp4"),
                 self.make("tv/Show/Season_01/Show S02E01.mp4")]
        folders = [(os.path.join(self.dir, "movies"), "movies"), (os.path.join(self.dir, "tv"), "tv")]
        codes = sorted(code for code, _, _ in scan.find_issues(files, folders))
        self.assertEqual(codes, ["loose_movie", "loose_movie", "no_dot", "season_folder"])


if __name__ == "__main__":
    unittest.main()
