FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml README.md ./
COPY p2p ./p2p
RUN pip install --no-cache-dir .
EXPOSE 8080
CMD ["p2p-signal-server"]
