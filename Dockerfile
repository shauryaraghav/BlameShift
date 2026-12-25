FROM python:3.10-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DEPLOYPULSE_HOST=0.0.0.0 \
    DEPLOYPULSE_PORT=5050

RUN apt-get update && apt-get install -y --no-install-recommends gcc libpq-dev curl git \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 5050

HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
  CMD curl -fsS http://127.0.0.1:5050/healthz || exit 1

CMD ["python", "app.py", "--host", "0.0.0.0", "--port", "5050"]
