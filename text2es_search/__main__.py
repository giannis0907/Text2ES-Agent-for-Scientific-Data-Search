from __future__ import annotations

from infrastructure.config import get_settings


def main() -> None:
    try:
        import uvicorn
    except ModuleNotFoundError as exc:
        raise SystemExit(
            "Missing runtime dependency: uvicorn. "
            "Run `python -m pip install -r requirements.txt` in the active Python environment."
        ) from exc

    settings = get_settings()
    uvicorn.run(
        "main:app",
        host=settings.app_host,
        port=settings.app_port,
        reload=False,
    )


if __name__ == "__main__":
    main()
