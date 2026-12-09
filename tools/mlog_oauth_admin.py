"""Administrative commands for the local Mlogent OAuth state store."""
import argparse
import sys

from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

import mlog_oauth


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    disable = commands.add_parser("disable-client",
                                  help="disable a dynamic client and revoke its grants")
    disable.add_argument("client_id")
    args = parser.parse_args(argv)
    if args.command == "disable-client":
        if not mlog_oauth.disable_client(args.client_id):
            parser.exit(1, "Unknown dynamic client.\n")
        print("Dynamic client disabled; related codes and token families revoked.")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
