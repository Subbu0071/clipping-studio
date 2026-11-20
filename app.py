"""Backward-compatible Flask entry point for Clipping Studio."""

from app import APP_VERSION, create_app


app = create_app()


if __name__ == "__main__":
    import os

    print("Clipping Studio running locally at http://127.0.0.1:5000")
    app.run(host="127.0.0.1", port=int(os.environ.get("CLIPPING_STUDIO_PORT", "5000")), threaded=True)
