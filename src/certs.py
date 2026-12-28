from __future__ import annotations

import datetime as dt
import ipaddress
import json
import ssl
from pathlib import Path
from typing import Iterable, List, Tuple

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


def _utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _generate_ca(ca_cert_path: Path, ca_key_path: Path) -> Tuple[x509.Certificate, ec.EllipticCurvePrivateKey]:
    key = ec.generate_private_key(ec.SECP256R1())
    subject = issuer = x509.Name(
        [
            x509.NameAttribute(NameOID.COMMON_NAME, "MicBridge Local Root CA"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "MicBridge"),
        ]
    )
    now = _utc_now()
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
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
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    ca_cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    ca_key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return cert, key


def _load_ca(ca_cert_path: Path, ca_key_path: Path) -> Tuple[x509.Certificate, ec.EllipticCurvePrivateKey]:
    if ca_cert_path.exists() and ca_key_path.exists():
        try:
            cert = x509.load_pem_x509_certificate(ca_cert_path.read_bytes())
            key = serialization.load_pem_private_key(ca_key_path.read_bytes(), password=None)
            if isinstance(key, ec.EllipticCurvePrivateKey) and cert.not_valid_after_utc > _utc_now() + dt.timedelta(days=30):
                return cert, key
        except Exception:
            pass
    return _generate_ca(ca_cert_path, ca_key_path)


def _normalize_ips(ips: Iterable[str]) -> List[str]:
    valid: set[str] = {"127.0.0.1"}
    for raw in ips:
        try:
            addr = ipaddress.ip_address(raw.strip())
            if isinstance(addr, ipaddress.IPv4Address):
                valid.add(str(addr))
        except ValueError:
            continue
    return sorted(valid)


def _generate_server_cert(
    ca_cert: x509.Certificate,
    ca_key: ec.EllipticCurvePrivateKey,
    server_cert_path: Path,
    server_key_path: Path,
    meta_path: Path,
    ip_list: List[str],
) -> None:
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name(
        [
            x509.NameAttribute(NameOID.COMMON_NAME, "MicBridge Server"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "MicBridge"),
        ]
    )
    san_entries: List[x509.GeneralName] = [x509.DNSName("localhost")]
    for ip_str in ip_list:
        san_entries.append(x509.IPAddress(ipaddress.ip_address(ip_str)))

    now = _utc_now()
    # Stay under Apple iOS Safari's 398-day leaf certificate maximum.
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=395))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=True,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )
    server_cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    server_key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    meta_path.write_text(json.dumps({"ips": ip_list}, indent=2), encoding="utf-8")


def ensure_certificates(certs_dir: Path, ips: Iterable[str]) -> Tuple[Path, Path, Path]:
    """Ensure local Root CA and SAN leaf cert exist and match current IPs."""
    certs_dir.mkdir(parents=True, exist_ok=True)
    ca_cert_path = certs_dir / "ca.pem"
    ca_key_path = certs_dir / "ca-key.pem"
    server_cert_path = certs_dir / "server.pem"
    server_key_path = certs_dir / "server-key.pem"
    meta_path = certs_dir / "san_meta.json"

    ca_cert, ca_key = _load_ca(ca_cert_path, ca_key_path)
    ip_list = _normalize_ips(ips)

    need_regen = not (server_cert_path.exists() and server_key_path.exists() and meta_path.exists())
    if not need_regen:
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            existing_cert = x509.load_pem_x509_certificate(server_cert_path.read_bytes())
            existing_ips = meta.get("ips", [])
            if (
                not set(ip_list).issubset(set(existing_ips))
                or existing_cert.not_valid_after_utc < _utc_now() + dt.timedelta(days=30)
                or existing_cert.issuer != ca_cert.subject
            ):
                need_regen = True
        except Exception:
            need_regen = True

    if need_regen:
        _generate_server_cert(ca_cert, ca_key, server_cert_path, server_key_path, meta_path, ip_list)

    return ca_cert_path, server_cert_path, server_key_path


def build_ssl_context(server_cert_path: Path, server_key_path: Path) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(certfile=str(server_cert_path), keyfile=str(server_key_path))
    return ctx
