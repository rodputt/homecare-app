release: python migrate.py && python seed.py --if-demo
web: gunicorn app:app --workers 1 --threads 4 --max-requests 500 --max-requests-jitter 50 --timeout 60 --graceful-timeout 25 --access-logfile -
worker: python worker.py
