"""Entrada do Gunicorn (Procfile: web: gunicorn app:app)."""
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # pragma: no cover
    pass

from homecare import create_app

app = create_app()

if __name__ == "__main__":
    app.run(port=5000, debug=True)
