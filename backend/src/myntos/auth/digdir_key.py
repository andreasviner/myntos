"""Print the public JWK to register with Digdir, or generate a new key pair.

Registering a client in Samarbeidsportalen means pasting a **public** JWK into
a form. The private half stays here; the portal never sees it, and neither does
anything that writes logs. This module exists because getting that one step
wrong is the single most common way the whole integration silently fails: the
``kid`` in the JWT header has to be the ``kid`` the portal recorded, and there
is no error message that says so: Maskinporten answers ``invalid_client`` and
leaves you guessing whether the key, the id or the environment is wrong.

    # what to register for the key already configured in .env
    uv run python -m myntos.auth.digdir_key show

    # a fresh 4096-bit key pair for a new client
    uv run python -m myntos.auth.digdir_key generate --out ../secrets/idporten.pem

Both print the public JWK and the ``kid``. ``generate`` writes the private key
as a PEM with owner-only permissions and prints the two environment variables
to set; it refuses to overwrite an existing file, because the file it would
overwrite may be the only copy of a key some registration depends on.

Registered keys **expire after at most one year** (Digdir's rule), so rotation
is a scheduled task and not an emergency: generate a second key, register it
alongside the first, switch the ``*_KID`` variable, then remove the old one from
the portal.
"""

from __future__ import annotations

import argparse
import json
import os
import stat
import sys
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
)

from myntos.auth.signing_keys import (
    _MINIMUM_KEY_SIZE,
    DIGDIR_KEY_MAX_AGE_DAYS,
    DIGDIR_KEY_WARN_BEFORE_DAYS,
    KeyAgeState,
    SigningKeyError,
    check_key_file_age,
    load_signing_key,
    public_jwk,
)
from myntos.core.config import Settings, get_settings

# Digdir's floor is 2048. 4096 costs a few milliseconds per token request, once
# per token, and the key lives for a year - there is nothing to save here.
_KEY_SIZE = 4096

# ``bankid`` is not a Digdir client, but its key is read the same way and
# registered the same way, as public key material pasted into a dashboard
# (Idura's: the application's OpenID Connect settings, "Client JWKS"), so it is
# shown here rather than by a second tool that would say the same thing.
_CLIENTS = ("maskinporten", "idporten", "bankid")
_DIGDIR_CLIENTS = ("maskinporten", "idporten")


def _key_path(settings: Settings, client: str) -> tuple[Path | None, str | None]:
    """The configured key file and ``kid`` for one client."""
    if client == "maskinporten":
        return settings.maskinporten_key_file, settings.maskinporten_kid
    if client == "bankid":
        return settings.bankid_key_file, settings.bankid_kid
    return settings.idporten_key_file, settings.idporten_kid


def _show(client: str) -> int:
    """Print what to register for a key that is already configured."""
    settings = get_settings()
    path, kid = _key_path(settings, client)
    if path is None:
        print(
            f"No key configured for {client}: set "
            f"{client.upper()}_JWK_PATH in .env first, or run "
            f"'python -m myntos.auth.digdir_key generate' to make one.",
            file=sys.stderr,
        )
        return 1

    try:
        # Loaded with the configured kid so this reports exactly what the token
        # requests will send, including the case where a PEM has no kid at all,
        # which is the failure this command exists to make visible.
        signing_key = load_signing_key(path, kid=kid)
    except SigningKeyError as error:
        print(f"{error}", file=sys.stderr)
        # A PEM without a kid still has a registrable public half, and printing
        # it is the whole point of being asked. Only fall through when no kid
        # was configured, so a rejected weak/invalid key is never described as fine.
        if kid is None or not kid.strip():
            return _show_unregistered(path)
        return 1

    jwk = public_jwk(signing_key.key, kid=signing_key.kid)
    print(f"{client}: {path}")
    print(f"kid: {signing_key.kid}")
    if client == "bankid":
        # Idura's guide registers a JWK *set*, so that is what is printed.
        print("Public JWKS to register as the broker application's client JWKS:")
        print(json.dumps({"keys": [jwk]}, indent=2))
        return 0
    print("Public JWK to register in Samarbeidsportalen:")
    print(json.dumps(jwk, indent=2))
    return 0


def _show_unregistered(path: Path) -> int:
    """Print the public JWK for a key with no usable ``kid`` configured."""
    from cryptography.exceptions import UnsupportedAlgorithm
    from cryptography.hazmat.primitives.serialization import load_pem_private_key

    try:
        key = load_pem_private_key(path.read_bytes(), password=None)
    except (OSError, ValueError, TypeError, UnsupportedAlgorithm):
        return 1
    if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < _MINIMUM_KEY_SIZE:
        return 1

    jwk = public_jwk(key)
    print()
    print("The key itself is fine. Register this public JWK, then set the")
    print(f"*_KID variable to {jwk['kid']}:")
    print(json.dumps(jwk, indent=2))
    return 1


def _generate(out: Path) -> int:
    """Write a new private key and print what to register and configure."""
    if out.exists():
        print(
            f"{out} already exists. Refusing to overwrite it: a key file may "
            "be the only copy of a key some registration depends on.",
            file=sys.stderr,
        )
        return 1

    key = rsa.generate_private_key(public_exponent=65537, key_size=_KEY_SIZE)
    pem = key.private_bytes(
        encoding=Encoding.PEM,
        format=PrivateFormat.PKCS8,
        encryption_algorithm=NoEncryption(),
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    # Create atomically with owner-only mode (0600) and O_EXCL so the private
    # key is never world-readable even briefly and an existing file or symlink
    # can never be overwritten via TOCTOU.
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(out, flags, stat.S_IRUSR | stat.S_IWUSR)
    except FileExistsError:
        print(
            f"{out} already exists. Refusing to overwrite it: a key file may "
            "be the only copy of a key some registration depends on.",
            file=sys.stderr,
        )
        return 1
    with os.fdopen(fd, "wb") as handle:
        if hasattr(os, "fchmod"):
            os.fchmod(handle.fileno(), stat.S_IRUSR | stat.S_IWUSR)
        handle.write(pem)

    jwk = public_jwk(key)
    # The public half goes to a file of its own, next to the key. Copying a
    # 4096-bit modulus out of a terminal is how a truncated key gets registered,
    # and a truncated key is answered with the same `invalid_client` as a wrong
    # one. This file is safe to open, mail or paste anywhere: it is the public
    # half, and the private exponent is not in it.
    public_path = out.with_suffix(".public.jwk.json")
    public_path.write_text(json.dumps(jwk, indent=2) + "\n", encoding="utf-8")

    print(f"Wrote a new {_KEY_SIZE}-bit private key to {out}")
    print(f"Wrote the public JWK to register to {public_path}")
    print()
    print(f"kid: {jwk['kid']}")
    print()
    print("Register the contents of that file in Samarbeidsportalen, then set")
    print("for a Maskinporten client:")
    print(f"  MASKINPORTEN_JWK_PATH={out}")
    print(f"  MASKINPORTEN_KID={jwk['kid']}")
    print("or the IDPORTEN_ or BANKID_ equivalents for those clients.")
    print()
    # Both have happened: the 2026-10-09 ID-porten test key came back with a
    # UUID, and the 2026-11-25 Maskinporten test key kept the kid printed here.
    # So read it back rather than predict it.
    print("Read the kid back from the portal after registering: it may keep the")
    print("one above or assign its own (a UUID), and the portal's value is the")
    print("one the JWT header has to carry.")
    return 0


def _has_inline_key(settings: Settings, client: str) -> bool:
    if client == "maskinporten":
        return settings.maskinporten_key_material is not None
    if client == "bankid":
        return settings.bankid_key_material is not None
    return settings.idporten_key_material is not None


def _check_age(
    client: str | None,
    *,
    warn_days: int = DIGDIR_KEY_WARN_BEFORE_DAYS,
    max_age_days: int = DIGDIR_KEY_MAX_AGE_DAYS,
) -> int:
    """Check file age of configured Digdir signing keys against the 1-year limit.

    Exits 0 when every checked key is within budget (or unconfigured), and 1
    when any key is within ``warn_days`` of expiry, expired, or unreadable on
    disk, so the command can be run directly from a timer or health check.
    """
    settings = get_settings()
    targets = (client,) if client is not None else _DIGDIR_CLIENTS
    exit_code = 0
    for target in targets:
        path, _ = _key_path(settings, target)
        if path is None:
            if _has_inline_key(settings, target):
                print(f"{target}: inline JWK env var configured (no file mtime to check)")
            else:
                print(f"{target}: not configured")
            continue
        try:
            status = check_key_file_age(
                path,
                client=target,
                max_age_days=max_age_days,
                warn_before_days=warn_days,
            )
        except SigningKeyError as error:
            print(f"{target}: ERROR ({error})", file=sys.stderr)
            exit_code = 1
            continue
        modified = status.modified_at.strftime("%Y-%m-%d")
        if status.state is KeyAgeState.EXPIRED:
            print(
                f"{target}: EXPIRED - {status.path} (mtime {modified}, {status.age_days} days old, "
                f"limit {max_age_days} days) - rotate now"
            )
            exit_code = 1
        elif status.state is KeyAgeState.EXPIRING_SOON:
            print(
                f"{target}: WARN - {status.path} (mtime {modified}, {status.age_days} days old, "
                f"{status.days_remaining} days left) - schedule rotation"
            )
            exit_code = 1
        else:
            print(
                f"{target}: OK - {status.path} (mtime {modified}, {status.age_days} days old, "
                f"{status.days_remaining} days left)"
            )
    return exit_code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m myntos.auth.digdir_key",
        description="Public JWKs for Digdir client registration.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    show = commands.add_parser("show", help="print the public JWK for a configured key")
    show.add_argument("client", nargs="?", default="maskinporten", choices=_CLIENTS)

    generate = commands.add_parser("generate", help="generate a new client key pair")
    generate.add_argument("--out", type=Path, required=True, help="where to write the PEM")

    check = commands.add_parser(
        "check-age",
        help="check whether configured Maskinporten/ID-porten key files are nearing 1-year expiry",
    )
    check.add_argument("client", nargs="?", default=None, choices=_CLIENTS)
    check.add_argument(
        "--warn-days",
        type=int,
        default=DIGDIR_KEY_WARN_BEFORE_DAYS,
        help="warn when fewer than this many days remain before 365 days (default: 30)",
    )

    args = parser.parse_args(argv)
    if args.command == "generate":
        return _generate(args.out)
    if args.command == "check-age":
        return _check_age(args.client, warn_days=args.warn_days)
    return _show(args.client)


if __name__ == "__main__":  # pragma: no cover - entry point
    raise SystemExit(main())
