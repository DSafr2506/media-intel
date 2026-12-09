"""Read an existing local database; never import the app or start its jobs."""

import argparse
from .database import Database


def main():
    parser = argparse.ArgumentParser(
        description="Create and verify a local SQLite backup (no overwrite)"
    )
    parser.add_argument("--source", required=True)
    parser.add_argument("--destination", required=True)
    args = parser.parse_args()
    database = Database(args.source, initialize=False)
    database.backup(args.destination)
    print("Backup created; integrity and schema verified.")


if __name__ == "__main__":
    main()
