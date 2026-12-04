import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from forge_workbench.core import task_recommendations  # noqa: E402


CATALOG = [
    {'id': 'crawler', 'url': 'https://example.test/a', 'title': 'Playwright crawler'},
    {'id': 'visual', 'url': 'https://example.test/b', 'title': 'Playwright visual assertions',
     'description': 'Compare screenshots across browsers.'},
    {'id': 'workshop', 'url': 'https://example.test/c', 'title': 'Playwright workshop'},
    {'id': 'snapshots', 'url': 'https://example.test/d', 'title': 'Playwright DOM snapshots'},
    {'id': 'fts', 'url': 'https://example.test/e', 'title': 'Search notes',
     'description': 'SQLite FTS5 query examples.'},
    {'id': 'database', 'url': 'https://example.test/f', 'title': 'SQLite database setup'},
    {'id': 'python', 'url': 'https://example.test/g', 'title': 'Python style guide'},
]

SCENARIOS = [
    ('Build Playwright interface tests', {'visual'}, 'visual', 'Playwright screenshots'),
    ('Compare Playwright screenshots', {'visual'}, 'crawler', 'SQLite schema backup'),
    ('Comparar capturas de tela', {'visual'}, 'visual', 'Playwright screenshots'),
    ('Buscar SQLite FTS5', {'fts'}, 'database', 'Playwright em Chromium'),
    ('Empacotar aplicação Python com PyInstaller', set(), 'python', 'Python style guide'),
]


def measure_rankings(use_feedback):
    hits, first_relevant, unrelated_promotions, empty_controls = [], [], 0, 0
    for goal, relevant, identifier, prior_goal in SCENARIOS:
        feedback = [{'id': identifier, 'selection': 'selected', 'usefulness': 'useful', 'goal': prior_goal}]
        rows = task_recommendations(CATALOG, goal, feedback=feedback if use_feedback else ())
        if relevant:
            ranks = [rank for rank, item in enumerate(rows, 1) if item['id'] in relevant]
            hits.append(len(ranks) / 5)
            first_relevant.append(1 / ranks[0] if ranks else 0)
        else:
            empty_controls += not rows
        unrelated_promotions += sum(item['id'] not in relevant and 'feedback' in item for item in rows)
    return (round(sum(hits) / len(hits), 3), round(sum(first_relevant) / len(first_relevant), 3),
            unrelated_promotions, empty_controls)


class TaskRankingBenchmarkTests(unittest.TestCase):
    def test_labeled_ranking_baseline(self):
        with patch('forge_workbench.core._TASK_TOKENS', re.compile(r'[^\W_]+(?:\+\+|#)?')):
            exact, exact_feedback = measure_rankings(False), measure_rankings(True)
        baseline, personalized = measure_rankings(False), measure_rankings(True)
        print(f'\nTask ranking (precision@5, mean reciprocal rank, unrelated boosts, correct empty controls)'
              f'\nExact terms: {exact}\nExact terms with feedback: {exact_feedback}'
              f'\nScreenshot equivalence: {baseline}\nScreenshot equivalence with feedback: {personalized}')
        self.assertEqual(exact, (0.15, 0.458, 0, 1))
        self.assertEqual(exact_feedback, (0.15, 0.625, 0, 1))
        self.assertEqual(baseline, (0.2, 0.708, 0, 1))
        self.assertEqual(personalized, (0.2, 0.875, 0, 1))

    def test_cross_language_match_reports_the_catalog_term(self):
        result = task_recommendations(CATALOG, 'Comparar capturas de tela')
        self.assertEqual([row['id'] for row in result], ['visual'])
        self.assertEqual(result[0]['matches'], {'description': ['screenshots']})
        self.assertNotIn('snapshots', result[0]['why'])
