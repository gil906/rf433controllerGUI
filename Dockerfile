FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
      gcc python3-dev libgpiod-dev curl && \
    rm -rf /var/lib/apt/lists/*

COPY app/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ .

EXPOSE 8433
ENV DATA_DIR=/data
VOLUME /data

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8433"]
