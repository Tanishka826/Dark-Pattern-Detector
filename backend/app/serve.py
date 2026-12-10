"""Start the local backend. It can only bind 127.0.0.1 (enforced by Settings validation).

    PYTHONPATH=backend python -m app.serve
"""
import uvicorn

from app.config import get_settings


def main() -> None:
    settings = get_settings()
    # access_log is off so no request line is written for each analysed page.
    uvicorn.run("app.main:app", host=settings.host, port=settings.port, access_log=False, log_level="info")


if __name__ == "__main__":
    main()
