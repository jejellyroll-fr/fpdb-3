FROM python:3.11-trixie
ENV QT_QPA_PLATFORM=offscreen PIP_NO_CACHE_DIR=1 UV_NO_CACHE=1
RUN apt-get update && apt-get install -y --no-install-recommends git cmake build-essential libegl1 libgl1 libglib2.0-0 libdbus-1-3 libxkbcommon0 libxcb-cursor0 && rm -rf /var/lib/apt/lists/*
RUN python -m pip install uv==0.12.7
WORKDIR /workspace
COPY . .
RUN python tools/install_ci_dependencies.py --extra build
RUN apt-get update && apt-get install -y --no-install-recommends xvfb xauth libxkbcommon-x11-0 libxcb-xkb1 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 libxcb-shape0 libxcb-xfixes0 libxcb-xinerama0 && rm -rf /var/lib/apt/lists/*
CMD ["python", "-m", "tools.hh_build_frozen_smoke"]
