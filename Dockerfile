FROM ghcr.io/astral-sh/uv:0.13.13 AS uv

FROM python:3.15-slim AS build

COPY --from=uv /uv /bin/uv
ENV UV_PROJECT_ENVIRONMENT=/venv \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never
WORKDIR /src
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.15-slim

# Nothing installs packages at runtime: drop pip, its bundled wheel, and the
# interpreter's dev tools so they aren't shipped (or scanned) in the image.
RUN rm -rf /usr/local/lib/python3.*/site-packages/pip \
           /usr/local/lib/python3.*/site-packages/pip-*.dist-info \
           /usr/local/lib/python3.*/ensurepip \
           /usr/local/lib/python3.*/idlelib \
           /usr/local/bin/pip* /usr/local/bin/idle* /usr/local/bin/pydoc*

ENV PATH=/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
COPY --from=build /venv /venv
WORKDIR /app
COPY gunicorn.conf.py ./

USER 65534:65534
EXPOSE 8080
ENTRYPOINT ["lestrade"]
