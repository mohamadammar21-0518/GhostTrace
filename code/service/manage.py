"""Explicit schema initialization; run from code: python -m service.manage init-db."""
import argparse
import os

from .database import database, initialize


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["init-db"])
    parser.parse_args()
    initialize(database(os.environ["GHOSTTRACE_DATABASE_URL"]))
    print("GhostTrace contract schema initialized (version 1).")


if __name__ == "__main__":
    main()
