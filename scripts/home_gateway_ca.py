#!/usr/bin/env python3
"""Create the certificate authority the home HTTPS gateway signs with.

A home network has no public name, so no public authority will issue it a
certificate. Families install this one on each device instead, including their
children's. An ordinary private CA could then impersonate ANY website to those
devices if the home server were ever compromised, so this one carries critical
X.509 name constraints: it is valid only for home-network names and private
addresses. Caddy's built-in CA cannot do that, which is why this script exists.

Runs as a one-shot container before the gateway starts
(docker/compose/docker-compose.home.yml, `snflwr-gateway-ca`). Idempotent: an
existing CA is kept, because replacing it means setting up every device again.
It is replaced only when it cannot work: unreadable, nearly expired, or not
permitted to cover the address the home server now has.

Layout under --data-dir (the gateway's /data volume):
    snflwr-ca/public/snflwr-home.crt    served to devices
    snflwr-ca/public/fingerprint.txt    served to devices
    snflwr-ca/private/root.key          never served; mode 0600
"""

from __future__ import annotations

import argparse
import ipaddress
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

COMMON_NAME = "snflwr.ai Home"
VALIDITY = timedelta(days=3650)
RENEW_BEFORE = timedelta(days=30)

# Names that never resolve on the public internet, and private address space.
HOME_DOMAINS = ("localhost", "local", "lan", "home", "internal", "home.arpa")
HOME_NETWORKS = (
    "127.0.0.0/8",
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "169.254.0.0/16",
    "100.64.0.0/10",  # carrier-grade NAT, used by Tailscale and similar
    "::1/128",
    "fc00::/7",
    "fe80::/10",
)


def _as_ip(host: str):
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


def _constraints_for(host: str) -> x509.NameConstraints:
    domains = list(HOME_DOMAINS)
    networks = [ipaddress.ip_network(n) for n in HOME_NETWORKS]
    address = _as_ip(host)
    if address is not None:
        if not any(
            address in net for net in networks if net.version == address.version
        ):
            networks.append(ipaddress.ip_network(host))
    elif host and not _domain_covered(host, domains):
        domains.append(host.lower())
    permitted: list[x509.GeneralName] = [x509.DNSName(d) for d in domains]
    permitted += [x509.IPAddress(n) for n in networks]
    return x509.NameConstraints(permitted_subtrees=permitted, excluded_subtrees=None)


def _domain_covered(host: str, domains: list[str]) -> bool:
    host = host.lower()
    return any(host == d or host.endswith("." + d) for d in domains)


def covers(cert: x509.Certificate, host: str) -> bool:
    """True if the CA's name constraints let it sign a certificate for host."""
    permitted = (
        cert.extensions.get_extension_for_class(
            x509.NameConstraints
        ).value.permitted_subtrees
        or []
    )
    address = _as_ip(host)
    if address is not None:
        return any(
            isinstance(p, x509.IPAddress)
            and isinstance(p.value, (ipaddress.IPv4Network, ipaddress.IPv6Network))
            and address in p.value
            for p in permitted
        )
    return _domain_covered(
        host, [p.value for p in permitted if isinstance(p, x509.DNSName)]
    )


def fingerprint(cert: x509.Certificate) -> str:
    return cert.fingerprint(hashes.SHA256()).hex(":").upper()


def unusable_reason(cert_path: Path, key_path: Path, host: str) -> str | None:
    """Why the CA on disk has to be replaced, or None to keep it."""
    if not cert_path.exists() and not key_path.exists():
        return "none exists yet"
    try:
        cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
        key = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
        if key.public_key() != cert.public_key():
            return "its key does not match"
        cert.verify_directly_issued_by(cert)
        if not covers(cert, host):
            return f"it is not permitted to cover {host}"
    except (
        OSError,
        ValueError,
        TypeError,
        InvalidSignature,
        x509.ExtensionNotFound,
    ) as exc:
        return f"it cannot be read ({type(exc).__name__})"
    if cert.not_valid_after_utc - datetime.now(timezone.utc) < RENEW_BEFORE:
        return "it is about to expire"
    return None


def create_ca(host: str) -> tuple[bytes, bytes, x509.Certificate]:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "snflwr.ai"),
            x509.NameAttribute(NameOID.COMMON_NAME, COMMON_NAME),
        ]
    )
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        # Tolerate a device whose clock is a little behind the server's.
        .not_valid_before(now - timedelta(hours=1))
        .not_valid_after(now + VALIDITY)
        # Path length 1: this root signs Caddy's intermediate, which signs sites.
        .add_extension(x509.BasicConstraints(ca=True, path_length=1), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=False,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False
        )
        .add_extension(_constraints_for(host), critical=True)
        .sign(key, hashes.SHA256())
    )
    key_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return cert.public_bytes(serialization.Encoding.PEM), key_pem, cert


def _write(path: Path, data: bytes, mode: int) -> None:
    """Write atomically, so an interrupted start never leaves half a file."""
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def ensure_ca(data_dir: Path, host: str) -> tuple[x509.Certificate, str | None]:
    """Return the CA to use and, if one had to be created, the reason."""
    public, private = data_dir / "snflwr-ca/public", data_dir / "snflwr-ca/private"
    cert_path, key_path = public / "snflwr-home.crt", private / "root.key"

    reason = unusable_reason(cert_path, key_path, host)
    if reason is None:
        cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
    else:
        public.mkdir(parents=True, exist_ok=True)
        private.mkdir(parents=True, exist_ok=True)
        private.chmod(0o700)
        cert_pem, key_pem, cert = create_ca(host)
        # Caddy caches an intermediate and site certificates signed by the
        # previous root. Left behind, they would be served and never validate.
        for stale in ("caddy/pki/authorities/local", "caddy/certificates/local"):
            shutil.rmtree(data_dir / stale, ignore_errors=True)
        _write(key_path, key_pem, 0o600)
        _write(cert_path, cert_pem, 0o644)
    _write(public / "fingerprint.txt", (fingerprint(cert) + "\n").encode(), 0o644)
    return cert, reason


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--data-dir", type=Path, default=Path("/data"))
    parser.add_argument("--host", default=os.getenv("HOME_LAN_HOST") or "localhost")
    args = parser.parse_args(argv)

    cert, reason = ensure_ca(args.data_dir, args.host)
    if reason:
        print(f"[gateway-ca] created a new home certificate: {reason}")
    else:
        print("[gateway-ca] keeping the existing home certificate")
    print(f"[gateway-ca] SHA-256 {fingerprint(cert)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
