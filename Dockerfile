# Everything the app needs goes into the image, so nothing is downloaded when it runs.
FROM python:3.13-slim
RUN if ! command -v tesseract >/dev/null; then \
      apt-get update && apt-get install -y --no-install-recommends tesseract-ocr && rm -rf /var/lib/apt/lists/*; fi
WORKDIR /srv
COPY requirements*.txt ./
RUN pip install --no-cache-dir -r requirements.txt
RUN pip install --no-cache-dir -r requirements-extra.txt || echo "recipe-scrapers was not installed; the built-in readers will be used"
COPY app ./app
RUN useradd --uid 1000 --home /data ladle 2>/dev/null; mkdir -p /data && chown 1000:1000 /data
USER 1000:1000
ENV DATA_DIR=/data PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s \
  CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health', timeout=4)"
# The app reads the headers of a proxy itself, and only when TRUST_PROXY says there is one.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-server-header", "--no-proxy-headers"]
