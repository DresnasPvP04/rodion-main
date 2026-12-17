"""Write the synthetic documents to a folder, for manual tests and demonstrations.

python -m app.cli.make_fixtures ../samples
"""

import argparse
from pathlib import Path

from app.fixtures import all_fixtures


def main() -> None:
    parser = argparse.ArgumentParser(description="Write synthetic test documents.")
    parser.add_argument("folder", type=Path)
    folder: Path = parser.parse_args().folder
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in all_fixtures().items():
        (folder / name).write_bytes(data)
        print(folder / name)


if __name__ == "__main__":
    main()
