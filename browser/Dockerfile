# A real browser, for recipe sites that don't answer a plain request. It has no access to Ladle's data.
FROM python:3.13-slim
RUN if ! command -v chromium >/dev/null && ! command -v google-chrome >/dev/null; then \
      apt-get update && apt-get install -y --no-install-recommends chromium && rm -rf /var/lib/apt/lists/*; fi
COPY serve.py /srv/serve.py
# Chromium keeps its files in /tmp, and they are gone when the container stops.
ENV HOME=/tmp PORT=3000 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 1000:1000
EXPOSE 3000
HEALTHCHECK --interval=60s --timeout=30s --start-period=30s \
  CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:3000/health', timeout=25)"
CMD ["python", "/srv/serve.py"]
