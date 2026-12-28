FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr curl && rm -rf /var/lib/apt/lists/*
WORKDIR /app
# The accurate Hindi and English models, checked against known fingerprints
RUN mkdir models && for l in hin eng; do curl -fsSL --retry 5 --retry-all-errors -o models/$l.traineddata https://github.com/tesseract-ocr/tessdata_best/raw/4.1.0/$l.traineddata; done \
 && echo "bd2e65a2184af08a167b0be2439e91fa5edbc4394399ca2f692b843ae26e78d6  models/hin.traineddata" | sha256sum -c \
 && echo "8280aed0782fe27257a68ea10fe7ef324ca0f8d85bd2fd145d1c2b560bcb66ba  models/eng.traineddata" | sha256sum -c
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY engine engine
COPY web web
RUN useradd -m app && mkdir data && chown app data
USER app
ENV QUOTA_DB=/app/data/quota.db PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
CMD ["sh", "-c", "exec uvicorn web.app:app --host 0.0.0.0 --port ${PORT:-8000} --no-server-header --log-level warning"]
