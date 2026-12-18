FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN groupadd --system appuser && useradd --system --gid appuser appuser

COPY requirements.txt /app/
RUN pip install --no-cache-dir --default-timeout=120 --retries 5 --upgrade "pip>=26.3.1" \
    && pip install --no-cache-dir --default-timeout=120 --retries 5 -r requirements.txt

COPY . /app/

RUN mkdir -p /app/staticfiles /app/private_uploads \
    && chmod +x /app/scripts/entrypoint.sh /app/scripts/backup_db.sh /app/scripts/restore_db.sh \
    && DJANGO_SECRET_KEY=build-only-placeholder \
       POSTGRES_DB=placeholder POSTGRES_USER=placeholder POSTGRES_PASSWORD=placeholder POSTGRES_HOST=localhost \
       python manage.py collectstatic --noinput --settings=config.settings.production \
    && chown -R appuser:appuser /app/staticfiles /app/private_uploads

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os, urllib.request; hosts = [x.strip() for x in os.getenv('DJANGO_ALLOWED_HOSTS', '').split(',') if x.strip() and x.strip() != '*']; h = hosts[0] if hosts else '127.0.0.1'; h = ('health' + h) if h.startswith('.') else h; req = urllib.request.Request('http://127.0.0.1:8000/health/ready/', headers={'Host': h}); r = urllib.request.urlopen(req, timeout=4); assert r.status == 200" || exit 1

ENTRYPOINT ["/app/scripts/entrypoint.sh"]
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "2", "--threads", "2", "--timeout", "60"]
