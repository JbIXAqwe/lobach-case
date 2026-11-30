FROM apache/superset:6.1.0

USER root
ARG BI_PYPI_INDEX=https://pypi.org/simple
RUN uv pip install --python /app/.venv/bin/python --index-url "$BI_PYPI_INDEX" --no-cache --only-binary :all: psycopg2-binary==2.9.13
USER superset
