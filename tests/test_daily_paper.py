import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from threading import Event
from time import sleep
from urllib.parse import parse_qs, urlparse
from unittest.mock import patch

import daily_paper
import feed_sources
import feedback_store
import paper_ui
import sports_desk
from sports_desk import SPORTS_DESK_VERSION
import weather


class FakeResponse:
    def __init__(self, data, status_code=200):
        self.data = data
        self.status_code = status_code

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


class IssueWeekTests(unittest.TestCase):
    def test_issue_week_runs_monday_through_sunday(self):
        self.assertEqual(
            daily_paper.issue_week("2026-12-08"),
            (date(2026, 12, 7), date(2026, 12, 13)),
        )

    def test_score_window_includes_issue_day_and_prior_six_days(self):
        self.assertEqual(
            daily_paper.score_window("2026-12-08"),
            (date(2026, 12, 2), date(2026, 12, 8)),
        )


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.feedback_path = Path(self.temp_dir.name) / "feedback.json"
        self.path_patch = patch.object(
            feedback_store, "FEEDBACK_PATH", self.feedback_path
        )
        self.path_patch.start()
        self.addCleanup(self.path_patch.stop)
        self.addCleanup(self.temp_dir.cleanup)

    def test_vote_can_be_changed_and_reorders_similar_topics(self):
        daily_paper.record_feedback(
            "2026-12-08", "science-1", "science", "up",
            "Solar panels improve battery storage", "New solar research advances."
        )
        clusters = [
            [{"title": "Deep sea fish discover new habitat", "summary": "Ocean study."}],
            [{"title": "Solar battery technology advances", "summary": "A new research study."}],
        ]
        daily_paper.rank_clusters_by_feedback(clusters, "science")
        self.assertIn("Solar", clusters[0][0]["title"])

        daily_paper.record_feedback(
            "2026-12-08", "science-1", "science", "down",
            "Solar panels improve battery storage", "New solar research advances."
        )
        saved = daily_paper.load_feedback()
        self.assertEqual(saved["votes"]["2026-12-08:science-1"]["rating"], "down")
        self.assertEqual(saved["weights"]["science"]["solar"], -1)


class DataSourceTests(unittest.TestCase):
    def test_album_lookup_limits_results_to_top_five(self):
        releases = [
            {
                "id": str(rank),
                "title": f"Album {rank}",
                "score": str(rank),
                "first-release-date": "2026-12-09",
                "artist-credit": [{"name": f"Artist {rank}"}],
            }
            for rank in range(1, 7)
        ]
        with patch.object(
            daily_paper.requests,
            "get",
            return_value=FakeResponse({"release-groups": releases}),
        ) as get:
            albums = daily_paper.fetch_weekly_albums("2026-12-08")

        self.assertEqual(len(albums), 5)
        self.assertEqual(albums[0]["title"], "Album 6")
        self.assertIn(
            "2026-12-07 TO 2026-12-13",
            get.call_args.kwargs["params"]["query"],
        )

    def test_album_lookup_reports_service_failure(self):
        with patch.object(
            daily_paper.requests,
            "get",
            side_effect=daily_paper.requests.ConnectionError("offline"),
        ):
            self.assertIsNone(daily_paper.fetch_weekly_albums("2026-12-08"))

    def test_article_fallback_is_short_and_has_subheadings(self):
        cluster = [
            {
                "title": f"Report {index}",
                "summary": "A source summary.",
                "link": f"https://example.test/{index}",
                "source": f"Outlet {index}",
                "bias": "C",
                "domain": "example.test",
                "published": "Today",
            }
            for index in range(5)
        ]
        with patch.object(
            daily_paper, "scrape_full_text", return_value="A detailed report. " * 80
        ):
            story, _ = daily_paper.synthesize_cluster(
                cluster, "Science", False, None, 0
            )

        self.assertEqual(len(story["paragraphs"]), 3)
        self.assertEqual(len(story["body_sections"]), 3)
        self.assertEqual(story["body_sections"][0]["heading"], "Key report")
        self.assertLessEqual(len(story["paragraphs"][0]), 600)

    def test_album_lookup_skips_partial_dates_and_pages_for_exact_week_releases(self):
        partial_and_invalid = [
            {
                "id": "partial",
                "title": "Year Only",
                "first-release-date": "2026",
                "artist-credit": [{"name": "Artist"}],
            },
            {
                "id": "out-of-week",
                "title": "Wrong Week",
                "first-release-date": "2026-12-14",
                "artist-credit": [{"name": "Artist"}],
            },
            {
                "id": "bootleg",
                "title": "Bootleg Album",
                "first-release-date": "2026-12-09",
                "artist-credit": [{"name": "Artist"}],
                "releases": [{"status": "Bootleg"}],
            },
        ]
        exact_releases = [
            {
                "id": f"valid-{rank}",
                "title": f"Valid Album {rank}",
                "first-release-date": "2026-12-09",
                "artist-credit": [{"name": f"Artist {rank}"}],
            }
            for rank in range(5)
        ]
        responses = [
            FakeResponse({"count": 101, "release-groups": partial_and_invalid}),
            FakeResponse({"count": 101, "release-groups": exact_releases}),
        ]
        with patch.object(daily_paper.requests, "get", side_effect=responses) as get, patch.object(
            daily_paper.time, "sleep"
        ):
            albums = daily_paper.fetch_weekly_albums("2026-12-08")

        self.assertEqual(len(albums), 5)
        self.assertEqual(albums[0]["title"], "Valid Album 0")
        self.assertEqual(get.call_args_list[1].kwargs["params"]["offset"], 100)

    def test_politics_has_multiple_sources_per_affiliation_and_pop_culture_exists(self):
        national = next(section for section in daily_paper.SECTIONS if section["id"] == "national")
        pop_culture = next(
            section for section in daily_paper.SECTIONS if section["id"] == "pop-culture"
        )
        affiliations = {
            label: sum(1 for _, bias, _ in national["feeds"] if bias == label)
            for label in ("L", "C", "R")
        }

        self.assertTrue(all(count >= 3 for count in affiliations.values()))
        self.assertTrue(any("IGN" in source or "GameSpot" in source for source, _, _ in pop_culture["feeds"]))
        self.assertTrue(any("Film" in source or "Movies" in source for source, _, _ in pop_culture["feeds"]))


class WeatherTests(unittest.TestCase):
    def test_forecast_uses_issue_date_and_highland_coordinates(self):
        response_data = {
            "daily": {
                "time": ["2026-12-09"],
                "weather_code": [2],
                "temperature_2m_max": [74],
                "temperature_2m_min": [48],
                "precipitation_probability_max": [10],
            }
        }
        with patch.object(
            weather.requests, "get", return_value=FakeResponse(response_data)
        ) as get:
            forecast = weather.fetch_daily_forecast("2026-12-09")

        self.assertEqual(forecast["condition"], "Partly cloudy")
        self.assertEqual(forecast["high_f"], 74)
        self.assertEqual(get.call_args.kwargs["params"]["timezone"], "America/Los_Angeles")
        self.assertEqual(get.call_args.kwargs["params"]["latitude"], weather.LOCATION_LATITUDE)


class ScoreDataTests(unittest.TestCase):
    def test_scorecard_uses_team_logos_and_league_filter(self):
        event = {
            "date": "2026-12-06T19:00Z",
            "competitions": [
                {
                    "competitors": [
                        {
                            "homeAway": "away",
                            "team": {
                                "displayName": "Visitor",
                                "shortDisplayName": "VIS",
                                "logos": [{"href": "https://example.test/visitor.png"}],
                            },
                            "score": {"displayValue": "99"},
                        },
                        {
                            "homeAway": "home",
                            "team": {
                                "displayName": "Knicks",
                                "shortDisplayName": "NYK",
                                "logos": [{"href": "https://example.test/knicks.png"}],
                            },
                            "score": {"displayValue": "101", "winner": True},
                        },
                    ]
                }
            ],
        }
        scorecard = daily_paper.scorecard_from_event(event, "NBA", "nba", "Knicks")

        self.assertTrue(scorecard["card_available"])
        self.assertEqual(scorecard["teams"][1]["logo"], "https://example.test/knicks.png")
        self.assertEqual(scorecard["teams"][1]["score"], "101")
        self.assertEqual(scorecard["sport_filter"], "nba")

    def test_recent_scores_format_espn_scores_and_thesportsdb_rugby(self):
        def competition(away, away_score, home, home_score):
            return {
                "status": {"type": {"completed": True}},
                "competitors": [
                    {
                        "homeAway": "away",
                        "team": {"displayName": away, "abbreviation": "AWY"},
                        "score": {"displayValue": str(away_score)},
                    },
                    {
                        "homeAway": "home",
                        "team": {"displayName": home, "abbreviation": "HME"},
                        "score": {"displayValue": str(home_score)},
                    },
                ],
            }

        def mock_get(url, **kwargs):
            if "thesportsdb.com" in url and "eventsday.php" in url:
                if kwargs.get("params", {}).get("d") == "2026-12-07":
                    return FakeResponse(
                        {
                            "events": [
                                {
                                    "idEvent": "9001",
                                    "idLeague": "4986",
                                    "strLeague": "The Rugby Championship",
                                    "strHomeTeam": "New Zealand",
                                    "strAwayTeam": "South Africa",
                                    "idHomeTeam": "135001",
                                    "idAwayTeam": "135002",
                                    "strHomeTeamBadge": "https://example.test/nz.png",
                                    "strAwayTeamBadge": "",
                                    "intHomeScore": "24",
                                    "intAwayScore": "19",
                                    "strStatus": "FT",
                                    "dateEvent": "2026-12-07",
                                }
                            ]
                        }
                    )
                return FakeResponse({"events": None})
            if "thesportsdb.com" in url and "eventspastleague.php" in url:
                return FakeResponse(
                    {
                        "events": [
                            {
                                "idEvent": "9002",
                                "idLeague": "4551",
                                "strLeague": "Super Rugby",
                                "strHomeTeam": "Crusaders Super Rugby",
                                "strAwayTeam": "Blues Super Rugby",
                                "strHomeTeamBadge": "https://example.test/crusaders.png",
                                "strAwayTeamBadge": "https://example.test/blues.png",
                                "intHomeScore": "31",
                                "intAwayScore": "28",
                                "strStatus": "FT",
                                "dateEvent": "2026-12-06",
                            }
                        ]
                    }
                )
            if "thesportsdb.com" in url and "lookupteam.php" in url:
                return FakeResponse(
                    {"teams": [{"strBadge": "https://example.test/sa.png"}]}
                )
            if "/teams/ny/schedule" in url:
                events = [
                    {
                        "date": "2026-12-06T19:00Z",
                        "competitions": [competition("Wizards", 99, "New York Knicks", 101)],
                    },
                    {
                        "date": "2026-12-01T19:00Z",
                        "competitions": [competition("Wizards", 99, "New York Knicks", 101)],
                    },
                ]
            elif "/teams/382/schedule" in url:
                events = [
                    {
                        "date": "2026-12-06T15:00Z",
                        "competitions": [competition("Arsenal", 1, "Manchester City", 2)],
                    }
                ]
            elif "/teams/132/schedule" in url:
                events = [
                    {
                        "date": "2026-12-06T14:30Z",
                        "competitions": [competition("Dortmund", 0, "Bayern Munich", 3)],
                    }
                ]
            else:
                events = []
            return FakeResponse({"events": events})

        with patch.object(sports_desk.requests, "get", side_effect=mock_get), patch.object(
            sports_desk.time, "sleep"
        ):
            scores = daily_paper.fetch_recent_scores("2026-12-08", [])

        knicks_score = next(score for score in scores if score["label"] == "Knicks")
        city_score = next(score for score in scores if score["label"] == "Man City")
        bayern_score = next(score for score in scores if score["label"] == "Bayern Munich")
        rugby_intl = next(score for score in scores if score["label"] == "All Blacks")
        super_rugby = next(score for score in scores if score["label"] == "Super Rugby Pacific")

        self.assertIn("New York Knicks 101", knicks_score["matchup"])
        self.assertFalse(knicks_score["card_available"])
        self.assertEqual(city_score["sport_filter"], "premier-league")
        self.assertEqual(bayern_score["sport_filter"], "bundesliga")
        self.assertTrue(rugby_intl["card_available"])
        self.assertEqual(rugby_intl["teams"][0]["logo"], "https://example.test/sa.png")
        self.assertEqual(rugby_intl["teams"][1]["logo"], "https://example.test/nz.png")
        self.assertTrue(rugby_intl["teams"][1]["winner"])
        self.assertEqual(super_rugby["teams"][1]["short_name"], "Crusaders")
        self.assertEqual(
            len([score for score in scores if score["label"] == "Knicks"]), 1
        )


class SportsDeskTests(unittest.TestCase):
    def test_digest_prioritizes_injuries_and_excludes_score_report_feeds(self):
        items = [
            {
                "group": "NBA & Knicks",
                "title": "Knicks beat the Celtics 114-110",
                "link": "https://example.test/knicks-score",
                "source": "Sports News",
                "summary": "A game recap.",
            },
            {
                "group": "NBA & Knicks",
                "title": "Knicks extend head coach through 2029",
                "link": "https://example.test/coach",
                "source": "Sports News",
                "summary": "The team confirmed a contract extension.",
            },
            {
                "group": "All Blacks Match Results",
                "title": "All Blacks beat England 24-19",
                "link": "https://example.test/score",
                "source": "Sports Results",
                "summary": "All Blacks won.",
            },
            {
                "group": "Injury Watch: Knicks",
                "team": "New York Knicks",
                "title": "Knicks injury report: player listed questionable",
                "link": "https://example.test/injury",
                "source": "Sports Desk",
                "summary": "The team listed a player as questionable.",
                "published_date": "2026-12-07",
                "image": None,
            },
        ]

        with patch.object(sports_desk, "scrape_article_text", return_value=""):
            digest, _ = sports_desk.synthesize_sports_digest(
                items, None, 0, "test-model", 0
            )

        self.assertEqual(len(digest["citations"]), 2)
        self.assertIn(
            "Knicks injury report: player listed questionable",
            [citation["title"] for citation in digest["citations"]],
        )
        self.assertIn("questionable", digest["paragraphs"][0])
        self.assertLessEqual(len(digest["body_sections"]), 3)

    def test_digest_requests_short_headed_articles_and_keeps_injury_news_in_story(self):
        source_url = "https://example.test/knicks-injury"

        class FakeModels:
            def generate_content(self, **kwargs):
                self.prompt = kwargs["contents"]
                return type(
                    "Response",
                    (),
                    {
                        "text": json.dumps(
                            {
                                "headline": "Across the leagues",
                                "deck": "Team developments from the issue week.",
                                "body_sections": [
                                    {
                                        "heading": "Player availability",
                                        "paragraph": "The outlet reported a player is questionable.",
                                    },
                                ],
                            }
                        )
                    },
                )()

        fake_models = FakeModels()
        client = type("FakeClient", (), {"models": fake_models})()
        item = {
            "group": "Injury Watch: Knicks",
            "team": "New York Knicks",
            "title": "Knicks list Example Player as questionable",
            "summary": "The team listed the player as questionable.",
            "link": source_url,
            "source": "Sports News",
            "published_date": "2026-12-08",
            "image": None,
        }
        with patch.object(sports_desk, "scrape_article_text", return_value="Full report details."):
            digest, _ = sports_desk.synthesize_sports_digest(
                [item], client, 0, "test-model", 0
            )

        self.assertIn("NAMED PLAYERS & SPECIFICS", fake_models.prompt)
        self.assertIn("Full report details.", fake_models.prompt)
        self.assertEqual(len(digest["paragraphs"]), 1)
        self.assertEqual(digest["body_sections"][0]["heading"], "Player availability")
        self.assertNotIn("injury_reports", digest)

    def test_injury_feeds_only_add_current_injury_news_as_story_sources(self):
        def fake_fetch(source, bias, url, *, group=None, use_entry_source=False):
            if group != "Injury Watch: Knicks":
                return []
            return [
                {
                    "title": "Knicks injury report lists a player as questionable",
                    "summary": "The player is questionable for the next game.",
                    "link": "https://example.test/current-injury",
                    "source": "Sports Desk",
                    "published_date": "2026-12-07",
                    "group": group,
                },
                {
                    "title": "Knicks post a big win",
                    "summary": "They won the game.",
                    "link": "https://example.test/no-injury",
                    "source": "Sports Desk",
                    "published_date": "2026-12-07",
                    "group": group,
                },
                {
                    "title": "Old injury update",
                    "summary": "A player had surgery.",
                    "link": "https://example.test/old-injury",
                    "source": "Sports Desk",
                    "published_date": "2026-11-30",
                    "group": group,
                },
            ]

        with patch.object(sports_desk, "fetch_feed_entries", side_effect=fake_fetch):
            items = sports_desk._fetch_sports_items("2026-12-08")

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["link"], "https://example.test/current-injury")


class SportsTemplateTests(unittest.TestCase):
    def test_scoreboard_renders_team_cards_and_text_fallback(self):
        edition = {
            "date": "2026-12-08",
            "display_date": "Tuesday, December 08, 2026",
            "location": "Highland, California",
            "model_used": "Test",
            "generated_at": "2026-12-08T10:00:00",
            "weather": {
                "location": "Highland, California",
                "condition": "Clear",
                "high_f": 74,
                "low_f": 48,
                "precipitation_probability": 0,
            },
            "weather_date": "2026-12-08",
            "sections": [
                {
                    "id": "sports",
                    "sports_desk_version": SPORTS_DESK_VERSION,
                    "title": "Sports",
                    "kicker": "Your teams",
                    "show_bias": False,
                    "stories": [
                        {
                            "id": "sports-1",
                            "headline": "A notable team update",
                            "deck": "Reported changes from the issue week.",
                            "paragraphs": ["A cited team update."],
                            "body_sections": [
                                {
                                    "heading": "Team update",
                                    "paragraph": "A concise sourced team update.",
                                }
                            ],
                            "left_framing": "",
                            "right_framing": "",
                            "image": None,
                            "bias_stats": {"total_sources": 1},
                            "citations": [
                                {
                                    "num": 1,
                                    "source": "Sports Desk",
                                    "bias_label": "Sports Desk",
                                    "title": "Original report",
                                    "url": "https://example.test/report",
                                    "domain": "example.test",
                                    "published": "2026-12-07",
                                    "full_text_scraped": False,
                                }
                            ],
                        }
                    ],
                    "score_window": {"start": "2026-12-02", "end": "2026-12-08"},
                    "scores": [
                        {
                            "label": "Knicks",
                            "league": "NBA",
                            "sport_filter": "nba",
                            "date": "2026-12-06",
                            "status": "Final",
                            "matchup": "Wizards 99 vs. Knicks 101",
                            "card_available": True,
                            "teams": [
                                {
                                    "name": "Wizards",
                                    "short_name": "WAS",
                                    "score": "99",
                                    "logo": "https://example.test/was.png",
                                    "winner": False,
                                },
                                {
                                    "name": "Knicks",
                                    "short_name": "NYK",
                                    "score": "101",
                                    "logo": "https://example.test/nyk.png",
                                    "winner": True,
                                },
                            ],
                        },
                        {
                            "label": "Lookouts",
                            "league": "MiLB",
                            "sport_filter": "milb",
                            "date": "Today",
                            "matchup": "Lookouts beat the Barons 5-2",
                            "card_available": False,
                            "url": "https://example.test/lookouts",
                            "source": "Local Sports",
                        },
                    ],
                }
            ],
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            edition_dir = Path(temp_dir)
            (edition_dir / "edition_2026-12-08.json").write_text(
                json.dumps(edition), encoding="utf-8"
            )
            with patch.object(paper_ui, "EDITIONS_DIR", edition_dir):
                client = paper_ui.app.test_client()
                response = client.get("/?date=2026-12-08")
                article_response = client.get(
                    "/?date=2026-12-08&article=sports-1"
                )
                script_response = client.get("/static/sports-scoreboard.js")
                script_response.close()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(article_response.status_code, 200)
        self.assertEqual(script_response.status_code, 200)
        self.assertIn(b"sports-scoreboard.js", response.data)
        self.assertIn(b".score-team-logo", response.data)
        self.assertIn(b"width: 24px", response.data)
        self.assertIn(b'id="sports-filter"', response.data)
        self.assertIn(b'https://example.test/nyk.png', response.data)
        self.assertIn(b"Lookouts beat the Barons 5-2", response.data)
        self.assertIn(b'value="serie-a">Serie A', response.data)
        self.assertIn(b'value="bundesliga">Bundesliga', response.data)
        self.assertIn(b"article-preview", response.data)
        self.assertIn(b".article-preview.is-truncated", response.data)
        self.assertNotIn(b"Injury &amp; Availability Report", response.data)
        self.assertNotIn(b"injury-grid", response.data)
        self.assertIn(b"<h3>Team update</h3>", article_response.data)
        self.assertIn("High 74°F".encode("utf-8"), response.data)
        self.assertIn(b'href="https://example.test/report"', article_response.data)

    def test_legacy_article_shows_three_paragraphs_with_headings(self):
        edition = {
            "date": "2026-12-08",
            "display_date": "Tuesday, December 08, 2026",
            "location": "Highland, California",
            "model_used": "Test",
            "generated_at": "2026-12-08T10:00:00",
            "sections": [
                {
                    "id": "science",
                    "title": "Science",
                    "kicker": "Research",
                    "show_bias": False,
                    "stories": [
                        {
                            "id": "science-1",
                            "headline": "A science report",
                            "deck": "A short deck.",
                            "paragraphs": ["First paragraph.", "Second paragraph.", "Third paragraph.", "Fourth paragraph."],
                            "bias_stats": {"total_sources": 0},
                            "citations": [],
                        }
                    ],
                }
            ],
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            edition_dir = Path(temp_dir)
            (edition_dir / "edition_2026-12-08.json").write_text(
                json.dumps(edition), encoding="utf-8"
            )
            with patch.object(paper_ui, "EDITIONS_DIR", edition_dir):
                response = paper_ui.app.test_client().get(
                    "/?date=2026-12-08&article=science-1"
                )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"<h3>Key development</h3>", response.data)
        self.assertIn(b"Third paragraph.", response.data)
        self.assertNotIn(b"Fourth paragraph.", response.data)

    def test_existing_issue_scores_are_upgraded_once(self):
        edition = {"sections": [{"id": "sports", "scores": [{"label": "old"}]}]}

        with tempfile.TemporaryDirectory() as temp_dir:
            edition_dir = Path(temp_dir)
            edition_file = edition_dir / "edition_2026-12-08.json"
            edition_file.write_text(json.dumps(edition), encoding="utf-8")

            def upgrade(loaded_edition, target_date):
                start, end = daily_paper.score_window(target_date)
                section = loaded_edition["sections"][0]
                section["scores"] = [{"label": "upgraded"}]
                section["score_window"] = {
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                }
                section["sports_desk_version"] = SPORTS_DESK_VERSION
                loaded_edition["weather_date"] = target_date

            with patch.object(paper_ui, "EDITIONS_DIR", edition_dir), patch.object(
                paper_ui, "refresh_edition_scores", side_effect=upgrade
            ) as refresh:
                first_load = paper_ui.load_edition("2026-12-08")
                second_load = paper_ui.load_edition("2026-12-08")

            self.assertEqual(refresh.call_count, 1)
            self.assertEqual(first_load[0]["sections"][0]["scores"][0]["label"], "upgraded")
            self.assertEqual(second_load[0]["sections"][0]["scores"][0]["label"], "upgraded")

    def test_typesetting_progress_is_reported_by_edition_builder(self):
        section = {
            "id": "science",
            "title": "Science",
            "kicker": "Research",
            "show_bias": False,
            "feeds": [],
        }
        progress = []
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            daily_paper, "EDITIONS_DIR", Path(temp_dir)
        ), patch.object(daily_paper, "SECTIONS", [section]), patch.object(
            daily_paper, "fetch_daily_forecast", return_value=None
        ), patch.dict("os.environ", {"GEMINI_API_KEY": ""}):
            output = daily_paper.build_edition(
                "2026-12-08",
                progress_callback=lambda percentage, status, message: progress.append(
                    (percentage, status, message)
                ),
            )
            self.assertTrue(output.exists())

        self.assertEqual(progress[0][0], 0)
        self.assertTrue(any(status == "Finished Science" for _, status, _ in progress))
        self.assertEqual(progress[-1][0], 100)

    def test_typeset_route_runs_in_background_and_exposes_status(self):
        started = Event()
        release_worker = Event()
        original_jobs = paper_ui._JOBS.copy()
        original_active_job_id = paper_ui._ACTIVE_JOB_ID
        paper_ui._JOBS.clear()
        paper_ui._ACTIVE_JOB_ID = None

        def delayed_build(target_date, progress_callback):
            progress_callback(35, "Loading sources", "Loaded a source batch.")
            started.set()
            release_worker.wait(2)
            return Path("edition.json")

        try:
            with tempfile.TemporaryDirectory() as temp_dir, patch.object(
                paper_ui, "EDITIONS_DIR", Path(temp_dir)
            ), patch.object(paper_ui, "build_edition", side_effect=delayed_build):
                client = paper_ui.app.test_client()
                response = client.post("/refresh")
                self.assertEqual(response.status_code, 302)
                self.assertTrue(started.wait(1))

                job_id = parse_qs(urlparse(response.location).query)["job_id"][0]
                status_response = client.get(f"/refresh/status/{job_id}")
                status = status_response.get_json()
                self.assertEqual(status_response.status_code, 200)
                self.assertEqual(status["percentage"], 35)
                self.assertIn("Loaded a source batch.", status["messages"])

                page = client.get(response.location)
                self.assertEqual(page.status_code, 200)
                self.assertIn(b"typeset-progress", page.data)
                self.assertIn(b"typeset-debug", page.data)
                self.assertIn(b"typeset-timer", page.data)

                duplicate = client.post("/refresh")
                self.assertEqual(
                    parse_qs(urlparse(duplicate.location).query)["job_id"][0],
                    job_id,
                )
                self.assertEqual(
                    client.get("/refresh/status/unknown-job").status_code, 404
                )
                release_worker.set()
                for _ in range(100):
                    status = client.get(f"/refresh/status/{job_id}").get_json()
                    if status["complete"]:
                        break
                    sleep(0.01)
                self.assertTrue(status["complete"])
                self.assertEqual(status["percentage"], 100)
                self.assertIsNotNone(status["elapsed_seconds"])
                self.assertTrue(status["elapsed_display"])
                self.assertTrue(
                    any(m.startswith("Generation time:") for m in status["messages"])
                )
        finally:
            release_worker.set()
            paper_ui._JOBS.clear()
            paper_ui._JOBS.update(original_jobs)
            paper_ui._ACTIVE_JOB_ID = original_active_job_id

    def test_homepage_does_not_synchronously_build_the_first_edition(self):
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            paper_ui, "EDITIONS_DIR", Path(temp_dir)
        ), patch.object(paper_ui, "build_edition") as build:
            response = paper_ui.app.test_client().get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Waiting for first edition", response.data)
        build.assert_not_called()


class LocalNewsAndPopCultureTests(unittest.TestCase):
    def test_google_news_logo_is_rejected_and_google_news_url_decodes(self):
        google_logo = (
            "https://lh3.googleusercontent.com/"
            "J6_coFbogxhRI9iM864NL_liGXvsQp2AupsKei7z0cNNfDvGUmWUy20nuUhkREQyrpY4bEeIBuc=s0-w300"
        )
        self.assertFalse(daily_paper._is_usable_highres_image(google_logo))
        self.assertIsNone(
            daily_paper._extract_og_image(
                '<meta property="og:image" content="https://example.test/photo.jpg" />',
                "https://news.google.com/rss/articles/ABC",
            )
        )

        article_html = '<c-wiz><div data-n-a-sg="SIG123" data-n-a-ts="1700000000"></div></c-wiz>'
        rpc_body = ')]}\'\n\n[["wrb.fr","Fbv4je","[\\"garturlres\\",\\"https://localnews.example/story\\"]"]]'
        page_resp = type("Resp", (), {
            "url": "https://news.google.com/articles/ABC",
            "text": article_html,
            "raise_for_status": lambda self: None,
        })()
        rpc_resp = type("Resp", (), {
            "text": rpc_body,
            "raise_for_status": lambda self: None,
        })()

        with patch.object(feed_sources.requests, "get", return_value=page_resp), patch.object(
            feed_sources.requests, "post", return_value=rpc_resp
        ):
            resolved = feed_sources.resolve_google_news_url(
                "https://news.google.com/rss/articles/ABC?oc=5"
            )

        self.assertEqual(resolved, "https://localnews.example/story")

    def test_pop_culture_guarantees_one_video_game_article(self):
        clusters = [
            [{"source": "Variety Film", "title": "Box office hit 1", "summary": "Film news"}],
            [{"source": "Deadline Movies", "title": "Festival premiere 2", "summary": "Cinema"}],
            [{"source": "IndieWire", "title": "Director interview 3", "summary": "Movie"}],
            [{"source": "IGN News", "title": "New RPG gameplay trailer on PS5", "summary": "Video game release"}],
            [{"source": "Polygon", "title": "Nintendo Switch 2 update", "summary": "Console gaming"}],
        ]
        selected = daily_paper._select_pop_culture_clusters(clusters, limit=3)
        self.assertEqual(len(selected), 3)
        game_count = sum(1 for c in selected if daily_paper._is_video_game_cluster(c))
        self.assertEqual(game_count, 1)
        self.assertEqual(selected[2][0]["source"], "IGN News")


if __name__ == "__main__":
    unittest.main()
