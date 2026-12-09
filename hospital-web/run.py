"""Start the HIS web console.

    python run.py                 # http://localhost:5000
    PORT=8080 python run.py       # another port

Without DATABASE_URL the app builds an offline SQLite demo from the
repository's sample SQL on first start (see README.md).
"""
import os

from app import create_app

app = create_app()

if __name__ == "__main__":
    app.run(
        debug=os.environ.get("FLASK_DEBUG", "0") == "1",
        host=os.environ.get("HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", "5000")),
    )
