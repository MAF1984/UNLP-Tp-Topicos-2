import hashlib
import json


def canonical_request_hash(method: str, route: str, body: dict) -> str:
    """D6: sha256(json_canónico + "|" + método + "|" + ruta), en hexadecimal.

    `json_canónico` ordena las claves y no deja espacios; un cuerpo ausente se canoniza como `{}`;
    `ruta` es el path con los parámetros ya sustituidos y sin query.
    """
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(f"{canonical}|{method.upper()}|{route}".encode()).hexdigest()
