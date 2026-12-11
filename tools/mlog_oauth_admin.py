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
    grant = commands.add_parser("grant-ops", help="grant ops:diagnostics to a verified provider identity")
    grant.add_argument("issuer", choices=sorted(mlog_oauth.OPS_ISSUERS))
    grant.add_argument("subject", help="immutable provider subject ID, never an email or display name")
    revoke = commands.add_parser("revoke-ops", help="revoke ops:diagnostics and invalidate its token epoch")
    revoke.add_argument("issuer", choices=sorted(mlog_oauth.OPS_ISSUERS))
    revoke.add_argument("subject", help="immutable provider subject ID")
    identity = commands.add_parser("ops-subject",
                                   help="derive the stable Ops protocol subject for a provider identity")
    identity.add_argument("issuer", choices=sorted(mlog_oauth.OPS_ISSUERS))
    identity.add_argument("subject", help="immutable provider subject ID")
    args = parser.parse_args(argv)
    if args.command == "disable-client":
        if not mlog_oauth.disable_client(args.client_id):
            parser.exit(1, "Unknown dynamic client.\n")
        print("Dynamic client disabled; related codes and token families revoked.")
        return 0
    if args.command == "grant-ops":
        if not mlog_oauth.grant_ops(args.issuer, args.subject):
            parser.exit(1, "Invalid issuer or subject.\n")
        print("Granted ops:diagnostics to the verified provider identity.")
        return 0
    if args.command == "revoke-ops":
        if not mlog_oauth.revoke_ops(args.issuer, args.subject):
            parser.exit(1, "No matching Ops grant.\n")
        print("Revoked ops:diagnostics. Existing access and refresh tokens no longer qualify.")
        return 0
    if args.command == "ops-subject":
        subject = mlog_oauth.ops_principal_id(args.issuer, args.subject)
        if subject is None:
            parser.exit(1, "Invalid issuer or subject.\n")
        print(subject)
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
