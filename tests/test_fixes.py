"""python3 -m unittest discover tests"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import courses  # noqa: E402
import fixes  # noqa: E402
import importer  # noqa: E402
import nfo
import permissions  # noqa: E402
from jellyfin import Jellyfin  # noqa: E402
import mediainfo  # noqa: E402
import titles  # noqa: E402
import movie_import  # noqa: E402
import settings  # noqa: E402
import review  # noqa: E402
import runtimes  # noqa: E402
import scan  # noqa: E402
import tags  # noqa: E402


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
        os.utime(path, (1e9, 1e9))      # long finished, as far as import is concerned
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
        self.assertEqual(change.new, os.path.join(folder, "Heat (1995) [tmdbid-949] - [dvd].mp4"))
        journal, _ = fixes.apply([change])
        self.assertEqual(sorted(os.listdir(folder)), [f"Heat (1995) [tmdbid-949] - [dvd]{e}"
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
        self.assertEqual([c.problem for c in changes], ["", "", ""])
        journal, done = fixes.apply(changes)
        season = os.path.dirname(files[0])
        self.assertEqual(sorted(os.listdir(season)), [f"Show S01E0{n}.mp4" for n in range(1, 5)])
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

    def test_import_names_and_numbers(self):
        show = os.path.join(self.dir, "tv", "Show")
        self.make("tv/Show/Season_02/The Show S02E03.mp4")
        files = [self.make(f"new/{n}") for n in
                 ("Disc_Title2.mkv", "Disc_Title10.mkv", "x S02E09 Finale - [dvd].mp4", "Y S02E03.mp4")]
        items = importer.plan(importer.videos_in(os.path.join(self.dir, "new")), show, "tv", 2,
                              importer.next_number(show, 2), "dvd")
        got = {os.path.basename(i.source): (os.path.basename(i.target), bool(i.problem)) for i in items}
        self.assertEqual(got["Disc_Title2.mkv"], ("Show S02E04 - [dvd].mkv", False))
        self.assertEqual(got["Disc_Title10.mkv"], ("Show S02E05 - [dvd].mkv", False))
        self.assertEqual(got[os.path.basename(files[2])], ("Show S02E09 Finale - [dvd].mp4", False))
        self.assertTrue(got["Y S02E03.mp4"][1])

    def test_import_waits_for_unfinished_files(self):
        show = os.path.join(self.dir, "tv", "Show")
        done, growing, temp = (self.make(f"new/{n}") for n in
                               ("x S01E01.mkv", "x S01E02.mkv", "x S01E03.mkv"))
        other = self.make("new/x S01E03.tmp.mkv")
        self.make("new/x S01E01.tmp.json")          # not a sign of work
        os.utime(growing)
        items = importer.plan([done, growing, temp, other], show, "tv", 1, 1)
        self.assertEqual([i.problem.startswith(importer.BUSY) for i in items], [False, True, True, True])
        ready = items[0]
        os.utime(done)                              # changed after the preview
        errors = []
        self.assertEqual(importer.run([ready], True, lambda i, e: errors.append(e)), [])
        self.assertIn(importer.BUSY, errors[0])
        self.assertTrue(os.path.exists(done))

    def test_import_course_copy_move_and_undo(self):
        course = os.path.join(self.dir, "gc", "Art (TGC1)")
        video = self.make("new/TGC_1_Lect02_Art.m4v", "lecture")
        self.make("new/TGC_1_Lect02_Art.nfo")
        item, = importer.plan([video], course, "courses", 1, 1)
        self.assertEqual(os.path.relpath(item.target, course), "Art (TGC1) S01E02.m4v")
        for move in (False, True):
            self.assertEqual(importer.run([item], move), [(video, item.target)])
            self.assertEqual(os.path.exists(video), not move)
            self.assertEqual(sorted(os.listdir(course)), ["Art (TGC1) S01E02.m4v", "Art (TGC1) S01E02.nfo"])
            fixes.undo(fixes.last_journal()[0])
            self.assertTrue(os.path.isfile(video))
            self.assertFalse(os.path.exists(course))

    def test_undo_keeps_a_copy_whose_original_is_gone(self):
        video = self.make("new/a S01E01.mp4", "only")
        item, = importer.plan([video], os.path.join(self.dir, "tv", "A"), "tv", 1, 1)
        importer.run([item], False)
        os.remove(video)
        fixes.undo(fixes.last_journal()[0])
        self.assertTrue(os.path.isfile(item.target))

    def test_movie_guess_and_pick(self):
        self.assertEqual(movie_import.guess("x/Blue_Steel (1934) - [dvd].mp4"), ("Blue Steel", 1934, "dvd"))
        self.assertEqual(movie_import.guess("Anna Karenina 1948.mp4"), ("Anna Karenina", 1948, ""))
        self.assertEqual(movie_import.guess("Blade Runner 2049.mkv"), ("Blade Runner 2049", None, ""))
        old, new = movie_import.Film("Blue Steel", 1934, "1", minutes=55), movie_import.Film(
            "Blue Steel", 1990, "2", minutes=102)
        self.assertEqual(movie_import.pick("Blue Steel", None, 52, [old, new])[0], old)
        self.assertEqual(movie_import.pick("Blue Steel", 1990, None, [old, new])[0], new)
        self.assertIsNone(movie_import.pick("Blue Steel", None, None, [old, new])[0])
        self.assertIsNone(movie_import.pick("Blue Steel", None, 150, [old])[0])
        self.assertIsNone(movie_import.pick("Red Steel", None, 55, [old])[0])

    def test_movie_import_folder_versions_and_undo(self):
        library = os.path.join(self.dir, "movies", "Westerns")
        os.makedirs(library)
        film = movie_import.Film("Blue Steel", 1934, "53828")
        video = self.make("new/blue.mp4")
        (item, _), = movie_import.plan([(video, film, "dvd")], library)
        folder = "Blue Steel (1934) [tmdbid-53828]"
        self.assertEqual(os.path.relpath(item.target, library), f"{folder}/{folder} - [dvd].mp4")
        importer.run([item], False)
        (same, _), = movie_import.plan([(video, film, "dvd")], library)
        (other, note), = movie_import.plan([(video, film, "1080p")], library)
        self.assertTrue(same.problem)
        self.assertEqual((other.problem, note), ("", "added as another version"))
        fixes.undo(fixes.last_journal()[0])
        self.assertEqual(os.listdir(library), [])

    def test_broken_video_is_listed(self):
        small = self.make("tv/A/Season_01/A S01E01.mp4")
        big = self.make("tv/A/Season_01/A S01E02.mp4", "x" * scan.TOO_SMALL)
        found = scan.find_issues([small, big], [(os.path.join(self.dir, "tv"), "tv")])
        self.assertEqual([p for c, p, _ in found if c == "broken"], [small])

    def test_looks_fine_and_length_fits(self):
        real = review.FILE, runtimes.wikidata_minutes
        review.FILE = os.path.join(self.dir, "data", "looks_fine.json")
        runtimes.wikidata_minutes = lambda ids: {"1": [100.0], "2": [50.0]}
        self.addCleanup(lambda: (setattr(review, "FILE", real[0]),
                                 setattr(runtimes, "wikidata_minutes", real[1])))
        review.mark([("duplicate", "/a"), ("unidentified", "/b")])
        review.moved([("/a", "/c")])
        self.assertEqual(review.marked(), {("duplicate", "/c"), ("unidentified", "/b")})
        review.mark([("duplicate", "/c")], fine=False)
        self.assertEqual(review.marked(), {("unidentified", "/b")})
        items = [{"Type": "Movie", "local": p, "RunTimeTicks": 101 * 6e8, "ProviderIds": {"Tmdb": t}}
                 for p, t in (("/x", "1"), ("/y", "2"))]
        issues = [("title_differs", "/x", ""), ("title_differs", "/y", ""), ("duplicate", "/x", "")]
        self.assertEqual(review.check_lengths(issues, {"items": items}, self.dir), 1)
        self.assertEqual(review.length_ok(self.dir), {("title_differs", "/x")})

    def test_leading_article_is_left_off_names(self):
        from collections import Counter
        self.assertEqual(scan.drop_article("The Lion King"), "Lion King")
        self.assertEqual(scan.drop_article("an_Affair_to_Remember"), "Affair_to_Remember")
        for name in ("A-Team", "A.I. Artificial Intelligence", "Theodora", "The"):
            self.assertEqual(scan.drop_article(name), name)
        self.assertEqual(movie_import.Film("The Lion King", 1994, "8587").name, "Lion King (1994) [tmdbid-8587]")
        self.assertEqual(fixes.movie_target("/m/The Ring.mp4", None)[0], "Ring")
        self.assertEqual(scan.show_name(Counter({"The_Waltons_": 3}), "The Waltons"), "Waltons")
        self.assertEqual(scan.show_name(Counter({"The Waltons ": 3, "Waltons ": 1}), "x"), "Waltons")

    def test_article_folders_and_files(self):
        movies, tv = os.path.join(self.dir, "movies"), os.path.join(self.dir, "tv")
        roots = [(movies, "movies"), (tv, "tv")]
        real = fixes.settings.load
        fixes.settings.load = lambda: {"folders": [{"path": p, "kind": k} for p, k in roots]}
        self.addCleanup(setattr, fixes.settings, "load", real)
        name = "The Ring (2002) [tmdbid-565]"
        files = [self.make(f"movies/Sci/{name}/{name} - [dvd].mp4"), self.make(f"movies/Sci/{name}/{name}.nfo"),
                 self.make("movies/Solo/An Affair.mp4"), self.make("movies/Solo/An Affair.srt"),
                 self.make("tv/The Show/Season_01/Show S01E01.mp4")]
        found = [p for c, p, _ in scan.find_issues(files, roots) if c == "article"]
        self.assertEqual(sorted(os.path.relpath(p, self.dir) for p in found),
                         [f"movies/Sci/{name}", "movies/Solo/An Affair.mp4", "tv/The Show"])
        journal, done = fixes.apply(fixes.plan("article", found))
        self.assertEqual(len(done), 3)
        short = "Ring (2002) [tmdbid-565]"
        self.assertEqual(sorted(os.listdir(os.path.join(movies, "Sci", short))),
                         [f"{short} - [dvd].mp4", f"{short}.nfo"])
        self.assertEqual(sorted(os.listdir(os.path.join(movies, "Solo"))), ["Affair.mp4", "Affair.srt"])
        self.assertTrue(os.path.isfile(os.path.join(tv, "Show", "Season_01", "Show S01E01.mp4")))
        fixes.undo(journal)
        self.assertTrue(all(os.path.isfile(f) for f in files))

    def test_folder_mapping_both_ways(self):
        root = os.path.abspath(os.sep)          # "/" here, a drive root on Windows
        for local in (root, os.path.join(root, "share"), os.path.join(root, "share", "")):
            jf = Jellyfin({"server": "http://x", "api_key": "", "path_map": {"/media/sdb2/": local}})
            here = os.path.join(local, "movies", "a.mp4")
            self.assertEqual(jf.local_path("/media/sdb2/movies/a.mp4"), os.path.normpath(here))
            self.assertEqual(jf.server_path(os.path.normpath(here)), "/media/sdb2/movies/a.mp4")

    def test_delete_only_what_is_still_broken(self):
        bad = self.make("tv/A/Season_01/A S01E01.mp4")
        good = self.make("tv/A/Season_01/A S01E02.mp4", "x" * scan.TOO_SMALL)
        self.assertEqual(fixes.delete("broken", [bad, good, bad + ".gone"]), [bad])
        self.assertEqual((os.path.exists(bad), os.path.exists(good)), (False, True))
        old, guide = self.make("tv/A/x.bak"), self.make("tv/A/guide.pdf")
        self.assertEqual(fixes.delete("stray", [old, guide, good]), [old])

    def test_rename_to_jellyfin_name_and_undo(self):
        loose = self.make("m/Horror of the Zombies (1974) - [dvd].mp4")
        self.make("m/Horror of the Zombies (1974) - [dvd].srt")
        other = self.make("m/Other.mp4")
        owned = self.make("m/Vice Versa (1946)/Vice Versa (1946).mp4")
        self.make("m/Vice Versa (1946)/folder.jpg")
        known = {loose: {"Name": "Tower of Evil", "ProductionYear": 1972, "ProviderIds": {"Tmdb": "1"}},
                 owned: {"Name": "Vice Versa", "ProductionYear": 1948, "ProviderIds": {"Tmdb": "2"}}}
        real = fixes.jellyfin_items
        fixes.jellyfin_items = lambda: known
        self.addCleanup(setattr, fixes, "jellyfin_items", real)
        changes = fixes.plan("title_differs", [loose, owned, other])
        self.assertEqual([c.note for c in changes[:2]], ["title changes, year changes", "year changes"])
        self.assertTrue(changes[2].problem)
        journal, done = fixes.apply(changes[:2])
        root = os.path.join(self.dir, "m")
        new = "Vice Versa (1948) [tmdbid-2]"
        self.assertEqual(sorted(os.listdir(os.path.join(root, new))), [f"{new}.mp4", "folder.jpg"])
        self.assertTrue(os.path.isfile(os.path.join(root, "Tower of Evil (1972) [tmdbid-1] - [dvd].srt")))
        self.assertFalse(os.path.exists(os.path.dirname(owned)))
        fixes.undo(journal)
        self.assertTrue(os.path.isfile(loose) and os.path.isfile(owned))

    def test_3d_marker_is_kept_as_a_label(self):
        item = {"Name": "Shrek the Third", "ProductionYear": 2007, "ProviderIds": {"Tmdb": "810"}}
        self.assertEqual(fixes.movie_target("/m/Shrek 3 3D.mkv", item)[1], "3D")
        self.assertEqual(fixes.movie_target("/m/Shrek 3 3D-TAB 1080p.mkv", item)[1], "3D TAB 1080p")
        self.assertEqual(fixes.movie_target("/m/Shrek 3 3D - [3D MVC].mkv", item)[1], "3D MVC")
        self.assertEqual(fixes.movie_target("/m/Shrek 3 3D 3D-TAB.mkv", item)[1], "3D TAB")
        self.assertEqual(fixes.split_format("Shrek 3 3D-TAB 1080p"), ("Shrek 3", "3D TAB 1080p"))
        self.assertEqual(fixes.split_format("Keeping Tab"), ("Keeping Tab", ""))
        self.assertEqual(fixes.split_format("Artist - Song 3D"), ("Artist - Song", "3D"))
        self.assertEqual(fixes.split_format("Song - 3D - Live"), ("Song - Live", "3D"))
        self.assertEqual(movie_import.guess("x/Shrek 3 3D.mkv"), ("Shrek 3", None, "3D"))
        self.assertEqual(fixes.movie_target("/m/Unknown 3D.mkv", None)[:2], ("Unknown", "3D"))

    def test_respell_a_label_and_undo(self):
        a = self.make("m/A [tmdbid-1] - [SBS].mkv")
        self.make("m/A [tmdbid-1] - [SBS].srt")
        b = self.make("m/B - [SBS].mkv")
        self.make("m/B - [3D SBS].mkv")
        root = os.path.join(self.dir, "m")
        found = tags.find([root])
        self.assertEqual(sorted(found), ["3D SBS", "SBS"])
        changes = tags.plan(found["SBS"], "SBS", tags.clean("[3D SBS]"))
        self.assertEqual([bool(c.problem) for c in changes], [False, True])
        journal, done = fixes.apply(changes[:1])
        self.assertTrue(os.path.isfile(os.path.join(root, "A [tmdbid-1] - [3D SBS].srt")))
        self.assertTrue(os.path.isfile(b))
        fixes.undo(journal)
        self.assertTrue(os.path.isfile(a))

    def test_capitals_only_change_goes_through_a_temporary_name(self):
        old = self.make("m/A - [DVD].mp4")
        new = os.path.join(self.dir, "m", "A - [dvd].mp4")
        journal, done = fixes.apply(tags.plan([old], "DVD", "dvd"))
        self.assertEqual(done, [(old, new)])
        with open(journal) as f:
            self.assertIn('"via"', f.read())
        self.assertEqual(os.listdir(os.path.dirname(new)), ["A - [dvd].mp4"])
        self.assertEqual(fixes.undo(journal), [(new, old)])
        self.assertEqual(os.listdir(os.path.dirname(new)), ["A - [DVD].mp4"])

    def test_capitals_rename_retries_when_the_share_does_nothing(self):
        old = self.make("m/a.mp4")
        new = os.path.join(self.dir, "m", "A.mp4")
        real, calls = os.rename, []

        def stale(src, dst):        # the share: the first second step is silently ignored
            calls.append(dst)
            if calls.count(new) != 1 or dst != new:
                real(src, dst)

        os.rename = stale
        self.addCleanup(setattr, os, "rename", real)
        fixes.rename(old, new, old + ".renaming")
        self.assertEqual(os.listdir(os.path.dirname(new)), ["A.mp4"])

    def test_nothing_playable_is_called_stray(self):
        keep = ["a.wmv", "a.m2ts", "a.vtt", "a.smi", "theme.mp3", ".ignore", "Disc/VIDEO_TS/VTS_01_0.IFO",
                "Disc/VIDEO_TS/VTS_01_1.VOB", "Disc/BDMV/STREAM/00001.m2ts", "Disc/BDMV/index.bdmv"]
        for name in keep:
            self.assertFalse(scan.is_stray(os.path.join(self.dir, *name.split("/"))), name)
        self.assertTrue(scan.is_stray("/x/a.bak"))
        files = [self.make("movies/Disc/VIDEO_TS/VTS_01_1.VOB"), self.make("movies/Disc/VIDEO_TS/VTS_02_1.VOB")]
        found = scan.find_issues(files, [(os.path.join(self.dir, "movies"), "movies")])
        self.assertEqual(found, [])

    def test_episodes_in_a_name(self):
        for name, wanted in (("S01E01", [1]), ("S01E01-E02", [1, 2]), ("S01E01E02E03", [1, 2, 3]),
                             ("S01E05-06 Title", [5, 6]), ("S01E01-24 Hours", [1]), ("S01E02 - 1999", [2]),
                             ("S01E03 Easy Money", [3])):
            self.assertEqual(scan.episodes(f"Show {name}")[1], wanted, name)

    def test_duplicate_episodes_and_empty_folders(self):
        files = [self.make(f"tv/A/Season_01/{n}") for n in
                 ("A S01E01.mp4", "A S01E01 Pilot.mp4", "A S01E02.mp4", "A S01E02 - [dvd].mp4",
                  "A S01E03 Part 1.mp4", "A S01E03 Part 2.mp4", "A S01E04-E05.mp4", "A S01E05.mp4")]
        os.makedirs(os.path.join(self.dir, "tv", "B", "Season_01"))
        os.makedirs(os.path.join(self.dir, "movies", "Kids"))
        folders = [(os.path.join(self.dir, "tv"), "tv"), (os.path.join(self.dir, "movies"), "movies")]
        found = scan.find_issues(files, folders)
        twice = sorted(os.path.basename(p) for c, p, _ in found if c == "duplicate_episode")
        self.assertEqual(twice, ["A S01E01 Pilot.mp4", "A S01E01.mp4", "A S01E04-E05.mp4", "A S01E05.mp4"])
        empty = [p for c, p, _ in found if c == "empty_folder"]
        self.assertEqual(empty, [os.path.join(self.dir, "tv", "B")])
        self.assertEqual(fixes.delete("empty_folder", empty), empty)
        self.assertFalse(os.path.exists(empty[0]))

    def test_import_several_episodes_in_one_file(self):
        show = os.path.join(self.dir, "tv", "Show")
        self.make("tv/Show/Season_01/Show S01E01-E02.mp4")
        self.assertEqual(importer.next_number(show, 1), 3)
        files = [self.make(f"new/{n}.mkv") for n in ("x S01E02", "y S01E03E04 Finale", "title1", "title2")]
        items = importer.plan(files, show, "tv", 1, 5, counts={files[2]: 2})
        self.assertEqual([i.number for i in items], ["S01E02", "S01E03-E04", "S01E05-E06", "S01E07"])
        self.assertEqual([bool(i.problem) for i in items], [True, False, False, False])
        self.assertEqual(os.path.basename(items[1].target), "Show S01E03-E04 Finale.mkv")

    def test_import_keeps_a_companion_already_there(self):
        source = self.make("new/Film.mp4")
        nfo_file, subtitle = self.make("new/Film.nfo"), self.make("new/Film.srt")
        target = os.path.join(self.dir, "movies", "Film", "Film - [3D].mp4")
        old = self.make("movies/Film/Film - [3D].nfo")
        with open(old, "w") as f:
            f.write("old")
        item = importer.Item(source, target=target, extras=[(nfo_file, target[:-4] + ".nfo"),
                                                            (subtitle, target[:-4] + ".srt")])
        errors = []
        fixes.JOURNAL_DIR, saved = os.path.join(self.dir, "journal"), fixes.JOURNAL_DIR
        try:
            done = importer.run([item], True, lambda item, error: errors.append(error))
        finally:
            fixes.JOURNAL_DIR = saved
        self.assertEqual((errors, done), ([""], [(source, target)]))
        self.assertEqual(item.kept, [(nfo_file, old)])
        self.assertTrue(os.path.exists(nfo_file) and os.path.exists(target[:-4] + ".srt"))
        with open(old) as f:
            self.assertEqual(f.read(), "old")

    @unittest.skipUnless(permissions.SUPPORTED, "needs owners and modes")
    def test_permissions(self):
        root = os.path.join(self.dir, "lib")
        good, hidden = self.make("lib/a/good.mp4"), self.make("lib/a/hidden.mp4")
        inside, nfo_file = self.make("lib/closed/inside.mp4"), self.make("lib/a/good.nfo")
        closed, folder = os.path.dirname(inside), os.path.dirname(good)
        for path, mode in ((root, 0o755), (folder, 0o755), (good, 0o644), (hidden, 0o600),
                           (nfo_file, 0o644), (closed, 0o700), (inside, 0o644)):
            os.chmod(path, mode)
        other = permissions.Account("other", 54321, {54321})

        def found(write=False):
            return {p.path: p.text for p in permissions.check([root], other, write) if not p.above}

        self.assertEqual(found(), {hidden: "cannot read", closed: "cannot open, list"})
        self.assertEqual(found(write=True)[nfo_file], "cannot change")
        self.assertIn("cannot write in", found(write=True)[folder])
        self.assertEqual(found(write=True)[root], "cannot write in")
        commands = permissions.suggestions(permissions.check([root], other), [root], other)
        self.assertIn(f"sudo setfacl -R -m u:other:rX {root}", commands)
        if shutil.which("setfacl"):         # an access list opens what the mode does not
            subprocess.run(["setfacl", "-m", "u:54321:r", hidden], check=True)
            subprocess.run(["setfacl", "-m", "u:54321:rx", closed], check=True)
            self.assertEqual(found(), {})
            subprocess.run(["setfacl", "-m", "m::0", hidden], check=True)
            self.assertEqual(found(), {hidden: "cannot read"})
        os.chmod(closed, 0o755)
        owner = permissions.Account("me", os.getuid(), {os.getgid()})
        self.assertEqual([p for p in permissions.check([root], owner, True) if not p.above], [])

    def test_network_mounts(self):
        table = self.make("mounts")
        with open(table, "w") as f:
            f.write("/dev/sda / ext4 rw 0 0\n//server/tv /media/tv cifs rw 0 0\n")
        self.assertEqual(permissions.network_mounts(["/media/tv/x", "/home"], table), ["/media/tv/x"])

    def test_copies_of_a_movie(self):
        def compare(*names):
            paths = [os.path.join("/m", n) for n in names]
            duplicates, versions = scan.compare_copies(paths)
            return (sorted(p[3:] for p in duplicates), sorted(p[3:] for p in versions))

        a, b = "a/Film - [dvd bw].mp4", "a/Film - [dvd color].mp4"
        self.assertEqual(compare(a, b), ([], [a, b]))                   # apart from their folder's name
        self.assertEqual(compare("m/Gig Disc 1.mp4", "m/Gig Disc 2.mp4"), ([], []))
        self.assertEqual(compare("Film/Film - [dvd bw].mp4", "Film/Film - [dvd color].mp4"), ([], []))
        self.assertEqual(compare("a/Film.mp4", "b/Film - [dvd].mp4"), (["a/Film.mp4", "b/Film - [dvd].mp4"], []))
        self.assertEqual(compare("a/Film.mp4", "3D TAB/Film 3D.mkv"), ([], ["3D TAB/Film 3D.mkv", "a/Film.mp4"]))
        self.assertEqual(compare("a/Film - [DVD].mp4", "b/Film - [dvd].mp4")[0],
                         ["a/Film - [DVD].mp4", "b/Film - [dvd].mp4"])

    def test_bring_versions_together(self):
        item = {"Id": "1", "Name": "The Film", "ProductionYear": 2009, "ProviderIds": {"Tmdb": "5"}}
        flat = self.make("movies/general/Film.mp4")
        solid = self.make("movies/3D MVC/The Film 3D.mkv")
        self.make("movies/3D MVC/The Film 3D.nfo")
        saved, fixes.jellyfin_items = fixes.jellyfin_items, lambda types=(): {flat: item, solid: item}
        try:
            changes = fixes.plan("versions", [flat, solid])
        finally:
            fixes.jellyfin_items = saved
        home = os.path.join(self.dir, "movies", "general", "Film (2009) [tmdbid-5]")
        self.assertEqual({c.old: (c.new, c.problem) for c in changes},
                         {flat: (os.path.join(home, "Film (2009) [tmdbid-5].mp4"), ""),
                          solid: (os.path.join(home, "Film (2009) [tmdbid-5] - [3D MVC].mkv"), "")})
        extras = next(c.extras for c in changes if c.old == solid)
        self.assertEqual(os.path.basename(extras[0][1]), "Film (2009) [tmdbid-5] - [3D MVC].nfo")

    def test_media_info_text(self):
        self.assertEqual(mediainfo.size_text(1753310844), "1.75 GB")
        self.assertEqual(mediainfo.size_text(843896837), "844 MB")
        self.assertEqual(mediainfo.length_text(5321.4), "1:28:41")
        self.assertEqual(mediainfo.length_text(0), "?")

    def test_import_titles_and_show_guess(self):
        name = "Psych - S3E1 Ghosts (2008) Online for Free (no ads).mp4"
        self.assertEqual(titles.guess_show([name]), "Psych")
        self.assertEqual(titles.match_show("The Office", ["tv/Office", "tv/Officer"]), "tv/Office")
        self.assertIsNone(titles.match_show("Psych", ["tv/Psych Hunter", "tv/Monk"]))
        self.assertEqual(importer.name_parts(name, "tv"), (3, [1], "Ghosts"))
        for dirty, clean in (("Pilot.720p.WEB-DL.x264-GRP", "Pilot"), ("Free Fall", "Free Fall"),
                             ("The Online Date - Watch Online Free", "The Online Date")):
            self.assertEqual(titles.clean_title(dirty), clean, dirty)
        show = os.path.join(self.dir, "tv", "Psych")
        files = [self.make(f"new/{n}") for n in
                 (name, "Psych - S3E2 Something Else Entirely.mp4", "Psych - S3E9 Extra.mp4")]
        standard = {(3, 1): "Ghosts", (3, 2): "Murder?... Anyone?"}
        items = importer.plan(files, show, "tv", 3, 1, standard=standard)
        self.assertEqual([os.path.basename(i.target) for i in items],
                         ["Psych S03E01 Ghosts.mp4", "Psych S03E02 Murder... Anyone.mp4",
                          "Psych S03E09 Extra.mp4"])
        self.assertEqual([i.note.split(":")[0] for i in items],
                         ["", "file says 'Something Else Entirely'", "no standard title for this number"])

    def test_remove_a_copy_with_its_companions(self):
        video = self.make("movies/general/Film.mp4")
        other = self.make("movies/general/Film - [dvd].mp4")
        extras = [self.make(f"movies/general/{n}") for n in ("Film.nfo", "Film.en.srt", "Film.trickplay/1.jpg")]
        keep = self.make("movies/general/Film - [dvd].nfo")
        root = os.path.join(self.dir, "movies")
        saved, settings.folders = settings.folders, lambda cfg: [(root, "movies")]
        try:
            change, = fixes.plan_copies([video])
            self.assertEqual(sorted(os.path.basename(new) for _, new in change.extras),
                             ["Film.en.srt", "Film.nfo", "Film.trickplay"])
        finally:
            settings.folders = saved
        self.assertEqual(fixes.delete("duplicate", [video]), [video])
        self.assertFalse(any(map(os.path.exists, [video, *extras])))
        self.assertTrue(os.path.exists(other) and os.path.exists(keep))

    def test_write_nfo_files(self):
        root = os.path.join(self.dir, "tv")
        video = self.make("tv/Show/Season_01/Show S01E01.mp4")
        self.make("tv/Show/Season_01/Show S01E02.mp4")
        self.make("tv/Show/Season_01/Show S01E02.nfo")
        show = os.path.join(root, "Show")

        class Fake:
            saved = []
            refuse = False

            def get(self, path):
                if path == "/Users":
                    return [{"Id": "u", "Policy": {"IsAdministrator": True}}]
                return [{"Name": "TV", "Locations": [root], "LibraryOptions": {"MetadataSavers": ["Nfo"]}}]

            def items(self, **query):
                for n, (kind, path) in enumerate((("Series", show), ("Episode", video),
                                                  ("Episode", video.replace("E01", "E02")))):
                    yield {"Id": str(n), "Type": kind, "Name": kind, "Path": path, "LocationType": "FileSystem"}

            def local_path(self, path):
                return path

            def set_fields(self, user, item, fields):
                self.saved.append((item, fields))
                if not self.refuse:
                    name = os.path.join(show, "tvshow.nfo") if item == "0" else video[:-4] + ".nfo"
                    open(name, "w").close()

        jf = Fake()
        rows = nfo.missing(jf, [(root, "tv")], lambda text: None)
        self.assertEqual([(r["kind"], r["problem"]) for r in rows], [("Series", ""), ("Episode", "")])
        jf.refuse = True
        written, failed = nfo.write(jf, rows, lambda text: None, wait=(0,))
        self.assertEqual((written, len(failed)), ([], 2))
        jf.refuse = False
        written, failed = nfo.write(jf, rows, lambda text: None, wait=(0,))
        self.assertEqual((written, failed), (["0", "1"], []))
        self.assertEqual({str(f) for _, f in jf.saved}, {"{}"})
        self.assertEqual(nfo.missing(jf, [(root, "tv")], lambda text: None), [])
        self.assertEqual(nfo.saving_on(video, [{"Name": "TV", "Locations": [root],
                                                "LibraryOptions": {"MetadataSavers": []}}]), ("TV", False))

    def test_scan_without_jellyfin(self):
        files = [self.make("movies/Onemp4"), self.make("movies/Two.mp4"),
                 self.make("tv/Show/Season_01/Show S02E01.mp4")]
        folders = [(os.path.join(self.dir, "movies"), "movies"), (os.path.join(self.dir, "tv"), "tv")]
        codes = sorted(code for code, _, _ in scan.find_issues(files, folders) if code != "broken")
        self.assertEqual(codes, ["loose_movie", "loose_movie", "no_dot", "season_folder"])


if __name__ == "__main__":
    unittest.main()
