FROM python:3.11-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    gcc g++ \
    ffmpeg \
    curl \
    fonts-liberation \
    fonts-noto-cjk \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --upgrade pip setuptools wheel \
    && pip install --no-cache-dir -r requirements.txt

COPY k.py background_engine.py shorts_v8.py ./
COPY shine/ ./shine/

RUN mkdir -p /app/shine_data/{backgrounds,voice,final,music,fonts} \
    /app/Appatheia_data/{backgrounds,voice,final,music,fonts} \
    /app/output/{reels,longform,audio}

EXPOSE 5000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -f http://localhost:5000/health || exit 1

CMD ["python", "k.py"]
