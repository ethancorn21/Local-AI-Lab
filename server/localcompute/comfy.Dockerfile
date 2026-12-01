# ComfyUI for the local-compute image setup on the RTX 5060 Ti (lc-image-install builds it, lc-image runs it).
FROM python:3.12-slim
ARG TORCH_INDEX=https://download.pytorch.org/whl/cu128
ARG COMFY_REF=master
RUN apt-get update && apt-get install -y --no-install-recommends git libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir torch torchvision torchaudio --index-url "$TORCH_INDEX"
RUN git clone https://github.com/Comfy-Org/ComfyUI /comfy && cd /comfy && git checkout "$COMFY_REF" \
    && pip install --no-cache-dir -r requirements.txt && chmod -R a+rX /comfy
WORKDIR /comfy
ENTRYPOINT ["python", "main.py", "--listen", "0.0.0.0", "--port", "8188", "--disable-auto-launch"]
