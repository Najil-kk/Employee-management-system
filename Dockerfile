# Employee Management System - production image
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    FLASK_APP=app

WORKDIR /app

# Run as an unprivileged user
RUN groupadd --system app && useradd --system --gid app --home-dir /app app

# Install dependencies first so Docker can cache this layer
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .
RUN chown -R app:app /app
USER app

EXPOSE 8000

# 1) create tables (waits for MySQL) and optional first admin, 2) start Gunicorn
CMD ["sh", "-c", "flask init-db && exec gunicorn --bind 0.0.0.0:8000 --workers 2 --threads 4 --timeout 60 --access-logfile - --error-logfile - app:app"]
