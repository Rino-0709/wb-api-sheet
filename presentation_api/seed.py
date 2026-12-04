"""Compatibility entry point: python -m presentation_api.seed --file JSON."""

import argparse

from presentation_api.manage import main


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", required=True)
    parser.add_argument("--workspace")
    args = parser.parse_args()
    argv = ["seed", args.file]
    if args.workspace:
        argv.extend(["--workspace", args.workspace])
    raise SystemExit(main(argv))
