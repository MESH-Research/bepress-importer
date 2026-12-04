# The record check: a small Flask app and the data file it shows.
# Sign-offs are not in the image: they are written to /data, which the
# compose file puts on a volume.

FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH

# The app runs as a user of its own, who owns nothing but /data and what is
# copied in below.
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin recordcheck \
    && mkdir -p /app /data \
    && chown recordcheck:recordcheck /data

WORKDIR /app

# The dependencies first, so that a new data file does not install them again.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# The app and the data, owned by the app's user whatever their mode was in
# the folder: the data file may have been written readable by its owner only.
COPY --chown=recordcheck:recordcheck recordcheck ./recordcheck
COPY --chown=recordcheck:recordcheck data ./data

ENV TESTING_DATA=/app/data/testing.sqlite3 \
    TESTING_SIGNOFFS=/data/signoffs.sqlite3

USER recordcheck
EXPOSE 8000

# One worker: the sign-offs file has one writer at a time. Several threads,
# so that one slow page does not hold up the others. The proxy in front says
# whether the tester came by https. gunicorn's control socket is not used,
# and the app's user has no home directory to keep it in.
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "1", "--threads", "8", \
     "--access-logfile", "-", "--forwarded-allow-ips", "*", "--no-control-socket", \
     "recordcheck.app:create_app()"]
