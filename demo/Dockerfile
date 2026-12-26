# Everything that decides how the demo looks: VHS with its fonts, Python, and
# RecoverPy with the dependencies of uv.lock. Built and run by record.sh.
FROM ghcr.io/astral-sh/uv:0.11.18 AS uv

FROM ghcr.io/charmbracelet/vhs:v2.0.1@sha256:fa3ee7d3a83ff04336b62cb9071ba81ad6a8ef3f55942d15b3d3cc40252b961c
RUN apt-get update \
    && apt-get install -y --no-install-recommends e2fsprogs \
    && rm -rf /var/lib/apt/lists/*
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PYTHON=3.14 UV_PYTHON_INSTALL_DIR=/opt/python UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1

# What gives the demo its mouse, apart from RecoverPy (demo/mouse).
RUN uv venv --python 3.14 /opt/mouse \
    && uv pip install --python /opt/mouse/bin/python pyte==0.8.2 pillow==12.0.0

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project
COPY recoverpy ./recoverpy
RUN uv sync --locked --no-dev

COPY demo /demo
ENV HOME=/home/sam XDG_CACHE_HOME=/tmp/cache PATH=/app/.venv/bin:$PATH COLORTERM=truecolor LANG=C.UTF-8
ENTRYPOINT ["/demo/render.sh"]
