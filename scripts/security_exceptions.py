#!/usr/bin/env python3
"""Gestiona las excepciones de Grype con fecha de vencimiento.

Fuente de verdad: security/exceptions.json. Salida generada: .grype.yaml.

  python scripts/security_exceptions.py --write   valida y regenera .grype.yaml
  python scripts/security_exceptions.py --check   falla si hay errores, vencidas o .grype.yaml desactualizado (CI)

Reglas:
- Campos obligatorios: id, vulnerability, package.name, package.version,
  justification, owner, created, expires (YYYY-MM-DD).
- expires debe ser posterior a created y no superar MAX_DAYS días desde created.
- Una excepción vencida hace fallar --check y deja de aplicarse en .grype.yaml.

Solo usa la biblioteca estándar.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
SOURCE = ROOT / "security" / "exceptions.json"
OUTPUT = ROOT / ".grype.yaml"
MAX_DAYS = 90
REQUIRED = ("id", "vulnerability", "justification", "owner", "created", "expires")
ID_RE = re.compile(r"^(CVE-\d{4}-\d{4,}|GHSA-[a-z0-9]{4}-[a-z0-9]{4}-[a-z0-9]{4})$")
HEADER = "# Generado por scripts/security_exceptions.py desde security/exceptions.json. No editar a mano."


def load_entries() -> list:
    data = json.loads(SOURCE.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("exceptions"), list):
        raise SystemExit("security/exceptions.json debe tener la clave 'exceptions' con una lista.")
    return data["exceptions"]


def _parse_date(value, field: str, eid: str, errors: list):
    try:
        return dt.date.fromisoformat(value)
    except (TypeError, ValueError):
        errors.append(f"{eid}: '{field}' debe ser YYYY-MM-DD (valor: {value!r})")
        return None


def validate(entries: list, today: dt.date) -> tuple[list, list, list]:
    """Devuelve (errores, vencidas, activas)."""
    errors, expired, active, seen = [], [], [], set()
    for e in entries:
        if not isinstance(e, dict):
            errors.append("entrada no válida: debe ser un objeto")
            continue
        eid = str(e.get("id", "<sin id>"))
        missing = [f for f in REQUIRED if not e.get(f)]
        pkg = e.get("package")
        if not isinstance(pkg, dict) or not pkg.get("name") or not pkg.get("version"):
            missing.append("package.name/package.version")
        if missing:
            errors.append(f"{eid}: faltan campos {', '.join(missing)}")
            continue
        if eid in seen:
            errors.append(f"{eid}: id duplicado")
        seen.add(eid)
        if not ID_RE.match(str(e["vulnerability"])):
            errors.append(f"{eid}: 'vulnerability' debe ser CVE-AAAA-NNNN o GHSA-xxxx-xxxx-xxxx")
        created = _parse_date(e["created"], "created", eid, errors)
        expires = _parse_date(e["expires"], "expires", eid, errors)
        if created is None or expires is None:
            continue
        if created > today:
            errors.append(f"{eid}: 'created' no puede estar en el futuro")
            continue
        if expires <= created:
            errors.append(f"{eid}: 'expires' debe ser posterior a 'created'")
            continue
        if (expires - created).days > MAX_DAYS:
            errors.append(f"{eid}: el vencimiento supera {MAX_DAYS} días desde 'created'")
            continue
        if expires < today:
            expired.append(f"{eid} ({e['vulnerability']}, {pkg['name']} {pkg['version']}) venció el {expires}")
        else:
            active.append(e)
    return errors, expired, active


def render(active: list) -> str:
    if not active:
        return f"{HEADER}\nignore: []\n"
    lines = [HEADER, "ignore:"]
    for e in active:
        lines.append(f"  - vulnerability: {json.dumps(e['vulnerability'])}")
        lines.append("    package:")
        lines.append(f"      name: {json.dumps(e['package']['name'])}")
        lines.append(f"      version: {json.dumps(e['package']['version'])}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="regenera .grype.yaml")
    mode.add_argument("--check", action="store_true", help="valida y verifica sincronía (CI)")
    parser.add_argument("--today", help="fecha de referencia YYYY-MM-DD (para pruebas)")
    args = parser.parse_args(argv)

    today = dt.date.fromisoformat(args.today) if args.today else dt.date.today()
    errors, expired, active = validate(load_entries(), today)
    for msg in errors:
        print(f"ERROR: {msg}", file=sys.stderr)
    for msg in expired:
        print(f"VENCIDA: {msg}", file=sys.stderr)

    if args.write:
        if errors:
            print("No se escribió .grype.yaml por errores en la fuente.", file=sys.stderr)
            return 1
        OUTPUT.write_text(render(active), encoding="utf-8", newline="\n")
        print(f"OK: .grype.yaml generado con {len(active)} excepción(es) activa(s).")
        return 0

    problems = bool(errors or expired)
    expected = render(active)
    current = OUTPUT.read_text(encoding="utf-8") if OUTPUT.exists() else None
    if current != expected:
        print("ERROR: .grype.yaml no coincide con security/exceptions.json. Ejecutar --write y commitear.", file=sys.stderr)
        problems = True
    if problems:
        return 1
    print(f"OK: {len(active)} excepción(es) activa(s), ninguna vencida.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
