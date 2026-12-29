# The family's phone page. Steps for Unraid are in web/README.md.
FROM python:3.13-slim
WORKDIR /app
COPY bambu_price.py phone_page.py update_amazon_prices.py ./
COPY db/schema.sql db/
COPY web/app.js web/style.css web/
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# Unraid's own "nobody" user, which owns the files in its shares.
USER 99:100
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=1m --timeout=5s --start-period=10s CMD ["python3", "-c", \
    "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/style.css', timeout=4)"]
CMD ["python3", "phone_page.py", "/data/filament.db", "--create", "--host", "0.0.0.0"]
