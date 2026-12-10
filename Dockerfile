FROM python:3.11-slim-bookworm

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY rules.yml .

RUN useradd --system --uid 10001 --no-create-home app \
 && mkdir -p /app/data && chown app /app/data

ENV PYTHONUNBUFFERED=1
ENV STATE_PATH=/app/data/state.json
ENV RULES_PATH=/app/rules.yml

HEALTHCHECK --interval=30s --timeout=10s --retries=3 --start-period=15s \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8000/healthz').status == 200 else 1)"]

USER app

CMD ["uvicorn", "app.web.app:app", "--host", "0.0.0.0", "--port", "8000"]
