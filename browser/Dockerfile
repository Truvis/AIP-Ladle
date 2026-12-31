# A real browser, for recipe sites that don't answer a plain request. It has no access to Ladle's data.
FROM python:3.13-slim
# Xvfb is a screen in memory for its window. The fonts are for the pictures of a page that people see in Ladle.
RUN apt-get update && apt-get install -y --no-install-recommends xvfb fonts-liberation && \
    if ! command -v chromium >/dev/null && ! command -v google-chrome >/dev/null; then \
      apt-get install -y --no-install-recommends chromium; fi && rm -rf /var/lib/apt/lists/*
COPY serve.py /srv/serve.py
RUN mkdir -p /state && chown 1000:1000 /state && chmod 700 /state
# Chromium keeps its files in /tmp, and they are gone when the container stops. Only cookies are kept, in /state.
ENV HOME=/tmp PORT=3000 STATE_DIR=/state PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
VOLUME /state
USER 1000:1000
EXPOSE 3000
HEALTHCHECK --interval=60s --timeout=30s --start-period=30s \
  CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:3000/health', timeout=25)"
CMD ["python", "/srv/serve.py"]
