FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    PYTHONUTF8=1 \
    LITELLM_LOCAL_MODEL_COST_MAP=True \
    UV_LINK_MODE=copy

RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

# Hugging Face Spaces requires running containers as non-root UID 1000.
RUN useradd -m -u 1000 user

ENV HOME=/home/user \
    PATH=/home/user/.local/bin:/usr/local/bin:$PATH \
    UV_CACHE_DIR=/home/user/.cache/uv \
    TASKFACTORY_PROJECT_ROOT=/home/user/app

WORKDIR /home/user/app

COPY --chown=user:user pyproject.toml README.md ./
COPY --chown=user:user src ./src

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir uv \
    && pip install --no-cache-dir .

COPY --chown=user:user outputs ./outputs
COPY --chown=user:user docs ./docs
COPY --chown=user:user tests ./tests
COPY --chown=user:user .env.example ./.env.example

RUN mkdir -p /home/user/app/workspaces /home/user/app/jobs /home/user/.cache/uv \
    && chown -R user:user /home/user/app /home/user/.cache

USER user

# Pre-clone pallets/click @ 8.5.1, create isolated pytest venv, and index cartography at build time
# so live verification and task synthesis work immediately without cold-start clone latency.
RUN taskfactory init-repo --tag 8.5.1 --skip-tests --project-root /home/user/app \
    && python -c "from pathlib import Path; import json; from taskfactory.config import load_factory_config; from taskfactory.repo_manager import RepoManager; cfg = load_factory_config(Path('/home/user/app')); pinned = json.loads((cfg.workspaces_dir / 'pinned_repo.json').read_text()); RepoManager(cfg).ensure_repo_venv(Path(pinned['isolated_checkout']))" \
    && taskfactory inspect-repo --project-root /home/user/app

EXPOSE 7860

CMD ["sh", "-c", "uvicorn taskfactory.web:app --host 0.0.0.0 --port ${PORT:-7860}"]
