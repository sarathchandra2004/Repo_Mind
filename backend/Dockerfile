FROM python:3.12-slim

# git: required at runtime by app/services/git_clone.py (invoked directly
# as a subprocess, never via a shell).
# ca-certificates: required for TLS verification of both the GitHub API
# (httpx) and HTTPS git clones.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

EXPOSE 8000

# Overridden per-service in docker-compose.yml (api runs migrations then
# uvicorn; worker runs the polling loop).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
