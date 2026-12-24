"""Runs every test in tests/test_modules.

The tests create the bot's tables and drop them again afterwards, so they must never run against a real database.
Settings come from `.env.test` in the repository root (see `.env.test.example`), or from the environment, as in CI.
They are loaded before anything imports `database.database`, which loads `.env` without overriding what's already
set, so the test values win. The run refuses to start unless DB_NAME contains "test".
"""
import os
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, ROOT)

from data.env.loader import load_environment  # noqa: E402

load_environment(os.path.join(ROOT, '.env.test'), override=True)
os.environ['TESTING'] = '1'

if 'test' not in os.getenv('DB_NAME', '').lower() :
	print("Refusing to run: DB_NAME must name a test database (it must contain 'test'). "
	      "Copy .env.test.example to .env.test and point it at a throwaway database.")
	sys.exit(2)

loader = unittest.TestLoader()
start_dir = os.path.join(os.path.dirname(__file__), 'test_modules')
suite = loader.discover(start_dir)
runner = unittest.TextTestRunner()
result = runner.run(suite)
# Exit with a non-zero status code if tests failed
sys.exit(not result.wasSuccessful())
