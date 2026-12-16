"""Allow executing the standalone worker via `python -m backend.app.workers`."""

from backend.app.workers.main import main

if __name__ == "__main__":
    raise SystemExit(main())
