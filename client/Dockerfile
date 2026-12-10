FROM python:3.15-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --root-user-action=ignore -r requirements.txt

RUN useradd --create-home --uid 10001 app

# Tests reuse this image so the block replies are validated against the same
# openai SDK version the client runs; pytest stays out of the runtime image.
FROM base AS test
RUN pip install --no-cache-dir --root-user-action=ignore pytest==9.2.0
USER app

FROM base AS client
COPY app.py .
USER app

ENTRYPOINT ["python", "app.py"]
