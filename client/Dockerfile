FROM python:3.15-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app
COPY app.py .

RUN useradd --create-home --uid 10001 app
USER app

ENTRYPOINT ["python", "app.py"]
