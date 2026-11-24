"""Revisor automático de PRs con Gemini filtrando únicamente código fuente (src/)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

DEFAULT_MODEL = "gemini-2.5-flash"
FALLBACK_MODELS = ("gemini-2.5-flash", "gemini-2.0-flash", "gemini-flash-lite-latest")
DEFAULT_MAX_DIFF_CHARS = 30_000

SYSTEM_PROMPT = """Eres un revisor senior de código para un proyecto Python 3.12 / FastAPI
con Arquitectura Hexagonal y PostgreSQL (SQLAlchemy 2 async / Alembic).

Reglas de revisión:
- Enfócate únicamente en bugs reales, riesgos de seguridad (JWT, RBAC, SQL, inyección,
  fugas de datos), problemas de concurrencia, violaciones de Arquitectura Hexagonal o
  regresiones funcionales.
- NO reportes estilo/formato ni imports desordenados (Ruff e import-linter ya corren en CI).
- Verifica tus afirmaciones contra el diff exacto; si algo es correcto, no inventes problemas.
- Responde en español, de forma concisa y accionable en Markdown:
  1. **Resumen** (2-3 líneas).
  2. **Hallazgos** agrupados por severidad (`🔴 Crítico`, `🟠 Importante`, `🟡 Menor`),
     indicando archivo y línea aproximada. Si no hay hallazgos relevantes, indícalo
     explícitamente y aprueba el cambio.
"""


def _run_git(*args: str) -> str:
    res = subprocess.run(
        ["git", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} falló: {res.stderr.strip()}")
    return res.stdout


def build_filtered_diff(base_sha: str, head_sha: str, max_chars: int) -> tuple[str, str, bool]:
    pathspecs = ["--", "src/", ":!*.lock", ":!*__pycache__*", ":!*.pyc"]
    stat = _run_git("diff", "--stat", f"{base_sha}...{head_sha}", *pathspecs).strip()
    diff = _run_git("diff", "--unified=3", f"{base_sha}...{head_sha}", *pathspecs)
    truncated = False
    if len(diff) > max_chars:
        diff = diff[:max_chars] + "\n\n... [diff truncado por límite de caracteres] ..."
        truncated = True
    return stat, diff, truncated


def call_gemini(api_key: str, model: str, prompt: str) -> str:
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:generateContent?key={api_key}"
    )
    payload = {
        "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.1, "maxOutputTokens": 2048},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    candidates = data.get("candidates") or []
    if not candidates:
        raise RuntimeError(f"Respuesta vacía de Gemini ({model}): {data}")
    parts = candidates[0].get("content", {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts).strip()
    if not text:
        raise RuntimeError(f"Sin texto en respuesta de Gemini ({model}).")
    return text


def call_gemini_with_fallback(api_key: str, preferred_model: str, prompt: str) -> tuple[str, str]:
    models = [preferred_model] + [m for m in FALLBACK_MODELS if m != preferred_model]
    last_error: Exception | None = None
    for model in models:
        for attempt in range(2):
            try:
                return model, call_gemini(api_key, model, prompt)
            except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, RuntimeError) as exc:
                last_error = exc
                print(
                    f"[gemini-review] Falló {model} (intento {attempt + 1}/2): {exc}",
                    file=sys.stderr,
                )
                if attempt == 0:
                    time.sleep(3)
    raise RuntimeError(f"No se pudo obtener respuesta de Gemini: {last_error}")


def post_pr_comment(repo: str, pr_number: str, token: str, body: str) -> None:
    url = f"https://api.github.com/repos/{repo}/issues/{pr_number}/comments"
    req = urllib.request.Request(
        url,
        data=json.dumps({"body": body}).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        if resp.status not in (200, 201):
            raise RuntimeError(f"Error publicando comentario en GitHub: HTTP {resp.status}")


def main() -> int:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    github_token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    pr_number = os.environ.get("PR_NUMBER", "").strip()
    base_sha = os.environ.get("BASE_SHA", "").strip()
    head_sha = os.environ.get("HEAD_SHA", "").strip()
    preferred_model = os.environ.get("GEMINI_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
    max_chars = int(os.environ.get("MAX_DIFF_CHARS", str(DEFAULT_MAX_DIFF_CHARS)))

    missing = [
        name
        for name, val in [
            ("GEMINI_API_KEY", api_key),
            ("GITHUB_TOKEN", github_token),
            ("GITHUB_REPOSITORY", repo),
            ("PR_NUMBER", pr_number),
            ("BASE_SHA", base_sha),
            ("HEAD_SHA", head_sha),
        ]
        if not val
    ]
    if missing:
        print(f"[gemini-review] Faltan variables de entorno: {', '.join(missing)}", file=sys.stderr)
        return 1

    stat, diff, truncated = build_filtered_diff(base_sha, head_sha, max_chars)
    if not diff.strip():
        body = (
            "## 🤖 Code Review by Gemini\n\n"
            "No se detectaron cambios de código en `src/` para revisar en este PR "
            "(solo documentación, specs o archivos excluidos)."
        )
        post_pr_comment(repo, pr_number, github_token, body)
        return 0

    trunc_note = (
        "\n> ⚠️ *El diff de `src/` excedió el límite configurado y fue acotado a "
        f"{max_chars} caracteres.*\n"
        if truncated
        else ""
    )
    prompt = (
        f"### Resumen de archivos modificados en `src/`\n```\n{stat}\n```\n\n"
        f"### Diff filtrado (`src/`)\n```diff\n{diff}\n```"
    )
    used_model, review_text = call_gemini_with_fallback(api_key, preferred_model, prompt)
    comment = (
        f"## 🤖 Code Review by Gemini (`{used_model}` — diff filtrado a `src/`)\n"
        f"{trunc_note}\n"
        f"{review_text}\n"
    )
    post_pr_comment(repo, pr_number, github_token, comment)
    print(f"[gemini-review] Comentario publicado en PR #{pr_number} usando {used_model}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
