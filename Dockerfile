# Public texlive/texlive full image, verified registry digest (2026-11-29).
# Override with --build-arg TEXLIVE_IMAGE=<your verified TeX Live image>.
ARG TEXLIVE_IMAGE=texlive/texlive@sha256:ce355cafd3d8680c7534aee5a55c7218de64570b03dba5ae80f63183cf041999
FROM ${TEXLIVE_IMAGE}

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MATHBANK_HOST=0.0.0.0 \
    MATHBANK_PORT=8000 \
    MATHBANK_DATA_DIR=/data

# Native PDF/TikZ and editable Word export are available without downloading
# desktop-only runtime components inside the running container.
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates python3 python3-venv pandoc fonts-noto-cjk fonts-liberation \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 mathbank \
    && useradd --uid 10001 --gid mathbank --create-home mathbank

WORKDIR /app
RUN python3 -m venv /opt/mathbank-venv
ENV PATH="/opt/mathbank-venv/bin:${PATH}"
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY main.py .env.example ./
COPY mathbank/ ./mathbank/
COPY static/ ./static/
COPY templates/ ./templates/
COPY scripts/__init__.py scripts/serve.py scripts/check_tex_runtime.py ./scripts/
RUN mkdir -p /data && chown mathbank:mathbank /data

# exam-zh's font=times selects Times New Roman, Arial and Courier New.
# Install the actual families before the existing non-root compilation check.
RUN sed -i '/^Components:/ { /contrib/! s/$/ contrib/; }' /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
       fontconfig ttf-mscorefonts-installer \
    && fc-cache -f \
    && rm -rf /var/lib/apt/lists/*

USER mathbank
# Validate with the actual service user, font cache and runtime libraries.
RUN python -m scripts.check_tex_runtime --require-year 2026 --smoke
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s --retries=3 \
    CMD python -c "import json,os,urllib.request; p=os.getenv('MATHBANK_PORT','8000'); r=json.load(urllib.request.urlopen('http://127.0.0.1:'+p+'/healthz',timeout=3)); assert r.get('ready') is True"
ENTRYPOINT []
CMD ["python", "-m", "scripts.serve"]
