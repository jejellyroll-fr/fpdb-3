FROM python:3.11-trixie
ENV QT_QPA_PLATFORM=offscreen PIP_NO_CACHE_DIR=1 UV_NO_CACHE=1
RUN rm -f /etc/apt/sources.list /etc/apt/sources.list.d/* \
    && echo 'deb [check-valid-until=no] https://snapshot.debian.org/archive/debian/20261122T000000Z/ trixie main' > /etc/apt/sources.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
       git=1:2.47.3-0+deb13u1 cmake=3.31.6-2 build-essential=12.12 \
       libegl1=1.7.0-1+b2 libgl1=1.7.0-1+b2 libglib2.0-0t64=2.84.4-3~deb13u5 \
       libdbus-1-3=1.16.2-2 libxkbcommon0=1.7.0-2 libxcb-cursor0=0.1.5-1 \
       xvfb=2:21.1.16-1.3+deb13u4 xauth=1:1.1.2-1.1 libxkbcommon-x11-0=1.7.0-2 \
       libxcb-xkb1=1.17.0-2+b1 libxcb-icccm4=0.4.2-1 libxcb-image0=0.4.0-2+b2 \
       libxcb-keysyms1=0.4.1-1 libxcb-randr0=1.17.0-2+b1 libxcb-render-util0=0.3.10-1 \
       libxcb-shape0=1.17.0-2+b1 libxcb-xfixes0=1.17.0-2+b1 libxcb-xinerama0=1.17.0-2+b1 \
    && rm -rf /var/lib/apt/lists/*
RUN python -m pip install uv==0.12.7
WORKDIR /workspace
COPY . .
RUN python tools/install_ci_dependencies.py --extra build && chown -R 65534:65534 /workspace
USER 65534:65534
CMD ["python", "-m", "tools.hh_build_frozen_smoke"]
