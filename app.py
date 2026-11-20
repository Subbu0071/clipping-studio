"""Backward-compatible Flask entry point for Clipping Studio."""

from app import APP_VERSION, create_app


app = create_app()


if __name__ == "__main__":
    import os

    port = int(os.environ.get("CLIPPING_STUDIO_PORT", "5000"))
    print(f"Clipping Studio running locally at http://127.0.0.1:{port}")
    app.run(host="127.0.0.1", port=port, threaded=True)
