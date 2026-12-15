FROM python:3.14-slim AS build
WORKDIR /build
COPY pyproject.toml LICENSE LICENSE-MIT LICENSE-FONTS MODEL_CARD.md NOTICE README.md ./
COPY src/yoomly/ src/yoomly/
RUN python -m pip wheel --no-cache-dir --wheel-dir /wheels .

FROM python:3.14-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN --mount=from=build,source=/wheels,target=/wheels \
    python -m pip install --no-cache-dir --no-index --find-links=/wheels yoomly
COPY docker/start.py /app/start.py
ARG REVISION
LABEL org.opencontainers.image.revision=$REVISION
# The launcher prepares an empty bind mount and drops to UID/GID 10001.
EXPOSE 8000
# Waitress handles KeyboardInterrupt and closes the application on exit.
STOPSIGNAL SIGINT
CMD ["python", "/app/start.py"]
