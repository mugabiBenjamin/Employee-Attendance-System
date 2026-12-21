"""ASGI entry point re-exporting the FastAPI ``app`` instance."""

from app.presentation.main import create_app

app = create_app()

__all__ = ["app", "create_app"]
