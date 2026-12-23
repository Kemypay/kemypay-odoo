import subprocess
import sys
import unittest

from tests._load import ROOT


class ExampleTest(unittest.TestCase):

    def test_example_runs_end_to_end(self):
        result = subprocess.run([sys.executable, str(ROOT / 'examples' / 'simulate_payment.py')],
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('transaction done', result.stdout)
        self.assertIn("amount sent: '49.00'", result.stdout)
